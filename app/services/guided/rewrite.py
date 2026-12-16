"""Selective per-slide AI rewriting for the guided engine.

Only the targeted slide is sent to OpenAI. Manual edits to identity,
purpose, slide-specific instructions, and locked image queries are
preserved. Rewrites are rate-limited per deck.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any

from app.core.config import settings
from app.services.guided.planner import GuidedPlanError, request_json


class GuidedRewriteError(RuntimeError):
    pass


def _rewrite_model() -> str:
    return os.getenv("GUIDED_REWRITE_MODEL") or getattr(settings, "GUIDED_REWRITE_MODEL", None) or "gpt-4o-mini"


def rewrite_count(guided: dict[str, Any]) -> int:
    try:
        return int(guided.get("rewrite_count") or 0)
    except (TypeError, ValueError):
        return 0


def check_rewrite_budget(guided: dict[str, Any]) -> None:
    max_rewrites = int(getattr(settings, "GUIDED_REWRITE_MAX_PER_DECK", 30) or 30)
    if rewrite_count(guided) >= max_rewrites:
        raise GuidedRewriteError(
            f"AI rewrite limit reached for this deck ({max_rewrites}). Edit slides manually or rebuild the outline."
        )


def _rewrite_request_json(*, instructions: str, input_text: str) -> dict[str, Any]:
    """Rewrite calls use the cheaper rewrite model and shorter timeout."""
    import requests

    from app.services.guided.planner import API_BASE, _token

    timeout = int(getattr(settings, "GUIDED_REWRITE_TIMEOUT_SECONDS", 60) or 60)
    last_error: Exception | None = None
    for attempt in range(2):
        try:
            response = requests.post(
                f"{API_BASE}/responses",
                headers={
                    "Authorization": f"Bearer {_token()}",
                    "Content-Type": "application/json",
                    "Connection": "close",
                },
                json={
                    "model": _rewrite_model(),
                    "instructions": instructions,
                    "input": input_text if "json" in input_text.lower() else f"{input_text}\nReturn valid json only.",
                    "text": {"format": {"type": "json_object"}},
                    "max_output_tokens": 3500,
                },
                timeout=(15, min(timeout, 90)),
            )
            response.raise_for_status()
            from app.services.guided.planner import _parse_object

            return _parse_object(response.json())
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            if attempt == 1:
                break
            time.sleep(attempt + 1)
    raise GuidedRewriteError(f"Slide rewrite failed: {last_error}")


def rewrite_slide(
    guided: dict[str, Any],
    slide: dict[str, Any],
    instruction: str,
    *,
    neighbors: list[str] | None = None,
) -> dict[str, Any]:
    """Rewrite one guided slide. Returns the new slide dict.

    ``guided`` is the guided state section (for budget accounting by caller);
    preservation rules: slide_id, purpose, instructions, and image queries
    when ``image_locked`` are kept from the existing slide.
    """
    check_rewrite_budget(guided)
    from app.services.guided.schema import sanitize_slide

    neighbors = neighbors or []
    payload = {
        "slide": slide,
        "instruction": str(instruction or "Improve this slide.")[:500],
        "neighbor_titles": neighbors,
        "deck_title": (guided.get("plan") or {}).get("title"),
        "thesis": (guided.get("plan") or {}).get("thesis"),
        "rules": (
            "Rewrite ONLY this slide. Return one JSON object containing the slide content and its "
            "complete declarative design. Preserve the same slide identity and coordinate system. "
            "Do not remove or simplify design elements unless the instruction requires it. Notes "
            "must be 60-110 words and different from before. Do not invent statistics or numbers. "
            "Titles are descriptive or declarative, never imperative commands."
        ),
    }
    raw = _rewrite_request_json(
        instructions=(
            "You are an expert presentation editor. Rewrite a single slide as strict JSON only. "
            "Preserve factual accuracy; never invent data."
        ),
        input_text=json.dumps(payload, ensure_ascii=False),
    )
    slide_obj = raw.get("slide") if isinstance(raw.get("slide"), dict) else raw
    updated = sanitize_slide(slide_obj, previous=slide)
    # Preserve guided-owned fields the model must not touch.
    updated["slide_id"] = slide.get("slide_id")
    updated["purpose"] = slide.get("purpose") or updated.get("purpose") or ""
    updated["instructions"] = slide.get("instructions") or ""
    if slide.get("image_locked") and isinstance(slide.get("image"), dict):
        updated["image"] = slide["image"]
        updated["image_locked"] = True
    updated["ai_dirty"] = True
    return updated


def neighbor_titles(slides: list[dict[str, Any]], index: int, window: int = 1) -> list[str]:
    out = []
    for i in range(max(0, index - window), min(len(slides), index + window + 1)):
        if i == index:
            continue
        title = str(slides[i].get("action_title") or "").strip()
        if title:
            out.append(title)
    return out


__all__ = ["GuidedRewriteError", "check_rewrite_budget", "neighbor_titles", "rewrite_count", "rewrite_slide"]
