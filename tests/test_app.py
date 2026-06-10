"""HTTP-level regression tests (BUG-01): endings fire mid-session and the
debrief is available immediately — long before turn max."""
import pytest
from fastapi.testclient import TestClient

import app
import engine


@pytest.fixture()
def client(monkeypatch):
    def fake_npc(messages):
        return "réponse"

    def hostile_structured(messages, validator):
        system = messages[0]["content"]
        if "state deltas" in system:
            return {"trust_delta": 0, "stress_delta": 0, "hostility_delta": 15}
        if "closed rubric" in system:
            return {"level": 1, "evidence": "q"}
        return {"met": False}

    monkeypatch.setattr(engine.llm_client, "npc_reply", fake_npc)
    monkeypatch.setattr(engine.llm_client, "free_text", fake_npc)
    monkeypatch.setattr(engine.llm_client, "structured_call", hostile_structured)
    return TestClient(app.app)


def test_rupture_mid_session_then_debrief_available(client):
    sid = client.post("/api/sessions", json={"scenario_id": "shortlist_92"}).json()["session_id"]
    max_turns = 24
    ended = None
    for i in range(max_turns):
        r = client.post(f"/api/sessions/{sid}/turn", json={"message": f"t{i}"}).json()
        if r["ended"]:
            ended = r
            break
    assert ended is not None
    assert ended["ended"] == "rupture"
    assert ended["turn"] < max_turns  # fired mid-session, not at turn max

    d = client.get(f"/api/sessions/{sid}/debrief")
    assert d.status_code == 200
    assert d.json()["outcome"] == "rupture"

    # further turns are rejected
    r = client.post(f"/api/sessions/{sid}/turn", json={"message": "more"})
    assert r.status_code == 409
