"""Declarative guided slide design and deterministic PowerPoint renderer.

OpenAI owns the design specification. This module only validates coordinates
and executes the declared primitives as editable PowerPoint objects.
"""

from __future__ import annotations

import io
import logging
import os
import re
from urllib.parse import urlparse
from typing import Any

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_AUTO_SHAPE_TYPE, MSO_CONNECTOR
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

from app.services.stock_images import download_image_bytes, fetch_pexels_image

CANVAS_W, CANVAS_H = 1000.0, 562.5
logger = logging.getLogger(__name__)


def _rgb(value: Any, fallback: str = "#FFFFFF") -> RGBColor:
    raw = str(value or fallback).strip().lstrip("#")
    if len(raw) != 6:
        raw = fallback.lstrip("#")
    try:
        return RGBColor.from_string(raw.upper())
    except ValueError:
        return RGBColor(255, 255, 255)


def _number(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_dict(value: Any) -> dict[str, Any]:
    """Coerce a nested field to a dict, tolerating models that return a list,
    string, number, or None where an object was expected."""
    return value if isinstance(value, dict) else {}


def normalize_design(design: dict[str, Any]) -> dict[str, Any]:
    """Normalize equivalent declarative coordinate conventions in-place."""
    elements = design.get("elements")
    if not isinstance(elements, list):
        return design
    normalized_elements = []
    for element in elements:
        if not isinstance(element, dict):
            continue
        position = element.get("position") if isinstance(element.get("position"), dict) else {}
        for target, aliases in {
            "x": ("left", "left_px"),
            "y": ("top", "top_px"),
            "w": ("width", "width_px"),
            "h": ("height", "height_px"),
        }.items():
            if target not in element:
                if target in position:
                    element[target] = position[target]
                else:
                    for alias in aliases:
                        if alias in element:
                            element[target] = element[alias]
                            break
        for target, aliases in {
            "x": ("left", "left_px"),
            "y": ("top", "top_px"),
            "w": ("width", "width_px"),
            "h": ("height", "height_px"),
        }.items():
            if target not in element:
                for alias in aliases:
                    if alias in element:
                        element[target] = element[alias]
                        break
        kind = str(element.get("type") or "").lower()
        if kind in {"textbox", "heading", "rich_text"}:
            element["type"] = "text"
            kind = "text"
        if kind in {"connector", "arrow", "arrow_line"}:
            element["type"] = "line"
            kind = "line"
        if kind in {"photo", "picture", "graphic"}:
            element["type"] = "image"
            kind = "image"
        if kind in {"card", "panel", "box", "callout"}:
            element["type"] = "shape"
            element.setdefault("shape", "rounded_rectangle")
            kind = "shape"
        if kind in {"chart", "graph", "grid"}:
            element["type"] = "table"
            kind = "table"
        if kind == "text" and not element.get("text") and isinstance(element.get("content"), str):
            element["text"] = element["content"]
        if kind == "text":
            style = element.setdefault("style", {})
            if isinstance(style, dict):
                style.setdefault("size", element.get("font_size"))
                style.setdefault("color", element.get("font_color") or element.get("color"))
        if kind == "image":
            # A URL can end up in "query" either because a model put it there
            # directly, or because an earlier (now-fixed) normalization bug
            # mangled it and persisted the bad value into saved deck state.
            # Repair that unconditionally so previously-saved decks self-heal
            # the moment they are re-validated, rather than requiring a fresh
            # generation.
            existing_query = element.get("query")
            if isinstance(existing_query, str) and re.match(r"^https?://", existing_query.strip(), flags=re.IGNORECASE):
                element.setdefault("url", existing_query.strip())
                element["query"] = ""
        if kind == "image" and not element.get("query"):
            source = element.get("image_query") or element.get("content") or element.get("src") or element.get("source")
            source = source.strip() if isinstance(source, str) else ""
            if re.match(r"^https?://", source, flags=re.IGNORECASE):
                # Models sometimes put a direct Pexels URL in a text-ish field
                # instead of "url". Treat it as a URL, not a mangled query.
                element.setdefault("url", source)
            elif source:
                query = re.sub(r"\.(png|jpe?g|webp|gif)$", "", source, flags=re.IGNORECASE)
                element["query"] = query.replace("_", " ").replace("-", " ").strip()
        if kind == "image" and isinstance(element.get("url"), str):
            host = (urlparse(element["url"]).hostname or "").lower()
            if host.endswith("pexels.com"):
                element["image_url"] = element["url"]
                if not element.get("query"):
                    path_name = urlparse(element["url"]).path.rsplit("/", 1)[-1]
                    path_name = re.sub(r"\.(png|jpe?g|webp|gif)$", "", path_name, flags=re.IGNORECASE)
                    path_name = re.sub(r"[-_]+", " ", path_name)
                    element["query"] = re.sub(r"\s+", " ", path_name).strip()
        if kind == "image" and isinstance(element.get("size"), dict):
            size = element["size"]
            element.setdefault("w", size.get("width"))
            element.setdefault("h", size.get("height"))
        if kind == "line":
            start = element.get("start") if isinstance(element.get("start"), dict) else {}
            end = element.get("end") if isinstance(element.get("end"), dict) else {}
            element.setdefault("x1", start.get("x"))
            element.setdefault("y1", start.get("y"))
            element.setdefault("x2", end.get("x"))
            element.setdefault("y2", end.get("y"))
        if kind in {"matrix", "diagram"}:
            element["type"] = "table"
            kind = "table"
        if kind == "table":
            data = element.get("data")
            if not element.get("columns") and isinstance(data, dict):
                headers = data.get("headers") or data.get("columns") or []
                rows = data.get("rows") or data.get("values") or []
                if isinstance(headers, list):
                    element["columns"] = [str(value) for value in headers]
                if isinstance(rows, list):
                    element["rows"] = rows
            if isinstance(data, list) and data and isinstance(data[0], list):
                if not element.get("columns"):
                    element["columns"] = [str(value) for value in data[0]]
                if not element.get("rows"):
                    element["rows"] = data[1:]
            if not element.get("columns"):
                element["columns"] = ["Item", "Detail"]
            rows = element.get("rows") if isinstance(element.get("rows"), list) else []
            normalized_rows = []
            for row in rows:
                if isinstance(row, list):
                    normalized_rows.append([str(value) for value in row[: len(element["columns"])]])
                else:
                    normalized_rows.append([str(row)])
            if normalized_rows:
                element["rows"] = normalized_rows
        if kind in {"rectangle", "rounded_rectangle", "ellipse", "circle"}:
            element["type"] = "shape"
            element.setdefault("shape", "rounded_rectangle" if "rounded" in kind else ("ellipse" if kind in {"ellipse", "circle"} else "rectangle"))
            style = element.setdefault("style", {})
            if isinstance(style, dict):
                style.setdefault("fill", element.get("background_color") or "#FFFFFF")
                style.setdefault("line", element.get("border_color") or style.get("fill"))
            nested_text = element.get("text")
            if isinstance(nested_text, dict):
                nested_position = _as_dict(nested_text.get("position"))
                text_element = {
                    "type": "text",
                    "x": nested_position.get("x", element.get("x", 0)),
                    "y": nested_position.get("y", element.get("y", 0)),
                    "w": nested_position.get("width", element.get("w", 120)),
                    "h": nested_position.get("height", element.get("h", 80)),
                    "text": nested_text.get("content") or "",
                    "style": {
                        "size": nested_text.get("font_size", 16),
                        "color": nested_text.get("color") or "#162033",
                    },
                    "z": _number(element.get("z"), 0) + 1,
                }
                normalized_elements.append(element)
                normalized_elements.append(text_element)
                continue
        elif kind == "shape":
            style = element.setdefault("style", {})
            if isinstance(style, dict):
                style.setdefault("fill", element.get("background_color") or element.get("color") or "#FFFFFF")
                style.setdefault("line", element.get("border_color") or style.get("fill"))
        elif kind in {"list", "bullet_list"}:
            element["type"] = "text"
            items = element.get("items") if isinstance(element.get("items"), list) else []
            element["text"] = "\n".join(f"• {item}" for item in items)
            element.setdefault("style", {"size": 16, "color": "#162033"})
        normalized_elements.append(element)
        if isinstance(element.get("elements"), list):
            normalize_design({"elements": element["elements"]})
    elements[:] = normalized_elements
    # Models occasionally express the same canvas in 1920x1080 pixels.
    max_x = max((_number(e.get("x")) + _number(e.get("w")) for e in elements if isinstance(e, dict)), default=CANVAS_W)
    max_y = max((_number(e.get("y")) + _number(e.get("h")) for e in elements if isinstance(e, dict)), default=CANVAS_H)
    if max_x > CANVAS_W * 1.05 or max_y > CANVAS_H * 1.05:
        scale_x = CANVAS_W / max_x
        scale_y = CANVAS_H / max_y
        for element in elements:
            if not isinstance(element, dict):
                continue
            for key in ("x", "w"):
                if key in element:
                    element[key] = _number(element[key]) * scale_x
            for key in ("y", "h"):
                if key in element:
                    element[key] = _number(element[key]) * scale_y
    return design


def repair_design_coordinates(design: dict[str, Any]) -> dict[str, Any]:
    """Repair only geometric defects while preserving the declared design."""
    normalize_design(design)
    for index, element in enumerate(design.get("elements") or []):
        if not isinstance(element, dict):
            continue
        kind = str(element.get("type") or "").lower()
        if kind == "line":
            for key, limit in (("x1", CANVAS_W), ("x2", CANVAS_W), ("y1", CANVAS_H), ("y2", CANVAS_H)):
                value = _number(element.get(key), 0.0)
                element[key] = max(0.0, min(limit, value))
            continue
        defaults = {"x": 0.0, "y": 0.0, "w": 800.0 if kind == "text" else 120.0, "h": 50.0 if kind == "text" else 80.0}
        for key, default in defaults.items():
            original = element.get(key)
            value = _number(original, default)
            if value != original:
                logger.warning(
                    "guided_design_coordinate_repaired element=%s field=%s raw=%r normalized=%s",
                    index, key, original, value,
                )
            element[key] = value
        element["x"] = max(0.0, min(CANVAS_W, element["x"]))
        element["y"] = max(0.0, min(CANVAS_H, element["y"]))
        element["w"] = max(1.0, min(CANVAS_W - element["x"], element["w"]))
        element["h"] = max(1.0, min(CANVAS_H - element["y"], element["h"]))
        if isinstance(element.get("elements"), list):
            repair_design_coordinates({"elements": element["elements"]})
    return design


def validate_design(design: Any, *, require_composition: bool = False) -> dict[str, Any]:
    if not isinstance(design, dict):
        raise ValueError("slide design must be an object")
    repair_design_coordinates(design)
    elements = design.get("elements")
    if not isinstance(elements, list) or not elements:
        raise ValueError("slide design must contain elements")
    if len(elements) > 120:
        raise ValueError("slide design contains too many elements")
    if require_composition:
        visible = [
            item for item in elements
            if isinstance(item, dict) and str(item.get("type") or "").lower() != "line"
        ]
        if len(visible) < 2:
            raise ValueError("content slide design must contain visible composition beyond its background")
        text_values = [
            str(item.get("text") or "").strip()
            for item in visible
            if str(item.get("type") or "").lower() == "text"
        ]
        if len(text_values) <= 1 and not any(
            str(item.get("type") or "").lower() in {"image", "table", "group"}
            for item in visible
        ):
            raise ValueError("content slide design contains only a heading")
    for element in elements:
        if not isinstance(element, dict):
            raise ValueError("slide elements must be objects")
        kind = str(element.get("type") or "").lower()
        if kind not in {"text", "shape", "line", "image", "table", "group"}:
            raise ValueError(f"unsupported slide element type: {kind}")
        if kind != "line":
            for key in ("x", "y", "w", "h"):
                value = _number(element.get(key), -1)
                if value < 0 or (key in {"x", "w"} and value > CANVAS_W) or (key in {"y", "h"} and value > CANVAS_H):
                    raise ValueError(f"invalid {key} coordinate")
        if kind == "text" and not str(element.get("text") or "").strip():
            raise ValueError("text element is missing visible text")
        if kind == "image":
            query = str(element.get("query") or element.get("image_query") or "").strip()
            image_url = str(element.get("image_url") or "").strip()
            if image_url:
                host = (urlparse(image_url).hostname or "").lower()
                if not host.endswith("pexels.com"):
                    raise ValueError("image URL must be hosted by Pexels")
            if not query and not image_url:
                raise ValueError("image element is missing its Pexels query")
            element["query"] = query
        if kind == "table":
            columns = element.get("columns")
            rows = element.get("rows")
            if not isinstance(columns, list) or not columns or not all(str(value).strip() for value in columns):
                raise ValueError("table element must contain columns")
            if not isinstance(rows, list) or not rows:
                raise ValueError("table element must contain rows")
            if any(not isinstance(row, list) or not row for row in rows):
                raise ValueError("table rows must be non-empty lists")
        if kind == "group":
            children = element.get("elements")
            if not isinstance(children, list) or not children:
                raise ValueError("group element must contain child elements")
            try:
                validate_design({"elements": children}, require_composition=False)
            except ValueError as exc:
                raise ValueError(f"invalid group child: {exc}") from exc
    return design


def _box(value: Any) -> tuple[float, float, float, float]:
    return tuple(_number(value.get(k)) / (CANVAS_W if k in {"x", "w"} else CANVAS_H) * (13.333 if k in {"x", "w"} else 7.5) for k in ("x", "y", "w", "h"))


def _add_text(slide, element: dict[str, Any]):
    x, y, w, h = _box(element)
    shape = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    frame = shape.text_frame
    frame.clear()
    frame.word_wrap = True
    frame.vertical_anchor = {
        "middle": MSO_ANCHOR.MIDDLE,
        "bottom": MSO_ANCHOR.BOTTOM,
    }.get(str(element.get("valign") or "").lower(), MSO_ANCHOR.TOP)
    paragraph = frame.paragraphs[0]
    paragraph.alignment = {
        "center": PP_ALIGN.CENTER,
        "right": PP_ALIGN.RIGHT,
    }.get(str(element.get("align") or "").lower(), PP_ALIGN.LEFT)
    run = paragraph.add_run()
    run.text = str(element.get("text") or "")
    style = element.get("style") if isinstance(element.get("style"), dict) else {}
    run.font.name = str(style.get("font") or "Aptos")
    run.font.size = Pt(max(6, min(96, _number(style.get("size"), 16))))
    run.font.bold = bool(style.get("bold"))
    run.font.italic = bool(style.get("italic"))
    run.font.color.rgb = _rgb(style.get("color"), "#162033")
    shape.name = str(element.get("id") or "guided_text")
    return shape


def _add_shape(slide, element: dict[str, Any]):
    x, y, w, h = _box(element)
    shape_name = str(element.get("shape") or "rectangle").lower()
    kind = MSO_AUTO_SHAPE_TYPE.ROUNDED_RECTANGLE if shape_name in {"round", "rounded_rectangle"} else (
        MSO_AUTO_SHAPE_TYPE.OVAL if shape_name in {"circle", "ellipse"} else MSO_AUTO_SHAPE_TYPE.RECTANGLE
    )
    shape = slide.shapes.add_shape(kind, Inches(x), Inches(y), Inches(w), Inches(h))
    style = element.get("style") if isinstance(element.get("style"), dict) else {}
    shape.fill.solid()
    shape.fill.fore_color.rgb = _rgb(style.get("fill"), "#FFFFFF")
    shape.line.color.rgb = _rgb(style.get("line"), style.get("fill") or "#FFFFFF")
    shape.line.width = Pt(max(0, _number(style.get("line_width"), 1)))
    shape.name = str(element.get("id") or "guided_shape")
    return shape


def _add_line(slide, element: dict[str, Any]):
    line = slide.shapes.add_connector(
        MSO_CONNECTOR.STRAIGHT,
        Inches(_number(element.get("x1")) / CANVAS_W * 13.333),
        Inches(_number(element.get("y1")) / CANVAS_H * 7.5),
        Inches(_number(element.get("x2")) / CANVAS_W * 13.333),
        Inches(_number(element.get("y2")) / CANVAS_H * 7.5),
    )
    style = element.get("style") if isinstance(element.get("style"), dict) else {}
    line.line.color.rgb = _rgb(style.get("color"), "#162033")
    line.line.width = Pt(max(0.5, _number(style.get("width"), 1.5)))
    return line


def _add_image_placeholder(slide, element: dict[str, Any], x: float, y: float, w: float, h: float):
    """Render a neutral placeholder so one missing photo never fails the deck."""
    shape = slide.shapes.add_shape(MSO_AUTO_SHAPE_TYPE.RECTANGLE, Inches(x), Inches(y), Inches(w), Inches(h))
    shape.fill.solid()
    shape.fill.fore_color.rgb = _rgb("#E2E8F0")
    shape.line.color.rgb = _rgb("#CBD5E1")
    shape.line.width = Pt(1)
    shape.name = str(element.get("id") or "guided_image_placeholder")
    label = str(element.get("query") or element.get("alt_text") or "Image unavailable").strip()
    frame = shape.text_frame
    frame.word_wrap = True
    frame.paragraphs[0].text = label[:80]
    for run in frame.paragraphs[0].runs:
        run.font.size = Pt(11)
        run.font.color.rgb = _rgb("#64748B")
    return shape


def _add_image(slide, element: dict[str, Any], used_queries: set[str]):
    query = str(element.get("query") or "").strip()
    direct_url = str(element.get("image_url") or "").strip()
    data = None
    if direct_url:
        try:
            data = download_image_bytes(direct_url)
        except Exception as exc:  # noqa: BLE001
            logger.warning("guided_image_download_failed url=%s error=%s", direct_url, exc)
            data = None
        if data:
            used_queries.add(direct_url)
    if not data and query:
        try:
            photo = fetch_pexels_image(query, used_urls=used_queries)
        except Exception as exc:  # noqa: BLE001
            logger.warning("guided_image_pexels_failed query=%s error=%s", query, exc)
            photo = None
        if photo:
            used_queries.add(str(photo.get("image_url") or ""))
            try:
                data = download_image_bytes(str(photo.get("image_url") or ""))
            except Exception as exc:  # noqa: BLE001
                logger.warning("guided_image_download_failed query=%s error=%s", query, exc)
                data = None
    if not data and not query and not direct_url:
        raise ValueError("image element is missing its Pexels query")
    x, y, w, h = _box(element)
    if not data:
        # A single unavailable photo (rate limit, no results, network hiccup)
        # should not abort an otherwise valid, editable deck.
        logger.warning("guided_image_placeholder_used query=%s url=%s", query, direct_url)
        return _add_image_placeholder(slide, element, x, y, w, h)
    picture = slide.shapes.add_picture(io.BytesIO(data), Inches(x), Inches(y), Inches(w), Inches(h))
    picture.name = str(element.get("id") or "guided_image")
    return picture


def _render_element(slide, element: dict[str, Any], used_queries: set[str]):
    kind = str(element.get("type") or "").lower()
    if kind == "text":
        return _add_text(slide, element)
    if kind == "shape":
        return _add_shape(slide, element)
    if kind == "line":
        return _add_line(slide, element)
    if kind == "image":
        return _add_image(slide, element, used_queries)
    if kind == "group":
        return [_render_element(slide, child, used_queries) for child in element.get("elements", []) if isinstance(child, dict)]
    if kind == "table":
        x, y, w, h = _box(element)
        rows = element.get("rows") if isinstance(element.get("rows"), list) else []
        cols = element.get("columns") if isinstance(element.get("columns"), list) else []
        if not rows or not cols:
            raise ValueError("table element must contain columns and rows")
        table = slide.shapes.add_table(len(rows) + 1, len(cols), Inches(x), Inches(y), Inches(w), Inches(h)).table
        for column, value in enumerate(cols):
            table.cell(0, column).text = str(value)
        for row, values in enumerate(rows, 1):
            for column, value in enumerate(values if isinstance(values, list) else []):
                if column < len(cols):
                    table.cell(row, column).text = str(value)
        return table
    raise ValueError(f"unsupported slide element type: {kind}")


def _render_chrome(slide, style: dict[str, Any], slide_index: int, total_slides: int, deck_title: str) -> None:
    """Deterministic per-slide accent bar and footer.

    OpenAI designs each slide independently, so title size, color, and
    margins can drift slide-to-slide. This adds one small, consistent,
    non-overlapping frame (hairline top accent + footer with page number)
    using the deck's own style_guide, so the whole deck reads as one
    cohesive, branded presentation rather than a stack of unrelated slides.
    """
    primary = str((style or {}).get("primary_color") or "#2457A6")
    muted = str((style or {}).get("muted_color") or "#667085")
    body_font = str((style or {}).get("body_font") or "Aptos")

    bar = slide.shapes.add_shape(MSO_AUTO_SHAPE_TYPE.RECTANGLE, Inches(0), Inches(0), Inches(13.333), Inches(0.06))
    bar.fill.solid()
    bar.fill.fore_color.rgb = _rgb(primary)
    bar.line.fill.background()
    bar.shadow.inherit = False
    bar.name = "guided_chrome_top_bar"

    footer_y = 7.5 - 0.32

    title_box = slide.shapes.add_textbox(Inches(0.4), Inches(footer_y), Inches(9.0), Inches(0.26))
    title_frame = title_box.text_frame
    title_frame.clear()
    title_frame.word_wrap = False
    title_run = title_frame.paragraphs[0].add_run()
    title_run.text = deck_title[:90]
    title_run.font.size = Pt(9)
    title_run.font.name = body_font
    title_run.font.color.rgb = _rgb(muted)
    title_box.name = "guided_chrome_footer_title"

    page_box = slide.shapes.add_textbox(Inches(13.333 - 1.3), Inches(footer_y), Inches(0.9), Inches(0.26))
    page_frame = page_box.text_frame
    page_frame.clear()
    page_frame.word_wrap = False
    page_frame.paragraphs[0].alignment = PP_ALIGN.RIGHT
    page_run = page_frame.paragraphs[0].add_run()
    page_run.text = f"{slide_index:02d} / {total_slides:02d}"
    page_run.font.size = Pt(9)
    page_run.font.name = body_font
    page_run.font.color.rgb = _rgb(muted)
    page_box.name = "guided_chrome_footer_page"


def render_design_deck(deck: dict[str, Any], out_path: str) -> str:
    plan = deck.get("plan") or {}
    slides = deck.get("slides") or []
    style = plan.get("style_guide") if isinstance(plan.get("style_guide"), dict) else {}
    deck_title = str(plan.get("title") or "Presentation")
    presentation = Presentation()
    presentation.slide_width = Inches(13.333)
    presentation.slide_height = Inches(7.5)
    blank = presentation.slide_layouts[6]
    used_queries: set[str] = set()
    for slide_index, slide_data in enumerate(slides, 1):
        design = validate_design(slide_data.get("design"))
        slide = presentation.slides.add_slide(blank)
        slide.background.fill.solid()
        slide.background.fill.fore_color.rgb = _rgb(design.get("background"), "#F8FAFC")
        for element_index, element in enumerate(
            sorted(design["elements"], key=lambda item: _number(item.get("z"), 0)), 1
        ):
            try:
                _render_element(slide, element, used_queries)
            except Exception as exc:
                raise ValueError(
                    f"Slide {slide_index} element {element_index} could not be rendered: {exc}"
                ) from exc
        _render_chrome(slide, style, slide_index, len(slides), deck_title)
        notes = str(slide_data.get("notes") or "").strip()
        slide.notes_slide.notes_text_frame.text = notes
    if not presentation.slides:
        raise ValueError("design specification contains no slides")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    presentation.save(out_path)
    return out_path
