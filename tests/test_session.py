"""Session loop tests with a stubbed llm_client (no real LLM calls)."""
import pytest

import engine
from scenario_loader import load_scenarios


@pytest.fixture()
def scenario():
    return load_scenarios()["shortlist_92"]


@pytest.fixture()
def stub_llm(monkeypatch):
    """Neutral stub: NPC always replies, deltas zero, scores level 2, judge False."""
    calls = {"npc": 0, "structured": []}

    def fake_npc(messages):
        calls["npc"] += 1
        return "réponse"

    def fake_structured(messages, validator):
        system = messages[0]["content"]
        calls["structured"].append(system[:40])
        if "state deltas" in system:
            return {"trust_delta": 0, "stress_delta": 0, "hostility_delta": 0}
        if "closed rubric" in system:
            return {"level": 2, "evidence": "quote"}
        return {"met": False}

    monkeypatch.setattr(engine.llm_client, "npc_reply", fake_npc)
    monkeypatch.setattr(engine.llm_client, "free_text", fake_npc)
    monkeypatch.setattr(engine.llm_client, "structured_call", fake_structured)
    return calls


def test_beat1_fires_turn2_and_scores_after_window(scenario, stub_llm):
    s = engine.Session(scenario)
    s.play_turn("bonjour")
    assert s.fired_beats == []
    s.play_turn("expliquez-moi")
    assert s.fired_beats == ["beat_1_tout_le_monde"]
    assert not s.scores  # window (2 turns) not elapsed
    s.play_turn("je comprends")
    s.play_turn("continuons")
    scored = {x["indicator_id"] for x in s.scores if x["beat_id"] == "beat_1_tout_le_monde"}
    assert scored == {"shadow_ai", "luisteren"}


def test_state_update_failure_applies_zero_delta(scenario, stub_llm, monkeypatch):
    def boom(messages, validator):
        raise engine.LLMInvalidResponseError("twice invalid")

    monkeypatch.setattr(engine.llm_client, "structured_call", boom)
    s = engine.Session(scenario)
    initial = dict(s.state)
    s.play_turn("bonjour")
    assert s.state == initial


def test_rupture_ends_session(scenario, stub_llm, monkeypatch):
    def hostile(messages, validator):
        if "state deltas" in messages[0]["content"]:
            return {"trust_delta": 0, "stress_delta": 0, "hostility_delta": 15}
        if "closed rubric" in messages[0]["content"]:
            return {"level": 1, "evidence": "q"}
        return {"met": False}

    monkeypatch.setattr(engine.llm_client, "structured_call", hostile)
    s = engine.Session(scenario)  # hostility starts at 55; 85 ruptures
    s.play_turn("t1")  # 70
    assert s.ended is None
    s.play_turn("t2")  # 85 -> rupture
    assert s.ended == "rupture"
    with pytest.raises(RuntimeError):
        s.play_turn("t3")


def test_timeout_at_max_turns(scenario, stub_llm):
    s = engine.Session(scenario)
    max_turns = scenario["meta"]["target_turns"]["max"]
    for i in range(max_turns):
        s.play_turn(f"t{i}")
        if s.ended:
            break
    assert s.ended == "timeout"
    assert s.turn == max_turns


def test_success_judge_only_after_last_beat(scenario, stub_llm, monkeypatch):
    judged_turns = []

    def judge_tracker(messages, validator):
        system = messages[0]["content"]
        if "state deltas" in system:
            return {"trust_delta": 0, "stress_delta": 0, "hostility_delta": 0}
        if "closed rubric" in system:
            return {"level": 2, "evidence": "q"}
        judged_turns.append(s.turn)
        return {"met": True}

    monkeypatch.setattr(engine.llm_client, "structured_call", judge_tracker)
    s = engine.Session(scenario)
    last_beat_turn = 15  # beat_5 turn_gte
    for i in range(20):
        s.play_turn(f"t{i}")
        if s.ended:
            break
    assert s.ended == "success"
    assert min(judged_turns) >= last_beat_turn


def test_debrief_structure(scenario, stub_llm):
    s = engine.Session(scenario)
    max_turns = scenario["meta"]["target_turns"]["max"]
    for i in range(max_turns):
        s.play_turn(f"t{i}")
        if s.ended:
            break
    d = s.debrief()
    assert d["outcome"] == "timeout"
    assert d["epilogue"]
    assert len(d["indicators"]) == 5
    assert len(d["state_curves"]["turns"]) == s.turn
    assert len(d["pivotal_moments"]) == 2
