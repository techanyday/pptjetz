"""Visual theme resolution for the guided, GPT-planned engine."""

from __future__ import annotations

import re
from typing import Any

from app.services.editorial.theme import EditorialTheme


_HEX = re.compile(r"^#?([0-9a-fA-F]{6})$")


def _color(value: Any, fallback: tuple[int, int, int]) -> tuple[int, int, int]:
    match = _HEX.match(str(value or "").strip())
    if not match:
        return fallback
    raw = match.group(1)
    return tuple(int(raw[index : index + 2], 16) for index in (0, 2, 4))


def theme_from_plan(plan: dict[str, Any], fallback_name: str = "SLEEK") -> EditorialTheme:
    """Build a native PPTX theme from the model's concrete style guide.

    The selected product theme remains a safe fallback for older plans that
    predate explicit color/font tokens.
    """
    # Guided decks default to a modern GPT-style canvas rather than one of the
    # legacy editorial palettes. Older plans without explicit tokens still
    # receive this visual language instead of silently becoming SLEEK.
    fallback = EditorialTheme(
        background=(245, 247, 250),
        ink=(13, 27, 48),
        muted=(93, 108, 126),
        blue=(28, 105, 190),
        rust=(45, 194, 210),
        white=(248, 250, 252),
        display_font="Aptos Display",
        body_font="Aptos",
    )
    style = plan.get("style_guide") if isinstance(plan.get("style_guide"), dict) else {}
    return EditorialTheme(
        background=_color(style.get("background_color"), fallback.background),
        ink=_color(style.get("ink_color"), fallback.ink),
        muted=_color(style.get("muted_color"), fallback.muted),
        blue=_color(style.get("primary_color"), fallback.blue),
        rust=_color(style.get("accent_color"), fallback.rust),
        white=(255, 255, 255),
        display_font=str(style.get("display_font") or fallback.display_font)[:80],
        body_font=str(style.get("body_font") or fallback.body_font)[:80],
    )


__all__ = ["theme_from_plan"]
