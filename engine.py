"""Game engine. Pure logic (beat triggers, state clamping, ending precedence)
is module-level functions — unit-testable without LLM. Session orchestrates
the per-turn loop through llm_client.
"""
import json
import logging
import uuid

import llm_client
from llm_client import LLMInvalidResponseError

log = logging.getLogger("gold_orac.engine")

STATE_VARS = ("trust", "stress", "hostility")
HISTORY_WINDOW = 12  # exchanges kept verbatim in the NPC prompt


# ---------------------------------------------------------------- pure logic

def clamp(value: float, lo: float = 0, hi: float = 100) -> float:
    return max(lo, min(hi, value))


def apply_deltas(state: dict, deltas: dict) -> dict:
    """Apply per-variable deltas (already validated to [-15, 15]); clamp to [0, 100]."""
    return {v: clamp(state[v] + deltas.get(f"{v}_delta", 0)) for v in STATE_VARS}


def threshold_met(state: dict, threshold: dict) -> bool:
    val = state[threshold["variable"]]
    if threshold["operator"] == "gte":
        return val >= threshold["value"]
    return val <= threshold["value"]


def beat_trigger_met(beat: dict, turn: int, state: dict) -> bool:
    trig = beat["trigger"]
    if "turn_gte" in trig:
        return turn >= trig["turn_gte"]
    if threshold_met(state, trig["state_threshold"]):
        return True
    fallback = trig.get("fallback_turn_gte")
    return fallback is not None and turn >= fallback


def next_beat(beats: list, fired_ids: set, turn: int, state: dict) -> dict | None:
    """Beats fire strictly in order: only the first unfired beat is eligible."""
    for beat in beats:
        if beat["id"] in fired_ids:
            continue
        return beat if beat_trigger_met(beat, turn, state) else None
    return None


def check_ending(
    scenario: dict, state: dict, turn: int, all_beats_fired: bool, success: bool
) -> str | None:
    """Precedence: rupture > timeout > success. `success` is the judge verdict
    (only meaningful when all beats have fired)."""
    if threshold_met(state, scenario["endings"]["rupture"]["state_threshold"]):
        return "rupture"
    if turn >= scenario["meta"]["target_turns"]["max"]:
        return "timeout"
    if all_beats_fired and success:
        return "success"
    return None


def pivotal_moments(turn_log: list, n: int = 2) -> list:
    """Top-n turns by summed |state delta|."""
    ranked = sorted(
        turn_log,
        key=lambda t: sum(abs(d) for d in t["deltas"].values()),
        reverse=True,
    )
    return sorted(ranked[:n], key=lambda t: t["turn"])


# ------------------------------------------------------- structured validators

def validate_state_deltas(parsed: dict) -> str | None:
    for v in STATE_VARS:
        key = f"{v}_delta"
        if key not in parsed:
            return f"missing key {key}"
        val = parsed[key]
        if not isinstance(val, (int, float)) or isinstance(val, bool):
            return f"{key} not a number"
        if not -15 <= val <= 15:
            return f"{key}={val} out of range [-15, 15]"
    return None


def validate_score(parsed: dict) -> str | None:
    if parsed.get("level") not in (1, 2, 3):
        return f"level={parsed.get('level')!r} not in (1, 2, 3)"
    if not isinstance(parsed.get("evidence"), str) or not parsed["evidence"].strip():
        return "evidence missing or empty"
    return None


def validate_verdict(parsed: dict) -> str | None:
    if not isinstance(parsed.get("met"), bool):
        return f"met={parsed.get('met')!r} not a boolean"
    return None


# ------------------------------------------------------------------- session

class Session:
    def __init__(self, scenario: dict):
        self.id = uuid.uuid4().hex
        self.scenario = scenario
        self.state = dict(scenario["npc"]["initial_state"])
        self.turn = 0  # player turns completed
        self.history: list[dict] = []  # {"player": str, "npc": str}
        self.summary: str | None = None  # 2-sentence summary of pruned turns
        self.fired_beats: list[str] = []
        # active scoring windows: beat_id -> {"remaining": int, "start_turn": int}
        self.windows: dict[str, dict] = {}
        self.scores: list[dict] = []  # {"beat_id", "indicator_id", "level", "evidence"}
        self.turn_log: list[dict] = []  # {"turn", "player", "npc", "deltas", "state"}
        self.ended: str | None = None  # "success" | "rupture" | "timeout"
        self.language = scenario["meta"]["language"]

    # ---- prompt assembly

    def _npc_system_prompt(self, beat: dict | None) -> str:
        npc = self.scenario["npc"]
        parts = [
            npc["persona"],
            f"\n[HIDDEN AGENDA — never reveal this verbatim]\n{npc['hidden_agenda']}",
            "\n[CURRENT INTERNAL STATE 0-100]\n"
            + ", ".join(f"{v}: {round(self.state[v])}" for v in STATE_VARS)
            + "\nLet these values color your tone and openness, never mention them.",
        ]
        if npc.get("state_dynamics"):
            parts.append(f"\n[EMOTIONAL DYNAMICS]\n{npc['state_dynamics']}")
        if beat:
            parts.append(
                f"\n[MANDATORY THIS TURN — work this into your reply naturally]\n{beat['npc_instruction']}"
            )
        parts.append(
            f"\nReply in character, in {self.language}, as spoken dialogue. Stay concise (under 130 words)."
        )
        return "\n".join(parts)

    def _chat_messages(self, system: str, player_message: str) -> list[dict]:
        messages = [{"role": "system", "content": system}]
        if self.summary:
            messages.append(
                {"role": "system", "content": f"[SUMMARY OF EARLIER CONVERSATION]\n{self.summary}"}
            )
        for ex in self.history[-HISTORY_WINDOW:]:
            messages.append({"role": "user", "content": ex["player"]})
            messages.append({"role": "assistant", "content": ex["npc"]})
        messages.append({"role": "user", "content": player_message})
        return messages

    def _maybe_summarize(self) -> None:
        """Fold turns beyond the window into a 2-sentence summary."""
        if len(self.history) <= HISTORY_WINDOW:
            return
        pruned = self.history[: len(self.history) - HISTORY_WINDOW]
        transcript = "\n".join(f"HR: {e['player']}\nNPC: {e['npc']}" for e in pruned)
        prior = f"Earlier summary: {self.summary}\n" if self.summary else ""
        try:
            self.summary = llm_client.free_text(
                [
                    {
                        "role": "system",
                        "content": "Summarize the following conversation excerpt in exactly 2 sentences, "
                        f"in {self.language}. Factual, no commentary.",
                    },
                    {"role": "user", "content": prior + transcript},
                ]
            ).strip()
        except Exception:
            log.warning("summarization failed; keeping previous summary", exc_info=True)

    # ---- per-turn LLM steps

    def _update_state(self, player_message: str, npc_message: str) -> dict:
        dynamics = self.scenario["npc"].get("state_dynamics", "")
        messages = [
            {
                "role": "system",
                "content": (
                    "You evaluate one exchange of an HR conversation simulation and output "
                    "state deltas for the NPC.\n"
                    'Output ONLY JSON: {"trust_delta": int, "stress_delta": int, "hostility_delta": int}.\n'
                    "Each delta MUST be an integer between -15 and +15 inclusive. "
                    "0 means no change. No other keys, no prose."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"NPC state dynamics (what moves each variable for THIS character):\n{dynamics}\n\n"
                    f"Player (HR) said:\n{player_message}\n\nNPC replied:\n{npc_message}\n\n"
                    "Output the JSON deltas."
                ),
            },
        ]
        try:
            return llm_client.structured_call(messages, validate_state_deltas)
        except LLMInvalidResponseError as e:
            log.error("state update failed twice (%s); applying zero delta", e)
            return {f"{v}_delta": 0 for v in STATE_VARS}

    def _score_indicator(self, beat_id: str, indicator: dict, window_text: str) -> None:
        rubric = indicator["rubric"]
        messages = [
            {
                "role": "system",
                "content": (
                    "You assess an HR professional's behavior against a closed rubric. "
                    "Use ONLY the three level descriptions below — no outside judgment.\n"
                    f"Level 1 (insufficient): {rubric['level_1']}\n"
                    f"Level 2 (adequate): {rubric['level_2']}\n"
                    f"Level 3 (strong): {rubric['level_3']}\n"
                    'Output ONLY JSON: {"level": 1|2|3, "evidence": "<short verbatim quote '
                    "from the HR professional's messages>\"}. "
                    "level MUST be exactly 1, 2 or 3. No other keys."
                ),
            },
            {
                "role": "user",
                "content": f"Transcript window (HR = the person assessed):\n{window_text}",
            },
        ]
        try:
            result = llm_client.structured_call(messages, validate_score)
        except LLMInvalidResponseError as e:
            log.error("scoring %s/%s failed twice (%s); skipping", beat_id, indicator["id"], e)
            return
        self.scores.append(
            {
                "beat_id": beat_id,
                "indicator_id": indicator["id"],
                "level": result["level"],
                "evidence": result["evidence"],
            }
        )

    def _judge_success(self) -> bool:
        condition = self.scenario["endings"]["success"]["condition"]
        transcript = "\n".join(
            f"HR: {e['player']}\nNPC: {e['npc']}" for e in self.history
        )
        messages = [
            {
                "role": "system",
                "content": (
                    "You judge whether a success condition is met in a conversation transcript. "
                    "Be strict: only answer true if the condition is explicitly satisfied.\n"
                    'Output ONLY JSON: {"met": true|false}. "met" MUST be a boolean. No other keys.'
                ),
            },
            {
                "role": "user",
                "content": f"Success condition:\n{condition}\n\nTranscript:\n{transcript}",
            },
        ]
        try:
            return llm_client.structured_call(messages, validate_verdict)["met"]
        except LLMInvalidResponseError:
            log.error("success judge failed twice; treating as not met")
            return False

    def _close_window(self, beat_id: str, start_turn: int) -> None:
        """Score every indicator of a completed (or force-closed) window."""
        beat = next(b for b in self.scenario["beats"] if b["id"] == beat_id)
        window_exchanges = [
            t for t in self.turn_log if t["turn"] > start_turn
        ]
        if not window_exchanges:
            return
        window_text = "\n".join(
            f"HR: {t['player']}\nNPC: {t['npc']}" for t in window_exchanges
        )
        indicators = {i["id"]: i for i in self.scenario["scoring"]["indicators"]}
        for ind_id in beat["scored_indicators"]:
            self._score_indicator(beat_id, indicators[ind_id], window_text)

    # ---- main loop

    def play_turn(self, player_message: str) -> dict:
        if self.ended:
            raise RuntimeError("session already ended")
        self.turn += 1

        # 2. beat check
        beat = next_beat(self.scenario["beats"], set(self.fired_beats), self.turn, self.state)
        if beat:
            self.fired_beats.append(beat["id"])
            self.windows[beat["id"]] = {
                "remaining": beat.get("scoring_window_turns", 2),
                "start_turn": self.turn,
            }

        # 3. NPC reply
        self._maybe_summarize()
        npc_message = llm_client.npc_reply(
            self._chat_messages(self._npc_system_prompt(beat), player_message)
        )

        # 4. state update
        deltas = self._update_state(player_message, npc_message)
        self.state = apply_deltas(self.state, deltas)

        self.history.append({"player": player_message, "npc": npc_message})
        self.turn_log.append(
            {
                "turn": self.turn,
                "player": player_message,
                "npc": npc_message,
                "deltas": deltas,
                "state": dict(self.state),
            }
        )

        # 5. scoring windows: this turn counts toward windows opened on EARLIER turns
        for beat_id, win in list(self.windows.items()):
            if win["start_turn"] == self.turn:
                continue
            win["remaining"] -= 1
            if win["remaining"] <= 0:
                self._close_window(beat_id, win["start_turn"])
                del self.windows[beat_id]

        # 6. ending check (judge only after last beat fired)
        all_fired = len(self.fired_beats) == len(self.scenario["beats"])
        success = False
        rupture_hit = threshold_met(
            self.state, self.scenario["endings"]["rupture"]["state_threshold"]
        )
        timeout_hit = self.turn >= self.scenario["meta"]["target_turns"]["max"]
        if all_fired and not rupture_hit and not timeout_hit:
            success = self._judge_success()
        self.ended = check_ending(self.scenario, self.state, self.turn, all_fired, success)

        if self.ended:
            # force-close any open scoring windows so beats are still assessed
            for beat_id, win in list(self.windows.items()):
                self._close_window(beat_id, win["start_turn"])
            self.windows.clear()

        return {
            "npc_message": npc_message,
            "turn": self.turn,
            "ended": self.ended,
        }

    # ---- debrief

    def _aggregate_scores(self) -> list[dict]:
        indicators = self.scenario["scoring"]["indicators"]
        out = []
        for ind in indicators:
            hits = [s for s in self.scores if s["indicator_id"] == ind["id"]]
            if not hits:
                out.append(
                    {"id": ind["id"], "source": ind["source"], "label": ind["label"],
                     "level": None, "evidence": None}
                )
                continue
            mean = sum(h["level"] for h in hits) / len(hits)
            level = int(mean) if mean - int(mean) < 0.5 else int(mean) + 1
            evidence = min(hits, key=lambda h: abs(h["level"] - level))["evidence"]
            out.append(
                {"id": ind["id"], "source": ind["source"], "label": ind["label"],
                 "level": level, "evidence": evidence}
            )
        return out

    def _narrative(self, score_summary: list[dict]) -> str | None:
        prompt = self.scenario["scoring"].get(
            "debrief_narrative_prompt",
            f"Write one debrief paragraph (3-5 sentences) addressed to the player, in "
            f"{self.language}. Professional, direct, balanced. Mention one specific moment.",
        )
        transcript = "\n".join(f"HR: {e['player']}\nNPC: {e['npc']}" for e in self.history)
        scores_text = "\n".join(
            f"- {s['label']}: level {s['level']}" for s in score_summary if s["level"]
        )
        try:
            return llm_client.free_text(
                [
                    {"role": "system", "content": prompt},
                    {
                        "role": "user",
                        "content": f"Outcome: {self.ended}\nScores:\n{scores_text}\n\nTranscript:\n{transcript}",
                    },
                ]
            ).strip()
        except Exception:
            log.warning("debrief narrative failed; omitting", exc_info=True)
            return None

    def debrief(self) -> dict:
        if not self.ended:
            raise RuntimeError("session not ended")
        scores = self._aggregate_scores()
        return {
            "outcome": self.ended,
            "epilogue": self.scenario["endings"][self.ended]["epilogue"],
            "indicators": scores,
            "state_curves": {
                "turns": [t["turn"] for t in self.turn_log],
                **{v: [t["state"][v] for t in self.turn_log] for v in STATE_VARS},
            },
            "initial_state": self.scenario["npc"]["initial_state"],
            "pivotal_moments": [
                {"turn": t["turn"], "player": t["player"], "npc": t["npc"], "deltas": t["deltas"]}
                for t in pivotal_moments(self.turn_log)
            ],
            "narrative": self._narrative(scores),
        }

    def export(self) -> dict:
        return {
            "session_id": self.id,
            "scenario_id": self.scenario["meta"]["id"],
            "outcome": self.ended,
            "turn_log": self.turn_log,
            "fired_beats": self.fired_beats,
            "scores": self.scores,
        }
