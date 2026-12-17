"""The fake chat endpoint: typed SSE events, script choice, citation resolution."""

import json

import pytest
from fastapi.testclient import TestClient

from tmutcd_navigator.api.app import create_app
from tmutcd_navigator.api.contract import CONTRACT_VERSION, event_adapter

# The two units the fake script cites, verbatim from data/parsed/units.jsonl,
# so the tests run where the manual-derived data is not checked in.
UNITS = [
    {
        "id": "section-2B.04-paragraph-1",
        "kind": "paragraph",
        "part": 2,
        "chapter": "2B",
        "section": "2B.04",
        "section_title": "STOP Sign (R1-1) and ALL-WAY Plaque (R1-3P)",
        "number": 1,
        "ptype": "Standard",
        "text": "When it is determined that a full stop is always required on an approach to an "
        "intersection, a STOP (R1-1) sign (see Figure 2B-1) shall be used.",
        "sentences": [
            {
                "n": 1,
                "text": "When it is determined that a full stop is always required "
                "on an approach to an intersection, a STOP (R1-1) sign (see Figure "
                "2B-1) shall be used.",
                "spans": [
                    {
                        "page": 129,
                        "bbox": [
                            75.78610229492188,
                            70.18399047851562,
                            543.1243896484375,
                            85.40798950195312,
                        ],
                    },
                    {
                        "page": 129,
                        "bbox": [
                            63.356101989746094,
                            82.18496704101562,
                            262.9797058105469,
                            97.40896606445312,
                        ],
                    },
                ],
            }
        ],
        "pdf_pages": [129],
        "page_labels": ["87"],
        "spans": [
            {"page": 129, "bbox": [54.0, 70.18399047851562, 543.1243896484375, 97.40896606445312]}
        ],
    },
    {
        "id": "section-2B.04-paragraph-4",
        "kind": "paragraph",
        "part": 2,
        "chapter": "2B",
        "section": "2B.04",
        "section_title": "STOP Sign (R1-1) and ALL-WAY Plaque (R1-3P)",
        "number": 4,
        "ptype": "Standard",
        "text": "At intersections where all approaches are controlled by STOP signs "
        "(see Section 2B.12), an ALL-WAY (R1-3P) supplemental plaque (see Figure "
        "2B-1) shall be mounted below each STOP sign. The ALL-WAY plaque shall "
        "have a white legend and border on a red background.",
        "sentences": [
            {
                "n": 1,
                "text": "At intersections where all approaches are controlled by STOP signs (see "
                "Section 2B.12), an ALL-WAY (R1-3P) supplemental plaque (see Figure 2B-1) shall be "
                "mounted below each STOP sign.",
                "spans": [
                    {
                        "page": 129,
                        "bbox": [
                            75.78610229492188,
                            123.58401489257812,
                            553.3841552734375,
                            138.80801391601562,
                        ],
                    },
                    {
                        "page": 129,
                        "bbox": [
                            63.356101989746094,
                            135.58499145507812,
                            475.1664123535156,
                            150.80899047851562,
                        ],
                    },
                ],
            },
            {
                "n": 2,
                "text": "The ALL-WAY plaque shall have a white legend and border "
                "on a red background.",
                "spans": [
                    {
                        "page": 129,
                        "bbox": [
                            477.7195129394531,
                            135.58499145507812,
                            551.4810791015625,
                            150.80899047851562,
                        ],
                    },
                    {
                        "page": 129,
                        "bbox": [
                            63.356101989746094,
                            147.58596801757812,
                            373.2469787597656,
                            162.80996704101562,
                        ],
                    },
                ],
            },
        ],
        "pdf_pages": [129],
        "page_labels": ["87"],
        "spans": [
            {"page": 129, "bbox": [54.0, 123.58401489257812, 553.3841552734375, 162.80996704101562]}
        ],
    },
]


@pytest.fixture
def fake_app(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    (data_dir / "parsed").mkdir(parents=True)
    with (data_dir / "parsed" / "units.jsonl").open("w", encoding="utf-8") as f:
        for unit in UNITS:
            f.write(json.dumps(unit) + "\n")
    monkeypatch.setenv("TMUTCD_DATA_DIR", str(data_dir))
    monkeypatch.setenv("CHAT_MODE", "fake")
    monkeypatch.setenv("FAKE_DELAY_SCALE", "0")
    return create_app()


def _events(client: TestClient, question: str) -> list[dict]:
    payload = {"messages": [{"role": "user", "content": question}]}
    with client.stream("POST", "/api/chat", json=payload) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert response.headers["cache-control"] == "no-cache"
        assert response.headers["x-accel-buffering"] == "no"
        data_lines = [line for line in response.iter_lines() if line.startswith("data: ")]
    return [json.loads(line[len("data: ") :]) for line in data_lines]


def test_cited_stream_has_the_event_types_in_order(fake_app):
    client = TestClient(fake_app)

    events = _events(client, "What colors is a STOP sign and its ALL-WAY plaque?")

    types = [event["type"] for event in events]
    assert types[0] == "run_started"
    assert types[-1] == "done"
    assert types.count("run_started") == 1
    for name in ("step", "answer_delta", "citation"):
        assert name in types, f"{name} missing from {types}"
    # steps before deltas, deltas before citations, citations before done
    assert types.index("step") < types.index("answer_delta") < types.index("citation")
    assert max(types.index(t) for t in types if t == "citation") < len(types) - 1
    assert events[0]["run_id"] and len(events[0]["run_id"]) == 32


def test_every_event_validates_against_the_contract(fake_app):
    client = TestClient(fake_app)

    events = _events(client, "What colors is a STOP sign and its ALL-WAY plaque?")

    for event in events:
        parsed = event_adapter.validate_python(event)
        assert parsed.type == event["type"]
    assert any(e["type"] == "done" and e["usage"]["cost_usd"] > 0 for e in events)


def test_citations_resolve_through_the_units_store(fake_app):
    client = TestClient(fake_app)

    events = _events(client, "What colors is a STOP sign and its ALL-WAY plaque?")

    citations = {e["id"]: e for e in events if e["type"] == "citation"}
    assert set(citations) == {
        "section-2B.04-paragraph-4-sentence-2",
        "section-2B.04-paragraph-1",
        "figure-2B-1",
    }
    sentence = citations["section-2B.04-paragraph-4-sentence-2"]
    assert sentence["label"] == "Section 2B.04, Paragraph 4, Sentence 2"
    assert sentence["ptype"] == "Standard"
    assert sentence["page_label"] == "87"
    assert sentence["pdf_page"] == 129
    assert len(sentence["spans"]) == 2
    assert all(s["page"] == 129 and len(s["bbox"]) == 4 for s in sentence["spans"])
    assert sentence["text"] == (
        "The ALL-WAY plaque shall have a white legend and border on a red background."
    )
    # figure-2B-1 is not in the units store: the script's own real fields are used
    figure = citations["figure-2B-1"]
    assert figure["label"] == "Figure 2B-1"
    assert figure["ptype"] is None
    assert figure["page_label"] == "87"
    assert figure["pdf_page"] == 129


def test_run_id_is_fresh_per_request(fake_app):
    client = TestClient(fake_app)

    first = _events(client, "What colors is a STOP sign?")
    second = _events(client, "What colors is a STOP sign?")

    assert first[0]["run_id"] != second[0]["run_id"]


def test_off_manual_topics_pick_the_not_found_script(fake_app):
    client = TestClient(fake_app)

    events = _events(client, "Does the manual say anything about drone parking garages?")

    types = [e["type"] for e in events]
    assert types[0] == "run_started" and types[-1] == "done"
    assert "citation" not in types
    answer = "".join(e["text"] for e in events if e["type"] == "answer_delta").lower()
    assert "does not say" in answer


def test_live_mode_streams_a_single_error(tmp_path, monkeypatch):
    monkeypatch.setenv("CHAT_MODE", "live")
    client = TestClient(create_app(tmp_path / "data"))

    events = _events(client, "What colors is a STOP sign?")

    assert [e["type"] for e in events] == ["error"]
    assert events[0]["message"] == "Live chat is not available yet."
    event_adapter.validate_python(events[0])


def test_contract_is_versioned():
    assert CONTRACT_VERSION == "v0"
