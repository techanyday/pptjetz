"""Guided engine data helpers.

Guided slides are stored as flat dicts that carry both editorial-renderable
fields (layout, action_title, fields, notes, image, ...) and guided-only
metadata (slide_id, purpose, instructions, image_locked). ``slide_to_editorial``
extracts the subset consumed by the editorial DeckSpec/build pipeline.
"""

from __future__ import annotations

import uuid
from typing import Any

from app.services.editorial.brief import coerce_slide
from app.services.editorial.schema import EDITORIAL_LAYOUTS

# Keys that belong to the guided outline state, not the editorial slide spec.
GUIDED_ONLY_KEYS = {"slide_id", "purpose", "instructions", "image_locked", "ai_dirty", "design"}

# Keys forwarded to the editorial slide contract.
EDITORIAL_KEYS = (
    "layout",
    "action_title",
    "variant",
    "section",
    "eyebrow",
    "so_what",
    "source",
    "notes",
    "image",
    "fields",
)

LAYOUT_LABELS = {
    "cover_photo_block": "Cover with photo",
    "split_photo_cards": "Photo + two cards",
    "stack_with_photo": "List + photo",
    "loop_diagram": "Loop diagram",
    "photo_overlay": "Full-bleed photo",
    "stat_pair_banner": "Stat pair + banner",
    "table": "Table",
    "numbered_columns": "Numbered columns",
    "color_block_list": "Color block + points",
    "numbered_list_photo": "Numbered list + photo",
    "quote": "Quote",
    "section_break": "Section break",
    "comparison": "Comparison",
    "timeline": "Timeline",
    "hub_spoke": "Hub and spoke",
    "closing_actions": "Closing actions",
    "big_number": "Big number",
    "image_grid": "Image grid",
    "process_chevrons": "Process chevrons",
    "quote_photo": "Quote over photo",
    "bar_chart": "Bar chart",
    "matrix_2x2": "2x2 matrix",
}


def new_slide_id() -> str:
    return uuid.uuid4().hex[:10]


def blank_slide(layout: str = "numbered_columns") -> dict[str, Any]:
    layout = layout if layout in EDITORIAL_LAYOUTS else "numbered_columns"
    return {
        "slide_id": new_slide_id(),
        "layout": layout,
        "action_title": "New slide",
        "purpose": "",
        "instructions": "",
        "image_locked": False,
        "ai_dirty": False,
        "notes": "",
        "fields": {},
    }


def slide_to_editorial(slide: dict[str, Any]) -> dict[str, Any]:
    """Return the editorial-contract subset of a guided slide."""
    return {key: slide.get(key) for key in EDITORIAL_KEYS if key in slide}


def sanitize_slide(raw: Any, *, previous: dict[str, Any] | None = None) -> dict[str, Any]:
    """Coerce an incoming slide dict to the guided+editorial contract.

    Guided-only keys are preserved from ``previous`` when the client omits
    them, so partial updates cannot silently drop slide identity or user
    flags. Returns a dict with ``ok`` removed — callers validate separately.
    """
    raw = raw if isinstance(raw, dict) else {}
    previous = previous if isinstance(previous, dict) else {}
    layout = str(raw.get("layout") or previous.get("layout") or "numbered_columns")
    if layout not in EDITORIAL_LAYOUTS:
        layout = str(previous.get("layout") or "numbered_columns")
        if layout not in EDITORIAL_LAYOUTS:
            layout = "numbered_columns"
    editorial_raw = {key: raw[key] for key in EDITORIAL_KEYS if key in raw}
    editorial_raw["layout"] = layout
    coerced = coerce_slide(editorial_raw, layout)
    merged = dict(previous)
    merged.update(coerced)
    merged["layout"] = layout
    for key in GUIDED_ONLY_KEYS:
        if key in raw:
            merged[key] = raw[key]
        elif key not in merged:
            merged[key] = False if key in {"image_locked", "ai_dirty"} else ""
    if "slide_id" not in merged or not str(merged.get("slide_id") or "").strip():
        merged["slide_id"] = new_slide_id()
    merged["image_locked"] = bool(merged.get("image_locked"))
    merged["ai_dirty"] = bool(merged.get("ai_dirty"))
    return merged


_SLIDE_ADAPTER = None


def _slide_adapter():
    global _SLIDE_ADAPTER
    if _SLIDE_ADAPTER is None:
        from pydantic import TypeAdapter

        from app.services.editorial.schema import EditorialSlide

        _SLIDE_ADAPTER = TypeAdapter(EditorialSlide)
    return _SLIDE_ADAPTER


def validate_slide(slide: dict[str, Any]):
    """Validate a guided slide against the editorial slide union.

    Returns (slide_obj, error). ``slide_obj`` is an EditorialSlide instance
    suitable for DeckSpec/rendering.
    """
    try:
        return _slide_adapter().validate_python(slide_to_editorial(slide)), None
    except Exception as exc:  # noqa: BLE001
        return None, str(exc)


__all__ = [
    "EDITORIAL_KEYS",
    "GUIDED_ONLY_KEYS",
    "LAYOUT_LABELS",
    "blank_slide",
    "new_slide_id",
    "sanitize_slide",
    "slide_to_editorial",
    "validate_slide",
]
