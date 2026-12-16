"""Renderer dispatch for an already-approved guided outline.

Three interchangeable backends can turn an approved outline into the final
editable .pptx, selected by ``settings.GUIDED_BUILD_ENGINE``:

- "editorial" (default): OpenAI only plans content and picks a layout per
  slide from the same fixed layout catalog used by EDITORIAL_ENABLED; our
  deterministic editorial renderer/theme system does all visual rendering.
- "declarative": the legacy per-pixel declarative JSON design, executed by
  ``app.services.guided.design``.
- "code_interpreter": OpenAI's hosted Code Interpreter writes and executes
  its own python-pptx script against the approved outline (the same
  mechanism chatgpt.com uses).
"""

from __future__ import annotations

import os
from typing import Any

from app.core.config import settings
from app.services.guided.design import render_design_deck, validate_design


class GuidedBuildError(RuntimeError):
    pass


def _build_via_editorial_renderer(deck: dict[str, Any], guided: dict[str, Any], theme_name: str | None) -> str:
    from app.services.editorial.build import build_editorial_pptx
    from app.services.editorial.schema import DeckSpec
    from app.services.guided.schema import slide_to_editorial
    from app.services.guided.theme import theme_from_plan

    plan = guided.get("plan") if isinstance(guided.get("plan"), dict) else {}
    slides = guided.get("slides") or []
    request = guided.get("request") if isinstance(guided.get("request"), dict) else {}
    style = plan.get("style_guide") if isinstance(plan.get("style_guide"), dict) else {}

    deck_payload: dict[str, Any] = {
        "title": str(plan.get("title") or deck.get("deck_title") or "Presentation")[:180] or "Presentation",
        "audience": str(plan.get("audience") or request.get("audience") or "General audience")[:120]
        or "General audience",
        "thesis": str(plan.get("thesis") or plan.get("storyline") or "")[:280]
        or "This presentation outlines the key ideas for the audience.",
        "style_guide": {
            "palette_hint": str(style.get("palette_hint") or "")[:120] or "modern, confident, professional",
            "image_style": str(style.get("image_style") or "")[:160] or "natural light, professional, candid",
            "mood": str(style.get("mood") or "")[:120] or "confident, clear, modern",
        },
        "slides": [slide_to_editorial(slide) for slide in slides],
    }
    subtitle = str(plan.get("subtitle") or "").strip()
    if subtitle:
        deck_payload["subtitle"] = subtitle[:240]

    try:
        deck_spec = DeckSpec(**deck_payload)
    except Exception as exc:  # noqa: BLE001
        raise GuidedBuildError(f"Guided outline could not be converted to an editorial deck: {exc}") from exc

    theme = theme_from_plan(plan)
    deck_id = str(deck.get("deck_id") or "guided")
    theme_label = theme_name or "GPT_GUIDED"
    out_dir = os.path.join(os.getcwd(), "tmp_previews", deck_id, "exports", theme_label)
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, f"deck_{deck_id}.pptx")
    try:
        build_editorial_pptx(deck_spec, out_path, theme=theme)
    except Exception as exc:  # noqa: BLE001
        raise GuidedBuildError(f"Editorial render failed: {exc}") from exc

    guided["built"] = {
        "theme": theme_label,
        "pptx": out_path,
        "slides": len(slides),
        "provider": "guided_editorial_renderer",
    }
    guided["theme_name"] = theme_label
    deck["guided"] = guided
    return out_path


def _build_via_code_interpreter(deck: dict[str, Any], guided: dict[str, Any], theme_name: str | None) -> str:
    from app.services.openai_code_interpreter import (
        OpenAICodeInterpreterError,
        build_guided_pptx_via_code_interpreter,
    )

    try:
        out_path = build_guided_pptx_via_code_interpreter(deck, theme_name=theme_name)
    except OpenAICodeInterpreterError as exc:
        raise GuidedBuildError(str(exc)) from exc
    theme = theme_name or "GPT_GUIDED"
    guided["built"] = {
        "theme": theme,
        "pptx": out_path,
        "slides": len(guided.get("slides") or []),
        "provider": "guided_code_interpreter_renderer",
    }
    guided["theme_name"] = theme
    deck["guided"] = guided
    return out_path


def _build_via_declarative_renderer(deck: dict[str, Any], guided: dict[str, Any], theme_name: str | None) -> str:
    slides = guided.get("slides") or []
    for index, slide in enumerate(slides, 1):
        if not isinstance(slide.get("design"), dict):
            raise GuidedBuildError(
                f"Slide {index} is missing its OpenAI declarative design specification"
            )
        validate_design(slide["design"])
    deck_id = str(deck.get("deck_id") or "guided")
    theme = theme_name or "GPT_GUIDED"
    out_dir = os.path.join(os.getcwd(), "tmp_previews", deck_id, "exports", theme)
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, f"deck_{deck_id}.pptx")
    try:
        render_design_deck(guided, out_path)
    except ValueError as exc:
        raise GuidedBuildError(str(exc)) from exc
    guided["built"] = {
        "theme": theme,
        "pptx": out_path,
        "slides": len(slides),
        "provider": "guided_declarative_renderer",
    }
    guided["theme_name"] = theme
    deck["guided"] = guided
    return out_path


def build_guided_pptx(deck: dict[str, Any], theme_name: str | None = None) -> str:
    guided = deck.get("guided") or {}
    slides = guided.get("slides") or []
    if not slides:
        raise GuidedBuildError("Guided outline has no slides to build")
    engine = str(getattr(settings, "GUIDED_BUILD_ENGINE", "editorial") or "editorial").strip().lower()
    if engine == "code_interpreter":
        return _build_via_code_interpreter(deck, guided, theme_name)
    if engine == "declarative":
        return _build_via_declarative_renderer(deck, guided, theme_name)
    return _build_via_editorial_renderer(deck, guided, theme_name)


__all__ = ["GuidedBuildError", "build_guided_pptx"]
