"""Load and validate scenario JSON files against scenario.schema.json."""
import json
from pathlib import Path

from jsonschema import Draft202012Validator

BASE_DIR = Path(__file__).parent
SCHEMA_PATH = BASE_DIR / "scenario.schema.json"
SCENARIOS_DIR = BASE_DIR / "scenarios"


class ScenarioValidationError(Exception):
    pass


def load_schema() -> dict:
    with open(SCHEMA_PATH, encoding="utf-8") as f:
        return json.load(f)


def validate_scenario(data: dict, schema: dict, name: str = "<scenario>") -> None:
    """Raise ScenarioValidationError with all schema errors, plus cross-reference checks."""
    validator = Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(data), key=lambda e: list(e.absolute_path))
    msgs = [
        f"{name}: {'/'.join(str(p) for p in e.absolute_path) or '<root>'}: {e.message}"
        for e in errors
    ]
    if not errors:
        # Cross-reference: every beat scored_indicator must exist in scoring.indicators
        indicator_ids = {i["id"] for i in data["scoring"]["indicators"]}
        for beat in data["beats"]:
            for ind in beat["scored_indicators"]:
                if ind not in indicator_ids:
                    msgs.append(
                        f"{name}: beat '{beat['id']}' references unknown indicator '{ind}'"
                    )
    if msgs:
        raise ScenarioValidationError("\n".join(msgs))


def load_scenarios(directory: Path = SCENARIOS_DIR) -> dict[str, dict]:
    """Load all scenarios; raise on first invalid file with clear message."""
    schema = load_schema()
    scenarios: dict[str, dict] = {}
    for path in sorted(directory.glob("*.json")):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except json.JSONDecodeError as e:
            raise ScenarioValidationError(f"{path.name}: invalid JSON: {e}") from e
        validate_scenario(data, schema, path.name)
        sid = data["meta"]["id"]
        if sid in scenarios:
            raise ScenarioValidationError(f"{path.name}: duplicate scenario id '{sid}'")
        scenarios[sid] = data
    return scenarios
