"""Static checks on the Chrome extension: minimal permissions, no network code, no unsafe patterns."""
import json
import re
from pathlib import Path

import pytest

EXT = Path(__file__).resolve().parents[2] / "extension"
MANIFEST = json.loads((EXT / "manifest.json").read_text(encoding="utf-8"))
SHIPPED = [p for p in EXT.rglob("*") if p.is_file() and "test" not in p.relative_to(EXT).parts]
SHIPPED_CODE = [p for p in SHIPPED if p.suffix in {".js", ".html", ".css"}]

FORBIDDEN_CODE = {
    r"\bfetch\b": "fetch",
    r"XMLHttpRequest": "XMLHttpRequest",
    r"\bWebSocket\b": "WebSocket",
    r"\bEventSource\b": "EventSource",
    r"sendBeacon": "sendBeacon",
    r"importScripts": "importScripts",
    r"\beval\s*\(": "eval()",
    r"new\s+Function\s*\(": "new Function()",
    r"\.innerHTML\s*=": "innerHTML assignment",
    r"insertAdjacentHTML": "insertAdjacentHTML",
    r"document\.write": "document.write",
    r"chrome\.(cookies|history|webRequest|storage|downloads|runtime\.sendMessage)": "unneeded chrome API",
}


ANALYZE_ORIGIN = "http://127.0.0.1:8000"


def test_manifest_v3_with_minimum_permissions():
    assert MANIFEST["manifest_version"] == 3
    assert sorted(MANIFEST["permissions"]) == ["activeTab", "scripting"]


def test_only_the_local_backend_is_a_host_permission():
    # Stage 5D decision: exactly one narrowly scoped host permission, loopback IPv4, fixed port, no wildcards elsewhere.
    assert MANIFEST["host_permissions"] == [f"{ANALYZE_ORIGIN}/*"]


@pytest.mark.parametrize(
    "key",
    [
        "optional_permissions", "optional_host_permissions", "content_scripts", "background",
        "externally_connectable", "web_accessible_resources", "declarative_net_request", "devtools_page",
        "content_security_policy",
    ],
)
def test_manifest_has_no_broad_or_unneeded_capabilities(key):
    assert key not in MANIFEST


def test_manifest_references_existing_files():
    assert (EXT / MANIFEST["action"]["default_popup"]).is_file()
    assert (EXT / "content" / "extractor.js").is_file()


def test_extension_files_present():
    for rel in ["content/extractor.js", "popup/popup.html", "popup/popup.css", "popup/popup.js", "popup/summarize.js"]:
        assert (EXT / rel).is_file(), rel


CLIENT = EXT / "popup" / "analyze_client.js"


@pytest.mark.parametrize("path", SHIPPED_CODE, ids=lambda p: str(p.relative_to(EXT)))
def test_no_network_or_unsafe_patterns(path):
    text = path.read_text(encoding="utf-8")
    forbidden = dict(FORBIDDEN_CODE)
    if path == CLIENT:
        forbidden.pop(r"\bfetch\b")  # the one module allowed to use the network; constrained by the tests below
    hits = [label for pattern, label in forbidden.items() if re.search(pattern, text)]
    assert not hits, f"{path.relative_to(EXT)} contains {hits}"


@pytest.mark.parametrize("path", SHIPPED_CODE, ids=lambda p: str(p.relative_to(EXT)))
def test_only_the_local_backend_url_appears_anywhere(path):
    urls = re.findall(r"https?://[^\s\"'`<>)]+", path.read_text(encoding="utf-8"))
    assert all(u.startswith(ANALYZE_ORIGIN) for u in urls), (path.name, urls)


def test_network_access_is_confined_to_the_analyze_client():
    client = CLIENT.read_text(encoding="utf-8")
    assert len(re.findall(r"\bfetchImpl\(", client)) == 1  # a single request site
    assert 'ANALYZE_URL = "http://127.0.0.1:8000/analyze"' in client
    for option in ('method: "POST"', 'credentials: "omit"', 'cache: "no-store"', 'referrerPolicy: "no-referrer"', "signal:"):
        assert option in client, option
    for other in SHIPPED_CODE:
        if other != CLIENT:
            assert not re.search(r"\bfetch\b|fetchImpl|analyzeExtraction\(", other.read_text(encoding="utf-8")) or other.name == "popup.js", other.name


def test_analyze_url_is_covered_by_the_declared_host_permission():
    client = CLIENT.read_text(encoding="utf-8")
    url = re.search(r'ANALYZE_URL = "([^"]+)"', client).group(1)
    pattern = MANIFEST["host_permissions"][0]
    assert url.startswith(pattern[:-1]) and pattern.endswith("/*")  # "http://127.0.0.1:8000/" + path


def test_data_is_sent_only_from_the_analyze_click_handler():
    popup = (EXT / "popup" / "popup.js").read_text(encoding="utf-8")
    calls = [m.start() for m in re.finditer(r"analyzeExtraction\(", popup)]
    assert len(calls) == 1, "exactly one call site"
    start = popup.index("async function analyze()")
    end = popup.index("\nasync function copyJson()")
    assert start < calls[0] < end, "the call must be inside analyze()"
    assert '$("analyze").addEventListener("click", analyze);' in popup
    toplevel = popup[:start] + popup[end:]
    assert "analyzeExtraction(" not in toplevel and "analyze()" not in toplevel.replace("async function analyze()", "")


def test_client_enforces_the_one_mib_limit_and_a_timeout():
    client = CLIENT.read_text(encoding="utf-8")
    assert "MAX_REQUEST_BYTES = 1024 * 1024" in client and re.search(r"TIMEOUT_MS = \d+", client)
    assert "AbortController" in client and "payload_too_large" in client


def test_popup_discloses_what_is_sent_and_where():
    html = (EXT / "popup" / "popup.html").read_text(encoding="utf-8")
    assert "Analyze page" in html and "http://127.0.0.1:8000" in html and "this computer" in html
    assert "does not store or log" in html and "Form-field values are never read" in html


def test_popup_html_has_no_inline_script_or_handlers_or_remote_assets():
    html = (EXT / "popup" / "popup.html").read_text(encoding="utf-8")
    for tag in re.findall(r"<script\b[^>]*>", html):
        assert "src=" in tag, "inline <script> is not allowed"
    assert not re.search(r"\son[a-z]+\s*=", html), "inline event handler"
    for ref in re.findall(r'(?:src|href)="([^"]+)"', html):
        assert not re.match(r"[a-z]+:", ref) and not ref.startswith("//"), ref


def test_extractor_never_reads_form_values_or_credentials():
    src = (EXT / "content" / "extractor.js").read_text(encoding="utf-8")
    assert not re.search(r"\.value\b", src), "extractor must not read .value"
    for needle in ("document.cookie", "localStorage", "sessionStorage", "location.search", "location.hash"):
        assert needle not in src, needle


def test_extractor_reports_page_url_without_query_or_fragment():
    src = (EXT / "content" / "extractor.js").read_text(encoding="utf-8")
    assert "url: `${win.location.origin}${win.location.pathname}`" in src
    # location.href may only appear as the base for resolving a link's origin, never as an output field
    assert not re.search(r"url:\s*win\.location\.href", src)
