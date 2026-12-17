"""The fake chat: replays a recorded event script with realistic delays.

Tonight's stand-in for the agent. A script names the words that trigger it and
the events to stream, one ``delay_ms`` apart; run ids are fresh per request and
citations are resolved through the unit store when it knows the id, otherwise
the script's own (real) fields are used.
"""

import asyncio
import json
import os
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

from tmutcd_navigator.api.contract import ChatEvent, ChatRequest, event_adapter
from tmutcd_navigator.api.units import UnitStore

SCRIPTS_DIR = Path(__file__).parent / "fake_scripts"


def load_scripts() -> list[dict]:
    """Every fake script, in file-name order (the order trigger matching runs)."""
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(SCRIPTS_DIR.glob("*.json"))]


def pick_script(request: ChatRequest, scripts: list[dict]) -> dict:
    """The first script whose trigger word is in the last user message, else 'cited'."""
    message = next((m.content for m in reversed(request.messages) if m.role == "user"), "")
    lowered = message.lower()
    for script in scripts:
        if any(word.lower() in lowered for word in script.get("triggers", [])):
            return script
    return next(s for s in scripts if s["name"] == "cited")


def _delay_scale() -> float:
    try:
        return float(os.environ.get("FAKE_DELAY_SCALE", "1.0"))
    except ValueError:
        return 1.0


def _resolve(raw: dict, run_id: str, store: UnitStore) -> ChatEvent:
    """The script's event as a validated model, with run id and citation filled in."""
    event = dict(raw)
    if event.get("type") == "run_started":
        event["run_id"] = run_id
    elif event.get("type") == "citation":
        resolved = store.citation(event["id"])
        if resolved is not None:
            for key, value in resolved.items():
                if value is not None:
                    event[key] = value
    return event_adapter.validate_python(event)


async def fake_events(request: ChatRequest, store: UnitStore) -> AsyncIterator[ChatEvent]:
    """The scripted stream for one fake chat turn."""
    script = pick_script(request, load_scripts())
    run_id = uuid.uuid4().hex
    scale = _delay_scale()
    for entry in script["events"]:
        delay_ms = entry.get("delay_ms", 0)
        if delay_ms and scale:
            await asyncio.sleep(delay_ms * scale / 1000.0)
        yield _resolve(entry["event"], run_id, store)
