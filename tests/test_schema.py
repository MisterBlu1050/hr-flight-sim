"""Schema validation tests: included scenarios pass; broken ones fail clearly."""
import copy

import pytest

from scenario_loader import (
    ScenarioValidationError,
    load_scenarios,
    load_schema,
    validate_scenario,
)


@pytest.fixture(scope="module")
def schema():
    return load_schema()


@pytest.fixture(scope="module")
def scenarios():
    return load_scenarios()


def test_all_included_scenarios_valid(scenarios):
    assert {
        "shortlist_92",
        "shortlist_92_en",
        "score_rouge",
        "avertissement_fantome",
    }.issubset(scenarios)
    assert scenarios["shortlist_92_en"]["meta"]["language"] == "en"


def test_missing_required_section_fails(schema, scenarios):
    broken = copy.deepcopy(next(iter(scenarios.values())))
    del broken["endings"]
    with pytest.raises(ScenarioValidationError, match="endings"):
        validate_scenario(broken, schema)


def test_bad_initial_state_range_fails(schema, scenarios):
    broken = copy.deepcopy(next(iter(scenarios.values())))
    broken["npc"]["initial_state"]["trust"] = 150
    with pytest.raises(ScenarioValidationError):
        validate_scenario(broken, schema)


def test_turn_trigger_combined_with_threshold_fails(schema, scenarios):
    broken = copy.deepcopy(next(iter(scenarios.values())))
    broken["beats"][0]["trigger"] = {
        "turn_gte": 2,
        "state_threshold": {"variable": "trust", "operator": "gte", "value": 50},
    }
    with pytest.raises(ScenarioValidationError):
        validate_scenario(broken, schema)


def test_unknown_indicator_reference_fails(schema, scenarios):
    broken = copy.deepcopy(next(iter(scenarios.values())))
    broken["beats"][0]["scored_indicators"] = ["does_not_exist"]
    with pytest.raises(ScenarioValidationError, match="does_not_exist"):
        validate_scenario(broken, schema)
