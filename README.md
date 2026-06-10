# Gold Orac

**An HR flight simulator for difficult conversations in the AI era.**

You are the HR professional. The employee across the table is an LLM-driven
character with a hidden, evolving internal state — trust, stress, hostility —
that you never see during play. Scripted "beats" punctuate the conversation:
a defensive outburst, a reluctant confession, a loaded question. Your
reactions are scored against closed competency rubrics. The debrief shows you
what the character was really feeling, turn by turn.

![demo](docs/demo.gif)
*(demo GIF placeholder)*

## Install & run

```
pip install -r requirements.txt
python run.py
```

Then open http://127.0.0.1:8000. You need an OpenAI-compatible LLM endpoint
(tested with [Ollama](https://ollama.com)).

Run the tests with `python -m pytest`.

## Configuration

| Env var | Default | Purpose |
|---|---|---|
| `LLM_BASE_URL` | `http://localhost:11434/v1` | OpenAI-compatible chat completions base URL |
| `LLM_MODEL` | `gemma4:26b` | Model name passed to the endpoint |
| `LLM_API_KEY` | `ollama` | Bearer token (any value for local Ollama) |

## How it works

Each player turn runs a pipeline: beat check → NPC reply (temperature 0.7) →
hidden-state update (closed rubric, temperature 0) → competency scoring inside
beat windows → ending check (rupture > timeout > success). All structured LLM
responses are schema-validated server-side; invalid output triggers one retry,
then a safe fallback. Sessions live in memory; the debrief is exportable as JSON.

## Write your own scenario

Scenarios are plain JSON files in [`/scenarios`](scenarios/), validated at
startup against [`scenario.schema.json`](scenario.schema.json). A scenario
defines:

- **player_briefing** — role, objective, context, optional in-world documents
- **npc** — persona, hidden agenda, initial state, and `state_dynamics`
  (what raises/lowers trust/stress/hostility for *this* character)
- **beats** — 2–6 mandatory events, triggered by turn number or state
  threshold, each anchored to scored competency indicators
- **endings** — success condition (judged by LLM), rupture threshold, timeout
- **scoring** — 3–5 indicators with closed 3-level rubrics; the judge sees
  only your rubric text and the transcript window

Drop a valid file in `/scenarios` and restart — the engine is fully
scenario-agnostic. Use an included scenario as a template.

## License

MIT
