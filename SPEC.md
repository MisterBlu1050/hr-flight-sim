# Gold Orac — Implementation Brief (FROZEN SPEC v1.1 — 2026-06-10)

> This spec is frozen. Build exactly this. Do not add features, do not propose
> alternatives to architectural decisions, do not refactor beyond what is needed
> to make THIS work. Anything not listed under "Scope" is out of scope.

## What it is
An HR "flight simulator" for difficult conversations in the AI era. The player
(an HR professional) conducts a free-text conversation with an LLM-driven NPC
(an employee) in a predefined scenario. The NPC has a hidden, evolving internal
state. Mandatory scripted "beats" punctuate the conversation. The player's
reactions to beats are scored against closed competency rubrics. A debrief
reveals scores and the NPC's hidden state curves.

## Stack (decided, not negotiable)
- Python 3.11+, FastAPI, uvicorn. Single process.
- Frontend: vanilla HTML/CSS/JS served by FastAPI (`/static`). No framework, no build step.
- No database. Sessions in memory (dict keyed by session id). Debrief exportable as JSON download.
- LLM access: OpenAI-compatible chat completions endpoint (`/v1/chat/completions`).
  Env vars: `LLM_BASE_URL` (default `http://localhost:11434/v1`), `LLM_MODEL`
  (default `gemma4:26b`), `LLM_API_KEY` (default `ollama`).
- LLM client module requirements (validated by manual curl test 2026-06-10,
  on Ollama native API — MUST be re-verified through /v1 as the FIRST task
  of session 1, before any engine code):
  - Thinking/reasoning MUST be disabled on all structured calls (state update,
    scoring, ending judge). On Ollama this is `think: false`; through the
    OpenAI-compat layer, pass via extra body params if needed. If it cannot be
    disabled through /v1, the client falls back to a generous `max_tokens`
    (>=1024) so generation is not consumed by the thinking field.
  - Temperatures pinned per call type: NPC reply 0.7; state update, scoring,
    ending judge, debrief narrative 0.0.
  - Every structured response is schema-validated server-side: required keys,
    enum membership, numeric ranges. Syntactically clean JSON with an
    out-of-range value (e.g. score outside the rubric scale) counts as
    INVALID and triggers the retry policy.
  - Structured-call prompts must explicitly enumerate allowed values and
    bounds for every closed field (the model produces clean JSON but can
    drift out of scale if bounds are not spelled out in the prompt).
- Scenarios: JSON files in `/scenarios`, validated at startup against
  `scenario.schema.json` (jsonschema lib). Engine is 100% scenario-agnostic:
  all content, rubrics, and dynamics come from the JSON.

## Game loop (per player turn)
1. Player sends free-text message.
2. **Beat check**: fire the next unfired beat if its trigger matches
   (turn number or state threshold). If fired, append its `npc_instruction`
   to the NPC system prompt for this turn.
3. **NPC reply**: one LLM call. System prompt = persona + hidden_agenda +
   current state values + state_dynamics guidance + (beat instruction if any)
   + last N exchanges (N=12; summarize older turns into 2 sentences if exceeded).
4. **State update**: one LLM call with a closed rubric — given the player's
   message, the NPC reply, and `state_dynamics`, return JSON deltas in
   [-15, +15] for trust/stress/hostility. Clamp to [0,100]. Retry once on
   invalid JSON; on second failure apply zero delta and log.
5. **Scoring** (only within a beat's `scoring_window_turns`): one LLM call per
   active indicator with ONLY the rubric's three level descriptions + the
   transcript window. Output: `{"level": 1|2|3, "evidence": "<quote>"}`.
   Same retry policy.
6. **Ending check**: rupture (state threshold) → timeout (max turns) →
   success (judge call on `endings.success.condition`, only after last beat
   has fired). First match ends the session.

## Debrief screen (C3)
Fixed structure: (1) outcome + epilogue; (2) per-indicator level + the quoted
evidence; (3) line chart of the three state variables over turns (Chart.js via
CDN — the single allowed external frontend dep); (4) the two pivotal moments
(highest |state delta| turns) replayed as quoted exchanges; (5) one generated
narrative paragraph (separate LLM call; if it fails, omit it silently).
Button: "Export session JSON".

## UI (minimal, EN)
- Home: scenario cards (title, language badge, briefing on click) → Start.
- Session: briefing panel (collapsible), chat pane, turn counter. NO state
  variables visible during play.
- Debrief: as above. That's all. Three screens.

## Quality bar / deliverables ("done" = all of these)
- `git init` from the start; meaningful commits per work session (resume points).
- `pip install -r requirements.txt && uvicorn app:main` (or one `run.py`) starts it.
- Startup validates all scenarios against the schema; clear error messages.
- Handles: LLM endpoint down (clear UI error), malformed LLM JSON (retry policy),
  scenario hot-reload NOT required.
- 3 scenario files included (content provided by author; engine built and tested
  first against the included `_template.json` example).
- Tests: schema validation, beat trigger logic, state clamping, ending precedence
  (rupture > timeout > success ordering as specified). pytest, no mocks of the
  whole engine — pure-logic units only. LLM calls behind one client module so
  tests can stub it.
- `README.md`: pitch, GIF placeholder, 3-command install, env vars table,
  "write your own scenario" section pointing to schema + template, MIT license.
- Repo name: `hr-flight-sim`. Product name in README: **Gold Orac**.

## Explicitly OUT of scope (E1 — do not build, do not suggest)
Multi-user, accounts, server persistence, TTS/voice, avatars/images,
trainer dashboard, PDF export, i18n framework (scenarios carry their own
language; UI is EN hardcoded), Docker, CI pipelines, streaming token display
(nice-to-have ONLY if trivial with fetch + SSE; abandon at first friction).
