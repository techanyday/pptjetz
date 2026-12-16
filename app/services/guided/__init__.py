"""Guided presentation engine.

Interactive OpenAI-powered workflow: understand the request, produce an
editable slide outline, allow selective AI rewrites, then render an editable
.pptx through the existing editorial python-pptx pipeline.

The engine is gated by a single env var, ``GUIDED_ENGINE_ENABLED`` (default
off). All other ``GUIDED_*`` settings are independent operational knobs.
"""

from __future__ import annotations

from app.core.config import settings


def guided_engine_enabled() -> bool:
    """Single centralized ON/OFF check for the guided engine."""
    return bool(getattr(settings, "GUIDED_ENGINE_ENABLED", False))


__all__ = ["guided_engine_enabled"]
