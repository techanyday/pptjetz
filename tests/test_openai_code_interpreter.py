import io
import zipfile
from unittest.mock import patch

import pytest

from app.services.openai_code_interpreter import (
    OpenAICodeInterpreterError,
    _build_outline_prompt,
    _extract_container_artifacts,
    _outline_image_queries,
    _outline_slide_bullets,
    _resolve_and_upload_outline_images,
    validate_pptx_bytes,
    validate_visual_design_bytes,
)


def _valid_pptx_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types></Types>")
        zf.writestr("ppt/presentation.xml", "<presentation></presentation>")
    return buf.getvalue()


def test_validate_pptx_bytes_accepts_minimal_valid_package() -> None:
    validate_pptx_bytes(_valid_pptx_bytes())


def test_validate_pptx_bytes_rejects_invalid_package() -> None:
    with pytest.raises(OpenAICodeInterpreterError):
        validate_pptx_bytes(b"not-a-pptx")


def test_extract_container_artifacts_finds_file_citation() -> None:
    response = {
        "output": [
            {
                "type": "message",
                "content": [
                    {
                        "type": "output_text",
                        "text": "Done",
                        "annotations": [
                            {
                                "type": "container_file_citation",
                                "container_id": "ctr_123",
                                "file_id": "file_456",
                            }
                        ],
                    }
                ],
            }
        ]
    }
    assert _extract_container_artifacts(response) == ("ctr_123", "file_456")


def test_extract_container_artifacts_finds_code_interpreter_output_file() -> None:
    response = {
        "output": [
            {
                "type": "code_interpreter_call",
                "container_id": "ctr_789",
                "outputs": [
                    {
                        "type": "files",
                        "files": [
                            {
                                "file_id": "file_pptx",
                                "filename": "generated_presentation.pptx",
                            }
                        ],
                    }
                ],
            }
        ]
    }
    assert _extract_container_artifacts(response) == ("ctr_789", "file_pptx")


def _base_pptx_bytes(num_slides: int = 3) -> bytes:
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank = prs.slide_layouts[6]
    for _ in range(num_slides):
        prs.slides.add_slide(blank)
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def _patch_slide_xml(pptx_bytes: bytes, slide_number: int, new_xml: str) -> bytes:
    src = zipfile.ZipFile(io.BytesIO(pptx_bytes))
    out_buf = io.BytesIO()
    target = f"ppt/slides/slide{slide_number}.xml"
    with zipfile.ZipFile(out_buf, "w") as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            if item.filename == target:
                data = new_xml.encode("utf-8")
            dst.writestr(item, data)
    return out_buf.getvalue()


_SLD_OPEN = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
)

_RICH_SLIDE_XML = (
    _SLD_OPEN
    + '<p:cSld><p:bg><p:bgPr><a:solidFill><a:srgbClr val="F5F7FA"/></a:solidFill></p:bgPr></p:bg>'
    + "<p:spTree><p:nvGrpSpPr><p:cNvPr id=\"1\" name=\"\"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>"
    + '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Title"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
    + '<p:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="100" cy="100"/></a:xfrm>'
    + '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/></p:spPr>'
    + "<p:txBody><a:bodyPr/><a:p><a:r><a:t>Title</a:t></a:r></a:p></p:txBody></p:sp>"
    + '<p:sp><p:nvSpPr><p:cNvPr id="3" name="Card"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
    + '<p:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="100" cy="100"/></a:xfrm>'
    + '<a:prstGeom prst="roundRect"><a:avLst/></a:prstGeom>'
    + '<a:solidFill><a:srgbClr val="2457A6"/></a:solidFill></p:spPr>'
    + "<p:txBody><a:bodyPr/><a:p><a:r><a:t>Card</a:t></a:r></a:p></p:txBody></p:sp>"
    + '<p:pic><p:nvPicPr><p:cNvPr id="4" name="Pic"/><p:cNvPicPr/><p:nvPr/></p:nvPicPr>'
    + '<p:blipFill><a:blip r:embed="rId1"/></p:blipFill>'
    + '<p:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="100" cy="100"/></a:xfrm>'
    + '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr></p:pic>'
    + "</p:spTree></p:cSld></p:sld>"
)

_THIN_SLIDE_XML = (
    _SLD_OPEN
    + '<p:cSld><p:bg><p:bgPr><a:solidFill><a:srgbClr val="F5F7FA"/></a:solidFill></p:bgPr></p:bg>'
    + "<p:spTree><p:nvGrpSpPr><p:cNvPr id=\"1\" name=\"\"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>"
    + '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Title"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
    + '<p:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="100" cy="100"/></a:xfrm>'
    + '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/></p:spPr>'
    + '<p:txBody><a:bodyPr/><a:p><a:r><a:rPr><a:solidFill><a:srgbClr val="2457A6"/></a:solidFill></a:rPr>'
    + "<a:t>Title</a:t></a:r></a:p></p:txBody></p:sp>"
    + '<p:sp><p:nvSpPr><p:cNvPr id="3" name="Body"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
    + '<p:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="100" cy="100"/></a:xfrm>'
    + '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/></p:spPr>'
    + "<p:txBody><a:bodyPr/><a:p><a:r><a:t>Body paragraph</a:t></a:r></a:p></p:txBody></p:sp>"
    + '<p:pic><p:nvPicPr><p:cNvPr id="4" name="Pic"/><p:cNvPicPr/><p:nvPr/></p:nvPicPr>'
    + '<p:blipFill><a:blip r:embed="rId1"/></p:blipFill>'
    + '<p:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="100" cy="100"/></a:xfrm>'
    + '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr></p:pic>'
    + "</p:spTree></p:cSld></p:sld>"
)

_PLACEHOLDER_SLIDE_XML = _RICH_SLIDE_XML.replace(
    '<p:cNvSpPr txBox="1"/><p:nvPr/>',
    '<p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr><p:nvPr><p:ph type="title"/></p:nvPr>',
    1,
)

_MISSING_GEOMETRY_SLIDE_XML = _RICH_SLIDE_XML.replace(
    '<p:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="100" cy="100"/></a:xfrm>'
    '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/></p:spPr>',
    "<p:spPr/>",
    1,
)


def test_validate_visual_design_accepts_rich_designed_deck() -> None:
    data = _base_pptx_bytes(3)
    for i in (1, 2, 3):
        data = _patch_slide_xml(data, i, _RICH_SLIDE_XML)
    validate_visual_design_bytes(data)


def test_validate_visual_design_rejects_layout_placeholder_shape() -> None:
    data = _base_pptx_bytes(3)
    data = _patch_slide_xml(data, 1, _PLACEHOLDER_SLIDE_XML)
    for i in (2, 3):
        data = _patch_slide_xml(data, i, _RICH_SLIDE_XML)
    with pytest.raises(OpenAICodeInterpreterError, match="layout placeholder"):
        validate_visual_design_bytes(data)


def test_validate_visual_design_rejects_shape_with_no_explicit_geometry() -> None:
    data = _base_pptx_bytes(3)
    data = _patch_slide_xml(data, 1, _MISSING_GEOMETRY_SLIDE_XML)
    for i in (2, 3):
        data = _patch_slide_xml(data, i, _RICH_SLIDE_XML)
    with pytest.raises(OpenAICodeInterpreterError, match="no explicit position/size"):
        validate_visual_design_bytes(data)


def test_validate_visual_design_rejects_deck_without_designed_shapes() -> None:
    data = _base_pptx_bytes(3)
    for i in (1, 2, 3):
        data = _patch_slide_xml(data, i, _THIN_SLIDE_XML)
    with pytest.raises(OpenAICodeInterpreterError, match="designed shapes"):
        validate_visual_design_bytes(data)


def test_validate_visual_design_rejects_text_only_deck() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "ppt/slides/slide1.xml",
            '<p:sp><a:t>Title</a:t></p:sp><p:sp><a:t>Body</a:t></p:sp>',
        )
        zf.writestr(
            "ppt/slides/slide2.xml",
            '<p:sp><a:t>Title</a:t></p:sp><p:sp><a:t>Body</a:t></p:sp>',
        )
    with pytest.raises(OpenAICodeInterpreterError, match="visual design"):
        validate_visual_design_bytes(buf.getvalue())


def test_http_json_retries_transient_connection_failures() -> None:
    from app.services import openai_code_interpreter as provider

    class Response:
        def raise_for_status(self):
            return None

    calls = {"count": 0}

    def request(*args, **kwargs):
        calls["count"] += 1
        if calls["count"] < 3:
            raise provider.requests.exceptions.ConnectionError("reset")
        return Response()

    with patch.object(provider.requests, "request", side_effect=request), patch.object(provider.time, "sleep"):
        result = provider._http_json("POST", "/responses", token="test", timeout=30)

    assert isinstance(result, Response)
    assert calls["count"] == 3


def test_outline_image_queries_prefers_structured_field_and_skips_urls() -> None:
    slide = {
        "image": {"queries": ["5g network towers"]},
        "design": {
            "elements": [
                {"type": "image", "query": "https://images.pexels.com/photos/1/pexels photo 1"},
                {"type": "image", "query": "factory floor automation"},
            ]
        },
    }
    assert _outline_image_queries(slide) == ["5g network towers", "factory floor automation"]


def test_outline_slide_bullets_extracts_from_fields_items() -> None:
    slide = {"fields": {"items": [{"heading": "Faster", "body": "Lower latency"}, "Plain bullet"]}}
    bullets = _outline_slide_bullets(slide)
    assert bullets[0] == "Faster: Lower latency"
    assert bullets[1] == "Plain bullet"


def test_build_outline_prompt_preserves_exact_slide_count_and_order() -> None:
    slides = [
        {"action_title": "Intro", "purpose": "set the stage"},
        {"action_title": "Business impact", "purpose": "show value"},
    ]
    prompt = _build_outline_prompt(
        deck_title="Impact of 5G on business",
        thesis="5G changes operating models",
        style_guide={"primary_color": "#2457A6"},
        slides=slides,
        slide_filenames={2: ["slide02_image1.jpg"]},
    )
    assert "EXACTLY 2 approved slides" in prompt
    assert "Slide 1: Intro" in prompt
    assert "Slide 2: Business impact" in prompt
    assert "slide02_image1.jpg" in prompt
    assert prompt.index("Slide 1:") < prompt.index("Slide 2:")


def test_resolve_and_upload_outline_images_skips_failed_lookups(monkeypatch) -> None:
    import app.services.openai_code_interpreter as ci_mod

    monkeypatch.setattr(ci_mod, "fetch_pexels_image", lambda query, used_urls=None: None)
    uploaded, filenames = _resolve_and_upload_outline_images(
        [{"image": {"queries": ["anything"]}}], token="tok", timeout=10
    )
    assert uploaded == []
    assert filenames == {}


def test_resolve_and_upload_outline_images_uploads_resolved_photos(monkeypatch) -> None:
    import app.services.openai_code_interpreter as ci_mod

    monkeypatch.setattr(
        ci_mod,
        "fetch_pexels_image",
        lambda query, used_urls=None: {"image_url": "https://images.pexels.com/photos/1/x.jpg"},
    )
    monkeypatch.setattr(ci_mod, "_fetch_image_bytes", lambda url: b"fake-image-bytes")
    monkeypatch.setattr(ci_mod, "_upload_source_files", lambda *, token, timeout, paths: [f"file_{i}" for i in range(len(paths))])

    uploaded, filenames = _resolve_and_upload_outline_images(
        [{"image": {"queries": ["5g towers"]}}], token="tok", timeout=10
    )
    assert uploaded == ["file_0"]
    assert filenames == {1: ["slide01_image1.jpg"]}


def test_hybrid_visual_spec_parses_responses_output() -> None:
    from app.services.hybrid_visual_spec import _parse_json, _output_text

    payload = {
        "output": [
            {
                "type": "message",
                "content": [
                    {
                        "type": "output_text",
                        "text": '[{"type":"title","title":"Topic","content":{"subtitle":"Brief"}},{"type":"cards","title":"Pillars","content":{"cards":[]}},{"type":"thank_you","title":"Next steps","content":{"bullets":["Act"]}}]',
                    }
                ],
            }
        ]
    }
    assert len(_parse_json(_output_text(payload))) == 3
