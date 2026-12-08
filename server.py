"""
server.py - A tiny Flask web server for the Control Tower.

  http://localhost:8000/            -> the control room page (live run)
  http://localhost:8000/?replay=1   -> the same page, playing the last saved run

The page opens /api/run and receives events with Server-Sent Events (SSE):
a long-lived HTTP response where the server writes one line per event,
as soon as it happens. That is what lets the animations play live.
"""

import json
import time
from typing import Any, Dict, Iterator

from flask import Flask, Response, request, send_from_directory

from agents import LAST_RUN_FILE, load_last_run, run_pipeline

# static_url_path="" serves static/style.css as /style.css, static/app.js as /app.js
app = Flask(__name__, static_folder="static", static_url_path="")


@app.route("/")
def home():
    return send_from_directory("static", "index.html")


@app.route("/api/run")
def api_run():
    """Stream the mission to the page: live (calls the model) or replay (no model)."""
    replay = request.args.get("replay") == "1"
    events = replay_saved_run() if replay else run_pipeline()
    return Response(
        as_sse(events),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def as_sse(events: Iterator[Dict[str, Any]]) -> Iterator[str]:
    """Turn each event (a dict) into one SSE message: 'data: {...json...}' + blank line."""
    for event in events:
        yield f"data: {json.dumps(event)}\n\n"


def replay_saved_run() -> Iterator[Dict[str, Any]]:
    """Play runs/last_run.json back with the same timing, without calling the model."""
    saved = load_last_run()
    if not saved:
        yield {"type": "error", "t": 0, "message": f"No saved run yet ({LAST_RUN_FILE.name}). Do one live run first."}
        return

    start = time.time()
    for event in saved["events"]:
        # Wait until this event's original moment ("t" seconds after the start).
        time.sleep(max(0.0, event["t"] - (time.time() - start)))
        event = dict(event)
        if event["type"] == "mission_start":
            event["mode"] = "replay"
            event["saved_at"] = saved.get("saved_at", "")
        if event["type"] == "mission_complete":
            event["saved"] = False  # a replay never re-saves
        yield event


if __name__ == "__main__":
    print("\n  Control Tower is running:")
    print("    Live run:  http://localhost:8000")
    print("    Replay:    http://localhost:8000/?replay=1\n")
    app.run(host="127.0.0.1", port=8000, debug=False, threaded=True)
