"""Gold Orac — FastAPI app. Run: uvicorn app:app  (or python run.py)."""
import logging
import sys

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from engine import Session
from llm_client import LLMUnavailableError
from scenario_loader import ScenarioValidationError, load_scenarios

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("gold_orac.app")

try:
    SCENARIOS = load_scenarios()
except ScenarioValidationError as e:
    print(f"FATAL — scenario validation failed:\n{e}", file=sys.stderr)
    sys.exit(1)

log.info("Loaded %d scenarios: %s", len(SCENARIOS), ", ".join(SCENARIOS))

app = FastAPI(title="Gold Orac")

SESSIONS: dict[str, Session] = {}


class StartRequest(BaseModel):
    scenario_id: str


class TurnRequest(BaseModel):
    message: str


@app.exception_handler(LLMUnavailableError)
async def llm_down_handler(request, exc):
    return JSONResponse(
        status_code=503,
        content={"detail": "The LLM endpoint is unreachable. Check that it is running "
                           "and that LLM_BASE_URL is correct."},
    )


@app.get("/api/scenarios")
def list_scenarios():
    return [
        {
            "id": s["meta"]["id"],
            "title": s["meta"]["title"],
            "language": s["meta"]["language"],
            "briefing": s["player_briefing"],
            "max_turns": s["meta"]["target_turns"]["max"],
        }
        for s in SCENARIOS.values()
    ]


@app.post("/api/sessions")
def start_session(req: StartRequest):
    scenario = SCENARIOS.get(req.scenario_id)
    if not scenario:
        raise HTTPException(404, "unknown scenario")
    session = Session(scenario)
    SESSIONS[session.id] = session
    return {
        "session_id": session.id,
        "npc_name": scenario["npc"]["name"],
        "briefing": scenario["player_briefing"],
        "title": scenario["meta"]["title"],
        "max_turns": scenario["meta"]["target_turns"]["max"],
    }


def _get_session(session_id: str) -> Session:
    session = SESSIONS.get(session_id)
    if not session:
        raise HTTPException(404, "unknown session")
    return session


@app.post("/api/sessions/{session_id}/turn")
def play_turn(session_id: str, req: TurnRequest):
    session = _get_session(session_id)
    if session.ended:
        raise HTTPException(409, "session already ended")
    if not req.message.strip():
        raise HTTPException(422, "empty message")
    return session.play_turn(req.message.strip())


@app.get("/api/sessions/{session_id}/debrief")
def debrief(session_id: str):
    session = _get_session(session_id)
    if not session.ended:
        raise HTTPException(409, "session not ended yet")
    return session.debrief()


@app.get("/api/sessions/{session_id}/export")
def export(session_id: str):
    session = _get_session(session_id)
    return JSONResponse(
        content=session.export(),
        headers={"Content-Disposition": f'attachment; filename="gold-orac-{session_id[:8]}.json"'},
    )


@app.get("/")
def index():
    return FileResponse("static/index.html")


app.mount("/static", StaticFiles(directory="static"), name="static")
