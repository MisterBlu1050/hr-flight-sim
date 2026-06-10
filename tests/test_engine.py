"""Pure-logic unit tests: beat triggers, state clamping, ending precedence,
structured-response validators."""
import pytest

from engine import (
    apply_deltas,
    beat_trigger_met,
    check_ending,
    clamp,
    next_beat,
    pivotal_moments,
    threshold_met,
    validate_score,
    validate_state_deltas,
    validate_verdict,
)

STATE = {"trust": 50, "stress": 50, "hostility": 50}


# ------------------------------------------------------------- state clamping

def test_clamp_bounds():
    assert clamp(-5) == 0
    assert clamp(105) == 100
    assert clamp(42) == 42


def test_apply_deltas_clamps_low_and_high():
    state = {"trust": 95, "stress": 5, "hostility": 50}
    deltas = {"trust_delta": 15, "stress_delta": -15, "hostility_delta": 0}
    out = apply_deltas(state, deltas)
    assert out == {"trust": 100, "stress": 0, "hostility": 50}


def test_apply_deltas_missing_key_means_zero():
    out = apply_deltas(STATE, {"trust_delta": 5})
    assert out == {"trust": 55, "stress": 50, "hostility": 50}


# --------------------------------------------------------------- beat triggers

def test_turn_trigger_fires_at_and_after():
    beat = {"id": "b", "trigger": {"turn_gte": 3}}
    assert not beat_trigger_met(beat, 2, STATE)
    assert beat_trigger_met(beat, 3, STATE)
    assert beat_trigger_met(beat, 7, STATE)


def test_state_threshold_trigger():
    beat = {
        "id": "b",
        "trigger": {"state_threshold": {"variable": "trust", "operator": "gte", "value": 55}},
    }
    assert not beat_trigger_met(beat, 1, {"trust": 54, "stress": 0, "hostility": 0})
    assert beat_trigger_met(beat, 1, {"trust": 55, "stress": 0, "hostility": 0})


def test_state_trigger_fallback_turn():
    beat = {
        "id": "b",
        "trigger": {
            "state_threshold": {"variable": "trust", "operator": "gte", "value": 90},
            "fallback_turn_gte": 9,
        },
    }
    assert not beat_trigger_met(beat, 8, STATE)
    assert beat_trigger_met(beat, 9, STATE)  # fallback fires
    assert beat_trigger_met(beat, 1, {"trust": 95, "stress": 0, "hostility": 0})


def test_beats_fire_strictly_in_order():
    beats = [
        {"id": "b1", "trigger": {"turn_gte": 5}},
        {"id": "b2", "trigger": {"turn_gte": 2}},
    ]
    # b2's trigger matched but b1 is first and unfired -> nothing fires
    assert next_beat(beats, set(), 3, STATE) is None
    assert next_beat(beats, set(), 5, STATE)["id"] == "b1"
    assert next_beat(beats, {"b1"}, 5, STATE)["id"] == "b2"
    assert next_beat(beats, {"b1", "b2"}, 10, STATE) is None


def test_threshold_lte():
    assert threshold_met({"trust": 10, "stress": 0, "hostility": 0},
                         {"variable": "trust", "operator": "lte", "value": 10})
    assert not threshold_met({"trust": 11, "stress": 0, "hostility": 0},
                             {"variable": "trust", "operator": "lte", "value": 10})


# ------------------------------------------------------------ ending precedence

SCENARIO = {
    "meta": {"target_turns": {"min": 4, "max": 10}},
    "endings": {
        "rupture": {"state_threshold": {"variable": "hostility", "operator": "gte", "value": 85}},
    },
}
HOSTILE = {"trust": 0, "stress": 0, "hostility": 90}


def test_rupture_beats_timeout_and_success():
    # all three conditions true simultaneously -> rupture wins
    assert check_ending(SCENARIO, HOSTILE, 10, True, True) == "rupture"


def test_timeout_beats_success():
    assert check_ending(SCENARIO, STATE, 10, True, True) == "timeout"


def test_success_only_when_all_beats_fired():
    assert check_ending(SCENARIO, STATE, 5, False, True) is None
    assert check_ending(SCENARIO, STATE, 5, True, True) == "success"


def test_no_ending():
    assert check_ending(SCENARIO, STATE, 5, True, False) is None


# ---------------------------------------------------------------- validators

def test_state_delta_validator():
    ok = {"trust_delta": 15, "stress_delta": -15, "hostility_delta": 0}
    assert validate_state_deltas(ok) is None
    assert validate_state_deltas({"trust_delta": 16, "stress_delta": 0, "hostility_delta": 0})
    assert validate_state_deltas({"trust_delta": 5, "stress_delta": 0})  # missing key
    assert validate_state_deltas({"trust_delta": "5", "stress_delta": 0, "hostility_delta": 0})
    assert validate_state_deltas({"trust_delta": True, "stress_delta": 0, "hostility_delta": 0})


def test_score_validator():
    assert validate_score({"level": 2, "evidence": "quote"}) is None
    assert validate_score({"level": 4, "evidence": "quote"})  # out of enum
    assert validate_score({"level": 2, "evidence": ""})
    assert validate_score({"level": "2", "evidence": "quote"})


def test_verdict_validator():
    assert validate_verdict({"met": True}) is None
    assert validate_verdict({"met": "true"})
    assert validate_verdict({})


# ------------------------------------------------------------ pivotal moments

def test_pivotal_moments_top2_by_abs_delta_chronological():
    log = [
        {"turn": 1, "deltas": {"a": 1, "b": 0, "c": 0}},
        {"turn": 2, "deltas": {"a": -10, "b": 5, "c": 0}},
        {"turn": 3, "deltas": {"a": 2, "b": 2, "c": 2}},
        {"turn": 4, "deltas": {"a": 0, "b": 0, "c": -20}},
    ]
    out = pivotal_moments(log)
    assert [t["turn"] for t in out] == [2, 4]
