"""Guided engine planner.

One OpenAI Responses API call produces the full presentation plan: central
message, audience, objective, storyline, alternative storylines, and fully
specced slides (layout, content fields, image queries, speaker notes).
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from typing import Any

import requests

from app.core.config import settings
from app.services.editorial.brief import _layout_contract
from app.services.editorial.schema import EDITORIAL_LAYOUTS
from app.services.editorial.variety import ROLE_LAYOUTS, seeded_plan
from app.services.guided.design import validate_design
from app.services.guided.schema import new_slide_id, sanitize_slide, validate_slide

logger = logging.getLogger(__name__)

API_BASE = os.environ.get("CHATGPT_API_BASE", "https://api.openai.com/v1").rstrip("/")

LAYOUT_GUIDE = "\n".join(f"- {layout}: {_layout_contract(layout)}" for layout in EDITORIAL_LAYOUTS)


class GuidedPlanError(RuntimeError):
    pass


def _token() -> str:
    token = settings.CHATGPT_API_TOKEN or settings.OPENAI_API_KEY
    if not token:
        raise GuidedPlanError("Missing API token for guided generation")
    return token


def _model() -> str:
    return os.getenv("GUIDED_MODEL") or getattr(settings, "GUIDED_MODEL", None) or "gpt-4o-mini"


def _output_text(payload: Any) -> str:
    """Extract text from Responses and OpenAI-compatible response shapes."""
    if isinstance(payload, str):
        return payload.strip()
    if isinstance(payload, list):
        return "\n".join(filter(None, (_output_text(item) for item in payload)))
    if not isinstance(payload, dict):
        return ""
    for key in ("output_text", "text", "value", "content"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    if payload.get("type") in {"output_text", "text"}:
        value = payload.get("text")
        if isinstance(value, str) and value.strip():
            return value.strip()
    chunks = []
    for key in ("output", "content", "message", "response", "choices", "data"):
        value = _output_text(payload.get(key))
        if value:
            chunks.append(value)
    if chunks:
        return "\n".join(chunks)

    # Some OpenAI-compatible gateways wrap message content under a provider-
    # specific object. Search nested values as a final, response-only fallback.
    for key, value in payload.items():
        if key in {"input", "instructions", "model"}:
            continue
        if isinstance(value, (dict, list)):
            nested = _output_text(value)
            if nested:
                return nested
    return "\n".join(chunks)


def _parse_object(payload: Any) -> dict[str, Any]:
    text = _output_text(payload).strip()
    if not text:
        raise GuidedPlanError("Guided response did not contain output text")
    if text.startswith("```"):
        lines = text.splitlines()
        text = "\n".join(lines[1:-1] if lines and lines[-1].strip().startswith("```") else lines[1:])
    try:
        value = json.loads(text)
    except Exception:
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            raise GuidedPlanError("Guided response was not valid JSON")
        value = json.loads(text[start : end + 1])
    if not isinstance(value, dict):
        raise GuidedPlanError("Guided response must be a JSON object")
    return value


# Hard ceiling on the per-request read timeout. ``timeout_seconds`` (driven by
# GUIDED_TIMEOUT_SECONDS) is still respected up to this value; large calls like
# a full-design-pass repair (up to 24000 output tokens) can legitimately take
# longer than a minute, so this must stay well above the old 120s clamp that
# previously made the GUIDED_TIMEOUT_SECONDS setting unable to help at all.
_MAX_REQUEST_READ_TIMEOUT_SECONDS = 240
_REQUEST_JSON_ATTEMPTS = 3


def request_json(*, instructions: str, input_text: str, max_output_tokens: int, timeout_seconds: int) -> dict[str, Any]:
    """Single OpenAI Responses API JSON call with bounded retries."""
    last_error: Exception | None = None
    payload_in = input_text if "json" in input_text.lower() else f"{input_text}\nReturn valid json only."
    read_timeout = min(max(int(timeout_seconds or 0), 1), _MAX_REQUEST_READ_TIMEOUT_SECONDS)
    for attempt in range(_REQUEST_JSON_ATTEMPTS):
        try:
            response = requests.post(
                f"{API_BASE}/responses",
                headers={
                    "Authorization": f"Bearer {_token()}",
                    "Content-Type": "application/json",
                    "Connection": "close",
                },
                json={
                    "model": _model(),
                    "instructions": instructions,
                    "input": payload_in,
                    "text": {"format": {"type": "json_object"}},
                    "max_output_tokens": max_output_tokens,
                },
                timeout=(20, read_timeout),
            )
            response.raise_for_status()
            payload = response.json()
            usage = payload.get("usage") if isinstance(payload, dict) else None
            if isinstance(usage, dict):
                logger.info(
                    "guided_llm_usage model=%s input_tokens=%s output_tokens=%s",
                    _model(), usage.get("input_tokens"), usage.get("output_tokens"),
                )
            try:
                return _parse_object(payload)
            except GuidedPlanError as exc:
                if isinstance(payload, dict) and payload.get("status") == "incomplete":
                    last_error = GuidedPlanError(f"Guided response was truncated ({payload.get('incomplete_details')})")
                    break
                if isinstance(payload, dict):
                    diagnostics = {
                        key: payload.get(key)
                        for key in ("status", "incomplete_details", "error", "refusal")
                        if payload.get(key) is not None
                    }
                    logger.error(
                        "Guided provider returned no usable text; response_keys=%s diagnostics=%s",
                        sorted(payload.keys()),
                        diagnostics,
                    )
                    if diagnostics:
                        raise GuidedPlanError(f"{exc} ({diagnostics})") from exc
                raise
        except requests.HTTPError as exc:
            detail = response.text[:1200] if response is not None else ""
            last_error = GuidedPlanError(f"OpenAI guided API error: {detail or exc}")
            if attempt == _REQUEST_JSON_ATTEMPTS - 1:
                break
            time.sleep(attempt + 1)
        except (requests.RequestException, GuidedPlanError, ValueError) as exc:
            last_error = exc
            if attempt == _REQUEST_JSON_ATTEMPTS - 1:
                break
            time.sleep(attempt + 1)
    raise GuidedPlanError(f"Guided JSON request failed: {last_error}")


# Layouts that invite invented content unless the source supports it.
_NUMBER_LAYOUT_SUBSTITUTES = {
    "stat_pair_banner": ("comparison", "color_block_list", "matrix_2x2"),
    "big_number": ("color_block_list", "numbered_columns", "comparison"),
    "bar_chart": ("table", "matrix_2x2", "comparison"),
    "timeline": ("process_chevrons", "numbered_columns", "color_block_list"),
}
_QUOTE_LAYOUT_SUBSTITUTES = {
    "quote": ("color_block_list", "numbered_columns", "comparison"),
    "quote_photo": ("photo_overlay", "split_photo_cards", "numbered_list_photo"),
}
_CYCLE_LAYOUT_SUBSTITUTES = {"loop_diagram": ("process_chevrons", "numbered_columns", "matrix_2x2")}
_EDGE_ONLY_LAYOUTS = {"cover_photo_block", "closing_actions"}
_ROLE_BRIEFS = {
    "hook": "open with the audience's problem or stake",
    "context": "set up the key concepts and why they matter now",
    "evidence": "prove the point with concrete, well-established practices, standards or comparisons (never invented studies or sources)",
    "process": "show how it works step by step",
    "comparison": "contrast the options with specific trade-offs",
    "example": "illustrate with a concrete, realistic example",
    "tension": "expose the risk, gap or common mistake",
    "solution": "present the recommended approach and why it works",
    "breather": "reinforce the core message in a memorable way",
    "action": "tell the audience exactly what to do next",
}



_GENERAL_LAYOUT_POOL = (
    "numbered_columns", "color_block_list", "comparison", "table", "matrix_2x2", "process_chevrons",
    "split_photo_cards", "photo_overlay", "numbered_list_photo", "stack_with_photo", "image_grid", "hub_spoke",
)


def _assign_layouts(topic: str, slide_count: int, source_text: str) -> list[dict[str, Any]]:
    """Deterministically plan each slide's narrative role and layout so decks
    always mix many layout types (the model alone defaults to one or two).
    Layouts that would force invented numbers, dates or quotations are
    swapped out unless the source material supports them."""
    _, plan = seeded_plan(topic or "presentation", max(2, slide_count))
    has_numbers = len(re.findall(r"\d", source_text or "")) >= 4
    has_quotes = bool(re.search(r"[\"“”]", source_text or ""))
    substitutes: dict[str, tuple[str, ...]] = dict(_CYCLE_LAYOUT_SUBSTITUTES)
    if not has_numbers:
        substitutes.update(_NUMBER_LAYOUT_SUBSTITUTES)
    if not has_quotes:
        substitutes.update(_QUOTE_LAYOUT_SUBSTITUTES)
    assigned: list[dict[str, Any]] = []
    used: dict[str, int] = {}
    for index, (role, layout, variant) in enumerate(plan[:slide_count], 1):
        if index in (1, slide_count):
            choice = layout
        else:
            options = list(substitutes.get(layout, (layout,)))
            options += [item for item in ROLE_LAYOUTS.get(role, ()) if item not in substitutes and item not in options]
            options = [item for item in options if item not in _EDGE_ONLY_LAYOUTS] or ["numbered_columns"]
            previous = assigned[-1]["layout"] if assigned else None
            allowed = [item for item in options if item != previous] or [item for item in _GENERAL_LAYOUT_POOL if item != previous]
            choice = min(allowed, key=lambda item: used.get(item, 0))
        used[choice] = used.get(choice, 0) + 1
        assigned.append({"index": index, "role": _ROLE_BRIEFS.get(role, role), "layout": choice})
    return assigned


def _planner_instructions() -> str:
    return (
        "You are an expert presentation strategist. Return ONE JSON object only. "
        "Plan a complete, coherent presentation outline AND fully written slides in a single response. "
        "If slide_count gives an exact number, return exactly that many slides; otherwise choose the deck length within the requested slide range. "
        "Never return fewer or more slides than the requested range. "
        "Never invent statistics, research findings, quotations, or numeric claims that are not supported "
        "by the user's source material; if numbers appear they must come from the source. "
        "Slide titles must be concise descriptive phrases or declarative claims (2-12 words), never "
        "imperative commands. "
        "You do not design pixel layouts. Visual design and rendering are handled by a separate, "
        "deterministic native-PowerPoint system with a fixed catalog of professionally designed layouts. "
        "Your job for each slide is to pick the single best-fitting layout from that catalog and supply "
        "the exact fields it requires, well written and specific to this slide's content. The layout "
        "catalog, with the exact fields each layout needs, is:\n"
        f"{LAYOUT_GUIDE}\n"
        "Match each slide's communication goal to the layout built for it: use photo layouts "
        "(cover_photo_block, split_photo_cards, stack_with_photo, photo_overlay, numbered_list_photo, "
        "image_grid, quote_photo) only when a real photograph genuinely strengthens that specific slide, "
        "use comparison/table/matrix_2x2/bar_chart for structured or contrasting information, use "
        "loop_diagram/process_chevrons/hub_spoke/timeline for processes, relationships, or sequences, "
        "and use section_break/closing_actions/big_number/stat_pair_banner/quote/color_block_list/"
        "numbered_columns where they fit best. Across a deck of six or more slides, use at least four "
        "different layouts and do not repeat the same layout on two adjacent slides. "
        "Every slide needs 70-110 words of distinct, useful speaker notes that add talking points "
        "beyond the visible text; never repeat the visible text verbatim in the notes. Photo layouts "
        "need 2-3 specific image queries of 2-6 words each; never reuse the same query across slides. "
        "Choose a distinctive visual identity for this deck and return concrete hex colors and font "
        "names in style_guide; do not leave the style tokens empty. Never return a heading-only slide, "
        "placeholder copy, or empty fields. "
        "If slide_plan is provided, it fixes each slide's layout and narrative role: use EXACTLY the layout "
        "given for each index (never substitute another) and write content that fits both that role and the "
        "layout's field contract. "
        "Content quality bar: every point must carry a concrete, specific insight - a mechanism, real example, "
        "named well-established standard/tool/practice, comparison, trade-off or consequence - never a bare "
        "definition or generic statement. Do not use filler titles such as 'Overview', 'Introduction to X', "
        "'Understanding X', 'Importance of X' or 'Definition of X'; titles state the takeaway (for example "
        "'Multi-factor authentication blocks most credential attacks'). Each body should use its word allowance "
        "for substance and must not restate its heading. Different slides must not repeat the same points, and "
        "facts must be well-established, with no invented numbers. Never fabricate studies, sources, citations, "
        "case studies, company names or quotations; when the source material does not supply evidence, use "
        "real, widely known standards, frameworks and practices, or clearly generic illustrations."
    )


def _planner_input(request: dict[str, Any]) -> str:
    return json.dumps(
        {
            "topic": request.get("topic") or "",
            "audience": request.get("audience") or "",
            "purpose": request.get("purpose") or "",
            "category": request.get("category") or "",
            "tone": request.get("tone") or "",
            "duration_minutes": request.get("duration_minutes") or "",
            "slide_count": (
                f"EXACTLY {int(request['slide_count'])} slides: the slides array must contain exactly "
                f"{int(request['slide_count'])} objects and slide {int(request['slide_count'])} is the closing slide"
                if str(request.get("slide_count") or "").isdigit()
                else "Choose an appropriate number within the requested slide range"
            ),
            "slide_range": (
                str(request["slide_count"])
                if str(request.get("slide_count") or "").isdigit()
                else request.get("slide_range") or "10-15"
            ),
            "instructions": request.get("instructions") or "",
            "source_text": str(request.get("source_text") or "")[:12000],
            **({"slide_plan": request["slide_plan"]} if request.get("slide_plan") else {}),
            "output_contract": {
                "title": "deck title",
                "subtitle": "one-line deck subtitle",
                "audience": "intended audience",
                "thesis": "central message in one sentence",
                "objective": "communication objective",
                "storyline": "one-paragraph narrative arc",
                "style_guide": {
                    "palette_hint": "...",
                    "background_color": "#F5F7FA",
                    "ink_color": "#162033",
                    "muted_color": "#667085",
                    "primary_color": "#2457A6",
                    "accent_color": "#F26B38",
                    "display_font": "Aptos Display",
                    "body_font": "Aptos",
                    "image_style": "...",
                    "mood": "...",
                },
                "slides": [
                    {
                        "layout": "one value chosen from layout_catalog that best fits this slide",
                        "action_title": "2-12 word descriptive title",
                        "purpose": "what this slide must achieve",
                        "so_what": "optional takeaway line",
                        "eyebrow": "optional 1-3 word eyebrow",
                        "section": "optional section label",
                        "notes": "70-110 word speaker notes",
                        "image": {"queries": ["2-3 photo searches, only if the chosen layout needs a photo"], "alt_text": "..."},
                        "fields": "the exact fields object required by the chosen layout, per layout_catalog "
                        "(e.g. split_photo_cards needs {cards:[{eyebrow,heading,body} x2], takeaway}; "
                        "stack_with_photo needs {rows:[{label,detail} x4-6], arrow_caption}; "
                        "numbered_columns needs {items:[{heading,body} x3-5]})",
                    }
                ],
            },
        },
        ensure_ascii=False,
    )


_FALLBACK_NOTES = (
    "Use this slide to connect the presentation's main ideas and make the "
    "next point easier to follow. Explain why the topic matters for this "
    "audience, restate only the context needed to understand the transition, "
    "and invite the presenter to add a concrete example from the source "
    "material. Keep the delivery concise, then move into the next section "
    "without introducing unsupported facts or repeating an earlier claim."
)

_CREATIVE_DIRECTIONS = [
    "Opening: establish the main idea with a strong visual focal point and one memorable thesis.",
    "Value: make the business benefits scannable through a meaningful visual relationship, not a paragraph.",
    "Applications: show how the topic connects across industries, stakeholders, or use cases.",
    "Comparison: make a meaningful before/after, old/new, or option comparison visible.",
    "Risks: make trade-offs, constraints, or risks easy to understand visually.",
    "Roadmap: end with a sequence of actions, milestones, or decisions the audience can take.",
]


def _creative_direction(index: int) -> str:
    return _CREATIVE_DIRECTIONS[(index - 1) % len(_CREATIVE_DIRECTIONS)]


def _required_visuals(index: int) -> str:
    requirements = [
        "Include at least one image-led focal area and one supporting business insight.",
        "Show business value through a comparison, quantified card set, or other data-like treatment.",
        "Show applications or ecosystem relationships with at least one image or visual grouping.",
        "Use a process, relationship, or operating-model treatment rather than stacked paragraphs.",
        "Show risks or trade-offs with a table, comparison grid, or clearly structured callout set.",
        "End with a roadmap, next-step sequence, or decision framework.",
    ]
    return requirements[(index - 1) % len(requirements)]


def _slide_signature(slide: Any) -> tuple[str, ...]:
    design = slide.get("design") if isinstance(slide, dict) else None
    elements = design.get("elements", []) if isinstance(design, dict) else []

    def canonical(kind: str) -> str:
        kind = str(kind or "").lower()
        if kind in {"matrix", "diagram", "chart", "graph", "grid"}:
            return "table"
        if kind in {"photo", "picture", "graphic"}:
            return "image"
        if kind in {"card", "panel", "box", "callout", "rectangle", "rounded_rectangle", "ellipse", "circle"}:
            return "shape"
        if kind in {"list", "bullet_list"}:
            return "text"
        return kind

    return tuple(
        canonical(element.get("type") or "")
        for element in elements
        if isinstance(element, dict)
    )


def _fallback_content_items(raw: dict[str, Any]) -> list[dict[str, str]]:
    """Keep model-generated substance when layout metadata is malformed."""
    fields = raw.get("fields") if isinstance(raw.get("fields"), dict) else {}
    items: list[dict[str, str]] = []

    def add(value: Any, heading: str = "") -> None:
        if isinstance(value, str) and value.strip():
            items.append({"heading": heading[:60], "body": value.strip()[:280]})

    def add_object(value: Any) -> None:
        if not isinstance(value, dict):
            add(value)
            return
        heading = str(value.get("heading") or value.get("label") or value.get("name") or "")
        body = value.get("body") or value.get("detail") or value.get("description") or value.get("text")
        if body:
            add(body, heading)
        else:
            for key, nested in value.items():
                if key not in {"id", "type", "style"}:
                    add(nested, key.replace("_", " ").title())

    for key, value in fields.items():
        if key in {"title", "subtitle", "footer_line", "alt_text", "queries"}:
            continue
        if isinstance(value, list):
            for item in value:
                add_object(item)
        elif isinstance(value, dict):
            add_object(value)
        else:
            add(value, key.replace("_", " ").title())
        if len(items) >= 3:
            break
    return items[:3]


def _fallback_slide(raw: Any, index: int) -> dict[str, Any]:
    """Create a valid slide without discarding useful model-generated text."""
    raw = raw if isinstance(raw, dict) else {}
    title = str(raw.get("action_title") or raw.get("title") or f"Supporting idea {index + 1}")
    purpose = str(raw.get("purpose") or "Provide context for the presentation narrative")[:200]
    items = _fallback_content_items(raw)
    while len(items) < 3:
        defaults = [
            ("Context", "Connect this idea to the presentation's central message."),
            ("Evidence", "Add the most relevant support from the supplied source material."),
            ("Implication", "Explain what the audience should take forward."),
        ]
        items.append({"heading": defaults[len(items)][0], "body": defaults[len(items)][1]})
    notes = str(raw.get("notes") or "").strip()
    if not 40 <= len(notes.split()) <= 120:
        notes = _FALLBACK_NOTES
    slide = sanitize_slide(
        {
            "layout": "numbered_columns",
            "action_title": title[:100],
            "purpose": purpose,
            "notes": notes,
            "fields": {
                "items": items
            },
        }
    )
    slide["slide_id"] = new_slide_id()
    slide["purpose"] = purpose
    slide["instructions"] = ""
    slide["image_locked"] = False
    slide["ai_dirty"] = False
    return slide


def _salvage_slide(slide: dict[str, Any]) -> dict[str, Any]:
    """Fill trivial, content-free requirements the model often omits so an
    otherwise good slide is not discarded for a placeholder fallback."""
    if slide.get("layout") == "cover_photo_block" and not str(slide.get("eyebrow") or "").strip():
        slide["eyebrow"] = "Presentation"
    image = slide.get("image")
    if isinstance(image, dict) and len(str(image.get("alt_text") or "").strip()) < 3:
        image["alt_text"] = str(slide.get("action_title") or "Presentation image")[:120]
    return slide


def _repair_missing_slides(
    raw_slides: list[Any],
    request: dict[str, Any],
    plan_raw: dict[str, Any],
    slide_count: int,
    layout_plan: list[dict[str, Any]] | None = None,
) -> list[Any]:
    """If the main planning call returned fewer slides than requested
    (commonly because its response was truncated), ask for only the missing
    tail slides with real, title/thesis-aware content, instead of silently
    padding the deck with generic placeholder slides.
    """
    raw_slides = list(raw_slides) if isinstance(raw_slides, list) else []
    missing = list(range(len(raw_slides) + 1, slide_count + 1))
    if not missing:
        return raw_slides
    try:
        repaired = request_json(
            instructions=(
                _planner_instructions()
                + " You are completing a deck that was cut off partway through. Write ONLY the "
                "missing slides listed below, continuing the same storyline, tone, and topic. "
                "Return JSON only: {\"slides\": [...]}, one item per requested slide_index, each "
                "with layout (from layout_catalog), action_title, notes (70-110 words), and fields "
                "matching that layout's exact contract."
            ),
            input_text=json.dumps(
                {
                    "deck_title": plan_raw.get("title"),
                    "thesis": plan_raw.get("thesis"),
                    "storyline": plan_raw.get("storyline"),
                    "existing_slide_titles": [
                        s.get("action_title") for s in raw_slides if isinstance(s, dict)
                    ],
                    "missing_slide_indices": missing,
                    "slide_plan": [slot for slot in (layout_plan or []) if slot.get("index") in missing],
                    "topic": request.get("topic"),
                    "layout_catalog": LAYOUT_GUIDE,
                },
                ensure_ascii=False,
            ),
            max_output_tokens=min(1400 * len(missing) + 2000, 16000),
            timeout_seconds=int(getattr(settings, "GUIDED_TIMEOUT_SECONDS", 180) or 180),
        )
    except GuidedPlanError as exc:
        logger.warning("guided_missing_slides_repair_failed error=%s", exc)
        return raw_slides
    returned = repaired.get("slides") if isinstance(repaired.get("slides"), list) else []
    by_index: dict[int, dict[str, Any]] = {}
    for item in returned:
        if not isinstance(item, dict):
            continue
        raw_index = item.get("slide_index") or item.get("index")
        if str(raw_index or "").isdigit():
            by_index[int(raw_index)] = item
    ordered_new = [by_index[i] for i in sorted(by_index) if i in missing]
    if not ordered_new and returned:
        # Model omitted slide_index; assume it returned them in order.
        ordered_new = [item for item in returned if isinstance(item, dict)][: len(missing)]
    last = raw_slides[-1] if raw_slides else None
    if ordered_new and isinstance(last, dict) and str(last.get("layout") or "") == "closing_actions":
        return raw_slides[:-1] + ordered_new + [last]
    return raw_slides + ordered_new


def _repair_invalid_content_slides(
    raw_slides: list[Any],
    request: dict[str, Any],
) -> list[Any]:
    """Give the model one targeted, batched chance to fix slides whose chosen
    layout's fields did not exactly match that layout's contract (field
    names, list lengths, word limits), instead of silently discarding its
    real content for a generic placeholder fallback.
    """
    if not isinstance(raw_slides, list) or not raw_slides:
        return raw_slides
    candidates: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_slides, 1):
        if not isinstance(raw, dict):
            continue
        slide = _salvage_slide(sanitize_slide(raw))
        _, error = validate_slide(slide)
        if not error:
            continue
        layout = str(raw.get("layout") or slide.get("layout") or "numbered_columns")
        candidates.append(
            {
                "slide_index": index,
                "layout": layout,
                "required_contract": _layout_contract(layout),
                "validation_error": str(error)[:300],
                "attempted_content": {
                    "action_title": raw.get("action_title"),
                    "purpose": raw.get("purpose"),
                    "notes": raw.get("notes"),
                    "fields": raw.get("fields"),
                    "eyebrow": raw.get("eyebrow"),
                    "section": raw.get("section"),
                    "so_what": raw.get("so_what"),
                    "image": raw.get("image"),
                },
            }
        )
    if not candidates:
        return raw_slides
    try:
        repaired = request_json(
            instructions=(
                "Fix these presentation slides so each one exactly matches its layout's required "
                "contract. Return JSON only: {\"slides\": [...]}. Each item must include "
                "slide_index, layout (unchanged), action_title, notes (70-110 words), and fields "
                "matching required_contract exactly: the same field names, list lengths, and word "
                "limits it specifies. Keep each slide's original substance and intent; only fix "
                "structure, field names, and lengths. Do not invent unrelated content."
            ),
            input_text=json.dumps({"slides_to_fix": candidates}, ensure_ascii=False),
            max_output_tokens=min(1200 * len(candidates), 9000),
            timeout_seconds=int(getattr(settings, "GUIDED_TIMEOUT_SECONDS", 180) or 180),
        )
    except GuidedPlanError as exc:
        logger.warning("guided_content_repair_failed error=%s", exc)
        return raw_slides
    returned = repaired.get("slides") if isinstance(repaired.get("slides"), list) else []
    by_index: dict[int, dict[str, Any]] = {}
    for item in returned:
        if not isinstance(item, dict):
            continue
        raw_index = item.get("slide_index") or item.get("index")
        if str(raw_index or "").isdigit():
            by_index[int(raw_index)] = item
    for candidate in candidates:
        index = candidate["slide_index"]
        fix = by_index.get(index)
        if not isinstance(fix, dict):
            continue
        original = raw_slides[index - 1] if isinstance(raw_slides[index - 1], dict) else {}
        merged = dict(original)
        for key in ("action_title", "purpose", "notes", "fields", "eyebrow", "section", "so_what", "layout", "image"):
            if fix.get(key) is not None:
                merged[key] = fix[key]
        raw_slides[index - 1] = merged
    return raw_slides


def _slide_title(slide: dict[str, Any], index: int) -> str:
    return str(slide.get("action_title") or slide.get("title") or f"Slide {index}")[:100]


def _slide_points(slide: dict[str, Any]) -> list[dict[str, str]]:
    items = _fallback_content_items(slide)
    defaults = [
        {"heading": "Context", "body": "Summarize the situation in practical business terms."},
        {"heading": "Evidence", "body": "Highlight the strongest supporting point visible on the slide."},
        {"heading": "Implication", "body": "Explain what the audience should do or remember next."},
    ]
    while len(items) < 3:
        items.append(defaults[len(items)])
    return items[:3]


def _slide_image_queries(slide: dict[str, Any], request: dict[str, Any], index: int) -> list[str]:
    image = slide.get("image") if isinstance(slide.get("image"), dict) else {}
    raw_queries = image.get("queries") if isinstance(image.get("queries"), list) else []
    queries = [str(query).strip()[:80] for query in raw_queries if str(query).strip()]
    title = _slide_title(slide, index)
    topic = str(request.get("topic") or title or "business strategy")[:80]
    for value in (title, topic, f"{topic} presentation"):
        if value and value not in queries:
            queries.append(value)
    return queries[:3] or ["business strategy"]


def _stabilize_slide_notes(slide: dict[str, Any], request: dict[str, Any], index: int) -> str:
    notes = str(slide.get("notes") or "").strip()
    words = notes.split()
    if 70 <= len(words) <= 110:
        return notes
    title = _slide_title(slide, index)
    purpose = str(slide.get("purpose") or "advance the presentation storyline").strip().rstrip(".")
    items = _slide_points(slide)
    note = (
        f"Use this slide to explain {title} in a practical way for the audience. "
        f"Start by restating the core point and connect it to {purpose}. "
        f"Expand on {items[0]['heading']}: {items[0]['body']} "
        f"Then add {items[1]['heading']}: {items[1]['body']} "
        f"Close with {items[2]['heading']}: {items[2]['body']} "
        "Keep the delivery concrete, avoid unsupported claims, tie the visible design to the wider story, "
        "and end with a clear transition into the next slide."
    )
    tokens = note.split()
    if len(tokens) < 70:
        note += " Reinforce why the point matters now, mention one grounded implication, and leave the audience with a crisp takeaway."
        tokens = note.split()
    if len(tokens) > 110:
        note = " ".join(tokens[:110])
    return note


def _text(x: float, y: float, w: float, h: float, text: str, **style: Any) -> dict[str, Any]:
    return {
        "type": "text",
        "x": x,
        "y": y,
        "w": w,
        "h": h,
        "text": text,
        "style": {"font": "Aptos", "size": 18, "color": "#162033", **style},
    }


def _shape(x: float, y: float, w: float, h: float, fill: str, *, shape: str = "rounded_rectangle") -> dict[str, Any]:
    return {
        "type": "shape",
        "shape": shape,
        "x": x,
        "y": y,
        "w": w,
        "h": h,
        "style": {"fill": fill, "line": fill},
    }


def _image(x: float, y: float, w: float, h: float, query: str) -> dict[str, Any]:
    return {"type": "image", "x": x, "y": y, "w": w, "h": h, "query": query}


def _line(x1: float, y1: float, x2: float, y2: float, color: str = "#94A3B8") -> dict[str, Any]:
    return {"type": "line", "x1": x1, "y1": y1, "x2": x2, "y2": y2, "style": {"color": color, "width": 2}}


def _table(x: float, y: float, w: float, h: float, columns: list[str], rows: list[list[str]]) -> dict[str, Any]:
    return {"type": "table", "x": x, "y": y, "w": w, "h": h, "columns": columns, "rows": rows}


def _stabilized_design(slide: dict[str, Any], request: dict[str, Any], index: int) -> dict[str, Any]:
    title = _slide_title(slide, index)
    purpose = str(slide.get("purpose") or "Advance the storyline with a specific business implication.")[:180]
    items = _slide_points(slide)
    queries = _slide_image_queries(slide, request, index)
    background = str(((slide.get("design") or {}) if isinstance(slide.get("design"), dict) else {}).get("background") or "#F8FAFC")
    variant = (index - 1) % 6
    if variant == 0:
        elements = [
            _text(60, 40, 400, 60, title, font="Aptos Display", size=30, bold=True),
            _text(60, 110, 360, 90, purpose, color="#52646E"),
            _image(540, 40, 360, 220, queries[0]),
            _shape(60, 240, 360, 180, "#2457A6"),
            _text(90, 275, 300, 110, f"{items[0]['heading']}: {items[0]['body']}", color="#FFFFFF", bold=True),
        ]
    elif variant == 1:
        elements = [
            _text(60, 40, 880, 55, title, font="Aptos Display", size=28, bold=True),
            _shape(60, 120, 250, 160, "#E8EEF7"),
            _text(85, 150, 200, 100, f"{items[0]['heading']}\n{items[0]['body']}"),
            _shape(345, 120, 250, 160, "#DCE8FB"),
            _text(370, 150, 200, 100, f"{items[1]['heading']}\n{items[1]['body']}"),
            _line(620, 200, 900, 200, "#2457A6"),
            _text(640, 150, 250, 95, f"{items[2]['heading']}: {items[2]['body']}", bold=True),
        ]
    elif variant == 2:
        elements = [
            _text(60, 40, 880, 55, title, font="Aptos Display", size=28, bold=True),
            _image(60, 120, 320, 250, queries[0]),
            _text(420, 130, 420, 120, f"{items[0]['heading']}: {items[0]['body']}", color="#334155"),
            _shape(420, 280, 420, 110, "#F26B38"),
            _text(450, 310, 360, 60, f"{items[1]['heading']}: {items[1]['body']}", color="#FFFFFF", bold=True),
        ]
    elif variant == 3:
        elements = [
            _text(60, 40, 880, 55, title, font="Aptos Display", size=28, bold=True),
            _shape(70, 180, 180, 90, "#2457A6"),
            _text(95, 205, 130, 40, items[0]['heading'], color="#FFFFFF", bold=True),
            _line(250, 225, 420, 225, "#2457A6"),
            _shape(420, 180, 180, 90, "#F26B38"),
            _text(445, 205, 130, 40, items[1]['heading'], color="#FFFFFF", bold=True),
            _line(600, 225, 770, 225, "#F26B38"),
            _shape(770, 180, 160, 90, "#0F766E"),
            _text(795, 205, 110, 40, items[2]['heading'], color="#FFFFFF", bold=True),
        ]
    elif variant == 4:
        elements = [
            _text(60, 40, 880, 55, title, font="Aptos Display", size=28, bold=True),
            _text(60, 105, 420, 70, purpose, color="#52646E"),
            _table(
                60,
                190,
                520,
                220,
                ["Theme", "Implication"],
                [[item['heading'], item['body'][:90]] for item in items],
            ),
            _shape(620, 190, 260, 180, "#162033"),
            _text(650, 225, 200, 110, f"Key takeaway\n{items[0]['body']}", color="#FFFFFF", bold=True),
        ]
    else:
        elements = [
            _text(60, 40, 880, 55, title, font="Aptos Display", size=28, bold=True),
            _shape(60, 160, 220, 90, "#E8EEF7"),
            _text(85, 190, 170, 45, items[0]['heading'], bold=True),
            _shape(320, 160, 220, 90, "#DCE8FB"),
            _text(345, 190, 170, 45, items[1]['heading'], bold=True),
            _shape(580, 160, 220, 90, "#FCE7DC"),
            _text(605, 190, 170, 45, items[2]['heading'], bold=True),
            _image(830, 120, 110, 180, queries[0]),
        ]
    return {"background": background, "elements": elements}


def _stabilize_quality_issues(slides: list[Any], request: dict[str, Any], quality_issues: dict[int, str]) -> list[Any]:
    if not quality_issues:
        return slides
    stabilized = [dict(slide) if isinstance(slide, dict) else {} for slide in slides]
    targets = _quality_repair_targets(stabilized, quality_issues) or sorted(quality_issues)
    for slide_index in targets:
        if not 1 <= slide_index <= len(stabilized):
            continue
        slide = dict(stabilized[slide_index - 1])
        slide["notes"] = _stabilize_slide_notes(slide, request, slide_index)
        slide["design"] = _stabilized_design(slide, request, slide_index)
        stabilized[slide_index - 1] = slide
    return stabilized


def _stabilize_invalid_designs(
    slides: list[Any],
    request: dict[str, Any],
    invalid_indices: list[int],
) -> list[Any]:
    if not invalid_indices:
        return slides
    stabilized = [dict(slide) if isinstance(slide, dict) else {} for slide in slides]
    for slide_index in invalid_indices:
        if not 1 <= slide_index <= len(stabilized):
            continue
        slide = dict(stabilized[slide_index - 1])
        slide["notes"] = _stabilize_slide_notes(slide, request, slide_index)
        slide["design"] = _stabilized_design(slide, request, slide_index)
        stabilized[slide_index - 1] = slide
    return stabilized


def _coerce_plan_slides(
    raw_slides: Any,
    slide_count: int,
    *,
    minimum: int = 10,
    strict_design: bool = False,
) -> list[dict[str, Any]]:
    """Coerce raw model slides to the editorial content contract (layout +
    fields + notes). Visual design/rendering is owned by the deterministic
    editorial renderer, not the model, so any stray "design" field the model
    might still include is ignored rather than strictly validated here.
    """
    slides: list[dict[str, Any]] = []
    for raw in raw_slides if isinstance(raw_slides, list) else []:
        if len(slides) >= slide_count:
            break
        if not isinstance(raw, dict):
            continue
        slide = _salvage_slide(sanitize_slide(raw))
        slide["slide_id"] = new_slide_id()
        slide["purpose"] = str(raw.get("purpose") or "")[:200]
        slide["instructions"] = ""
        slide["image_locked"] = False
        slide["ai_dirty"] = False
        if strict_design:
            raise GuidedPlanError(
                f"Slide {len(slides) + 1} is missing its OpenAI declarative design specification"
            )
        _, error = validate_slide(slide)
        if error:
            logger.warning("Guided planner slide %d failed validation; using safe native fallback: %s", len(slides) + 1, error[:160])
            slide = _fallback_slide(raw, len(slides))
        slides.append(slide)
    if strict_design and len(slides) < minimum:
        raise GuidedPlanError(
            f"OpenAI returned {len(slides)} slides but at least {minimum} fully designed slides are required"
        )
    while len(slides) < minimum:
        slides.append(_fallback_slide({}, len(slides)))
    return slides


def _quality_repair_targets(slides: list[Any], quality_issues: dict[int, str]) -> list[int]:
    if not quality_issues:
        return []
    signatures = [_slide_signature(slide) for slide in slides]
    targets: set[int] = set()

    for index, slide in enumerate(slides, 1):
        notes_words = len(str(slide.get("notes") or "").split()) if isinstance(slide, dict) else 0
        if notes_words < 70:
            targets.add(index)
        if len(signatures[index - 1]) < 2:
            targets.add(index)

    for index in range(1, len(signatures)):
        if signatures[index] and signatures[index] == signatures[index - 1]:
            targets.add(index + 1)

    unique_signatures = {signature for signature in signatures if signature}
    if len(slides) >= 6 and len(unique_signatures) < 4:
        seen: set[tuple[str, ...]] = set()
        for index, signature in enumerate(signatures, 1):
            if not signature:
                continue
            if signature in seen:
                targets.add(index)
            else:
                seen.add(signature)

    image_count = sum(sum(kind == "image" for kind in signature) for signature in signatures)
    if len(slides) >= 6 and image_count < 2:
        preferred_image_slots = [1, 3, 6, 2, 4, 5]
        needed = 2 - image_count
        for index in preferred_image_slots:
            if not 1 <= index <= len(signatures):
                continue
            if "image" in signatures[index - 1]:
                continue
            targets.add(index)
            needed -= 1
            if needed <= 0:
                break

    if not targets:
        targets.update(quality_issues)
    return sorted(targets)


def _repair_missing_designs(
    raw_slides: list[Any],
    request: dict[str, Any],
    target_indices: list[int] | None = None,
    repair_reasons: dict[int, str] | None = None,
    full_design_pass: bool = False,
) -> list[Any]:
    missing_existing = [
        index + 1 for index, slide in enumerate(raw_slides)
        if not isinstance(slide, dict) or not isinstance(slide.get("design"), dict)
    ]
    targets = sorted(set((target_indices or []) + missing_existing))
    if not targets:
        return raw_slides
    while len(raw_slides) < max(targets):
        raw_slides.append({})
    deck_context = [
        {
            "slide_index": index + 1,
            "title": str(slide.get("action_title") or slide.get("title") or f"Slide {index + 1}"),
            "purpose": str(slide.get("purpose") or ""),
            "current_signature": list(_slide_signature(slide)),
        }
        for index, slide in enumerate(raw_slides)
        if isinstance(slide, dict)
    ]
    candidates = [
        {
            "slide_index": index + 1,
            "title": str(slide.get("action_title") or slide.get("title") or f"Slide {index + 1}"),
            "purpose": str(slide.get("purpose") or "Advance the presentation storyline"),
            "visible_content": slide.get("fields") or {},
            "notes": str(slide.get("notes") or ""),
            "current_design": slide.get("design") or {},
            "validation_error": (repair_reasons or {}).get(index + 1, ""),
            "creative_direction": _creative_direction(index + 1),
            "required_visuals": _required_visuals(index + 1),
            "neighbor_titles": [
                str(raw_slides[neighbor].get("action_title") or raw_slides[neighbor].get("title") or "")
                for neighbor in (index - 1, index + 1)
                if 0 <= neighbor < len(raw_slides) and isinstance(raw_slides[neighbor], dict)
            ],
            "neighbor_signatures": [
                list(_slide_signature(raw_slides[neighbor]))
                for neighbor in (index - 1, index + 1)
                if 0 <= neighbor < len(raw_slides) and isinstance(raw_slides[neighbor], dict)
            ],
            "forbidden_signatures": [
                list(_slide_signature(raw_slides[neighbor]))
                for neighbor in (index - 1, index + 1)
                if 0 <= neighbor < len(raw_slides)
                and isinstance(raw_slides[neighbor], dict)
                and _slide_signature(raw_slides[neighbor])
                and _slide_signature(raw_slides[neighbor]) == _slide_signature(slide)
            ],
        }
        for index, slide in enumerate(raw_slides)
        if index + 1 in targets and isinstance(slide, dict)
    ]
    repaired = request_json(
        instructions=(
            (
                "You are the dedicated visual-design pass for this presentation. Design every "
                "specified slide from the supplied narrative outline. "
                if full_design_pass
                else "You are repairing only the specified PowerPoint slide designs. "
            )
            + "Return JSON only with a "
            "'slides' array. For every supplied slide, return its slide_index, action_title, "
            "purpose, fields, notes, and a complete declarative design using a 1000x562.5 "
            "coordinate space. Use at least two visible elements beyond the background, make "
            "substantive approved content visible, and use text, shape, line, image, table, or "
                "group primitives. If the validation error says the slide contains only a heading, "
                "preserve that heading and add body text, cards, a diagram, a table, or another "
                "meaningful visual composition. Do not return layout names or notes instead of "
                "positioned elements. Across the supplied deck, vary the visual treatment: do not "
                "repeat the same element-type pattern on adjacent slides. For a deck of six or "
                "more slides, include at least two relevant image elements using specific Pexels "
                "queries unless the topic genuinely cannot benefit from imagery. Across a deck of six "
                "or more slides, use at least four distinct visual structures; include at least one "
                "comparison/data/table/diagram treatment and one process, timeline, relationship, or "
                "recommendation treatment. Do not repeat text-plus-image arrangements on every slide. "
                "The returned "
                "design must pass the composition validator and the deck quality checks. Fix every "
                "quality issue supplied in validation_error, including speaker-note length and "
                "repeated visual structures. Treat creative_direction as a creative brief, not a "
                "fixed template: invent the actual composition, styling, and relationships yourself. "
                "The required_visuals field is mandatory for that slide and must be made visible in "
                "the returned design. Do not ignore it or replace it with a generic text-and-card slide. "
                "If forbidden_signatures is non-empty, your returned element-type sequence must not "
                "exactly match any forbidden signature, and it must differ materially from neighbor_signatures."
        ),
        input_text=json.dumps(
            {
                "topic": request.get("topic"),
                "slide_count": len(raw_slides),
                "deck_context": deck_context,
                "slides_requiring_design": candidates,
            },
            ensure_ascii=False,
        ),
        max_output_tokens=24000 if full_design_pass else 9000,
        timeout_seconds=int(getattr(settings, "GUIDED_TIMEOUT_SECONDS", 120) or 120),
    )
    returned = repaired.get("slides") if isinstance(repaired.get("slides"), list) else []
    if not returned and isinstance(repaired.get("designs"), list):
        returned = repaired["designs"]
    logger.info(
        "guided_design_repair_response targets=%s response_keys=%s returned_count=%s",
        targets, sorted(repaired.keys()), len(returned),
    )
    by_index = {}
    unindexed = []
    for item in returned:
        if not isinstance(item, dict):
            continue
        design = item.get("design") if isinstance(item.get("design"), dict) else item
        raw_index = item.get("slide_index") or item.get("index")
        if str(raw_index or "").isdigit() and isinstance(design, dict):
            by_index[int(raw_index)] = item
        elif isinstance(design, dict):
            unindexed.append(item)
    if len(unindexed) == len(targets):
        by_index.update(dict(zip(targets, unindexed)))
    elif len(unindexed) == 1 and len(targets) == 1:
        by_index[targets[0]] = unindexed[0]
    for index in targets:
        repaired_slide = by_index.get(index)
        if repaired_slide is None:
            continue
        if isinstance(repaired_slide.get("design"), dict):
            raw_slides[index - 1].update(
                {
                    key: value
                    for key, value in repaired_slide.items()
                    if key not in {"slide_index", "index"} and value is not None
                }
            )
        elif isinstance(repaired_slide.get("elements"), list):
            raw_slides[index - 1]["design"] = repaired_slide
    return raw_slides


def _refine_slide_notes(slides: list[dict[str, Any]], request: dict[str, Any], plan: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    plan = plan if isinstance(plan, dict) else {}
    targets = [
        {
            "slide_index": index,
            "action_title": slide.get("action_title"),
            "purpose": slide.get("purpose"),
            "visible_content": slide.get("fields") or {},
            "current_notes": slide.get("notes") or "",
        }
        for index, slide in enumerate(slides, 1)
        if len(str(slide.get("notes") or "").split()) < 50
    ]
    if not targets:
        return slides
    raw = request_json(
        instructions=(
            "You are rewriting speaker notes for specific presentation slides. Return JSON only with a "
            "slides array. Each item must include slide_index and notes containing 70-110 words. "
            "Preserve factual accuracy, expand the presenter guidance, avoid repeating visible text "
            "verbatim, and do not invent statistics or unsupported claims."
        ),
        input_text=json.dumps(
            {
                "topic": request.get("topic"),
                "deck_title": plan.get("title"),
                "thesis": plan.get("thesis"),
                "slides_requiring_notes": targets,
            },
            ensure_ascii=False,
        ),
        max_output_tokens=min(1000 * len(targets), 9000),
        timeout_seconds=int(getattr(settings, "GUIDED_TIMEOUT_SECONDS", 120) or 120),
    )
    returned = raw.get("slides") if isinstance(raw.get("slides"), list) else []
    if not returned and isinstance(raw.get("notes"), str) and len(targets) == 1:
        returned = [{"slide_index": targets[0]["slide_index"], "notes": raw.get("notes")}]
    for item in returned:
        if not isinstance(item, dict):
            continue
        raw_index = item.get("slide_index") or item.get("index")
        if not str(raw_index or "").isdigit():
            continue
        slide_index = int(raw_index)
        if not 1 <= slide_index <= len(slides):
            continue
        notes = str(item.get("notes") or item.get("speaker_notes") or "").strip()
        if 70 <= len(notes.split()) <= 110:
            slides[slide_index - 1]["notes"] = notes
    return slides


def _deck_quality_issues(slides: list[Any]) -> dict[int, str]:
    """Return slide-level quality issues before the outline is exposed."""
    issues: dict[int, list[str]] = {}
    signatures: list[tuple[str, ...]] = []
    image_count = 0
    for index, slide in enumerate(slides, 1):
        signature = _slide_signature(slide)
        signatures.append(signature)
        image_count += sum(kind == "image" for kind in signature)
        notes_words = len(str(slide.get("notes") or "").split()) if isinstance(slide, dict) else 0
        if notes_words < 70:
            issues.setdefault(index, []).append("speaker notes must contain at least 70 words")
        if len(signature) < 2:
            issues.setdefault(index, []).append("slide needs more than one visible primitive")
    for index in range(1, len(signatures)):
        if signatures[index] and signatures[index] == signatures[index - 1]:
            issues.setdefault(index, []).append("adjacent slides use the same visual structure")
            issues.setdefault(index + 1, []).append("adjacent slides use the same visual structure")
    unique_signatures = {signature for signature in signatures if signature}
    if len(slides) >= 6 and len(unique_signatures) < 4:
        for index in range(1, len(slides) + 1):
            issues.setdefault(index, []).append(
                "deck needs at least four distinct visual structures"
            )
    if len(slides) >= 6 and image_count < 2:
        for index in range(1, len(slides) + 1):
            issues.setdefault(index, []).append("deck needs at least two relevant image-led moments")
    deduped = {}
    for index, values in issues.items():
        ordered = list(dict.fromkeys(values))
        deduped[index] = "; ".join(ordered)
    return deduped


def plan_deck(
    request: dict[str, Any],
    progress_callback: Any | None = None,
) -> dict[str, Any]:
    """Produce the guided deck plan + fully specced slides in one API call."""
    progress = progress_callback if callable(progress_callback) else None
    try:
        range_min = int(request.get("slide_min") or 10)
        range_max = int(request.get("slide_max") or 15)
    except (TypeError, ValueError):
        range_min, range_max = 10, 15
    range_min = max(1, min(15, range_min))
    range_max = max(range_min, min(15, range_max))
    slide_count = (range_min + range_max + 1) // 2 if range_max > range_min else range_max

    timeout = int(getattr(settings, "GUIDED_TIMEOUT_SECONDS", 120) or 120)
    layout_plan = _assign_layouts(str(request.get("topic") or ""), slide_count, str(request.get("source_text") or ""))
    if progress:
        progress("planning", "Planning deck narrative…")
    raw = request_json(
        instructions=_planner_instructions(),
        input_text=_planner_input({**request, "slide_count": slide_count, "slide_plan": layout_plan}),
        # Scale with the requested deck length: a 15-slide deck's full
        # narrative + per-slide layout/fields/notes can truncate at a fixed
        # budget, silently dropping trailing slides (they then get padded
        # with generic placeholder content instead of real AI-written slides).
        max_output_tokens=min(max(16000, 1400 * slide_count + 6000), 24000),
        timeout_seconds=timeout,
    )

    raw_slides = raw.get("slides") if isinstance(raw.get("slides"), list) else []
    for slot, item in zip(layout_plan, raw_slides):
        if isinstance(item, dict):
            item["layout"] = slot["layout"]
    if len(raw_slides) < slide_count:
        if progress:
            progress("repairing", "Writing the remaining slides…")
        raw_slides = _repair_missing_slides(raw_slides, request, raw, slide_count, layout_plan)
        for slot, item in zip(layout_plan, raw_slides):
            if isinstance(item, dict):
                item["layout"] = slot["layout"]
    if progress:
        progress("repairing", "Fixing slides that need formatting corrections…")
    raw_slides = _repair_invalid_content_slides(raw_slides, request)
    if progress:
        progress("notes", "Refining speaker notes…")
    raw["slides"] = _refine_slide_notes(raw_slides, request, raw)

    # Visual design is owned by the deterministic editorial renderer, not the
    # model, so slides only need to satisfy the editorial content contract
    # (layout + fields + notes). Anything that fails validation safely falls
    # back to a simple, always-valid layout rather than aborting the deck.
    slides = _coerce_plan_slides(
        raw.get("slides"), slide_count, minimum=range_min, strict_design=False
    )
    missing_content = [
        index + 1
        for index, slide in enumerate(slides)
        if not str(slide.get("action_title") or "").strip()
    ]
    if missing_content:
        raise GuidedPlanError(
            "OpenAI did not provide substantive slide content for slides "
            + ", ".join(map(str, missing_content))
        )
    if not range_min <= len(slides) <= range_max:
        raise GuidedPlanError(
            f"Guided planner returned {len(slides)} slides; requested range is {range_min}-{range_max}"
        )

    storylines = []
    for item in raw.get("storylines") or []:
        if isinstance(item, dict):
            storylines.append(
                {
                    "title": str(item.get("title") or "")[:120],
                    "angle": str(item.get("angle") or "")[:240],
                    "slide_titles": [str(t)[:120] for t in (item.get("slide_titles") or [])[:slide_count]],
                }
            )
        if len(storylines) >= 3:
            break

    style = raw.get("style_guide") if isinstance(raw.get("style_guide"), dict) else {}
    if progress:
        progress("finalizing", "Finalizing guided outline…")
    plan = {
        "title": str(raw.get("title") or request.get("topic") or "Presentation")[:180],
        "subtitle": str(raw.get("subtitle") or "")[:240],
        "audience": str(raw.get("audience") or request.get("audience") or "General audience")[:120],
        "thesis": str(raw.get("thesis") or "")[:280],
        "objective": str(raw.get("objective") or "")[:280],
        "storyline": str(raw.get("storyline") or "")[:600],
        "storylines": storylines,
        "style_guide": {
            "palette_hint": str(style.get("palette_hint") or "")[:120],
            "background_color": str(style.get("background_color") or "")[:20],
            "ink_color": str(style.get("ink_color") or "")[:20],
            "muted_color": str(style.get("muted_color") or "")[:20],
            "primary_color": str(style.get("primary_color") or "")[:20],
            "accent_color": str(style.get("accent_color") or "")[:20],
            "display_font": str(style.get("display_font") or "")[:80],
            "body_font": str(style.get("body_font") or "")[:80],
            "image_style": str(style.get("image_style") or "")[:160],
            "mood": str(style.get("mood") or "")[:120],
            "theme_id": str(style.get("theme_id") or "warm_editorial")[:40],
        },
    }
    return {"plan": plan, "slides": slides, "slide_count": slide_count}


def replan_storyline(state: dict[str, Any], storyline_index: int) -> dict[str, Any]:
    """Regenerate slides for an alternative storyline (one API call)."""
    guided = state.get("guided") or {}
    plan = guided.get("plan") or {}
    options = plan.get("storylines") or []
    if not (0 <= int(storyline_index) < len(options)):
        raise GuidedPlanError("Unknown storyline option")
    option = options[int(storyline_index)]
    request = guided.get("request") or {}
    slides = _coerce_plan_slides(
        guided.get("slides") or [],
        len(guided.get("slides") or []),
        strict_design=False,
    )
    # Ask the model to rewrite slides along the chosen arc, keeping the deck spec.
    rewrite_input = json.dumps(
        {
            "deck_title": plan.get("title"),
            "thesis": plan.get("thesis"),
            "chosen_storyline": option,
            "current_slides": [
                {
                    "layout": s.get("layout"),
                    "action_title": s.get("action_title"),
                    "purpose": s.get("purpose"),
                    "notes": s.get("notes"),
                    "fields": s.get("fields"),
                }
                for s in slides
            ],
            "source_text": str(request.get("source_text") or "")[:12000],
            "instructions": request.get("instructions") or "",
            "output_contract": "Return {\"slides\": [...]} with the same number and order, "
            "each with a layout chosen from layout_catalog and its exact fields.",
        },
        ensure_ascii=False,
    )
    raw = request_json(
        instructions=_planner_instructions() + " Keep the same number of slides and slide order roles; only change content and titles to follow the chosen storyline.",
        input_text=rewrite_input,
        max_output_tokens=16000,
        timeout_seconds=int(getattr(settings, "GUIDED_TIMEOUT_SECONDS", 120) or 120),
    )
    revised_raw = raw.get("slides") if isinstance(raw.get("slides"), list) else []
    revised_raw = _repair_invalid_content_slides(revised_raw, request)
    new_slides = _coerce_plan_slides(revised_raw, len(slides), strict_design=False)
    if len(new_slides) != len(slides):
        raise GuidedPlanError("Storyline rewrite returned a different slide count")
    # Preserve guided metadata by position.
    for fresh, old in zip(new_slides, slides):
        fresh["slide_id"] = old.get("slide_id") or new_slide_id()
        fresh["instructions"] = old.get("instructions") or ""
        fresh["image_locked"] = bool(old.get("image_locked"))
    plan["active_storyline"] = int(storyline_index)
    guided["plan"] = plan
    guided["slides"] = new_slides
    state["guided"] = guided
    return state


__all__ = ["GuidedPlanError", "plan_deck", "replan_storyline", "request_json"]
