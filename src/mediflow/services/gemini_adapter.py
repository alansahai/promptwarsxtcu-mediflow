"""Optional Gemini REST rewrite adapter with silent fallback."""

import json
import logging
import urllib.error
import urllib.request

from mediflow.config import AppSettings
from mediflow.domain.models import Facility, Insight, Medicine

logger = logging.getLogger(__name__)
_GEMINI_URL_TEMPLATE = (
    "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
)


def rewrite_with_gemini(
    insight: Insight,
    facility: Facility,
    medicine: Medicine,
    settings: AppSettings,
) -> str | None:
    """Optionally polish the deterministic explanation with Gemini, failing silently."""
    api_key = settings.gemini_api_key
    if not api_key:
        return None
    request = _build_request(insight, (facility, medicine), settings, api_key)
    return _execute_request(request, settings)


def _build_prompt(insight: Insight, facility: Facility, medicine: Medicine) -> str:
    """Format a compact, PII-free prompt for Gemini narrative polishing."""
    return (
        "Rewrite this regional pharmacy supply decision into 2-3 concise sentences for a "
        "Regional Health Supply Coordinator. Preserve every number, date, and facility code. "
        "Do not invent facts.\n\n"
        f"Facility: {facility.id} ({facility.name})\n"
        f"Medicine: {medicine.id} ({medicine.name})\n"
        f"Recommended action: {insight.recommended_action.value}\n"
        f"Deterministic explanation: {insight.explanation}"
    )


def _build_request(
    insight: Insight,
    pair: tuple[Facility, Medicine],
    settings: AppSettings,
    api_key: str,
) -> urllib.request.Request:
    """Construct the non-PII Gemini generateContent HTTP request."""
    facility, medicine = pair
    prompt = _build_prompt(insight, facility, medicine)
    payload = json.dumps(
        {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": settings.gemini_temperature,
                "maxOutputTokens": settings.gemini_max_output_tokens,
            },
        }
    ).encode("utf-8")
    url = _GEMINI_URL_TEMPLATE.format(model=settings.gemini_model)
    return urllib.request.Request(
        url,
        data=payload,
        method="POST",
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
    )


def _execute_request(request: urllib.request.Request, settings: AppSettings) -> str | None:
    """Execute the Gemini HTTP request and validate response size and content."""
    # Network, timeout, and malformed-JSON errors intentionally fall back to offline text.
    try:
        with urllib.request.urlopen(request, timeout=settings.gemini_timeout_seconds) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        text = _extract_text(body)
        if not text or len(text) > settings.gemini_max_chars:
            return None
        return text
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError, IndexError, OSError) as exc:
        logger.warning(
            "Gemini rewrite skipped (%s); using deterministic explanation.", type(exc).__name__
        )
        return None


def _extract_text(body: object) -> str:
    """Safely pull the first candidate text block from a Gemini JSON response."""
    if not isinstance(body, dict):
        return ""
    candidates = body.get("candidates")
    first = candidates[0] if isinstance(candidates, list) and candidates else None
    parts = first.get("content", {}).get("parts") if isinstance(first, dict) else None
    part0 = parts[0] if isinstance(parts, list) and parts else None
    raw = part0.get("text", "") if isinstance(part0, dict) else ""
    return raw.strip() if isinstance(raw, str) else ""
