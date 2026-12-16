# Guided generation engine — architecture assessment

Status: implemented (v1). Env switch: `GUIDED_ENGINE_ENABLED` (default off).
Scope: new OpenAI-powered, interactive presentation engine. Existing engines
(`hybrid_visual_spec`, `editorial`, `openai_code_interpreter`, legacy
`create_deck_slides`) remain untouched and remain the default when the new
engine is disabled.

## 1. Existing architecture audit

### Request flow (current)

1. `GET /generate` renders `generate.html`, which posts JSON to
   `POST /api/generate` (`app/routes.py` ~line 1701).
2. `generate()` spawns a daemon thread (`_run_generation_job`) and returns
   `{deck_id, poll_url}` immediately; the client polls
   `GET /api/generate/<deck_id>` and is redirected to a `redirect_url`.
3. Inside the job, `generation_mode` (payload or `PPTJET_GENERATION_MODE`,
   default `hybrid_visual_spec`) selects one of four branches:
   - `openai_code_interpreter` → `app/services/openai_code_interpreter.py`
     (hosted OpenAI code execution returns a .pptx).
   - `editorial` / `editorial_deck` → gated by `EDITORIAL_ENABLED`
     (`app/core/config.py:43`); `build_editorial_spec()` +
     `build_editorial_pptx()` in `app/services/editorial/`.
   - `hybrid_visual_spec` → `generate_visual_spec()` in
     `app/services/hybrid_visual_spec.py` (OpenAI structured spec → native
     python-pptx render).
   - fallback → `create_deck_slides()` → `app/services/ai_content.py` +
     `app/services/pptx_builder.py` (legacy).
4. Deck state is stored in `DECK_STORE` (in-memory) and persisted to
   `tmp_previews/<deck_id>/deck.json` — this already survives refreshes and
   is the natural persistence layer for the new engine.
5. Post-generation screens: `/outline/<deck_id>` (`outline.html`, legacy
   outline→export flow), `/preview/<deck_id>` (`preview.html`),
   `/preview_loading/<deck_id>`, `/download_page/<deck_id>`, and
   `POST /export` (`_export_presentation_impl`, ~line 3466) which rebuilds
   .pptx per theme.

### Reusable components

- `app/services/editorial/` — `schema.py` (Pydantic slide specs, 20+
  layouts), `brief.py` (plan + per-slide generation + title/note rewrite),
  `layouts.py` (native python-pptx renderers), `images.py` (Pexels
  candidate ranking/dedup), `theme.py`, `variety.py`, `qa.py`.
- `app/services/stock_images.py` — Pexels search, candidate metadata,
  dedup (`_SESSION_USED_IMAGE_URLS`, `.stock_image_history.json`),
  attribution fields (`creator`, `source_url`, `license`).
- `app/services/slide_finalizer.py`, `app/schemas/slide_object.py` —
  slide normalization used by legacy/hybrid paths.
- `LLMCall` model (`app/models.py:150`) — already logs model, tokens,
  route, deck_id; reuse for cost tracking of the new engine.
- Config conventions: pydantic `Settings` in `app/core/config.py`,
  `.env`-backed, `extra="ignore"`. Boolean gates use `*_ENABLED`
  (`EDITORIAL_ENABLED`); mode strings use `PPTJET_*`.

### Known limitations of current engines (motivation for the new engine)

- No interactive stage: generation is one-shot topic→deck; the user cannot
  approve or edit a narrative plan before build.
- No per-slide AI rewrite endpoint; edits are all-or-nothing.
- Outline page (`/outline/<deck_id>`) is a legacy read-mostly flow, not an
  editable storyboard.
- Layout choice is model-driven per slide but there is no user control and
  no outline-level layout editing.
- Preview exists but there is no outline↔preview round-trip with
  per-slide rebuild.

## 2. Architecture options

### Option A — OpenAI generates a pptx-generation script, executed via hosted code interpreter

OpenAI writes Python (python-pptx) executed in the Responses API code
interpreter; the .pptx comes back as a file.

- Output quality: high visual freedom, but layout consistency and editable
  structure depend entirely on generated code.
- Editable PowerPoint: yes, but element quality is unverifiable until
  opened; QA is limited to post-hoc inspection.
- Reliability/safety: no arbitrary code on our server (runs on OpenAI
  infra), but we cannot unit-test rendering, cannot do per-slide rebuilds,
  and debugging means re-prompting.
- Cost/latency: one long code-interpreter session per deck; expensive to
  iterate; per-slide regeneration would need new sessions.
- Interactive editing: poor fit — the outline would have to be a parallel
  spec anyway, then re-generated wholesale on change.
- Already exists in the codebase as `openai_code_interpreter` mode, so it
  remains available as a fallback engine.

### Option B — OpenAI generates a structured presentation spec; server-side python-pptx renders it

OpenAI produces validated JSON (plan → slides → layout + image queries +
notes); our renderer turns it into native .pptx.

- Output quality: bounded by our layout library, which is already
  substantial (editorial: cover, split, stack, loop, overlay, stat banner,
  table, columns, comparison, timeline, hub-spoke, quote, section, closing,
  big number, image grid, chevrons, bar chart, matrix).
- Editable PowerPoint: guaranteed — every element is a native shape/text/
  table/connector we create deliberately.
- Reliability: schema validation (Pydantic), deterministic rendering,
  unit-testable, per-slide rebuild trivial.
- Safety: no AI-generated code executes anywhere.
- Cost: planning is ~1 call; per-slide rewrite is ~1 cheap call
  (gpt-4o-mini); build is free (local python-pptx + Pexels).
- Interactive editing: natural fit — the spec IS the outline; edits are
  field-level, rebuilds are per-slide.
- Operational complexity: we own the layout library (already built for
  editorial).

### Option C — Hybrid: spec-driven, with code interpreter only as an escape hatch

Not recommended as the primary path; Option B already covers the
requirements and Option A remains selectable via the existing
`openai_code_interpreter` mode.

## 3. Recommended architecture

**Option B: structured spec → server-side python-pptx renderer**, packaged
as a new `guided` engine under `app/services/guided/` that reuses the
editorial rendering/image/theme primitives but owns its own spec schema,
pipeline, and API surface.

Rationale: the spec's core requirements — editable outline, selective
per-slide AI rewrite, per-slide rebuild, undo, Pexels-only imagery,
native editable diagrams, cost control — are all natural fits for a
validated spec + deterministic renderer, and are all poor fits for
generated-code rendering. The codebase already proves this pattern works
(editorial + hybrid_visual_spec engines).

### Engine switch (mandatory single env var)

- New setting: `GUIDED_ENGINE_ENABLED: bool = False` in
  `app/core/config.py` (follows the `EDITORIAL_ENABLED` convention).
- Single helper, e.g. `guided_engine_enabled()`, consulted in exactly one
  place: the `/api/generate` job dispatch in `routes.py`. When ON, the job
  runs the guided planning stage and returns a `redirect_url` to the new
  guided outline screen; when OFF/unset, the existing
  `generation_mode` dispatch runs byte-for-byte as today.
- All other knobs (`GUIDED_MODEL`, timeouts, rewrite limits, etc.) are
  independent settings and do not affect the ON/OFF decision.
- The flag is also exposed to templates (like `generation_mode_default`)
  so the frontend can route to the guided flow only when enabled.

### Guided pipeline (new package `app/services/guided/`)

1. `brief.py`-style planner: ONE OpenAI call producing a `GuidedDeckPlan`
   (central message, audience, objective, storyline, per-slide: title,
   purpose, layout, content fields, image queries, notes). Optional
   alternative storylines in the same response (no extra calls).
2. `schema.py`: Pydantic models for plan, slide, outline state; layout
   enum superset of editorial layouts plus new compositions (org chart,
   roadmap, funnel, KPI band, etc. as needed).
3. `rewrite.py`: per-slide AI rewrite endpoint logic — single-slide prompt,
   cheap model (`gpt-4o-mini` default via `GUIDED_REWRITE_MODEL`), strict
   rate limit (`GUIDED_REWRITE_MAX_PER_DECK`), preserves manual edits by
   only touching AI-owned fields marked dirty.
4. `build.py`: consumes the approved outline → reuses
   `editorial.layouts.render_editorial_slide`-style native rendering
   (extended where new layouts require it), `editorial.images` /
   `stock_images` for Pexels with per-slide queries, dedup, attribution,
   and image-free fallback layouts. Speaker notes embedded per slide
   (~60–110 words) via the existing `_write_notes` pattern.
5. `state.py`: outline/build state machine persisted into
   `deck.json` under `tmp_previews/<deck_id>/` (same pattern as today) with
   `engine: "guided"`, plan, slides, edits, undo stack (bounded snapshots),
   build status, pptx reference.

### Routes / UX (reuse existing patterns, no new blueprint)

- Guided flow lives behind the same `/api/generate` entry; the job's
  `redirect_url` points to a new guided outline route (e.g.
  `/guided/<deck_id>/outline`) rendered by a new template extending
  `base.html` in the existing style.
- New JSON endpoints under `/api/guided/<deck_id>/...`: get/update outline,
  add/delete/duplicate/reorder slides, set layout, set image queries,
  global instructions, AI rewrite one slide, approve → build, rebuild.
- Build reuses `POST /export`-style output: .pptx written to
  `tmp_previews/<deck_id>/exports/<THEME>/`, then the existing
  `/preview/<deck_id>` + `/download_page/<deck_id>` + `download_pptx`
  routes serve it unchanged.
- Manual edits (title/content/layout/order/delete/duplicate/image
  keywords) are local state mutations — no OpenAI calls. AI is invoked
  only for planning and explicit rewrite requests.

### What is deliberately NOT reused

- `pptx_builder.py` legacy renderer (different slide model).
- `openai_code_interpreter` path (stays as its own mode).
- The existing `/outline/<deck_id>` legacy flow (kept for non-guided decks).

## 4. Open questions / risks

- New layouts beyond the editorial set increase renderer surface; phase
  them (start with editorial superset, add org-chart/roadmap/funnel in
  later phases).
- `DECK_STORE` is in-memory; multi-instance deployments already rely on
  `deck.json` fallback — guided state must always round-trip through
  `deck.json`, not just memory.
- Undo is bounded snapshot history in `deck.json` (practical limit ~20
  steps).
- Rate limiting for rewrites must be enforced server-side per deck.
