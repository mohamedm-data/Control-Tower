"""
test_agents.py - Run the 4 agents in the terminal, without the web page.

Usage (with LM Studio running and a model loaded):
    python test_agents.py           # run once, print every agent's JSON
    python test_agents.py --save    # same, and save it to runs/last_run.json

This test skips the artificial pauses, so it runs as fast as the model allows.
"""

import json
import sys

from agents import run_pipeline


def main() -> None:
    save = "--save" in sys.argv
    for event in run_pipeline(pauses=False, save=save):
        kind = event["type"]

        if kind == "mission_start":
            print(f"Model: {event['model']}   (risk threshold: {event['threshold']})")

        elif kind == "agent_start":
            print(f"\n=== {event['agent'].upper()} is working... (t = {event['t']}s)")

        elif kind == "agent_done":
            print(f"--- {event['agent'].upper()} done at t = {event['t']}s   "
                  f"source: {event['source']}   tries: {event['attempts']}")
            if event.get("error"):
                print(f"    last error: {event['error']}")
            print(json.dumps(event["result"], indent=2))

        elif kind == "error":
            print(f"\nERROR: {event['message']}")

        elif kind == "mission_complete":
            note = "saved to runs/last_run.json" if event["saved"] else "not saved"
            print(f"\n=== Mission complete in {event['t']}s ({note})")


if __name__ == "__main__":
    main()
