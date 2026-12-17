"""GET /api/units/{id}: one resolved unit, ids normalized, unknown ids are 404."""

import json

import pytest
from fastapi.testclient import TestClient

from tmutcd_navigator.api.app import create_app

UNIT = {
    "id": "section-2B.04-paragraph-4",
    "kind": "paragraph",
    "part": 2,
    "chapter": "2B",
    "section": "2B.04",
    "section_title": "STOP Sign (R1-1) and ALL-WAY Plaque (R1-3P)",
    "number": 4,
    "ptype": "Standard",
    "text": "At intersections where all approaches are controlled by STOP signs (see Section "
    "2B.12), an ALL-WAY (R1-3P) supplemental plaque (see Figure 2B-1) shall be mounted below "
    "each STOP sign. The ALL-WAY plaque shall have a white legend and border on a red background.",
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
                }
            ],
        },
        {
            "n": 2,
            "text": "The ALL-WAY plaque shall have a white legend and border on a red background.",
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
}


@pytest.fixture
def units_app(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    (data_dir / "parsed").mkdir(parents=True)
    (data_dir / "parsed" / "units.jsonl").write_text(json.dumps(UNIT) + "\n", encoding="utf-8")
    monkeypatch.setenv("TMUTCD_DATA_DIR", str(data_dir))
    return create_app()


def test_paragraph_unit_resolves_with_label_page_and_spans(units_app):
    response = TestClient(units_app).get("/api/units/section-2B.04-paragraph-4")

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == "section-2B.04-paragraph-4"
    assert body["kind"] == "paragraph"
    assert body["label"] == "Section 2B.04, Paragraph 4"
    assert body["ptype"] == "Standard"
    assert body["section"] == "2B.04"
    assert body["section_title"].startswith("STOP Sign")
    assert body["page_label"] == "87"
    assert body["pdf_page"] == 129
    assert body["spans"] == [
        {"page": 129, "bbox": [54.0, 123.58401489257812, 553.3841552734375, 162.80996704101562]}
    ]


def test_sentence_unit_resolves_to_the_sentence_within_its_paragraph(units_app):
    response = TestClient(units_app).get("/api/units/section-2B.04-paragraph-4-sentence-2")

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == "section-2B.04-paragraph-4-sentence-2"
    assert body["label"] == "Section 2B.04, Paragraph 4, Sentence 2"
    assert body["text"] == (
        "The ALL-WAY plaque shall have a white legend and border on a red background."
    )
    assert len(body["spans"]) == 2


def test_id_normalization_fixes_case_and_zeros(units_app):
    response = TestClient(units_app).get("/api/units/SECTION-2b.04-PARAGRAPH-04")

    assert response.status_code == 200
    assert response.json()["id"] == "section-2B.04-paragraph-4"


def test_unknown_unit_is_404(units_app):
    client = TestClient(units_app)

    assert client.get("/api/units/section-9.99-paragraph-99").status_code == 404
    assert client.get("/api/units/nonsense").json() == {"detail": "unknown unit"}


def test_missing_units_file_is_404(tmp_path, monkeypatch):
    monkeypatch.setenv("TMUTCD_DATA_DIR", str(tmp_path / "data"))

    assert TestClient(create_app()).get("/api/units/section-2B.04-paragraph-4").status_code == 404
