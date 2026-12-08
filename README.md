# Control Tower

**Applications of AI · Final Project**
By Mohamed Mohamed and Yusuf Ali

A crew of 4 AI agents runs an airport's afternoon departures while the class
watches. Press **Start**, and for just under 2 minutes the agents work in a relay,
each one handing its JSON to the next:

| # | Agent | Job | Hands on |
|---|-------|-----|----------|
| 1 | **RADA** (radar station) | Cleans the messy radar feed in `data/flights.json` | `{"flights": [...]}` |
| 2 | **NIMBUS** (delay forecaster) | Risk score 0-100, status, delay minutes and a reason for every flight | `{"predictions": [...]}` |
| 3 | **GATSBY** (gate desk) | Moves only flights with risk **≥ 70** to a free gate | `{"gate_changes": [...]}` |
| 4 | **ECHO** (announcer booth) | Writes a friendly announcement for every changed flight | `{"announcements": [...]}` |

Everything runs on your laptop with a local model in LM Studio. It's based on
Lab 08b (the resume matcher). It uses the same `lmstudio_chat()` helper, one
system prompt per agent, JSON handoffs, `extract_json_object()`, and a
threshold gate.

---

## How to run it

### 1. Install (one time)

You need Python 3.10 or newer. Download the project and set it up:

```bash
git clone https://github.com/mohamedm-data/Control-Tower.git
cd Control-Tower
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Start LM Studio

1. Open **LM Studio**.
2. Load a chat/instruct model. This project was tested with `mistral-7b-instruct-v0.2`.
3. Go to the **Developer** tab and start the local server. It should say `http://localhost:1234`.

The app picks the first loaded chat model automatically. Embedding models are skipped.

### 3. (Optional) Test the agents in the terminal

```bash
python test_agents.py
```

This prints each agent's JSON. It runs with no pauses, so it takes about 25
seconds. Add `--save` to also save the run for replay mode.

### 4. Run the server

```bash
python server.py
```

Leave this terminal open. It also prints what the agents are doing, including retries.

### 5. Open the page

Go to **http://localhost:8000** and press **Start**.

Each fully successful live run is saved to `runs/last_run.json`.

### 6. Replay mode (your backup for the demo)

Go to **http://localhost:8000/?replay=1** and press **Start**.

Replay mode plays the last saved run with the same timing and animations, and
**never calls the model**. LM Studio doesn't even need to be open. The top-right
tag says `REPLAY · saved <date>` so you always know which mode you're in.

> **Before class:** do one live run at home so `runs/last_run.json` holds a good
> run. A saved run is already included.

---

## What if the model misbehaves during the live demo?

Each agent gets **two tries**:

1. The model answers, and the code parses the JSON and checks the rules (see below).
2. If the answer is bad, the agent asks again and tells the model what was wrong.
3. If the second try also fails (or LM Studio isn't running), the agent uses its
   answer from `runs/last_run.json` instead of crashing. Its station shows a
   yellow **BACKUP DATA** tag, so the class can see what happened.

A run that used backup data is never saved over your good run.

---

## Files

```
Control-Tower/
├── agents.py          # the 4 agents: prompts, model calls, checks, retry/backup, the relay
├── server.py          # Flask web server: serves the page, streams events, replay mode
├── test_agents.py     # run the agents in the terminal, no web page
├── data/flights.json  # 6 made-up CA flights (messy on purpose) + the gate list
├── runs/last_run.json # the last fully successful run (used by replay + backup)
├── static/
│   ├── index.html     # the room: windows, 4 stations, departures board, caption bar
│   ├── style.css      # the look and every animation
│   ├── app.js         # plays the events from the server as animations
│   └── fonts/         # B612 + B612 Mono (Airbus cockpit font), Chakra Petch, Barlow (free, OFL licence files included)
└── requirements.txt   # flask, requests
```

## How it works (for explaining to the class)

**1. The relay (`agents.py`, `run_pipeline`).** It runs RADA → NIMBUS → GATSBY → ECHO
in order. Each agent is one function, and each follows the lab's pattern:
build a prompt → `lmstudio_chat(SYSTEM_PROMPT, user_prompt)` →
`extract_json_object()` → check the answer.

**2. Guardrails.** Every system prompt says *"Do not invent flights, gates,
cities, or facts that are not in the input."* Small models still slip, so the
code also checks each answer:
- **RADA:** every flight from the feed is there, nothing extra, and the times, gates and cities match the feed.
- **NIMBUS:** exactly one prediction per known flight. Scores are clamped to 0-100.
- **GATSBY:** the new gate exists, is different from the old one, and is actually free (no two flights hold the same gate at overlapping times). The `why` must name the flight it would have clashed with.
- **ECHO:** one announcement per changed flight. It mentions the new gate and no gates that aren't in the input.

**3. Threshold gate.** In the lab, the tailor agent only ran if the match
score was ≥ 75. Here, GATSBY only handles flights with `risk_score >= 70`
(`RISK_THRESHOLD` in `agents.py`). If no flight reaches 70, GATSBY and ECHO
are skipped.

**4. The rigged data.** `data/flights.json` has thunderstorms with a ground
stop in Chicago and heavy snow in Boston. Those flights get delayed. The delay
makes them overlap the next flight at the same gate (CA 214 vs CA 330 at B4,
CA 305 vs CA 412 at B6), so GATSBY must move them. Seattle has light rain:
some risk, but below 70, so it keeps its gate.

**5. Live streaming (`server.py`).** The page opens `/api/run` with
Server-Sent Events. `run_pipeline()` *yields* an event each time something
happens (`mission_start`, `agent_start`, `agent_done` with the JSON,
`mission_complete`), and Flask sends each one to the browser right away.
Open DevTools → Console during a run to see each event's raw JSON.

**6. Pacing.** Even a fast model gets short pauses so the audience can follow:
- `MIN_WORK_SECONDS` and `HANDOFF_PAUSE_SECONDS` in `agents.py`
- the `TIMING` settings at the top of `static/app.js`

The page plays events from a queue, one animation at a time. To make the
whole show slower or faster, change the numbers in `TIMING`.

**7. Replay.** Every event has a `t` (seconds since the start). Replay reads
`runs/last_run.json` and sends the same events at the same `t`, so the page
can't tell the difference.

## Troubleshooting

- **"Could not reach LM Studio"** in the terminal: start the LM Studio server (step 2), or use replay mode.
- **Port 8000 already in use:** stop the other program, or change `port=8000` at the bottom of `server.py`.
- **The page looks small or big:** the scene scales to fit the window. Use full screen (Ctrl+Cmd+F on a Mac) on the projector.
- **Opening `static/index.html` directly doesn't work:** the page needs the server. Always go through `http://localhost:8000`.
- **Fonts look plain:** the fonts (B612 and B612 Mono for the board, Chakra Petch, Barlow) are bundled in `static/fonts/`, so no internet is needed. If they look wrong, check that this folder came along when you copied the project.
