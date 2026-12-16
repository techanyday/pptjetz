"""Guided engine state persistence.

State lives inside ``tmp_previews/<deck_id>/deck.json`` under the ``guided``
key, alongside the top-level slide fields the existing preview/download
routes already understand. Disk is the source of truth so state survives
refreshes and multi-instance deployments; callers may also mirror into
``DECK_STORE`` for fast reads.
"""

from __future__ import annotations

import copy
import json
import os
import time
from typing import Any

PREVIEW_ROOT = os.path.join(os.getcwd(), "tmp_previews")
UNDO_LIMIT = 20


def deck_dir(deck_id: str) -> str:
    return os.path.join(PREVIEW_ROOT, deck_id)


def deck_json_path(deck_id: str) -> str:
    return os.path.join(deck_dir(deck_id), "deck.json")


def load_deck(deck_id: str) -> dict[str, Any] | None:
    try:
        with open(deck_json_path(deck_id), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def is_guided_deck(deck: dict[str, Any] | None) -> bool:
    if not isinstance(deck, dict):
        return False
    guided = deck.get("guided")
    return isinstance(guided, dict) and bool(guided)


def guided_state(deck: dict[str, Any]) -> dict[str, Any]:
    guided = deck.get("guided")
    return guided if isinstance(guided, dict) else {}


def save_deck(deck_id: str, deck: dict[str, Any]) -> None:
    out_dir = deck_dir(deck_id)
    os.makedirs(out_dir, exist_ok=True)
    tmp = deck_json_path(deck_id) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(deck, f, ensure_ascii=False)
    os.replace(tmp, deck_json_path(deck_id))


def sync_top_level(deck: dict[str, Any]) -> dict[str, Any]:
    """Mirror guided slides into the top-level fields preview/export read."""
    guided = guided_state(deck)
    slides = guided.get("slides") or []
    plan = guided.get("plan") or {}
    deck["engine"] = "guided"
    deck["generation_mode"] = "guided"
    deck["provider"] = "guided"
    deck["slides"] = slides
    deck["slides_out"] = slides
    deck["deck_title"] = plan.get("title") or deck.get("deck_title") or "Guided Presentation"
    deck["theme_name"] = guided.get("theme_name") or deck.get("theme_name") or "SLEEK"
    request = guided.get("request") or {}
    deck["input_text"] = request.get("source_text") or request.get("topic") or deck.get("input_text") or ""
    return deck


def push_undo(guided: dict[str, Any]) -> None:
    undo = guided.setdefault("undo", [])
    snapshot = {
        "slides": copy.deepcopy(guided.get("slides") or []),
        "plan": copy.deepcopy(guided.get("plan") or {}),
        "global_instructions": guided.get("global_instructions") or "",
        "at": time.time(),
    }
    undo.append(snapshot)
    del undo[:-UNDO_LIMIT]


def pop_undo(guided: dict[str, Any]) -> bool:
    undo = guided.get("undo") or []
    if not undo:
        return False
    snapshot = undo.pop()
    guided["slides"] = snapshot.get("slides") or []
    guided["plan"] = snapshot.get("plan") or guided.get("plan") or {}
    guided["global_instructions"] = snapshot.get("global_instructions") or ""
    guided["undo"] = undo
    return True


def invalidate_build(deck: dict[str, Any]) -> None:
    """Drop the built .pptx reference/file after outline mutations so preview
    and download never serve stale slides."""
    guided = guided_state(deck)
    built = guided.get("built") or {}
    pptx_path = built.get("pptx")
    if pptx_path and isinstance(pptx_path, str) and os.path.isfile(pptx_path):
        try:
            os.remove(pptx_path)
        except OSError:
            pass
    guided["built"] = None
    deck["guided"] = guided


def new_guided_state(request: dict[str, Any], plan_result: dict[str, Any]) -> dict[str, Any]:
    plan = plan_result.get("plan") or {}
    slides = plan_result.get("slides") or []
    return {
        "status": "outline",
        "request": {
            "topic": str(request.get("topic") or "")[:500],
            "audience": str(request.get("audience") or "")[:200],
            "purpose": str(request.get("purpose") or "")[:300],
            "category": str(request.get("category") or "")[:120],
            "tone": str(request.get("tone") or "")[:120],
            "duration_minutes": request.get("duration_minutes"),
            "num_slides": request.get("num_slides"),
            "instructions": str(request.get("instructions") or "")[:2000],
            "source_text": str(request.get("source_text") or "")[:50000],
        },
        "plan": plan,
        "slides": slides,
        "global_instructions": "",
        "theme_name": "SLEEK",
        "rewrite_count": 0,
        "undo": [],
        "created_at": time.time(),
        "built": None,
    }


__all__ = [
    "deck_dir",
    "deck_json_path",
    "guided_state",
    "invalidate_build",
    "is_guided_deck",
    "load_deck",
    "new_guided_state",
    "pop_undo",
    "push_undo",
    "save_deck",
    "sync_top_level",
    "UNDO_LIMIT",
]
