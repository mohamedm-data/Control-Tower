# Control Tower

**Applications of AI · Final Project**
By Mohamed Mohamed and Yusuf Ali

Four AI agents run an airport's afternoon departures while you watch. They check
six flights leaving Denver, move the ones delayed by storms to free gates, and
announce the changes. Everything runs on a local model in LM Studio.

![The Control Tower website during a run](docs/screenshot.png)

**Slides:** [docs/Control-Tower-slides.pdf](docs/Control-Tower-slides.pdf)

## The agents

The agents work in order, and each one passes its answer to the next as JSON.

| Agent | Job |
|-------|-----|
| **RADA** | Reads the messy flight list in `data/flights.json` and cleans it up |
| **NIMBUS** | Checks the weather and gives each flight a delay risk from 0 to 100 |
| **GATSBY** | Moves each flight with a risk of 70 or more to a free gate |
| **ECHO** | Writes a passenger announcement for each gate change |

## How to run it

You need Python 3.10 or newer and [LM Studio](https://lmstudio.ai).

1. Download and install:
   ```bash
   git clone https://github.com/mohamedm-data/Control-Tower.git
   cd Control-Tower
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
2. In LM Studio, load a chat model (we used `mistral-7b-instruct-v0.2`), then
   start the local server on the **Developer** tab (`http://localhost:1234`).
3. Start the app:
   ```bash
   python server.py
   ```
4. Open http://localhost:8000 and press **Start**. A run takes just under 2 minutes.

**No model?** Open http://localhost:8000/?replay=1 instead. It plays the saved run
in `runs/last_run.json`, and LM Studio doesn't need to be open.

## How it works

- **Same pattern as Lab 08b.** Each agent has its own system prompt and follows
  the same steps: build the prompt, call the model with `lmstudio_chat()`, read
  the JSON with `extract_json_object()`, then check the answer.
- **Threshold gate.** Only flights with a risk of 70 or more (`RISK_THRESHOLD`
  in `agents.py`) go on to GATSBY. If none reach 70, GATSBY and ECHO have
  nothing to do.
- **Checks in code.** The code checks every answer. For example, GATSBY's new
  gate must exist, be different from the old one, and be free for the hour
  before the flight leaves. A bad answer gets one retry, with the error added to
  the prompt. If that fails too, the agent uses its answer from the last saved run.
- **Live website.** `server.py` (Flask) sends each agent's answer to the page as
  soon as it's ready, and `static/app.js` animates it.

## Files

```
agents.py           the four agents: prompts, model calls, checks, retry and backup
server.py           Flask server: serves the page, streams the run, replay mode
test_agents.py      runs the agents in the terminal, without the website
data/flights.json   the six flights, their weather, and the gates (written by us)
runs/last_run.json  the last good run, used by replay mode and as the backup
static/             the website: index.html, style.css, app.js, fonts
docs/               the slides (PDF) and a screenshot
```

The fonts in `static/fonts/` are free under the SIL Open Font License. Their
licence files are in the same folder.
