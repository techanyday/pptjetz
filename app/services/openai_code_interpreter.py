from __future__ import annotations

import io
import json
import logging
import os
import re
import tempfile
import time
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

import requests
from pptx import Presentation
from pptx.util import Inches

from app import db
from app.core.config import settings
from app.models import LLMCall, Pricing
from app.services.stock_images import download_image_bytes as _fetch_image_bytes
from app.services.stock_images import fetch_pexels_image

logger = logging.getLogger(__name__)

OPENAI_API_BASE = os.environ.get("CHATGPT_API_BASE", "https://api.openai.com/v1").rstrip("/")
DEFAULT_OUTPUT_PATH = "/mnt/data/generated_presentation.pptx"
ALLOWED_SOURCE_EXTENSIONS = {
    ".pdf",
    ".txt",
    ".md",
    ".csv",
    ".json",
    ".docx",
    ".pptx",
    ".png",
    ".jpg",
    ".jpeg",
}


def _artifact_filename(value: Any) -> str:
    """Return a normalized artifact filename from filename/name/path fields."""
    raw = str(value or "").replace("\\", "/")
    return raw.rsplit("/", 1)[-1].strip().lower()

GENERATION_INSTRUCTIONS = """You are an expert presentation designer and Python PowerPoint developer.
You must use the Python code interpreter tool to generate the presentation file.
Write a complete, self-contained python-pptx script and execute it inside the hosted sandbox.
Create native, editable PowerPoint elements wherever possible.
Use professional typography, colour palettes, spacing, alignment, and visual hierarchy.
Choose layouts that match the content of each slide. Use diagrams, process flows, timelines, tables, charts, comparison layouts, and infographic-style elements when appropriate.
Avoid repetitive slide layouts, excessive text, overcrowded slides, blank slides, and text-only slides.
Respect the requested audience, tone, topic, slide count, and design preferences.
Include a professional cover slide where appropriate.
Use the provided Pexels image files when the brief includes a Pexels image manifest. Place
the matching image on the indicated slide, crop it intentionally, and preserve the attribution
in speaker notes or a small sources line. Do not replace provided Pexels images with random
placeholder graphics. Use images only when they materially improve the presentation.
Do not fabricate facts, statistics, citations, or sources.
This is a visual presentation, not an outline. Every slide must have deliberate visual design:
- Define a coherent 4-6 colour palette and use coloured backgrounds, panels, accent bars, or cards.
- Use at least 3-5 meaningful visual elements on most slides, such as cards, shapes, diagrams, connectors, timelines, tables, charts, icons made from shapes, or comparison panels.
- Do not make a slide with only a title textbox and one paragraph textbox.
- Use charts or data-like visualizations only for facts present in the brief; otherwise use diagrams, process flows, comparisons, or labelled shape-based infographics.
- Vary layouts across the deck: cover, section divider, cards, two-column comparison, process/timeline, metric or chart slide, and conclusion/next steps when relevant.
- Set explicit fills, line colours, font sizes, and spacing rather than relying on the default PowerPoint theme.
- Keep text concise and make the visual hierarchy obvious at a glance.
Use this quality bar as the visual reference: a polished executive technology briefing
with a deep navy canvas (#0D1B30), electric blue (#1C69BE), cyan accent (#2DC2D2),
near-white content surfaces (#F8FAFC), and restrained slate body text. Use Aptos or
another modern sans-serif family, oversized declarative headlines, small uppercase
section labels, generous whitespace, crisp alignment, and strong contrast. Alternate
light content slides with dark or blue section-divider moments. Make the cover feel
authored rather than templated, using a large title hierarchy, a deliberate accent
block or image treatment, and a concise subtitle. Content slides should visibly vary:
designed cards, comparison panels, diagrams with connectors, timelines, process flows,
industry/application grids, and conclusion/action cards. Do not repeat the same
four-column layout on consecutive slides. The visual system should feel like a
professional consulting or strategy deck, similar in finish to a high-quality ChatGPT
PowerPoint output, while using original content and images.
For a typical 8-12 slide deck, deliberately include several of these visual compositions when they fit the topic:
- a cover with a full-slide background, accent shape, and title hierarchy;
- a cards or infographic slide with 3-5 labelled cards;
- a process slide with 4-6 nodes and connector arrows;
- a hub-and-spoke slide with one central concept, 4-6 surrounding nodes, and connectors;
- a timeline or roadmap with 4-6 milestones;
- a comparison slide with two or more designed panels;
- a matrix, KPI card, or chart slide when supported by facts in the brief;
- a conclusion slide with visual next-step cards.
Implement these with native python-pptx shapes and connectors, not just text boxes. Define reusable helper functions for cards, nodes, connectors, labels, and section headers so the visual system is consistent. Before saving, inspect the slide collection and ensure content slides contain multiple shapes beyond their title.
The script must save the final presentation to /mnt/data/generated_presentation.pptx.
Do not return the Python source as the final deliverable. Execute it and produce the actual PowerPoint file.
If execution fails, explain the failure clearly. Do not retry with alternate scripts unless explicitly instructed.
"""


class OpenAICodeInterpreterError(RuntimeError):
    pass


@dataclass
class GeneratedPresentationResult:
    deck_title: str
    pptx_bytes: bytes
    model: str
    request_id: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    token_cost_usd: float
    code_interpreter_cost_usd: float
    total_cost_usd: float
    container_id: str | None
    openai_file_id: str | None
    uploaded_file_ids: list[str]
    raw_response: dict[str, Any]


def _resolve_model() -> str:
    return (
        getattr(settings, "OPENAI_CODE_INTERPRETER_MODEL", None)
        or os.environ.get("OPENAI_CODE_INTERPRETER_MODEL")
        or "gpt-4o"
    )


def _resolve_api_key() -> str:
    token = settings.CHATGPT_API_TOKEN or settings.OPENAI_API_KEY
    if not token:
        raise OpenAICodeInterpreterError("Missing API token: set CHATGPT_API_TOKEN or OPENAI_API_KEY")
    return token


def _resolve_timeout() -> int:
    raw = getattr(settings, "OPENAI_CODE_INTERPRETER_TIMEOUT_SECONDS", None) or os.environ.get(
        "OPENAI_CODE_INTERPRETER_TIMEOUT_SECONDS", "240"
    )
    try:
        return max(30, int(raw))
    except Exception:
        return 240


def _resolve_connect_timeout() -> int:
    raw = getattr(settings, "OPENAI_CODE_INTERPRETER_CONNECT_TIMEOUT_SECONDS", None) or os.environ.get(
        "OPENAI_CODE_INTERPRETER_CONNECT_TIMEOUT_SECONDS", "30"
    )
    try:
        return max(5, int(raw))
    except Exception:
        return 30


def _resolve_max_output_tokens() -> int:
    raw = getattr(settings, "OPENAI_CODE_INTERPRETER_MAX_OUTPUT_TOKENS", None) or os.environ.get(
        "OPENAI_CODE_INTERPRETER_MAX_OUTPUT_TOKENS", "18000"
    )
    try:
        return max(2000, min(int(raw), 30000))
    except Exception:
        return 18000


def _resolve_memory_limit() -> str:
    return (
        getattr(settings, "OPENAI_CODE_INTERPRETER_MEMORY_LIMIT", None)
        or os.environ.get("OPENAI_CODE_INTERPRETER_MEMORY_LIMIT")
        or "4g"
    )


def _resolve_tool_cost() -> float:
    raw = getattr(settings, "OPENAI_CODE_INTERPRETER_TOOL_COST_USD", None)
    if raw is None:
        raw = os.environ.get("OPENAI_CODE_INTERPRETER_TOOL_COST_USD", "0")
    try:
        return max(0.0, float(raw))
    except Exception:
        return 0.0


def _resolve_max_source_files() -> int:
    raw = getattr(settings, "OPENAI_CODE_INTERPRETER_MAX_SOURCE_FILES", None)
    if raw is None:
        raw = os.environ.get("OPENAI_CODE_INTERPRETER_MAX_SOURCE_FILES", "5")
    try:
        return max(0, int(raw))
    except Exception:
        return 5


def _resolve_max_source_file_bytes() -> int:
    raw = getattr(settings, "OPENAI_CODE_INTERPRETER_MAX_SOURCE_FILE_BYTES", None)
    if raw is None:
        raw = os.environ.get("OPENAI_CODE_INTERPRETER_MAX_SOURCE_FILE_BYTES", str(15 * 1024 * 1024))
    try:
        return max(1024, int(raw))
    except Exception:
        return 15 * 1024 * 1024


def _resolve_max_pptx_bytes() -> int:
    raw = getattr(settings, "OPENAI_CODE_INTERPRETER_MAX_PPTX_BYTES", None)
    if raw is None:
        raw = os.environ.get("OPENAI_CODE_INTERPRETER_MAX_PPTX_BYTES", str(25 * 1024 * 1024))
    try:
        return max(1024, int(raw))
    except Exception:
        return 25 * 1024 * 1024


def _coerce_dict(obj: Any) -> dict[str, Any]:
    if obj is None:
        return {}
    if isinstance(obj, dict):
        return obj
    for attr in ("model_dump", "to_dict_recursive", "to_dict"):
        fn = getattr(obj, attr, None)
        if callable(fn):
            try:
                data = fn()
                if isinstance(data, dict):
                    return data
            except Exception:
                pass
    try:
        return json.loads(json.dumps(obj, default=lambda x: getattr(x, "__dict__", str(x))))
    except Exception:
        return {}


def _iter_dicts(node: Any) -> Iterable[dict[str, Any]]:
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _iter_dicts(value)
    elif isinstance(node, list):
        for item in node:
            yield from _iter_dicts(item)


def _extract_container_artifacts(response_dict: dict[str, Any]) -> tuple[str | None, str | None]:
    container_id = None
    file_id = None
    for item in _iter_dicts(response_dict):
        item_type = str(item.get("type") or "").strip()
        candidate_container = item.get("container_id")
        if not isinstance(candidate_container, str):
            candidate_container = item.get("container")
        if isinstance(candidate_container, dict):
            candidate_container = candidate_container.get("id") or candidate_container.get("container_id")
        if isinstance(candidate_container, str) and candidate_container.strip():
            container_id = container_id or candidate_container.strip()
        if item_type == "container_file_citation":
            file_id = file_id or item.get("file_id") or item.get("container_file_id")
        elif item_type == "code_interpreter_call":
            for output_key in ("results", "outputs"):
                outputs = item.get(output_key)
                if not isinstance(outputs, list):
                    continue
                for output in outputs:
                    if not isinstance(output, dict):
                        continue
                    files = output.get("files")
                    if isinstance(files, list):
                        for generated_file in files:
                            if not isinstance(generated_file, dict):
                                continue
                            filename = _artifact_filename(
                                generated_file.get("filename")
                                or generated_file.get("name")
                                or generated_file.get("path")
                            )
                            candidate_file = generated_file.get("file_id") or generated_file.get("id")
                            if filename.endswith(".pptx") and candidate_file:
                                file_id = candidate_file

        filename = _artifact_filename(
            item.get("filename") or item.get("name") or item.get("path")
        )
        if filename.endswith(".pptx") and (item.get("file_id") or item.get("id")):
            file_id = file_id or item.get("file_id") or item.get("id")
    return str(container_id) if container_id else None, str(file_id) if file_id else None


def _extract_text_output(response_dict: dict[str, Any]) -> str:
    texts: list[str] = []
    for item in _iter_dicts(response_dict):
        if str(item.get("type") or "") == "output_text":
            t = str(item.get("text") or "").strip()
            if t:
                texts.append(t)
    return "\n".join(texts).strip()


def _http_json(
    method: str,
    path: str,
    *,
    token: str,
    timeout: int,
    stream: bool = False,
    json_body: dict[str, Any] | None = None,
    data: Any = None,
    files: Any = None,
    extra_headers: dict[str, str] | None = None,
) -> Any:
    url = f"{OPENAI_API_BASE}{path}"
    headers = {"Authorization": f"Bearer {token}"}
    if extra_headers:
        headers.update(extra_headers)
    if json_body is not None:
        headers.setdefault("Content-Type", "application/json")
    # A hosted Code Interpreter request can take several minutes, but the
    # initial TCP connection should not be held hostage by a stale socket.
    request_timeout = (_resolve_connect_timeout(), timeout)
    resp = None
    last_connection_error: Exception | None = None
    for attempt in range(3):
        try:
            resp = requests.request(
                method,
                url,
                headers=headers,
                timeout=request_timeout,
                stream=stream,
                json=json_body,
                data=data,
                files=files,
            )
            break
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as exc:
            last_connection_error = exc
            if attempt >= 2:
                raise OpenAICodeInterpreterError(
                    f"Could not connect to OpenAI at {OPENAI_API_BASE} after 3 attempts: {exc}"
                ) from exc
            time.sleep(1.0 * (attempt + 1))
    if resp is None:
        raise OpenAICodeInterpreterError(
            f"Could not connect to OpenAI at {OPENAI_API_BASE}: {last_connection_error}"
        )
    try:
        resp.raise_for_status()
    except requests.HTTPError as exc:
        detail = resp.text[:4000]
        try:
            payload = resp.json()
            if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
                err = payload["error"]
                message = str(err.get("message") or detail)
                raise OpenAICodeInterpreterError(f"OpenAI request failed: {message}") from exc
        except OpenAICodeInterpreterError:
            raise
        except Exception:
            pass
        raise OpenAICodeInterpreterError(f"OpenAI request failed: {exc} – {detail}") from exc
    return resp


def _list_container_files(container_id: str, *, token: str, timeout: int) -> list[dict[str, Any]]:
    # Container file publication can lag behind the completed execution event.
    for attempt in range(4):
        resp = _http_json("GET", f"/containers/{container_id}/files", token=token, timeout=timeout)
        data = resp.json()
        if isinstance(data, dict):
            files = data.get("data") or data.get("files") or []
            if isinstance(files, list):
                normalized = [f for f in files if isinstance(f, dict)]
                if normalized:
                    return normalized
        if attempt < 3:
            time.sleep(2.0)
    return []


def _download_container_file(container_id: str, file_id: str, *, token: str, timeout: int) -> bytes:
    resp = _http_json(
        "GET",
        f"/containers/{container_id}/files/{file_id}/content",
        token=token,
        timeout=timeout,
        stream=True,
    )
    body = resp.content
    if not body:
        raise OpenAICodeInterpreterError("OpenAI returned an empty file for the generated presentation")
    return body


def validate_pptx_bytes(data: bytes) -> None:
    if not data:
        raise OpenAICodeInterpreterError("Generated PowerPoint file is empty")
    if len(data) > _resolve_max_pptx_bytes():
        raise OpenAICodeInterpreterError("Generated PowerPoint file exceeds the configured size limit")
    try:
        with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
            names = set(zf.namelist())
            if "[Content_Types].xml" not in names or "ppt/presentation.xml" not in names:
                raise OpenAICodeInterpreterError("Generated file is not a valid PowerPoint package")
    except OpenAICodeInterpreterError:
        raise
    except Exception as exc:
        raise OpenAICodeInterpreterError(f"Generated file is not a valid PPTX: {exc}") from exc


def normalize_generated_pptx(data: bytes) -> bytes:
    """Make an otherwise valid OpenAI deck independent of template metadata."""
    try:
        presentation = Presentation(io.BytesIO(data))
        presentation.slide_width = Inches(13.333)
        presentation.slide_height = Inches(7.5)
        p_ns = "http://schemas.openxmlformats.org/presentationml/2006/main"
        for slide in presentation.slides:
            for shape in slide.shapes:
                if not getattr(shape, "is_placeholder", False):
                    continue
                nv_pr = getattr(shape._element, "nvSpPr", None)
                if nv_pr is None:
                    continue
                nv_pr_properties = getattr(nv_pr, "nvPr", None)
                if nv_pr_properties is None:
                    continue
                placeholder = nv_pr_properties.find(f"{{{p_ns}}}ph")
                if placeholder is not None:
                    nv_pr_properties.remove(placeholder)
        output = io.BytesIO()
        presentation.save(output)
        return output.getvalue()
    except Exception as exc:
        raise OpenAICodeInterpreterError(
            f"Could not normalize generated PowerPoint: {exc}"
        ) from exc


def _shape_pr_block(sp_block: str) -> str:
    match = re.search(r"<p:spPr>(.*?)</p:spPr>", sp_block, flags=re.DOTALL)
    return match.group(1) if match else ""


def validate_visual_design_bytes(data: bytes) -> None:
    """Reject an apparently valid but broken or text-only deck before download.

    Beyond a coarse shape-count heuristic, this also catches a concrete defect
    seen in real Code Interpreter output: a shape copied from a slide layout
    (a true placeholder, or a shape with no explicit position/size at all)
    instead of an explicitly created, positioned element. That class of shape
    renders unpredictably in PowerPoint and signals the script ignored the
    "no placeholders, explicit geometry on every shape" instruction.
    """
    try:
        presentation = Presentation(io.BytesIO(data))
        width_ratio = presentation.slide_width / max(presentation.slide_height, 1)
        if abs(width_ratio - (16 / 9)) > 0.04:
            raise OpenAICodeInterpreterError(
                f"Generated presentation must use a 16:9 canvas (ratio {width_ratio:.3f})"
            )
        with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
            slide_names = sorted(
                name
                for name in zf.namelist()
                if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)
            )
            if not slide_names:
                raise OpenAICodeInterpreterError("Generated PowerPoint contains no slides")

            rich_slides = 0
            coloured_slides = 0
            designed_shape_slides = 0
            for name in slide_names:
                xml = zf.read(name).decode("utf-8", errors="ignore")

                if re.search(r"<p:ph\b", xml):
                    raise OpenAICodeInterpreterError(
                        f"{name} uses a layout placeholder; every slide must use explicitly created, "
                        "non-placeholder shapes with their own position and size"
                    )

                sp_blocks = re.findall(r"<p:sp>.*?</p:sp>", xml, flags=re.DOTALL)
                orphaned = [block for block in sp_blocks if "<a:xfrm>" not in block]
                if orphaned:
                    raise OpenAICodeInterpreterError(
                        f"{name} contains {len(orphaned)} shape(s) with no explicit position/size "
                        "(likely copied from a slide layout instead of created directly); every "
                        "shape must set its own geometry"
                    )

                visual_elements = (
                    xml.count("<p:sp>")
                    + xml.count("<p:graphicFrame>")
                    + xml.count("<p:pic>")
                    + xml.count("<p:cxnSp>")
                )
                if visual_elements >= 3:
                    rich_slides += 1
                if xml.count("<a:solidFill>") + xml.count("<a:gradFill>") >= 2:
                    coloured_slides += 1
                if any("<a:solidFill>" in _shape_pr_block(block) or "<a:gradFill>" in _shape_pr_block(block) for block in sp_blocks):
                    designed_shape_slides += 1

            minimum_rich = max(2, (len(slide_names) + 1) // 2)
            minimum_coloured = max(2, (len(slide_names) + 2) // 3)
            minimum_designed = max(2, (len(slide_names) + 2) // 3)
            if rich_slides < minimum_rich or coloured_slides < minimum_coloured:
                raise OpenAICodeInterpreterError(
                    "Generated PowerPoint passed file validation but does not contain enough visual design "
                    f"(rich slides {rich_slides}/{len(slide_names)}, coloured slides {coloured_slides}/{len(slide_names)})"
                )
            if designed_shape_slides < minimum_designed:
                raise OpenAICodeInterpreterError(
                    "Generated PowerPoint relies on plain text and photos without enough designed shapes "
                    f"(cards/panels/icons) across the deck ({designed_shape_slides}/{len(slide_names)} slides "
                    "have at least one filled shape beyond a title and a paragraph)"
                )
    except OpenAICodeInterpreterError:
        raise
    except Exception as exc:
        raise OpenAICodeInterpreterError(f"Could not inspect PowerPoint visual design: {exc}") from exc


BUILD_FROM_OUTLINE_INSTRUCTIONS = """You are an expert presentation designer and Python PowerPoint developer.
You will be given an outline that the user has ALREADY REVIEWED AND APPROVED: a deck title, a
central message, and an ordered list of slides with each slide's title, purpose, and supporting
content. You must build the final, polished PowerPoint for exactly that outline.
Do not add, remove, merge, reorder, or rename slides. Preserve every slide's approved title and intent.
Use the Python code interpreter tool to write a complete, self-contained python-pptx script and
execute it inside the hosted sandbox. Create native, editable PowerPoint elements wherever possible.
If a slide has one or more uploaded image files assigned to it, you must use exactly those files for
that slide (they are already provided in the sandbox); never invent a URL, hotlink an image, or
substitute a different picture. If a slide has no assigned image, do not add one.
This is a visual presentation, not a text outline. Every slide must have deliberate visual design:
- Give the whole deck one consistent, coherent identity: the same title font/size/weight on every
  slide, a consistent accent palette drawn from the visual identity hints provided, and consistent
  margins, so the deck reads as one authored document rather than a stack of unrelated slides.
- Use at least 3-5 meaningful visual elements on most slides beyond the title: cards, labelled
  shapes, diagrams, connectors, timelines, tables, comparison panels, or icons made from shapes.
  At least one of those elements must be a filled/coloured shape (a card, panel, badge, or icon
  shape with its own fill colour), not only plain text boxes and photos.
- Never ship a slide with only a title, one paragraph of body text, and photo(s). That composition
  is explicitly not acceptable even if it looks clean; add real shape-based design around the content.
- Vary the layout across the deck (cover, cards, two-column comparison, process/timeline, table or
  matrix, conclusion/next-steps) while keeping the shared visual identity above.
- Start from python-pptx `Presentation()` and use only `presentation.slide_layouts[6]` (the blank
  layout) for every slide. Never use `slide.shapes.title`, `slide.placeholders`, or any other
  layout's built-in placeholders anywhere in the script, even by accident.
- Every single shape, text box, picture, table, and connector must be created explicitly (e.g.
  `slide.shapes.add_textbox(...)`, `add_shape(...)`, `add_picture(...)`, `add_table(...)`,
  `add_connector(...)`) with its own explicit `left`, `top`, `width`, and `height` passed in. Never
  leave a shape's position or size to be inherited from a layout or master; a shape with no explicit
  geometry is invalid for this deck.
- Set explicit fills, line colours, font sizes, and spacing rather than relying on PowerPoint's
  default theme.
- Do not fabricate facts, statistics, or citations beyond what is given in the outline below.
The script must save the final presentation to /mnt/data/generated_presentation.pptx.
Do not finish the response until you have executed the script, verified that the file exists with a
non-zero size, and saved that exact file. Do not return the Python source as the final deliverable.
If execution fails, fix the script and re-run it rather than returning an explanation instead of a file.
"""


def _outline_image_queries(slide: dict[str, Any], *, max_queries: int = 2) -> list[str]:
    """Best-effort extraction of the image intent a guided slide already declared."""
    queries: list[str] = []
    image = slide.get("image") if isinstance(slide.get("image"), dict) else {}
    for value in image.get("queries") or []:
        text = str(value).strip()
        if text and text not in queries:
            queries.append(text)
    design = slide.get("design") if isinstance(slide.get("design"), dict) else {}
    for element in design.get("elements") or []:
        if not isinstance(element, dict) or str(element.get("type") or "").lower() != "image":
            continue
        text = str(element.get("query") or "").strip()
        if text and not re.match(r"^https?://", text, flags=re.IGNORECASE) and text not in queries:
            queries.append(text)
    return queries[:max_queries]


def _outline_slide_bullets(slide: dict[str, Any], *, max_items: int = 4) -> list[str]:
    """Best-effort extraction of visible supporting content for the build prompt."""
    bullets: list[str] = []
    fields = slide.get("fields") if isinstance(slide.get("fields"), dict) else {}
    for key in ("items", "cards", "rows", "points", "steps", "actions", "spokes", "columns", "stats", "captions"):
        value = fields.get(key)
        if not isinstance(value, list):
            continue
        for item in value:
            if isinstance(item, dict):
                heading = str(item.get("heading") or item.get("label") or "").strip()
                body = str(item.get("body") or item.get("detail") or "").strip()
                text = f"{heading}: {body}" if heading and body else (body or heading)
            else:
                text = str(item or "").strip()
            if text:
                bullets.append(text)
        if len(bullets) >= max_items:
            break
    if not bullets:
        design = slide.get("design") if isinstance(slide.get("design"), dict) else {}
        for element in design.get("elements") or []:
            if isinstance(element, dict) and str(element.get("type") or "").lower() == "text":
                text = str(element.get("text") or "").strip()
                if text:
                    bullets.append(text)
            if len(bullets) >= max_items:
                break
    return bullets[:max_items]


def _resolve_and_upload_outline_images(
    slides: list[dict[str, Any]],
    *,
    token: str,
    timeout: int,
) -> tuple[list[str], dict[int, list[str]]]:
    """Resolve each slide's declared image intent through Pexels and upload the
    real photo bytes to OpenAI, so the sandboxed script embeds an actual,
    relevant image instead of inventing or hotlinking one. Any Pexels or
    upload failure for a single slide is skipped, never fatal to the build."""
    slide_filenames: dict[int, list[str]] = {}
    used_urls: set[str] = set()
    upload_paths: list[Path] = []
    tmp_dir = tempfile.mkdtemp(prefix="pptjet_guided_ci_")
    try:
        for slide_index, slide in enumerate(slides, 1):
            filenames: list[str] = []
            for photo_index, query in enumerate(_outline_image_queries(slide), 1):
                try:
                    photo = fetch_pexels_image(query, used_urls=used_urls)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("guided_ci_pexels_failed slide=%s query=%s error=%s", slide_index, query, exc)
                    photo = None
                if not photo:
                    continue
                image_url = str(photo.get("image_url") or "")
                used_urls.add(image_url)
                try:
                    data = _fetch_image_bytes(image_url)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("guided_ci_image_download_failed slide=%s query=%s error=%s", slide_index, query, exc)
                    data = None
                if not data:
                    continue
                filename = f"slide{slide_index:02d}_image{photo_index}.jpg"
                (Path(tmp_dir) / filename).write_bytes(data)
                upload_paths.append(Path(tmp_dir) / filename)
                filenames.append(filename)
            if filenames:
                slide_filenames[slide_index] = filenames
        uploaded_file_ids = _upload_source_files(token=token, timeout=timeout, paths=upload_paths) if upload_paths else []
    finally:
        for path in upload_paths:
            try:
                path.unlink(missing_ok=True)
            except Exception:  # noqa: BLE001
                pass
        try:
            os.rmdir(tmp_dir)
        except Exception:  # noqa: BLE001
            pass
    return uploaded_file_ids, slide_filenames


def _build_outline_prompt(
    *,
    deck_title: str,
    thesis: str,
    style_guide: dict[str, Any],
    slides: list[dict[str, Any]],
    slide_filenames: dict[int, list[str]],
) -> str:
    style_guide = style_guide if isinstance(style_guide, dict) else {}
    lines = [
        f"Presentation title: {deck_title or 'Untitled presentation'}",
    ]
    if thesis:
        lines.append(f"Central message: {thesis}")
    lines.extend(
        [
            "Visual identity hints (adapt as needed, but keep it consistent across every slide):",
            f"  background: {style_guide.get('background_color') or '#F8FAFC'}",
            f"  ink/text: {style_guide.get('ink_color') or '#162033'}",
            f"  primary accent: {style_guide.get('primary_color') or '#2457A6'}",
            f"  secondary accent: {style_guide.get('accent_color') or '#F26B38'}",
            f"  display font: {style_guide.get('display_font') or 'Aptos Display'}",
            f"  body font: {style_guide.get('body_font') or 'Aptos'}",
            "",
            f"This outline has EXACTLY {len(slides)} approved slides. Build exactly these slides, "
            "in this exact order, with these exact titles. Do not add, remove, merge, or reorder slides.",
            "",
        ]
    )
    for index, slide in enumerate(slides, 1):
        title = str(slide.get("action_title") or slide.get("title") or f"Slide {index}").strip()
        purpose = str(slide.get("purpose") or "").strip()
        lines.append(f"Slide {index}: {title}")
        if purpose:
            lines.append(f"  Purpose: {purpose}")
        for bullet in _outline_slide_bullets(slide):
            lines.append(f"  - {bullet}")
        filenames = slide_filenames.get(index)
        if filenames:
            lines.append(f"  Use these uploaded image file(s) on this slide: {', '.join(filenames)}")
        lines.append("")
    lines.append(
        "Requirements:\n"
        "- Use python-pptx, a blank 13.333x7.5in canvas, and save to /mnt/data/generated_presentation.pptx.\n"
        "- Use native editable PowerPoint elements wherever practical; no placeholder shapes.\n"
        "- Give the deck one consistent visual identity (colors, fonts, margins, title treatment) across every slide.\n"
        "- Use each slide's assigned uploaded image file(s) exactly as given; never invent or hotlink an image.\n"
        "- Every content slide needs at least 3 non-title visual elements (cards, shapes, diagrams, tables, "
        "or comparison panels); never ship a slide with only a title and one paragraph.\n"
        "- Do not fabricate facts, statistics, or citations beyond what is given above."
    )
    return "\n".join(lines)


def build_guided_pptx_via_code_interpreter(
    deck: dict[str, Any],
    *,
    theme_name: str | None = None,
) -> str:
    """Build the final PPTX for an ALREADY-APPROVED guided outline by handing it
    to OpenAI's hosted Code Interpreter, the same mechanism chatgpt.com uses:
    the model writes and executes its own python-pptx script in a sandbox,
    rather than our own declarative-JSON renderer executing a fixed schema."""
    guided = deck.get("guided") or {}
    slides = guided.get("slides") or []
    if not slides:
        raise OpenAICodeInterpreterError("Guided outline has no slides to build")

    plan = guided.get("plan") if isinstance(guided.get("plan"), dict) else {}
    style_guide = plan.get("style_guide") if isinstance(plan.get("style_guide"), dict) else {}
    deck_title = str(plan.get("title") or deck.get("deck_title") or "Presentation")
    thesis = str(plan.get("thesis") or "")

    token = _resolve_api_key()
    model = _resolve_model()
    timeout = _resolve_timeout()
    memory_limit = _resolve_memory_limit()
    max_output_tokens = _resolve_max_output_tokens()
    tool_cost = _resolve_tool_cost()

    uploaded_file_ids, slide_filenames = _resolve_and_upload_outline_images(slides, token=token, timeout=timeout)

    container_cfg: dict[str, Any] = {"type": "auto", "memory_limit": memory_limit}
    if uploaded_file_ids:
        container_cfg["file_ids"] = uploaded_file_ids

    user_prompt = _build_outline_prompt(
        deck_title=deck_title,
        thesis=thesis,
        style_guide=style_guide,
        slides=slides,
        slide_filenames=slide_filenames,
    )

    try:
        response = _http_json(
            "POST",
            "/responses",
            token=token,
            timeout=timeout,
            json_body={
                "model": model,
                "tools": [{"type": "code_interpreter", "container": container_cfg}],
                "tool_choice": {"type": "code_interpreter"},
                "instructions": BUILD_FROM_OUTLINE_INSTRUCTIONS,
                "input": user_prompt,
                "max_output_tokens": max_output_tokens,
            },
        )
        response_dict = response.json()
    except Exception as exc:  # noqa: BLE001
        raise OpenAICodeInterpreterError(f"OpenAI Responses API error: {exc}") from exc

    request_id = str(response_dict.get("id") or "")
    usage = response_dict.get("usage") or {}
    prompt_tokens = int((usage.get("input_tokens") if isinstance(usage, dict) else 0) or 0)
    completion_tokens = int((usage.get("output_tokens") if isinstance(usage, dict) else 0) or 0)
    total_tokens = int((usage.get("total_tokens") if isinstance(usage, dict) else 0) or (prompt_tokens + completion_tokens))

    container_id, file_id = _extract_container_artifacts(response_dict)
    if not container_id:
        raise OpenAICodeInterpreterError(
            _extract_text_output(response_dict) or "Code Interpreter did not return a container id or generated file reference"
        )
    if not file_id:
        files = _list_container_files(container_id, token=token, timeout=timeout)
        pptx_candidates = [
            f for f in files
            if _artifact_filename(f.get("filename") or f.get("name") or f.get("path")).endswith(".pptx")
        ]
        chosen = pptx_candidates[0] if pptx_candidates else None
        if not chosen:
            raise OpenAICodeInterpreterError("Code Interpreter completed but no generated presentation file was found")
        file_id = str(chosen.get("id") or chosen.get("file_id") or "")
    if not file_id:
        raise OpenAICodeInterpreterError("Generated presentation file id could not be determined")

    body = _download_container_file(container_id, file_id, token=token, timeout=timeout)
    body = normalize_generated_pptx(body)
    validate_pptx_bytes(body)
    validate_visual_design_bytes(body)

    token_cost = _compute_token_cost(model, prompt_tokens, completion_tokens)
    total_cost = token_cost + tool_cost
    deck_id = str(deck.get("deck_id") or "")
    _log_usage(
        model=model,
        route="guided_build_code_interpreter",
        deck_id=deck_id or None,
        user_id=None,
        request_id=request_id,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        total_cost_usd=total_cost,
    )

    theme = theme_name or "GPT_GUIDED"
    out_dir = os.path.join(os.getcwd(), "tmp_previews", deck_id or "guided", "exports", theme)
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, f"deck_{deck_id or 'guided'}.pptx")
    with open(out_path, "wb") as f:
        f.write(body)
    return out_path


def _compute_token_cost(model_id: str, prompt_tokens: int, completion_tokens: int) -> float:
    try:
        row = Pricing.query.filter(Pricing.model_id == model_id).order_by(Pricing.effective_from.desc()).first()
        if not row:
            return 0.0
        return (prompt_tokens / 1000.0) * float(row.input_per_1k) + (completion_tokens / 1000.0) * float(row.output_per_1k)
    except Exception:
        return 0.0


def _log_usage(*, model: str, route: str, deck_id: str | None, user_id: str | None, request_id: str, prompt_tokens: int, completion_tokens: int, total_tokens: int, total_cost_usd: float) -> None:
    try:
        rec = LLMCall(
            deck_id=deck_id,
            export_id=deck_id,
            user_id=user_id,
            route=route,
            model=model,
            request_id=request_id,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            cost_usd=total_cost_usd,
            created_at=datetime.utcnow(),
        )
        db.session.add(rec)
        db.session.commit()
    except Exception:
        try:
            db.session.rollback()
        except Exception:
            pass


def _build_user_prompt(*, title: str, subtitle: str | None, presenter: str | None, date: str | None, theme_name: str, input_text: str, num_slides: int, source_file_names: list[str]) -> str:
    requested_count = num_slides if num_slides and num_slides > 0 else 10
    bits = [
        f"Presentation title: {title or 'Generate an appropriate presentation title'}",
        f"Requested slide count: {requested_count}",
        f"Theme preference: {theme_name or 'Use a professional modern theme'}",
        f"Subtitle: {subtitle or 'None provided'}",
        f"Presenter: {presenter or 'None provided'}",
        f"Date: {date or 'None provided'}",
        "Primary user brief:",
        input_text.strip() or "Create a professional presentation based on the title.",
        "Requirements:",
        "- Use python-pptx and save the final file to /mnt/data/generated_presentation.pptx.",
        "- Respect the requested slide count as closely as possible.",
        "- Use native editable PowerPoint elements wherever practical.",
        "- Avoid slides with overflowing text or objects outside the slide bounds.",
        "- Use a 16:9 widescreen canvas and apply professional spacing, hierarchy, and visual polish.",
        "- Use charts, tables, timelines, process diagrams, comparisons, or infographic elements where they improve understanding.",
        "- Do not invent facts or citations.",
        "- Do not create a deck where most slides consist only of one title and one body textbox.",
        "- Do not use PowerPoint template placeholders or default layouts; create and position every visual element explicitly.",
        "- Start from a blank python-pptx Presentation, set slide_width to 13.333 inches and "
        "slide_height to 7.5 inches, and use only blank slide layouts. Never use a built-in "
        "title/content layout and never leave placeholder shapes in the saved file.",
        "- Do not finish the response until you have executed the script, verified that "
        "/mnt/data/generated_presentation.pptx exists and has a non-zero size, and saved that exact file.",
        "- For a 10-slide deck, include at minimum: one card/infographic slide, one process-flow slide, one hub-and-spoke or architecture slide, one timeline/roadmap slide, one comparison or matrix slide, and one visual conclusion slide.",
        "- For fewer slides, combine these compositions rather than omitting visual structure.",
        "- After building the deck, run a self-check in the script: each content slide must contain at least 3 non-title visual shapes and the deck must use explicit fills or accent colours on most slides. Add shapes before saving if the check fails.",
    ]
    if source_file_names:
        bits.extend(
            [
                "Source files have been provided in the sandbox. Read them and preserve their terminology and factual content.",
                f"Available source files: {', '.join(source_file_names)}",
            ]
        )
    return "\n".join(bits).strip()


def _normalize_source_paths(source_files: Any) -> list[Path]:
    out: list[Path] = []
    if not isinstance(source_files, list):
        return out
    max_files = _resolve_max_source_files()
    max_bytes = _resolve_max_source_file_bytes()
    for raw in source_files[:max_files]:
        value = raw.get("path") if isinstance(raw, dict) else raw
        path_str = str(value or "").strip()
        if not path_str:
            continue
        path = Path(path_str).expanduser()
        if not path.exists() or not path.is_file():
            raise OpenAICodeInterpreterError(f"Source file not found: {path}")
        if path.suffix.lower() not in ALLOWED_SOURCE_EXTENSIONS:
            raise OpenAICodeInterpreterError(f"Unsupported source file type: {path.name}")
        if path.stat().st_size > max_bytes:
            raise OpenAICodeInterpreterError(f"Source file exceeds size limit: {path.name}")
        out.append(path)
    return out


def _upload_source_files(*, token: str, timeout: int, paths: list[Path]) -> list[str]:
    uploaded: list[str] = []
    for path in paths:
        try:
            with path.open("rb") as f:
                resp = _http_json(
                    "POST",
                    "/files",
                    token=token,
                    timeout=timeout,
                    data={"purpose": "assistants"},
                    files={"file": (path.name, f)},
                )
                payload = resp.json()
        except Exception as exc:
            raise OpenAICodeInterpreterError(f"Failed to upload source file '{path.name}': {exc}") from exc
        file_id = payload.get("id") if isinstance(payload, dict) else None
        if not file_id:
            raise OpenAICodeInterpreterError(f"OpenAI did not return a file id for '{path.name}'")
        uploaded.append(str(file_id))
    return uploaded


def generate_presentation_with_code_interpreter(
    *,
    title: str,
    subtitle: str | None,
    presenter: str | None,
    date: str | None,
    theme_name: str,
    input_text: str,
    num_slides: int,
    deck_id: str | None = None,
    user_id: str | None = None,
    source_files: Any = None,
) -> GeneratedPresentationResult:
    token = _resolve_api_key()
    model = _resolve_model()
    timeout = _resolve_timeout()
    memory_limit = _resolve_memory_limit()
    max_output_tokens = _resolve_max_output_tokens()
    tool_cost = _resolve_tool_cost()

    source_paths = _normalize_source_paths(source_files)
    uploaded_file_ids = _upload_source_files(token=token, timeout=timeout, paths=source_paths) if source_paths else []

    container_cfg: dict[str, Any] = {"type": "auto", "memory_limit": memory_limit}
    if uploaded_file_ids:
        container_cfg["file_ids"] = uploaded_file_ids

    user_prompt = _build_user_prompt(
        title=title,
        subtitle=subtitle,
        presenter=presenter,
        date=date,
        theme_name=theme_name,
        input_text=input_text,
        num_slides=num_slides,
        source_file_names=[p.name for p in source_paths],
    )

    try:
        response = _http_json(
            "POST",
            "/responses",
            token=token,
            timeout=timeout,
            json_body={
                "model": model,
                "tools": [{"type": "code_interpreter", "container": container_cfg}],
                "tool_choice": {"type": "code_interpreter"},
                "instructions": GENERATION_INSTRUCTIONS,
                "input": user_prompt,
                "max_output_tokens": max_output_tokens,
            },
        )
        response_dict = response.json()
    except Exception as exc:
        raise OpenAICodeInterpreterError(f"OpenAI Responses API error: {exc}") from exc

    request_id = str(response_dict.get("id") or "")
    usage = response_dict.get("usage") or {}
    prompt_tokens = int((usage.get("input_tokens") if isinstance(usage, dict) else 0) or (usage.get("prompt_tokens") if isinstance(usage, dict) else 0) or 0)
    completion_tokens = int((usage.get("output_tokens") if isinstance(usage, dict) else 0) or (usage.get("completion_tokens") if isinstance(usage, dict) else 0) or 0)
    total_tokens = int((usage.get("total_tokens") if isinstance(usage, dict) else 0) or (prompt_tokens + completion_tokens))

    container_id, file_id = _extract_container_artifacts(response_dict)
    if not container_id:
        raise OpenAICodeInterpreterError(
            _extract_text_output(response_dict) or "Code Interpreter did not return a container id or generated file reference"
        )
    if not file_id:
        files = _list_container_files(container_id, token=token, timeout=timeout)
        pptx_candidates = [
            f for f in files
            if _artifact_filename(f.get("filename") or f.get("name") or f.get("path")).endswith(".pptx")
        ]
        chosen = pptx_candidates[0] if pptx_candidates else None
        if not chosen:
            raise OpenAICodeInterpreterError("Code Interpreter completed but no generated presentation file was found")
        file_id = str(chosen.get("id") or chosen.get("file_id") or "")
    if not file_id:
        raise OpenAICodeInterpreterError("Generated presentation file id could not be determined")

    body = _download_container_file(container_id, file_id, token=token, timeout=timeout)
    body = normalize_generated_pptx(body)
    validate_pptx_bytes(body)
    validate_visual_design_bytes(body)

    token_cost = _compute_token_cost(model, prompt_tokens, completion_tokens)
    total_cost = token_cost + tool_cost
    _log_usage(
        model=model,
        route="generate_code_interpreter",
        deck_id=deck_id,
        user_id=user_id,
        request_id=request_id,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        total_cost_usd=total_cost,
    )

    deck_title = (title or "Generated Presentation").strip() or "Generated Presentation"
    return GeneratedPresentationResult(
        deck_title=deck_title,
        pptx_bytes=body,
        model=model,
        request_id=request_id,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        token_cost_usd=token_cost,
        code_interpreter_cost_usd=tool_cost,
        total_cost_usd=total_cost,
        container_id=container_id,
        openai_file_id=file_id,
        uploaded_file_ids=uploaded_file_ids,
        raw_response=response_dict,
    )
