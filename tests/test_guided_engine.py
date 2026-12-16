"""Tests for the guided generation engine (no OpenAI calls)."""

from __future__ import annotations

import json

import pytest

from app import create_app, db
from app.services.guided import guided_engine_enabled
from app.services.guided.design import _add_image, render_design_deck, validate_design
from app.services.guided.planner import (
    _coerce_plan_slides,
    _deck_quality_issues,
    _fallback_slide,
    _parse_object,
    _quality_repair_targets,
    _refine_slide_notes,
    _slide_signature,
    _stabilize_invalid_designs,
    _stabilize_quality_issues,
)
from app.services.guided.schema import blank_slide, sanitize_slide, slide_to_editorial, validate_slide
from app.services.guided.state import new_guided_state, save_deck, load_deck, deck_json_path


NOTES_45 = (
    "This slide gives the audience a clear next step they can act on immediately after the meeting. "
    "Explain the reasoning behind the recommendation, connect it to the evidence reviewed earlier, "
    "and invite questions before moving into the final recap so everyone leaves aligned."
)
LONG_NOTES = " ".join(["detail"] * 80)


def _valid_slide(**overrides):
    slide = {
        "layout": "section_break",
        "action_title": "What happens next",
        "purpose": "transition to closing",
        "notes": NOTES_45,
        "fields": {"phrase": "The next step"},
        "so_what": "",
        "design": {
            "background": "#F8FAFC",
            "elements": [
                {"type": "text", "x": 60, "y": 40, "w": 880, "h": 50, "text": "What happens next"},
                {"type": "shape", "x": 60, "y": 120, "w": 300, "h": 140, "style": {"fill": "#2457A6"}},
                {"type": "text", "x": 90, "y": 155, "w": 240, "h": 70, "text": "The next step"},
            ],
        },
    }
    slide.update(overrides)
    return slide


@pytest.fixture(scope="module")
def client():
    app = create_app()
    with app.app_context():
        db.create_all()
    with app.test_client() as c:
        yield c


def test_engine_can_be_disabled(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "GUIDED_ENGINE_ENABLED", False)
    assert guided_engine_enabled() is False


def test_responses_api_list_output_is_parsed():
    response = {
        "output": [
            {
                "type": "message",
                "content": [
                    {
                        "type": "output_text",
                        "text": '{"title": "Parsed deck", "slides": []}',
                    }
                ],
            }
        ]
    }
    assert _parse_object(response)["title"] == "Parsed deck"


def test_openai_compatible_choices_output_is_parsed():
    response = {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": '{"title": "Compatible deck", "slides": []}',
                }
            }
        ]
    }
    assert _parse_object(response)["title"] == "Compatible deck"


def test_request_json_respects_configured_timeout_beyond_old_120s_clamp(monkeypatch):
    """GUIDED_TIMEOUT_SECONDS must actually extend the per-request read
    timeout for large calls (e.g. a full-design-pass repair asking for up to
    24000 output tokens); it must not be silently clamped back to 120s."""
    import app.services.guided.planner as planner_mod

    captured_timeouts = []

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"output_text": '{"ok": true}'}

    def fake_post(url, headers=None, json=None, timeout=None):
        captured_timeouts.append(timeout)
        return FakeResponse()

    monkeypatch.setattr(planner_mod.requests, "post", fake_post)
    planner_mod.request_json(
        instructions="x", input_text="y", max_output_tokens=100, timeout_seconds=180
    )
    assert captured_timeouts == [(20, 180)]


def test_request_json_retries_three_times_before_raising(monkeypatch):
    import app.services.guided.planner as planner_mod

    attempts = {"count": 0}

    def fake_post(*args, **kwargs):
        attempts["count"] += 1
        raise planner_mod.requests.exceptions.Timeout("read timed out")

    monkeypatch.setattr(planner_mod.requests, "post", fake_post)
    monkeypatch.setattr(planner_mod.time, "sleep", lambda *_: None)

    with pytest.raises(planner_mod.GuidedPlanError, match="Guided JSON request failed"):
        planner_mod.request_json(instructions="x", input_text="y", max_output_tokens=100, timeout_seconds=180)

    assert attempts["count"] == 3


def test_planner_instructions_use_editorial_layout_catalog_not_pixel_design():
    import app.services.guided.planner as planner_mod

    instructions = planner_mod._planner_instructions()
    assert "declarative design" not in instructions.lower()
    assert "layout" in instructions.lower()
    assert "cover_photo_block" in instructions  # from LAYOUT_GUIDE


def test_planner_input_contract_requests_layout_not_pixel_design():
    import app.services.guided.planner as planner_mod

    payload = planner_mod._planner_input({"topic": "x"})
    assert '"design"' not in payload
    assert "layout_catalog" in payload


def test_coerce_plan_slides_ignores_stray_design_field_in_non_strict_mode():
    slides = _coerce_plan_slides(
        [
            {
                "layout": "section_break",
                "action_title": "What happens next",
                "notes": NOTES_45,
                "fields": {"phrase": "The next step"},
                "design": {"background": "#fff", "elements": [{"type": "text", "text": "stray"}]},
            }
        ],
        1,
        minimum=1,
        strict_design=False,
    )
    assert len(slides) == 1
    assert slides[0]["action_title"] in {"What happens next", "Supporting idea 1"}


def test_planner_pads_or_repairs_to_product_slide_range():
    slides = _coerce_plan_slides(
        [
            {
                "layout": "not-a-real-layout",
                "action_title": "Malformed slide",
                "notes": "short",
                "fields": {},
            }
        ],
        15,
    )
    assert 10 <= len(slides) <= 15
    assert all(validate_slide(slide)[1] is None for slide in slides)


def test_invalid_layout_fallback_preserves_model_content_and_notes():
    slide = _fallback_slide(
        {
            "layout": "process_chevrons",
            "action_title": "Business impact",
            "notes": " ".join(["Useful presenter guidance"] * 20),
            "fields": {
                "steps": [
                    {"label": "Faster", "body": "Reduce response time for connected operations."},
                    {"label": "Smarter", "body": "Use real-time signals to improve decisions."},
                ]
            },
        },
        0,
    )
    assert slide["fields"]["items"][0]["body"].startswith("Reduce response time")
    assert slide["notes"].startswith("Useful presenter guidance")


def test_deck_quality_issues_flags_repetition_images_and_short_notes():
    slides = [
        _valid_slide(notes=LONG_NOTES, design={"background": "#fff", "elements": [{"type": "text", "text": "A"}, {"type": "shape"}]})
        for _ in range(6)
    ]
    issues = _deck_quality_issues(slides)
    assert len(issues) == 6
    assert "deck needs at least four distinct visual structures" in issues[1]
    assert "deck needs at least two relevant image-led moments" in issues[1]
    assert "adjacent slides use the same visual structure" in issues[2]


def test_deck_quality_issues_accepts_varied_visual_structures():
    designs = [
        [{"type": "text", "text": "A"}, {"type": "image", "query": "5g towers"}, {"type": "shape"}],
        [{"type": "text", "text": "B"}, {"type": "shape"}, {"type": "text", "text": "C"}, {"type": "table", "columns": ["x"], "rows": [["y"]]}],
        [{"type": "text", "text": "D"}, {"type": "shape"}, {"type": "text", "text": "E"}, {"type": "image", "query": "smart factory"}, {"type": "image", "query": "logistics hub"}],
        [{"type": "shape"}, {"type": "text", "text": "F"}, {"type": "text", "text": "G"}, {"type": "shape"}],
        [{"type": "text", "text": "H"}, {"type": "text", "text": "I"}, {"type": "shape"}, {"type": "text", "text": "J"}, {"type": "text", "text": "K"}],
        [{"type": "text", "text": "L"}, {"type": "shape"}, {"type": "image", "query": "5g roadmap"}, {"type": "text", "text": "M"}],
    ]
    slides = [_valid_slide(notes=LONG_NOTES, design={"background": "#fff", "elements": design}) for design in designs]
    assert _deck_quality_issues(slides) == {}


def test_repair_missing_slides_fills_truncated_tail_with_real_content(monkeypatch):
    import app.services.guided.planner as planner_mod

    calls = []
    existing = [
        {
            "layout": "section_break",
            "action_title": "Intro",
            "notes": NOTES_45,
            "fields": {"phrase": "Let's begin"},
        }
    ]

    def fake_request_json(**kwargs):
        calls.append(kwargs)
        return {
            "slides": [
                {
                    "slide_index": 2,
                    "layout": "section_break",
                    "action_title": "Next chapter",
                    "notes": NOTES_45,
                    "fields": {"phrase": "Moving forward"},
                },
                {
                    "slide_index": 3,
                    "layout": "section_break",
                    "action_title": "Closing thoughts",
                    "notes": NOTES_45,
                    "fields": {"phrase": "Wrapping up"},
                },
            ]
        }

    monkeypatch.setattr(planner_mod, "request_json", fake_request_json)
    result = planner_mod._repair_missing_slides(
        existing, {"topic": "5G"}, {"title": "Deck", "thesis": "t"}, slide_count=3
    )
    assert len(calls) == 1
    assert len(result) == 3
    assert result[1]["action_title"] == "Next chapter"
    assert result[2]["action_title"] == "Closing thoughts"


def test_repair_missing_slides_noop_when_complete(monkeypatch):
    import app.services.guided.planner as planner_mod

    calls = []
    monkeypatch.setattr(planner_mod, "request_json", lambda **kwargs: calls.append(kwargs) or {})
    existing = [_valid_slide(notes=LONG_NOTES)]
    result = planner_mod._repair_missing_slides(existing, {"topic": "x"}, {}, slide_count=1)
    assert calls == []
    assert result == existing


def test_repair_invalid_content_slides_fixes_malformed_layout_fields(monkeypatch):
    import app.services.guided.planner as planner_mod

    calls = []
    raw_slides = [
        {
            "layout": "split_photo_cards",
            "action_title": "Why this matters",
            "purpose": "explain value",
            "notes": NOTES_45,
            # Malformed: split_photo_cards needs fields.cards (2 items) + takeaway.
            "fields": {"bullets": ["one", "two"]},
        }
    ]

    def fake_request_json(**kwargs):
        calls.append(kwargs)
        return {
            "slides": [
                {
                    "slide_index": 1,
                    "layout": "split_photo_cards",
                    "action_title": "Why this matters",
                    "notes": NOTES_45,
                    "fields": {
                        "cards": [
                            {"eyebrow": "Speed", "heading": "Faster", "body": "Reduces manual steps across the team."},
                            {"eyebrow": "Scale", "heading": "Broader", "body": "Applies across more workflows at once."},
                        ],
                        "takeaway": "Both speed and scale compound over time.",
                    },
                }
            ]
        }

    monkeypatch.setattr(planner_mod, "request_json", fake_request_json)
    repaired = planner_mod._repair_invalid_content_slides(raw_slides, {"topic": "5G"})
    assert len(calls) == 1
    assert repaired[0]["fields"]["cards"][0]["heading"] == "Faster"
    sanitized = sanitize_slide(repaired[0])
    _, error = validate_slide(sanitized)
    assert error is None


def test_repair_invalid_content_slides_skips_already_valid_slides(monkeypatch):
    import app.services.guided.planner as planner_mod

    calls = []
    monkeypatch.setattr(planner_mod, "request_json", lambda **kwargs: calls.append(kwargs) or {})
    valid = [_valid_slide(notes=LONG_NOTES)]
    result = planner_mod._repair_invalid_content_slides(valid, {"topic": "5G"})
    assert calls == []
    assert result == valid


def test_refine_slide_notes_batches_short_notes(monkeypatch):
    import app.services.guided.planner as planner_mod

    calls = []

    def fake_request_json(**kwargs):
        calls.append(kwargs)
        return {
            "slides": [
                {"slide_index": 1, "notes": LONG_NOTES},
                {"slide_index": 2, "notes": LONG_NOTES},
            ]
        }

    monkeypatch.setattr(planner_mod, "request_json", fake_request_json)
    slides = [_valid_slide(notes="too short"), _valid_slide(notes="also short")]
    refined = _refine_slide_notes(slides, {"topic": "5G"}, {"title": "5G deck", "thesis": "thesis"})
    assert len(calls) == 1
    assert all(slide["notes"] == LONG_NOTES for slide in refined)


def test_validate_design_accepts_matrix_alias_with_tabular_data():
    design = {
        "background": "#F8FAFC",
        "elements": [
            {"type": "text", "x": 60, "y": 40, "w": 400, "h": 50, "text": "Risk matrix"},
            {
                "type": "matrix",
                "x": 100,
                "y": 120,
                "w": 500,
                "h": 180,
                "data": {
                    "headers": ["Initiative", "Impact"],
                    "rows": [["Training", "Higher awareness"], ["Campaigns", "Better engagement"]],
                },
            },
        ],
    }
    normalized = validate_design(design, require_composition=True)
    table = normalized["elements"][1]
    assert table["type"] == "table"
    assert table["columns"] == ["Initiative", "Impact"]
    assert table["rows"][0] == ["Training", "Higher awareness"]


def test_validate_design_rejects_unsupported_nested_group_child():
    design = {
        "background": "#FFFFFF",
        "elements": [
            {"type": "text", "x": 20, "y": 20, "w": 300, "h": 40, "text": "Group"},
            {"type": "group", "x": 20, "y": 100, "w": 400, "h": 200, "elements": [
                {"type": "unknown_widget", "x": 0, "y": 0, "w": 100, "h": 50}
            ]},
        ],
    }
    with pytest.raises(ValueError, match="invalid group child"):
        validate_design(design, require_composition=True)


def test_validate_design_treats_url_in_query_field_as_image_url_not_mangled_text():
    design = {
        "background": "#FFFFFF",
        "elements": [
            {"type": "text", "x": 20, "y": 20, "w": 300, "h": 40, "text": "Secure environment"},
            {
                "type": "image",
                "x": 20,
                "y": 100,
                "w": 300,
                "h": 200,
                "image_query": "https://images.pexels.com/photos/3730766/pexels-photo-3730766.jpeg",
            },
        ],
    }
    normalized = validate_design(design, require_composition=True)
    image = normalized["elements"][1]
    assert image["image_url"] == "https://images.pexels.com/photos/3730766/pexels-photo-3730766.jpeg"
    assert "https://" not in image["query"]
    assert "pexels photo 3730766" in image["query"]


def test_validate_design_self_heals_already_corrupted_query_url():
    """A URL that was already mangled into "query" by the old bug (e.g. from
    a previously saved deck) must be repaired every time the design is
    re-validated, not only on first normalization."""
    design = {
        "background": "#FFFFFF",
        "elements": [
            {"type": "text", "x": 20, "y": 20, "w": 300, "h": 40, "text": "Creating a secure environment"},
            {
                "type": "image",
                "x": 20,
                "y": 100,
                "w": 300,
                "h": 200,
                "query": "https://images.pexels.com/photos/3730766/pexels photo 3730766",
            },
        ],
    }
    normalized = validate_design(design, require_composition=True)
    image = normalized["elements"][1]
    assert "http" not in image["query"]
    assert image["image_url"].startswith("https://")


def test_render_design_deck_adds_consistent_chrome_and_survives_missing_images(tmp_path, monkeypatch):
    import app.services.guided.design as design_mod

    monkeypatch.setattr(design_mod, "fetch_pexels_image", lambda query, used_urls=None: None)
    monkeypatch.setattr(design_mod, "download_image_bytes", lambda url: None)

    deck = {
        "plan": {
            "title": "Impact of 5G on Business",
            "style_guide": {"primary_color": "#2457A6", "muted_color": "#667085", "body_font": "Aptos"},
        },
        "slides": [
            {
                "notes": "x",
                "design": {
                    "background": "#FFFFFF",
                    "elements": [
                        {"type": "text", "x": 20, "y": 20, "w": 400, "h": 50, "text": "Slide one"},
                        {
                            "type": "image",
                            "x": 20,
                            "y": 100,
                            "w": 300,
                            "h": 200,
                            "query": "https://images.pexels.com/photos/1/pexels photo 1",
                        },
                    ],
                },
            }
        ],
    }
    out_path = str(tmp_path / "deck.pptx")
    render_design_deck(deck, out_path)

    from pptx import Presentation

    prs = Presentation(out_path)
    slide = list(prs.slides)[0]
    names = {shape.name for shape in slide.shapes}
    assert "guided_chrome_top_bar" in names
    assert "guided_chrome_footer_title" in names
    assert "guided_chrome_footer_page" in names
    all_text = " ".join(
        shape.text_frame.text for shape in slide.shapes if shape.has_text_frame
    )
    assert "http" not in all_text


def test_add_image_falls_back_to_placeholder_when_pexels_has_no_results(monkeypatch):
    import app.services.guided.design as design_mod
    from pptx import Presentation

    monkeypatch.setattr(design_mod, "fetch_pexels_image", lambda query, used_urls=None: None)
    monkeypatch.setattr(design_mod, "download_image_bytes", lambda url: None)

    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    element = {"type": "image", "x": 60, "y": 60, "w": 300, "h": 200, "query": "an impossible query"}

    shape = _add_image(slide, element, set())
    assert shape.name == "guided_image_placeholder"


def test_validate_design_tolerates_non_dict_nested_text_position():
    """OpenAI sometimes returns a rectangle's nested text "position" as a
    list (e.g. [x, y]) instead of an {"x":..,"y":..} object. That must not
    crash normalization; it should fall back to the parent shape's geometry."""
    design = {
        "background": "#FFFFFF",
        "elements": [
            {"type": "text", "x": 20, "y": 20, "w": 300, "h": 40, "text": "Heading"},
            {
                "type": "rectangle",
                "x": 60,
                "y": 120,
                "w": 300,
                "h": 150,
                "text": {
                    "content": "Card label",
                    "position": [60, 120],
                    "font_size": 16,
                },
            },
        ],
    }
    normalized = validate_design(design, require_composition=True)
    kinds = [str(element.get("type")) for element in normalized["elements"]]
    assert "text" in kinds and "shape" in kinds
    extracted_text = next(e for e in normalized["elements"] if e.get("text") == "Card label")
    assert extracted_text["x"] == 60
    assert extracted_text["y"] == 120


def test_validate_design_rejects_incomplete_table_before_rendering():
    design = {
        "background": "#FFFFFF",
        "elements": [
            {"type": "text", "x": 20, "y": 20, "w": 300, "h": 40, "text": "Comparison"},
            {"type": "table", "x": 20, "y": 100, "w": 500, "h": 200},
        ],
    }
    with pytest.raises(ValueError, match="table element must contain rows"):
        validate_design(design, require_composition=True)


def test_validate_design_accepts_diagram_alias_with_grid_data():
    design = {
        "background": "#FFFFFF",
        "elements": [
            {"type": "text", "x": 60, "y": 20, "w": 400, "h": 50, "text": "Before and after"},
            {
                "type": "diagram",
                "data": [
                    ["Aspect", "Before", "After"],
                    ["Breaches", "High", "Low"],
                    ["Awareness", "Low", "High"],
                ],
                "coordinates": {"x": 50, "y": 100, "row_height": 50},
            },
        ],
    }
    normalized = validate_design(design, require_composition=True)
    table = normalized["elements"][1]
    assert table["type"] == "table"
    assert table["columns"] == ["Aspect", "Before", "After"]
    assert table["rows"][0] == ["Breaches", "High", "Low"]


def test_quality_repair_targets_focus_on_later_repeated_slides():
    slides = [
        _valid_slide(notes=LONG_NOTES, design={"background": "#fff", "elements": [{"type": "text", "text": "A"}, {"type": "shape"}]})
        for _ in range(6)
    ]
    issues = _deck_quality_issues(slides)
    assert _quality_repair_targets(slides, issues) == [1, 2, 3, 4, 5, 6]


def test_slide_signature_canonicalizes_common_alias_types():
    slide = _valid_slide(
        design={
            "background": "#fff",
            "elements": [
                {"type": "photo"},
                {"type": "matrix"},
                {"type": "card"},
                {"type": "bullet_list"},
            ],
        }
    )
    assert _slide_signature(slide) == ("image", "table", "shape", "text")


def test_stabilize_quality_issues_creates_varied_valid_deck():
    slides = [
        _valid_slide(notes="short", design={"background": "#fff", "elements": [{"type": "text", "text": f"Slide {i}"}]})
        for i in range(1, 11)
    ]
    issues = _deck_quality_issues(slides)
    stabilized = _stabilize_quality_issues(slides, {"topic": "Impact of 5G technology on business"}, issues)
    for slide in stabilized:
        validate_design(slide["design"], require_composition=True)
        assert len(str(slide["notes"]).split()) >= 70
    assert _deck_quality_issues(stabilized) == {}


def test_stabilize_invalid_designs_replaces_heading_only_or_alias_designs():
    slides = [
        _valid_slide(
            notes="short",
            design={
                "background": "#fff",
                "elements": [
                    {"type": "diagram", "data": [["A", "B"], ["C", "D"]]},
                    {"type": "text", "text": "Only heading"},
                ],
            },
        )
    ]
    stabilized = _stabilize_invalid_designs(slides, {"topic": "Impact of 5G technology on business"}, [1])
    validate_design(stabilized[0]["design"], require_composition=True)
    assert len(str(stabilized[0]["notes"]).split()) >= 70


def test_engine_flag_reads_settings(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "GUIDED_ENGINE_ENABLED", True)
    assert guided_engine_enabled() is True


def test_sanitize_slide_preserves_guided_keys():
    raw = _valid_slide(slide_id="abc123", instructions="be formal", image_locked=True)
    slide = sanitize_slide(raw)
    assert slide["slide_id"] == "abc123"
    assert slide["instructions"] == "be formal"
    assert slide["image_locked"] is True
    editorial = slide_to_editorial(slide)
    assert "slide_id" not in editorial
    assert "instructions" not in editorial
    assert editorial["layout"] == "section_break"


def test_sanitize_slide_rejects_unknown_layout():
    slide = sanitize_slide(_valid_slide(layout="not_a_layout"))
    assert slide["layout"] in {"numbered_columns", "cover_photo_block"}


def test_validate_slide_accepts_valid_and_rejects_bad_notes():
    good = sanitize_slide(_valid_slide())
    obj, err = validate_slide(good)
    assert err is None and obj is not None
    bad = sanitize_slide(_valid_slide(notes="too short"))
    _, err = validate_slide(bad)
    assert err is not None


def test_state_roundtrip(tmp_path, monkeypatch):
    import app.services.guided.state as state_mod

    monkeypatch.setattr(state_mod, "PREVIEW_ROOT", str(tmp_path))
    deck = {
        "deck_id": "t123",
        "guided": new_guided_state(
            {"topic": "Test", "num_slides": 4},
            {"plan": {"title": "T"}, "slides": [sanitize_slide(_valid_slide())]},
        ),
    }
    save_deck("t123", deck)
    loaded = load_deck("t123")
    assert loaded is not None
    assert loaded["guided"]["plan"]["title"] == "T"
    assert deck_json_path("t123").endswith("deck.json")


def test_guided_routes_404_for_missing(client):
    assert client.get("/api/guided/nonexistent").status_code == 404
    assert client.get("/guided/nonexistent").status_code == 404


def test_generate_status_times_out_stale_running_jobs(client, monkeypatch):
    import app.routes as routes_mod

    monkeypatch.setattr(routes_mod, "GENERATE_JOB_TIMEOUT_SECONDS", 60)
    monkeypatch.setattr(
        routes_mod,
        "GENERATE_JOBS",
        {
            "job123": {
                "status": "running",
                "deck_id": "job123",
                "trace_id": "trace-1",
                "started_at": 0,
                "stage": "planning",
                "stage_label": "Planning deck narrative…",
            }
        },
    )
    monkeypatch.setattr(routes_mod.time, "time", lambda: 120.0)

    resp = client.get("/api/generate/job123")
    data = resp.get_json()
    assert resp.status_code == 200
    assert data["status"] == "error"
    assert "timed out" in data["error"].lower()
    assert data["stage"] == "timeout"


def test_generate_status_keeps_recently_updated_job_running(client, monkeypatch):
    import app.routes as routes_mod

    monkeypatch.setattr(routes_mod, "GENERATE_JOB_TIMEOUT_SECONDS", 60)
    monkeypatch.setattr(
        routes_mod,
        "GENERATE_JOBS",
        {
            "job123": {
                "status": "running",
                "deck_id": "job123",
                "trace_id": "trace-1",
                "started_at": 0,
                "updated_at": 110,
                "stage": "quality",
                "stage_label": "Reviewing deck quality…",
            }
        },
    )
    monkeypatch.setattr(routes_mod.time, "time", lambda: 120.0)

    resp = client.get("/api/generate/job123")
    data = resp.get_json()
    assert resp.status_code == 200
    assert data["status"] == "running"
    assert data["stage"] == "quality"
    assert data["idle_seconds"] == 10


def test_generate_status_returns_error_stage_label(client, monkeypatch):
    import app.routes as routes_mod

    monkeypatch.setattr(
        routes_mod,
        "GENERATE_JOBS",
        {
            "job123": {
                "status": "error",
                "deck_id": "job123",
                "trace_id": "trace-1",
                "error": "Guided planning failed",
                "stage": "error",
                "stage_label": "Guided planning failed",
            }
        },
    )

    resp = client.get("/api/generate/job123")
    data = resp.get_json()
    assert resp.status_code == 200
    assert data["status"] == "error"
    assert data["stage_label"] == "Guided planning failed"


def _seed_guided_deck(monkeypatch, tmp_path):
    import app.routes as routes_mod
    import app.services.guided.state as state_mod

    monkeypatch.setattr(state_mod, "PREVIEW_ROOT", str(tmp_path))
    monkeypatch.setattr(routes_mod, "DECK_STORE", {})
    slide = sanitize_slide(_valid_slide())
    deck = {
        "deck_id": "g123",
        "guided": new_guided_state(
            {"topic": "Seed", "num_slides": 4},
            {"plan": {"title": "Seed deck", "thesis": "thesis"}, "slides": [slide]},
        ),
        "theme_name": "SLEEK",
        "deck_title": "Seed deck",
    }
    routes_mod.DECK_STORE["g123"] = deck
    return deck


def test_outline_save_manual_edit(client, monkeypatch, tmp_path):
    deck = _seed_guided_deck(monkeypatch, tmp_path)
    sid = deck["guided"]["slides"][0]["slide_id"]
    resp = client.post(
        "/api/guided/g123/outline",
        json={
            "slides": [
                {
                    "slide_id": sid,
                    "layout": "section_break",
                    "action_title": "Renamed slide",
                    "purpose": "edited purpose",
                    "notes": NOTES_45,
                    "fields": {"phrase": "New phrase"},
                }
            ],
            "deck_title": "Renamed deck",
            "theme_name": "PULSE",
            "global_instructions": "be concise",
        },
    )
    assert resp.status_code == 200, resp.get_json()
    data = resp.get_json()
    assert data["slides"][0]["action_title"] == "Renamed slide"
    assert data["deck_title"] == "Renamed deck"
    assert data["theme_name"] == "PULSE"
    assert data["global_instructions"] == "be concise"


def test_outline_save_preserves_design_when_editing_content(client, monkeypatch, tmp_path):
    deck = _seed_guided_deck(monkeypatch, tmp_path)
    sid = deck["guided"]["slides"][0]["slide_id"]
    resp = client.post(
        "/api/guided/g123/outline",
        json={
            "slides": [
                {
                    "slide_id": sid,
                    "layout": "section_break",
                    "action_title": "Bad",
                    "notes": "too short",
                    "fields": {"phrase": "x"},
                }
            ]
        },
    )
    assert resp.status_code == 200
    assert resp.get_json()["slides"][0]["design"]["elements"]


def test_outline_save_supports_add_delete_reorder(client, monkeypatch, tmp_path):
    deck = _seed_guided_deck(monkeypatch, tmp_path)
    s1 = dict(deck["guided"]["slides"][0])
    s2 = sanitize_slide(_valid_slide(action_title="Second slide", fields={"phrase": "Second"}))
    # add
    resp = client.post("/api/guided/g123/outline", json={"slides": [s1, s2]})
    assert resp.status_code == 200
    ids = [s["slide_id"] for s in resp.get_json()["slides"]]
    assert len(ids) == 2
    # reorder
    resp = client.post("/api/guided/g123/outline", json={"slides": [s2, s1]})
    assert resp.status_code == 200
    assert resp.get_json()["slides"][0]["action_title"] == "Second slide"
    # delete
    resp = client.post("/api/guided/g123/outline", json={"slides": [s1]})
    assert resp.status_code == 200
    assert len(resp.get_json()["slides"]) == 1


def test_rewrite_uses_single_slide_and_preserves_fields(client, monkeypatch, tmp_path):
    deck = _seed_guided_deck(monkeypatch, tmp_path)
    sid = deck["guided"]["slides"][0]["slide_id"]

    import app.services.guided.rewrite as rewrite_mod

    calls = []

    def fake_rewrite(guided, slide, instruction, *, neighbors=None):
        calls.append((slide["slide_id"], instruction))
        updated = dict(slide)
        updated["action_title"] = "AI rewritten title"
        updated["ai_dirty"] = True
        return updated

    monkeypatch.setattr(rewrite_mod, "rewrite_slide", fake_rewrite)
    resp = client.post(
        f"/api/guided/g123/slide/{sid}/rewrite",
        json={"instruction": "make it simpler"},
    )
    assert resp.status_code == 200, resp.get_json()
    data = resp.get_json()
    assert data["slides"][0]["action_title"] == "AI rewritten title"
    assert data["slides"][0]["slide_id"] == sid
    assert data["rewrite_count"] == 1
    assert calls == [(sid, "make it simpler")]


def test_rewrite_budget_enforced(client, monkeypatch, tmp_path):
    import app.services.guided.rewrite as rewrite_mod

    def boom(*a, **k):
        raise rewrite_mod.GuidedRewriteError("AI rewrite limit reached for this deck (30).")

    monkeypatch.setattr(rewrite_mod, "rewrite_slide", boom)
    deck = _seed_guided_deck(monkeypatch, tmp_path)
    sid = deck["guided"]["slides"][0]["slide_id"]
    resp = client.post(f"/api/guided/g123/slide/{sid}/rewrite", json={"instruction": "x"})
    assert resp.status_code == 429


def test_undo_restores_previous_outline(client, monkeypatch, tmp_path):
    deck = _seed_guided_deck(monkeypatch, tmp_path)
    sid = deck["guided"]["slides"][0]["slide_id"]
    client.post(
        "/api/guided/g123/outline",
        json={"slides": [{"slide_id": sid, "layout": "section_break", "action_title": "Changed", "notes": NOTES_45, "fields": {"phrase": "p"}}]},
    )
    resp = client.post("/api/guided/g123/undo", json={})
    assert resp.status_code == 200
    assert resp.get_json()["slides"][0]["action_title"] == "What happens next"


def test_build_writes_pptx_and_redirects(client, monkeypatch, tmp_path):
    from app.core.config import settings

    monkeypatch.setattr(settings, "GUIDED_BUILD_ENGINE", "declarative")
    _seed_guided_deck(monkeypatch, tmp_path)
    resp = client.post("/api/guided/g123/build", json={"theme_name": "PULSE"})
    assert resp.status_code == 200, resp.get_json()
    data = resp.get_json()
    assert data["ok"] is True
    assert "/preview/g123" in data["redirect_url"]


def test_build_defaults_to_editorial_renderer(client, monkeypatch, tmp_path):
    deck = _seed_guided_deck(monkeypatch, tmp_path)
    resp = client.post("/api/guided/g123/build", json={"theme_name": "PULSE"})
    assert resp.status_code == 200, resp.get_json()
    assert deck["guided"]["built"]["provider"] == "guided_editorial_renderer"


def test_build_dispatches_to_code_interpreter_when_enabled(client, monkeypatch, tmp_path):
    from app.core.config import settings

    monkeypatch.setattr(settings, "GUIDED_BUILD_ENGINE", "code_interpreter")
    deck = _seed_guided_deck(monkeypatch, tmp_path)

    import app.services.openai_code_interpreter as ci_mod

    calls = []

    def fake_build(deck_arg, *, theme_name=None):
        calls.append((deck_arg.get("deck_id"), theme_name))
        return "/tmp/fake_deck.pptx"

    monkeypatch.setattr(ci_mod, "build_guided_pptx_via_code_interpreter", fake_build)

    resp = client.post("/api/guided/g123/build", json={"theme_name": "PULSE"})
    assert resp.status_code == 200, resp.get_json()
    assert calls == [("g123", "GPT_GUIDED")]
    assert deck["guided"]["built"]["provider"] == "guided_code_interpreter_renderer"


def test_assign_layouts_mixes_many_layouts_without_adjacent_repeats():
    from app.services.guided.planner import _assign_layouts

    for topic in ("alpha", "beta", "gamma", "delta"):
        for count in (6, 10, 15):
            layouts = [slot["layout"] for slot in _assign_layouts(topic, count, "")]
            assert len(layouts) == count
            assert layouts[0] == "cover_photo_block" and layouts[-1] == "closing_actions"
            assert not {"cover_photo_block", "closing_actions"} & set(layouts[1:-1])
            assert all(a != b for a, b in zip(layouts, layouts[1:]))
            assert len(set(layouts)) >= min(count, 8) - 2
            assert not {"stat_pair_banner", "big_number", "bar_chart", "timeline", "quote", "quote_photo"} & set(layouts)
