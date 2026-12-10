"""POST /analyze: the existing Stage 5C pipeline behind a local-only HTTP endpoint.

Privacy and safety rules enforced here:
  * request bodies are limited to 1 MiB, checked against Content-Length and again while streaming;
  * nothing from the request (page text, bodies, findings) is logged, stored or written anywhere;
    the only log line is the exception *type* of an unexpected failure;
  * only loopback clients, loopback Host headers and extension/localhost Origins are accepted;
  * the text classifier is never run here: only the rule-based pipeline is exposed.
"""
import json
import logging
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from app.config import get_settings
from app.pipeline import AnalysisReport, analyze_extraction
from app.signals import ExtractionError, PairHint

MAX_REQUEST_BYTES = 1024 * 1024
MAX_PAIR_HINTS = 50
LOOPBACK_CLIENTS = {"127.0.0.1", "::1"}
ALLOWED_HOST_NAMES = {"127.0.0.1", "localhost"}
ALLOWED_ENVELOPE_KEYS = {"extraction", "pair_hints"}

logger = logging.getLogger("dpd.analyze")
router = APIRouter()


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        {"error": {"code": code, "message": message[:300]}}, status_code=status, headers={"Cache-Control": "no-store"}
    )


def _problem(exc: ValidationError) -> str:
    # Location and rule only; pydantic's `input` (the offending value, possibly page text) is never included.
    first = exc.errors()[0]
    where = ".".join(str(p) for p in first["loc"]) or "request"
    return f"{where}: {first['msg']}"


def _forbidden(request: Request) -> JSONResponse | None:
    client = request.client.host if request.client else None
    host = request.headers.get("host", "").split(":")[0].lower()
    origin = request.headers.get("origin")
    if client not in LOOPBACK_CLIENTS or host not in ALLOWED_HOST_NAMES:
        return _error(403, "forbidden", "This service only accepts requests from this computer.")
    if origin is not None and not (origin.startswith("chrome-extension://") or origin in get_settings().cors_origin_list):
        return _error(403, "forbidden", "Requests from this origin are not accepted.")
    return None


@router.post(
    "/analyze",
    response_model=AnalysisReport,
    tags=["analysis"],
    summary="Analyse one extension extraction (rule-based pipeline only)",
    description=(
        "Body: a JSON object `{\"extraction\": <extension JSON, schema 0.1.x>, \"pair_hints\": [optional]}`, at most "
        "1 MiB, `Content-Type: application/json`. Returns the Stage 5C `AnalysisReport`. Findings are potential "
        "signals, not legal determinations. The text classifier is never run."
    ),
)
async def analyze(request: Request) -> JSONResponse:
    denied = _forbidden(request)
    if denied:
        return denied

    declared = request.headers.get("content-length")
    if declared is not None:
        if not declared.isdigit():
            return _error(400, "invalid_request", "Invalid Content-Length header.")
        if int(declared) > MAX_REQUEST_BYTES:
            return _error(413, "payload_too_large", f"Request body exceeds {MAX_REQUEST_BYTES} bytes.")
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        return _error(415, "unsupported_media_type", "Content-Type must be application/json.")

    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_REQUEST_BYTES:
            return _error(413, "payload_too_large", f"Request body exceeds {MAX_REQUEST_BYTES} bytes.")

    try:
        data: Any = json.loads(bytes(body))
    except (ValueError, RecursionError):  # includes UnicodeDecodeError and JSONDecodeError
        return _error(400, "invalid_json", "The request body is not valid JSON.")

    if not isinstance(data, dict):
        return _error(422, "invalid_request", "The request body must be a JSON object.")
    unknown = sorted(set(data) - ALLOWED_ENVELOPE_KEYS)
    if unknown:
        return _error(422, "invalid_request", f"Unexpected field(s): {', '.join(map(str, unknown))[:100]}.")
    if "extraction" not in data:
        return _error(422, "invalid_request", "Missing required field: extraction.")

    hints: list[PairHint] | None = None
    raw_hints = data.get("pair_hints")
    if raw_hints is not None:
        if not isinstance(raw_hints, list) or len(raw_hints) > MAX_PAIR_HINTS:
            return _error(422, "invalid_pair_hints", f"pair_hints must be a list of at most {MAX_PAIR_HINTS} items.")
        try:
            hints = [PairHint.model_validate(h) for h in raw_hints]
        except ValidationError as exc:
            return _error(422, "invalid_pair_hints", _problem(exc))

    try:
        report = analyze_extraction(data["extraction"], hints)
    except ExtractionError as exc:
        return _error(422, "invalid_extraction", str(exc))
    except ValueError as exc:  # pair designations that do not fit this extraction
        return _error(422, "invalid_pair_hints", str(exc))
    except Exception as exc:  # noqa: BLE001 - never surface or log request-derived content
        logger.warning("analysis failed with %s", type(exc).__name__)
        return _error(500, "internal_error", "The analysis failed unexpectedly.")

    return JSONResponse(json.loads(report.model_dump_json()), headers={"Cache-Control": "no-store"})
