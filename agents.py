"""
agents.py - The 4 Control Tower agents.

Built on the pattern from Lab 08b (Multi-Agent Resume Matcher):
  * lmstudio_chat()        -> one HTTP call to the local model running in LM Studio
  * one SYSTEM prompt per agent
  * agents hand JSON to each other, like a relay
  * extract_json_object()  -> turns the model's reply into a Python dict
  * a threshold gate       -> the lab only tailored a resume if match_score >= 75;
                              here GATSBY only moves flights with risk_score >= 70

The relay:
  RADA (radar)  ->  NIMBUS (delay forecast)  ->  GATSBY (gate desk)  ->  ECHO (announcer)

run_pipeline() runs all 4 agents in order and "yields" one event at a time
(agent started, agent finished + its JSON, ...). server.py streams those
events to the web page, and test_agents.py prints them in the terminal.
"""

from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Tuple

import requests


# ---------------------------------------------------------------------------
# 1. Settings
# ---------------------------------------------------------------------------

BASE_DIR = Path(__file__).parent
FLIGHTS_FILE = BASE_DIR / "data" / "flights.json"
LAST_RUN_FILE = BASE_DIR / "runs" / "last_run.json"

# Same LM Studio settings as the lab (Cell 2). setdefault() lets you override
# them from the terminal, e.g.  OPENAI_BASE_URL=http://other-pc:1234/v1
os.environ.setdefault("OPENAI_BASE_URL", "http://localhost:1234/v1")
os.environ.setdefault("OPENAI_API_KEY", "lmstudio-key")  # LM Studio accepts any non-empty key

RISK_THRESHOLD = 70        # GATSBY only moves flights with risk_score >= this
GATE_HOLD_MINUTES = 60     # a flight holds its gate for the hour before it departs

# Artificial pauses so the audience can follow, even when the model is fast.
MIN_WORK_SECONDS = 2.5     # every agent "works" for at least this long
HANDOFF_PAUSE_SECONDS = 1.0  # short pause each time JSON is handed to the next agent


class AgentError(Exception):
    """The model answered, but we can't use the answer (bad JSON or a broken rule)."""


class PipelineError(Exception):
    """An agent failed twice AND there is no saved run to fall back on."""


# ---------------------------------------------------------------------------
# 2. Talking to LM Studio (from the lab)
# ---------------------------------------------------------------------------

def detect_model() -> str:
    """Ask LM Studio which models are loaded and pick the first chat model (lab Cell 2).

    Small change from the lab: we skip embedding models (their id contains
    "embed"), because they can't chat. LM Studio often has one loaded too.
    """
    models_url = f"{os.environ['OPENAI_BASE_URL'].rstrip('/')}/models"
    resp = requests.get(models_url, timeout=10)
    resp.raise_for_status()

    model_ids = [item.get("id") for item in resp.json().get("data", []) if item.get("id")]
    chat_models = [m for m in model_ids if "embed" not in m.lower()]
    if not chat_models:
        raise RuntimeError("LM Studio is running, but no chat model is loaded. Load a chat/instruct model first.")

    os.environ["MODEL"] = chat_models[0]
    return chat_models[0]


def lmstudio_chat(system_prompt: str, user_prompt: str, temperature: float = 0.2, max_tokens: int = 1200) -> str:
    """Direct OpenAI-compatible HTTP call to LM Studio (copied from the lab, Cell 3)."""
    url = f"{os.environ['OPENAI_BASE_URL'].rstrip('/')}/chat/completions"
    headers = {
        "Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}",
        "Content-Type": "application/json",
    }

    model_name = os.environ.get("MODEL", "").strip()
    if not model_name:
        raise RuntimeError("No MODEL is set. Start LM Studio, load a model, and try again.")

    payload = {
        "model": model_name,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
        # Some models (e.g. Mistral instruct) don't accept a "system" role, so,
        # like the lab, we fold the system instructions into one user message.
        "messages": [
            {
                "role": "user",
                "content": (
                    "SYSTEM INSTRUCTIONS:\n"
                    f"{system_prompt.strip()}\n\n"
                    "USER INPUT:\n"
                    f"{user_prompt.strip()}"
                ),
            }
        ],
    }

    resp = requests.post(url, headers=headers, json=payload, timeout=180)
    if not resp.ok:
        raise RuntimeError(
            "LM Studio chat completion failed.\n"
            f"Status: {resp.status_code}\nModel sent: {model_name}\n"
            f"Response body:\n{resp.text[:2000]}"
        )
    return resp.json()["choices"][0]["message"]["content"]


# ---------------------------------------------------------------------------
# 3. JSON helpers (from the lab)
# ---------------------------------------------------------------------------

def extract_json_object(text: str) -> Dict[str, Any]:
    """Best-effort JSON parser for model outputs (copied from the lab)."""
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?", "", text).strip()
        text = re.sub(r"```$", "", text).strip()
    try:
        return json.loads(text)
    except Exception:
        pass

    match = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if match:
        try:
            return json.loads(match.group(0))
        except Exception:
            pass
    return {"raw_text": text}


def clamp_score(value: Any) -> int:
    """Turn anything into a whole number from 0 to 100 (copied from the lab)."""
    try:
        score = int(round(float(value)))
    except Exception:
        return 0
    return max(0, min(100, score))


def get_list(reply: str, key: str) -> List[Dict[str, Any]]:
    """Parse the model's reply and return the list stored under `key`.

    If the JSON is broken or the list is missing, raise AgentError so the
    agent gets one retry.
    """
    data = extract_json_object(reply)
    items = data.get(key) if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise AgentError(f'The reply was not valid JSON with a "{key}" list.')
    return [item for item in items if isinstance(item, dict)]


# ---------------------------------------------------------------------------
# 4. Small helpers for flight codes, gates and times
# ---------------------------------------------------------------------------

def flight_key(code: Any) -> str:
    """'ca-214', 'CA 214', 'Ca214' -> 'CA214', so we can compare flight codes."""
    return re.sub(r"[^A-Z0-9]", "", str(code).upper())


def nice_flight(code: Any) -> str:
    """'CA214' -> 'CA 214' (airline code, space, number)."""
    key = flight_key(code)
    return f"{key[:2]} {key[2:]}"


def gate_code(text: Any) -> str:
    """'gate b4', 'Gate B4', 'b4' -> 'B4'."""
    return re.sub(r"^GATE\s*", "", str(text).strip().upper())


def to_minutes(text: Any) -> int | None:
    """'14:10', '2:10pm', '2:10 PM' -> minutes after midnight (850). None if unreadable."""
    match = re.match(r"^\s*(\d{1,2}):(\d{2})\s*([ap])?\.?\s*m?\.?\s*$", str(text).lower())
    if not match:
        return None
    hours, minutes, am_pm = int(match[1]), int(match[2]), match[3]
    if am_pm:
        hours = hours % 12 + (12 if am_pm == "p" else 0)
    return hours * 60 + minutes


def to_hhmm(minutes: int) -> str:
    """850 -> '14:10' (24-hour clock, like a departures board)."""
    return f"{(minutes // 60) % 24:02d}:{minutes % 60:02d}"


def to_12h(minutes: int) -> str:
    """850 -> '2:10 PM' (friendlier for passenger announcements)."""
    hours = (minutes // 60) % 24
    return f"{hours % 12 or 12}:{minutes % 60:02d} {'PM' if hours >= 12 else 'AM'}"


def retry_note(feedback: str) -> str:
    """Extra text added to the prompt on the second try, saying what went wrong."""
    if not feedback:
        return ""
    return (
        "\n\nIMPORTANT: your previous answer was rejected because: "
        f"{feedback}\nFix this and return ONLY valid JSON."
    )


# ---------------------------------------------------------------------------
# 5. The four system prompts (one per agent, like the lab)
# ---------------------------------------------------------------------------

GUARDRAIL = "Do not invent flights, gates, cities, or facts that are not in the input."

RADA_SYSTEM = f"""
You are Agent 1: RADA, the radar station in an airport control tower.
You receive a messy raw radar feed of departing flights. Clean it into tidy flight records.
Rules:
- Keep every flight in the feed. Do not add, drop, or merge flights.
- "flight": airline code, one space, number, uppercase. Example: "ca-777" becomes "CA 777".
- "from" and "to": city name only, in Title Case. Example: "NEW YORK" becomes "New York".
- "departure": 24-hour time HH:MM. Example: "9:45pm" becomes "21:45".
- "gate": the gate code only, uppercase. Example: "gate c9" becomes "C9".
- "weather": one tidy sentence with the same facts as the feed. Fix the formatting only.
- {GUARDRAIL}
Return ONLY valid JSON with this schema:
{{
  "flights": [
    {{"flight": "string", "from": "string", "to": "string", "departure": "HH:MM", "gate": "string", "weather": "string"}}
  ]
}}
"""

NIMBUS_SYSTEM = f"""
You are Agent 2: NIMBUS, the delay forecaster in an airport control tower.
For EACH flight in the input, predict if it will leave on time, using ONLY the weather and data given.
Scoring guidance for risk_score:
- 70-100: severe weather (thunderstorms, lightning, heavy snow, ice, ground stop). status "Delayed", delay_minutes 30-120.
- 40-69: moderate weather (rain, strong wind, low clouds). Usually "On time", delay_minutes 0-15.
- 0-39: calm or clear weather. status "On time", delay_minutes 0.
Rules:
- Exactly one prediction per input flight, using the same flight codes. No extra flights.
- "reason": ONE full sentence (10 to 20 words) based only on the input weather for that city.
- {GUARDRAIL}
Return ONLY valid JSON with this schema:
{{
  "predictions": [
    {{"flight": "string", "risk_score": 0, "status": "On time or Delayed", "delay_minutes": 0, "reason": "string"}}
  ]
}}
"""

GATSBY_SYSTEM = f"""
You are Agent 3: GATSBY, the gate desk in an airport control tower.
The input lists flights with a delay risk of {RISK_THRESHOLD} or higher. Each of them must move to a new gate.
Gate rule: a flight holds its gate for the {GATE_HOLD_MINUTES} minutes before it departs.
Two flights may never hold the same gate at overlapping times.
For each flight:
- Pick a new gate from the gate list that is free during the flight's new busy window.
- Never pick the flight's current gate.
- Never give two of these flights the same new gate.
- "why": ONE short sentence explaining the move, using only facts from the input. Mention the weather, and if
  "would_clash_at_current_gate_with" is not empty, name that flight. Example: "Snow delays CA 999, so it would clash with CA 998 at C2."
- {GUARDRAIL}
Return ONLY valid JSON with this schema:
{{
  "gate_changes": [
    {{"flight": "string", "old_gate": "string", "new_gate": "string", "why": "string"}}
  ]
}}
"""

ECHO_SYSTEM = f"""
You are Agent 4: ECHO, the announcer in an airport control tower.
Write one short, friendly, calm passenger announcement for each changed flight in the input.
Each announcement:
- 1 or 2 sentences, under 40 words.
- Mentions the flight number, the destination city, the NEW gate, and the new estimated departure time.
- Briefly apologizes for the delay.
- {GUARDRAIL} No meal vouchers, no other gates, no reasons that are not in the input.
Return ONLY valid JSON with this schema:
{{
  "announcements": [
    {{"flight": "string", "text": "string"}}
  ]
}}
"""


# ---------------------------------------------------------------------------
# 6. The four agents
#    Each one: build the user prompt -> ask the model -> check the answer.
#    `feedback` is empty on the first try, and holds the error on the retry.
# ---------------------------------------------------------------------------

FLIGHT_FIELDS = ["flight", "from", "to", "departure", "gate", "weather"]


def agent_1_rada(raw: Dict[str, Any], feedback: str = "") -> Dict[str, Any]:
    """RADA: messy radar feed -> clean flight records."""
    user = "Raw radar feed JSON:\n" + json.dumps(raw["radar_feed"], indent=2) + retry_note(feedback)
    flights = get_list(lmstudio_chat(RADA_SYSTEM, user), "flights")
    return {"flights": check_rada(flights, raw)}


def check_rada(flights: List[Dict[str, Any]], raw: Dict[str, Any]) -> List[Dict[str, str]]:
    """Guardrail: every clean record must match the raw feed. Nothing invented, nothing lost."""
    feed = {flight_key(row["flt"]): row for row in raw["radar_feed"]}
    clean: List[Dict[str, str]] = []

    for record in flights:
        key = flight_key(record.get("flight"))
        if key not in feed or any(flight_key(c["flight"]) == key for c in clean):
            continue  # drop invented or duplicate flights
        source = feed[key]
        r = {field: str(record.get(field, "")).strip() for field in FLIGHT_FIELDS}
        name = nice_flight(key)

        if to_minutes(r["departure"]) != to_minutes(source["dep_time"]):
            raise AgentError(f'{name}: departure must be {to_hhmm(to_minutes(source["dep_time"]))}, not "{r["departure"]}".')
        if gate_code(r["gate"]) != gate_code(source["gate"]):
            raise AgentError(f'{name}: gate must be {gate_code(source["gate"])}, not "{r["gate"]}".')
        if source["dest"].strip().lower() not in r["to"].lower():
            raise AgentError(f'{name}: "to" must be {source["dest"].strip().title()}, not "{r["to"]}".')
        if source["origin"].strip().lower() not in r["from"].lower():
            raise AgentError(f'{name}: "from" must be {source["origin"].strip().title()}, not "{r["from"]}".')
        if not r["weather"]:
            raise AgentError(f"{name}: weather is empty.")

        # Safety net: exact formats for the board (the facts were checked above).
        r["flight"] = name
        r["departure"] = to_hhmm(to_minutes(r["departure"]))
        r["gate"] = gate_code(r["gate"])
        clean.append(r)

    missing = [nice_flight(k) for k in feed if not any(flight_key(c["flight"]) == k for c in clean)]
    if missing:
        raise AgentError(f"These flights are missing: {', '.join(missing)}. Keep every flight.")
    return clean


def agent_2_nimbus(flights: List[Dict[str, str]], feedback: str = "") -> Dict[str, Any]:
    """NIMBUS: clean flights -> delay prediction for each flight."""
    user = "Clean flight records JSON (from RADA):\n" + json.dumps({"flights": flights}, indent=2) + retry_note(feedback)
    predictions = get_list(lmstudio_chat(NIMBUS_SYSTEM, user, max_tokens=1500), "predictions")
    return {"predictions": check_nimbus(predictions, flights)}


def check_nimbus(predictions: List[Dict[str, Any]], flights: List[Dict[str, str]]) -> List[Dict[str, Any]]:
    """Guardrail: exactly one sensible prediction per known flight."""
    by_key = {flight_key(p.get("flight")): p for p in predictions}
    clean = []
    for flight in flights:  # loop over OUR flights, so invented ones are ignored
        p = by_key.get(flight_key(flight["flight"]))
        if p is None:
            raise AgentError(f'No prediction for {flight["flight"]}. Give one prediction per flight.')
        reason = str(p.get("reason", "")).strip()
        if not reason:
            raise AgentError(f'{flight["flight"]}: the reason is empty.')

        status = "Delayed" if "delay" in str(p.get("status", "")).lower() else "On time"
        try:
            delay = max(0, min(300, int(round(float(p.get("delay_minutes", 0))))))
        except Exception:
            delay = 0
        if status == "On time":
            delay = 0  # keep status and minutes consistent

        clean.append({
            "flight": flight["flight"],
            "risk_score": clamp_score(p.get("risk_score")),
            "status": status,
            "delay_minutes": delay,
            "reason": reason,
        })
    return clean


def gate_windows(flights: List[Dict[str, str]], predictions: List[Dict[str, Any]]) -> Dict[str, Tuple[int, int]]:
    """When does each flight hold its gate? The hour before its (estimated) departure.

    Returns {"CA214": (start_minute, end_minute), ...}
    """
    delays = {flight_key(p["flight"]): p["delay_minutes"] for p in predictions}
    windows = {}
    for f in flights:
        key = flight_key(f["flight"])
        departs = to_minutes(f["departure"]) + delays.get(key, 0)
        windows[key] = (departs - GATE_HOLD_MINUTES, departs)
    return windows


def clashes_at_current_gate(key: str, by_key: Dict[str, Dict[str, str]],
                            windows: Dict[str, Tuple[int, int]]) -> List[str]:
    """Other flights that would overlap flight `key` if it stayed at its current gate."""
    start, end = windows[key]
    return [
        other for other, f in by_key.items()
        if other != key and f["gate"] == by_key[key]["gate"]
        and start < windows[other][1] and windows[other][0] < end
    ]


def agent_3_gatsby(raw: Dict[str, Any], flights: List[Dict[str, str]], predictions: List[Dict[str, Any]],
                   feedback: str = "") -> Dict[str, Any]:
    """GATSBY: risky flights (score >= threshold) -> new, free gates."""
    risky = [p for p in predictions if p["risk_score"] >= RISK_THRESHOLD]
    risky_keys = {flight_key(p["flight"]) for p in risky}
    by_key = {flight_key(f["flight"]): f for f in flights}
    windows = gate_windows(flights, predictions)

    def window_text(key: str) -> str:
        start, end = windows[key]
        return f"{to_hhmm(start)}-{to_hhmm(end)}"

    # The flights GATSBY must move, with their new busy window.
    to_move = []
    for p in risky:
        key = flight_key(p["flight"])
        to_move.append({
            "flight": p["flight"],
            "to": by_key[key]["to"],
            "current_gate": by_key[key]["gate"],
            "scheduled_departure": by_key[key]["departure"],
            "estimated_departure": to_hhmm(windows[key][1]),
            "will_hold_a_gate": window_text(key),
            "would_clash_at_current_gate_with": [
                f"{nice_flight(other)} ({window_text(other)})" for other in clashes_at_current_gate(key, by_key, windows)
            ],
            "risk_score": p["risk_score"],
            "forecast": p["reason"],
        })

    # Which gates are already busy, and when (flights that are NOT moving).
    busy = {gate: [] for gate in raw["gates"]}
    for key, f in by_key.items():
        if key not in risky_keys:
            busy.setdefault(f["gate"], []).append(f'{f["flight"]} holds it {window_text(key)}')

    user = (
        f"Gate list: {json.dumps(raw['gates'])}\n"
        f"Gate rule: {raw['gate_rule']}\n\n"
        f"Flights you must move (risk_score >= {RISK_THRESHOLD}):\n{json.dumps(to_move, indent=2)}\n\n"
        f"Gates already busy (flights that are NOT moving). An empty list means the gate is free all afternoon:\n"
        f"{json.dumps(busy, indent=2)}"
        + retry_note(feedback)
    )
    changes = get_list(lmstudio_chat(GATSBY_SYSTEM, user), "gate_changes")
    return {"gate_changes": check_gatsby(changes, risky, flights, windows, raw["gates"])}


def check_gatsby(changes: List[Dict[str, Any]], risky: List[Dict[str, Any]], flights: List[Dict[str, str]],
                 windows: Dict[str, Tuple[int, int]], gates: List[str]) -> List[Dict[str, str]]:
    """Guardrail: every risky flight moves to a real gate that is actually free."""
    by_key = {flight_key(f["flight"]): f for f in flights}
    final_gate = {key: f["gate"] for key, f in by_key.items()}  # where each flight ends up
    by_change = {flight_key(c.get("flight")): c for c in changes}
    clean = []

    for p in risky:  # loop over OUR risky flights, so invented ones are ignored
        key = flight_key(p["flight"])
        change = by_change.get(key)
        if change is None:
            raise AgentError(f'{p["flight"]} has risk {p["risk_score"]} and must get a new gate.')
        old_gate = by_key[key]["gate"]  # a known fact, taken from RADA, not from the model
        new_gate = gate_code(change.get("new_gate"))
        why = str(change.get("why", "")).strip()
        if new_gate not in gates:
            raise AgentError(f'{p["flight"]}: gate "{new_gate}" does not exist. Use one of {gates}.')
        if new_gate == old_gate:
            raise AgentError(f'{p["flight"]}: the new gate must be different from {old_gate}.')
        if not why:
            raise AgentError(f'{p["flight"]}: "why" is empty.')
        clashes = clashes_at_current_gate(key, by_key, windows)
        if clashes and not any(c in flight_key(why) for c in clashes):
            names = " or ".join(nice_flight(c) for c in clashes)
            raise AgentError(f'{p["flight"]}: "why" must name the flight it would clash with at {old_gate} ({names}).')
        final_gate[key] = new_gate
        clean.append({"flight": p["flight"], "old_gate": old_gate, "new_gate": new_gate, "why": why})

    # No two flights may hold the same gate at the same time.
    moved = {flight_key(c["flight"]) for c in clean}
    for a in moved:
        for b in by_key:
            if a == b or final_gate[a] != final_gate[b]:
                continue
            (a_start, a_end), (b_start, b_end) = windows[a], windows[b]
            if a_start < b_end and b_start < a_end:
                raise AgentError(
                    f"Gate {final_gate[a]} is not free: {nice_flight(a)} ({to_hhmm(a_start)}-{to_hhmm(a_end)}) "
                    f"and {nice_flight(b)} ({to_hhmm(b_start)}-{to_hhmm(b_end)}) would overlap. Pick another gate."
                )
    return clean


def agent_4_echo(flights: List[Dict[str, str]], predictions: List[Dict[str, Any]],
                 gate_changes: List[Dict[str, str]], feedback: str = "") -> Dict[str, Any]:
    """ECHO: gate changes -> friendly passenger announcements."""
    by_key = {flight_key(f["flight"]): f for f in flights}
    preds = {flight_key(p["flight"]): p for p in predictions}

    changed = []
    for c in gate_changes:
        key = flight_key(c["flight"])
        scheduled = to_minutes(by_key[key]["departure"])
        estimated = scheduled + preds[key]["delay_minutes"]
        changed.append({
            "flight": c["flight"],
            "to": by_key[key]["to"],
            "old_gate": c["old_gate"],
            "new_gate": c["new_gate"],
            "scheduled_departure": to_12h(scheduled),
            "estimated_departure": to_12h(estimated),
            "delay_minutes": preds[key]["delay_minutes"],
            "reason": preds[key]["reason"],
        })

    user = "Changed flights JSON:\n" + json.dumps(changed, indent=2) + retry_note(feedback)
    announcements = get_list(lmstudio_chat(ECHO_SYSTEM, user, temperature=0.4), "announcements")
    return {"announcements": check_echo(announcements, gate_changes)}


def check_echo(announcements: List[Dict[str, Any]], gate_changes: List[Dict[str, str]]) -> List[Dict[str, str]]:
    """Guardrail: one announcement per changed flight, naming the right gate and no other."""
    by_key = {flight_key(a.get("flight")): a for a in announcements}
    clean = []
    for c in gate_changes:
        a = by_key.get(flight_key(c["flight"]))
        text = str(a.get("text", "")).strip() if a else ""
        if not text:
            raise AgentError(f'No announcement for {c["flight"]}.')
        if c["new_gate"] not in text.upper():
            raise AgentError(f'The announcement for {c["flight"]} must mention the new gate {c["new_gate"]}.')
        mentioned = set(re.findall(r"\b([A-Z]\d{1,2})\b", text.upper()))
        invented = mentioned - {c["old_gate"], c["new_gate"]}
        if invented:
            raise AgentError(f'The announcement for {c["flight"]} mentions gates that are not in the input: {sorted(invented)}.')
        clean.append({"flight": c["flight"], "text": text})
    return clean


# ---------------------------------------------------------------------------
# 7. Retry once, then fall back to the last saved run
# ---------------------------------------------------------------------------

def run_with_retry(agent: str, ask: Callable[[str], Dict[str, Any]]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Ask an agent up to 2 times. If both tries fail, reuse its answer from runs/last_run.json.

    `ask` is a function that takes the feedback text and returns the agent's JSON.
    Returns (result, info). info["source"] is "model" or "backup".
    """
    feedback = ""
    for attempt in (1, 2):
        try:
            return ask(feedback), {"source": "model", "attempts": attempt}
        except Exception as error:  # bad JSON, broken rule, or LM Studio not reachable
            feedback = str(error)
            print(f"[{agent.upper()}] try {attempt} failed: {feedback}")

    backup = load_backup(agent)
    if backup is None:
        raise PipelineError(f"{agent.upper()} failed twice and there is no saved run to fall back on. Last error: {feedback}")
    print(f"[{agent.upper()}] using backup data from {LAST_RUN_FILE.name}")
    return backup, {"source": "backup", "attempts": 2, "error": feedback}


def load_last_run() -> Dict[str, Any] | None:
    """Read runs/last_run.json, or None if there isn't one yet."""
    try:
        return json.loads(LAST_RUN_FILE.read_text())
    except Exception:
        return None


def load_backup(agent: str) -> Dict[str, Any] | None:
    """Find what `agent` answered in the last saved run."""
    saved = load_last_run()
    for event in (saved or {}).get("events", []):
        if event.get("type") == "agent_done" and event.get("agent") == agent:
            return event["result"]
    return None


def save_run(events: List[Dict[str, Any]], model: str) -> None:
    """Save a fully successful run so replay mode (and the fallback) can use it."""
    LAST_RUN_FILE.parent.mkdir(exist_ok=True)
    data = {"saved_at": datetime.now().isoformat(timespec="seconds"), "model": model, "events": events}
    LAST_RUN_FILE.write_text(json.dumps(data, indent=2))


# ---------------------------------------------------------------------------
# 8. The relay: run all 4 agents in order, one event at a time
# ---------------------------------------------------------------------------

def run_pipeline(pauses: bool = True, save: bool = True) -> Iterator[Dict[str, Any]]:
    """Run RADA -> NIMBUS -> GATSBY -> ECHO and yield events as they happen.

    Every event has a "type" and "t" (seconds since the start). Replay mode
    uses "t" to play a saved run back with the same timing.
    """
    start = time.time()
    events: List[Dict[str, Any]] = []
    all_live = True  # stays True only if no agent needed backup data

    def event(kind: str, **fields: Any) -> Dict[str, Any]:
        ev = {"type": kind, "t": round(time.time() - start, 2), **fields}
        events.append(ev)
        return ev

    def finish_agent(agent: str, began: float, result: Dict[str, Any], info: Dict[str, Any]) -> Dict[str, Any]:
        nonlocal all_live
        if pauses:  # make the "working" animation last at least MIN_WORK_SECONDS
            time.sleep(max(0.0, MIN_WORK_SECONDS - (time.time() - began)))
        if info["source"] == "backup":
            all_live = False
        return event("agent_done", agent=agent, result=result, **info)

    def handoff() -> None:
        if pauses:
            time.sleep(HANDOFF_PAUSE_SECONDS)

    try:
        model = detect_model()
    except Exception as error:
        model = ""
        print(f"Could not reach LM Studio ({error}). Agents will fall back to saved data.")

    raw = json.loads(FLIGHTS_FILE.read_text())
    yield event("mission_start", mode="live", model=model or "not connected",
                threshold=RISK_THRESHOLD, airport=raw["airport"], gates=raw["gates"])

    try:
        # --- Agent 1: RADA cleans the radar feed ---------------------------
        yield event("agent_start", agent="rada")
        began = time.time()
        rada, info = run_with_retry("rada", lambda fb: agent_1_rada(raw, fb))
        yield finish_agent("rada", began, rada, info)
        handoff()

        # --- Agent 2: NIMBUS forecasts delays ------------------------------
        yield event("agent_start", agent="nimbus")
        began = time.time()
        nimbus, info = run_with_retry("nimbus", lambda fb: agent_2_nimbus(rada["flights"], fb))
        yield finish_agent("nimbus", began, nimbus, info)
        handoff()

        # --- Agent 3: GATSBY moves risky flights (threshold gate) ----------
        yield event("agent_start", agent="gatsby")
        began = time.time()
        risky = [p for p in nimbus["predictions"] if p["risk_score"] >= RISK_THRESHOLD]
        if risky:
            gatsby, info = run_with_retry(
                "gatsby", lambda fb: agent_3_gatsby(raw, rada["flights"], nimbus["predictions"], fb))
        else:  # like the lab's "Tailoring skipped": nothing above the threshold
            gatsby, info = {"gate_changes": []}, {"source": "skipped", "attempts": 0}
        yield finish_agent("gatsby", began, gatsby, info)
        handoff()

        # --- Agent 4: ECHO writes announcements ----------------------------
        yield event("agent_start", agent="echo")
        began = time.time()
        if gatsby["gate_changes"]:
            echo, info = run_with_retry(
                "echo", lambda fb: agent_4_echo(rada["flights"], nimbus["predictions"], gatsby["gate_changes"], fb))
        else:
            echo, info = {"announcements": []}, {"source": "skipped", "attempts": 0}
        yield finish_agent("echo", began, echo, info)

    except PipelineError as error:
        yield event("error", message=str(error))
        return

    # Save only runs where every agent answered live (never overwrite a good run with backup data).
    should_save = save and all_live and bool(model)
    done = event("mission_complete", saved=should_save)
    if should_save:
        save_run(events, model)
    yield done
