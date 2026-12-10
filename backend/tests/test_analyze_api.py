import copy
import json
import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import analyze_api, serve
from app.analyze_api import MAX_REQUEST_BYTES
from app.config import Settings
from app.main import app
from app.pipeline import AnalysisReport, analyze_extraction
from app.signals import PairHint

SAMPLE_PATH = Path(__file__).parent / "fixtures" / "extraction_sample.json"
PAIR = {"pair_id": "popup", "accept_element_id": "e29", "decline_element_id": "e30"}
JSON_HEADERS = {"Content-Type": "application/json"}
MARKER = "PRIVATE-PAGE-TEXT-MARKER-7f3a"


@pytest.fixture
def sample():
    return json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))


@pytest.fixture
def client():
    return TestClient(
        app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000), raise_server_exceptions=False
    )


def post(client, body, headers=None, **kw):
    if not isinstance(body, (bytes, str)):
        body = json.dumps(body)
    return client.post("/analyze", content=body, headers={**JSON_HEADERS, **(headers or {})}, **kw)


def code(resp):
    return resp.json()["error"]["code"]


# ============================================================================ success and contract
def test_valid_request_returns_the_existing_report_contract(client, sample):
    r = post(client, {"extraction": sample})
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store"
    body = r.json()
    report = AnalysisReport.model_validate(body)  # exactly the Stage 5C schema
    assert report == analyze_extraction(sample)
    assert body["rules"]["total"] == 5 and body["rules"]["assessed"] == 0 and body["rules"]["assessment"] == "none"
    assert {s["status"] for s in body["rules"]["per_rule"]} == {"insufficient_signals"}
    assert body["findings"] == [] and body["outcome"] == "no_findings_reported"
    assert body["pipeline_version"] and body["source"]["element_count"] == 30


def test_classifier_is_never_enabled_through_the_endpoint(client, sample, monkeypatch):
    import app.pipeline as pipeline

    monkeypatch.setattr(pipeline, "classify_elements", lambda *a, **k: pytest.fail("classifier must not run"))
    body = post(client, {"extraction": sample, "pair_hints": [PAIR]}).json()
    assert body["classifier_enabled"] is False and body["experimental"] is None
    src = Path(analyze_api.__file__).read_text(encoding="utf-8")
    assert "experimental_classifier" not in src and "ExperimentalClassifier" not in src and "load_model" not in src


def test_pair_hints_produce_findings_with_element_ids(client, sample):
    body = post(client, {"extraction": sample, "pair_hints": [PAIR]}).json()
    assert body["rules"]["assessed"] == 1 and body["rules"]["triggered"] == 1
    f = body["findings"][0]
    assert f["finding"]["category"] == "interface_interference" and f["element_ids"] == ["e29", "e30"]
    bs1 = next(r for r in body["rules"]["per_rule"] if r["rule_id"] == "BS-001")
    assert {m["refers_to"] for m in bs1["missing"]} == {"e2", "e6", "e8", "e14"}


def test_charset_in_content_type_is_accepted(client, sample):
    assert post(client, {"extraction": sample}, headers={"Content-Type": "application/json; charset=utf-8"}).status_code == 200


# ============================================================================ validation errors (4xx)
def test_invalid_json(client):
    for body in (b"", b"{not json", b"\xff\xfe\x00", b"[" * 100_000):
        r = post(client, body)
        assert (r.status_code, code(r)) == (400, "invalid_json"), body[:10]


@pytest.mark.parametrize("body", [[1, 2], "text", 5, None])
def test_non_object_bodies_are_rejected(client, body):
    r = post(client, json.dumps(body))
    assert (r.status_code, code(r)) == (422, "invalid_request")


def test_envelope_rules(client, sample):
    assert code(post(client, {})) == "invalid_request"
    r = post(client, {"extraction": sample, "classifier": True})
    assert r.status_code == 422 and code(r) == "invalid_request" and "classifier" in r.json()["error"]["message"]


def test_invalid_extraction_schema(client, sample):
    bad = copy.deepcopy(sample)
    bad["schema_version"] = "9.9.9"
    r = post(client, {"extraction": bad})
    assert (r.status_code, code(r)) == (422, "invalid_extraction")
    assert "schema_version" in r.json()["error"]["message"]
    for mutate in (
        lambda d: d.pop("elements"),
        lambda d: d["elements"][0].update(kind="iframe"),
        lambda d: d["elements"][1].update(id=d["elements"][0]["id"]),
        lambda d: d["elements"][0]["rect"].update(width=-1),
        lambda d: d["elements"][0]["state"].update(checked="yes"),
    ):
        broken = copy.deepcopy(sample)
        mutate(broken)
        r = post(client, {"extraction": broken})
        assert (r.status_code, code(r)) == (422, "invalid_extraction")
    assert code(post(client, {"extraction": "text"})) == "invalid_extraction"
    assert code(post(client, {"extraction": None})) == "invalid_extraction"


def test_invalid_pair_hints(client, sample):
    cases = [
        [{"pair_id": "p", "accept_element_id": "e15", "decline_element_id": "e404"}],  # unknown element
        [{"pair_id": "p", "accept_element_id": "e15", "decline_element_id": "e15"}],  # identical
        [{"pair_id": "p", "accept_element_id": "e2", "decline_element_id": "e16"}],  # not a button/link
        [{"pair_id": "", "accept_element_id": "e15", "decline_element_id": "e16"}],  # malformed
        [{"pair_id": "p", "accept_element_id": "e15", "decline_element_id": "e16", "extra": 1}],
        ["not an object"],
        "not a list",
        [PAIR] * 2,  # duplicate pair_id
        [dict(PAIR, pair_id=f"p{i}") for i in range(51)],  # too many
    ]
    for hints in cases:
        r = post(client, {"extraction": sample, "pair_hints": hints})
        assert (r.status_code, code(r)) == (422, "invalid_pair_hints"), hints


def test_validation_errors_do_not_echo_request_content(client, sample):
    bad = copy.deepcopy(sample)
    bad["elements"][0]["text"] = MARKER
    bad["elements"][0]["kind"] = "iframe"
    r = post(client, {"extraction": bad, "pair_hints": [{"pair_id": MARKER}]})
    assert MARKER not in r.text
    bad2 = copy.deepcopy(sample)
    bad2["elements"][0]["label_text"] = MARKER
    bad2["elements"][0]["rect"]["width"] = -1
    assert MARKER not in post(client, {"extraction": bad2}).text


def test_wrong_method_and_media_type(client, sample):
    assert client.get("/analyze").status_code == 405
    for headers in ({"Content-Type": "text/plain"}, {"Content-Type": "application/x-www-form-urlencoded"}):
        r = client.post("/analyze", content=json.dumps({"extraction": sample}), headers=headers)
        assert (r.status_code, code(r)) == (415, "unsupported_media_type")
    r = client.post("/analyze", content=json.dumps({"extraction": sample}), headers={"Content-Type": ""})
    assert r.status_code == 415


# ============================================================================ size limit (1 MiB)
def padded(sample, size):
    raw = json.dumps({"extraction": sample}).encode()
    assert len(raw) < size
    return raw + b" " * (size - len(raw))  # trailing whitespace keeps it valid JSON


def test_body_of_exactly_one_mib_is_accepted_and_one_byte_more_is_rejected(client, sample):
    assert MAX_REQUEST_BYTES == 1_048_576
    ok = post(client, padded(sample, MAX_REQUEST_BYTES))
    assert ok.status_code == 200
    too_big = post(client, padded(sample, MAX_REQUEST_BYTES + 1))
    assert (too_big.status_code, code(too_big)) == (413, "payload_too_large")
    assert "1048576" in too_big.json()["error"]["message"]


def test_large_body_is_rejected_before_parsing(client):
    r = post(client, b"x" * (3 * MAX_REQUEST_BYTES))  # not even JSON: the size gate comes first
    assert (r.status_code, code(r)) == (413, "payload_too_large")


def test_streamed_body_without_content_length_is_still_limited(client, sample):
    raw = padded(sample, MAX_REQUEST_BYTES + 1)

    def chunks():
        for i in range(0, len(raw), 64 * 1024):
            yield raw[i : i + 64 * 1024]

    r = client.post("/analyze", content=chunks(), headers=JSON_HEADERS)
    assert r.request.headers.get("content-length") is None  # genuinely chunked
    assert (r.status_code, code(r)) == (413, "payload_too_large")
    ok = client.post("/analyze", content=iter([padded(sample, MAX_REQUEST_BYTES)]), headers=JSON_HEADERS)
    assert ok.status_code == 200


def test_declared_content_length_over_the_limit_is_rejected_without_reading_the_body(client):
    r = client.post("/analyze", content=b"{}", headers={**JSON_HEADERS, "Content-Length": str(2 * MAX_REQUEST_BYTES)})
    assert (r.status_code, code(r)) == (413, "payload_too_large")  # the tiny body would otherwise be a 422


def test_bad_content_length_header(client, sample):
    r = client.post("/analyze", content=b"{}", headers={**JSON_HEADERS, "Content-Length": "abc"})
    assert r.status_code in (400, 422)  # rejected by the HTTP stack or by the endpoint, never processed


# ============================================================================ local-only guards
def test_non_loopback_client_is_refused(sample):
    remote = TestClient(app, base_url="http://127.0.0.1:8000", client=("192.168.1.20", 50000))
    r = post(remote, {"extraction": sample})
    assert (r.status_code, code(r)) == (403, "forbidden")


@pytest.mark.parametrize("host", ["evil.example", "evil.example:8000", "192.168.1.5:8000", "0.0.0.0:8000", "127.0.0.1.evil.example"])
def test_foreign_host_headers_are_refused(client, sample, host):
    r = post(client, {"extraction": sample}, headers={"Host": host})
    assert (r.status_code, code(r)) == (403, "forbidden")


def test_web_page_origins_are_refused_but_extension_origin_is_accepted(client, sample):
    for origin in ("https://evil.example", "http://localhost:3000", "null"):
        assert post(client, {"extraction": sample}, headers={"Origin": origin}).status_code == 403
    assert post(client, {"extraction": sample}, headers={"Origin": "chrome-extension://abcdefghijklmnopabcdefghijklmnop"}).status_code == 200
    assert post(client, {"extraction": sample}, headers={"Origin": "http://127.0.0.1:8000"}).status_code == 200
    assert post(client, {"extraction": sample}).status_code == 200  # no Origin (curl, tests)


def test_cors_stays_narrow_with_no_wildcard(client):
    evil = client.options("/analyze", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})
    assert "access-control-allow-origin" not in evil.headers
    local = client.options("/analyze", headers={"Origin": "http://127.0.0.1:8000", "Access-Control-Request-Method": "POST"})
    assert local.headers.get("access-control-allow-origin") == "http://127.0.0.1:8000"
    assert "*" not in {v for k, v in local.headers.items() if k.startswith("access-control")}


def test_health_endpoint_is_unchanged(sample):
    plain = TestClient(app)  # default test client: not loopback, and /health needs no guard
    assert plain.get("/health").json() == {"status": "ok", "service": "dark-pattern-detector", "version": "0.1.0"}


# ============================================================================ binding / launcher
@pytest.mark.parametrize("host", ["0.0.0.0", "::", "::1", "localhost", "192.168.1.5", "", "127.0.0.2"])
def test_settings_refuse_any_host_but_loopback_ipv4(monkeypatch, host):
    monkeypatch.setenv("DPD_HOST", host)
    with pytest.raises(Exception, match="127.0.0.1"):
        Settings()


@pytest.mark.parametrize("port", ["0", "80", "1023", "65536", "-1"])
def test_settings_refuse_privileged_or_invalid_ports(monkeypatch, port):
    monkeypatch.setenv("DPD_PORT", port)
    with pytest.raises(Exception):
        Settings()


def test_default_settings_bind_loopback_port_8000(monkeypatch):
    monkeypatch.delenv("DPD_HOST", raising=False)
    monkeypatch.delenv("DPD_PORT", raising=False)
    s = Settings()
    assert (s.host, s.port) == ("127.0.0.1", 8000)


def test_launcher_binds_only_loopback_with_no_access_log(monkeypatch):
    calls = []
    monkeypatch.setattr(serve.uvicorn, "run", lambda *a, **k: calls.append((a, k)))
    monkeypatch.setenv("DPD_HOST", "127.0.0.1")
    serve.get_settings.cache_clear()
    try:
        serve.main()
    finally:
        serve.get_settings.cache_clear()
    (args, kwargs), = calls
    assert args == ("app.main:app",) and kwargs["host"] == "127.0.0.1" and kwargs["access_log"] is False


def test_no_all_interfaces_address_in_shipped_code_or_docs_commands():
    root = Path(__file__).resolve().parents[2]
    for path in [*(root / "backend" / "app").rglob("*.py"), root / ".env.example"]:
        assert "0.0.0.0" not in path.read_text(encoding="utf-8").replace("must never listen", ""), path.name


# ============================================================================ privacy
def test_page_text_is_never_logged_or_written(client, sample, tmp_path, monkeypatch, caplog):
    monkeypatch.chdir(tmp_path)
    caplog.set_level(logging.DEBUG)
    logging.getLogger().setLevel(logging.DEBUG)
    marked = copy.deepcopy(sample)
    marked["elements"][1]["label_text"] = MARKER
    marked["elements"][1]["text"] = MARKER
    marked["page"]["title"] = MARKER
    post(client, {"extraction": marked, "pair_hints": [PAIR]})  # success
    post(client, {"extraction": marked, "pair_hints": [{"pair_id": MARKER}]})  # validation failure
    bad = copy.deepcopy(marked)
    bad["elements"][0]["kind"] = MARKER
    post(client, {"extraction": bad})
    post(client, json.dumps(marked) + "{")  # invalid JSON containing the marker
    post(client, padded(marked, MAX_REQUEST_BYTES + 1))  # oversize
    assert MARKER not in caplog.text
    assert list(tmp_path.iterdir()) == []  # nothing written to the working directory


def test_unexpected_failures_return_a_generic_500_and_log_only_the_exception_type(client, sample, monkeypatch, caplog):
    def boom(*a, **k):
        raise RuntimeError(MARKER)

    monkeypatch.setattr(analyze_api, "analyze_extraction", boom)
    caplog.set_level(logging.DEBUG)
    r = post(client, {"extraction": sample})
    assert (r.status_code, code(r)) == (500, "internal_error")
    assert MARKER not in r.text and MARKER not in caplog.text
    assert "RuntimeError" in caplog.text


def test_endpoint_code_has_no_persistence_or_network_calls():
    import re

    banned_imports = r"^\s*(import|from)\s+(requests|httpx|urllib|socket|ssl|http\.client|aiohttp|sqlite3|shelve|pickle|dbm|tempfile)\b"
    banned_calls = r"\bopen\(|\.write\(|write_text|write_bytes|\bprint\(|logger\.(info|debug)|logging\.(info|debug)"
    for name in ("analyze_api.py", "pipeline.py", "serve.py"):
        text = (Path(__file__).parents[1] / "app" / name).read_text(encoding="utf-8")
        assert not re.search(banned_imports, text, re.M), name
        assert not re.search(banned_calls, text), name


def test_pair_hints_validate_against_the_same_model_as_the_pipeline(sample):
    assert analyze_extraction(sample, [PairHint(**PAIR)]).rules.triggered == 1


# ============================================================================ extension <-> backend contract fixtures
@pytest.mark.parametrize("name, hints", [("analysis_report_none.json", None), ("analysis_report_partial.json", [PAIR])])
def test_report_fixtures_used_by_the_extension_tests_match_what_the_backend_emits(client, sample, name, hints):
    fixture = json.loads((Path(__file__).parent / "fixtures" / name).read_text(encoding="utf-8"))
    body = {"extraction": sample} if hints is None else {"extraction": sample, "pair_hints": hints}
    assert post(client, body).json() == fixture  # regenerate the fixtures if the report contract changes on purpose
