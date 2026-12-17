"""The parsed manual's unit store: citation ids resolved to real content.

Reads data/parsed/units.jsonl (one unit per line) and answers two questions:
what a citation id points at (for the citation events), and what one unit looks
like (for GET /api/units/{id}). Sentence ids resolve to the sentence inside its
paragraph, with the paragraph's ptype and the sentence's own spans.
"""

import json
from pathlib import Path

from tmutcd_navigator.parser.ids import label_for, normalize_id, parse_id

_UNITS_FILE = Path("parsed") / "units.jsonl"


class UnitStore:
    """The units keyed by canonical id; empty when the units file is absent."""

    def __init__(self, units: dict[str, dict]) -> None:
        self._units = units

    @classmethod
    def load(cls, data_dir: str | Path) -> "UnitStore":
        """The units under <data_dir>/parsed/units.jsonl, or an empty store."""
        units: dict[str, dict] = {}
        path = Path(data_dir) / _UNITS_FILE
        if path.is_file():
            with path.open(encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        unit = json.loads(line)
                        units[unit["id"]] = unit
        return cls(units)

    def resolve(self, raw_id: str) -> dict | None:
        """The unit an id points at, or None when it names nothing known.

        For a sentence id the unit's paragraph is returned with the matching
        sentence under the "sentence" key and the sentence id under "id".
        """
        # parse_id accepts only canonical ids; normalize what a model or a URL wrote first.
        parsed = parse_id(normalize_id(raw_id) or "")
        if parsed is None:
            return None
        if parsed.kind in ("paragraph", "sentence"):
            para_raw = f"section-{parsed.section}-paragraph-{parsed.paragraph}"
            para_id = normalize_id(para_raw, self._units)
            if para_id is None:
                return None
            unit = self._units[para_id]
            if parsed.kind == "paragraph":
                return unit
            sentence = next(
                (s for s in unit.get("sentences") or [] if s.get("n") == parsed.sentence),
                None,
            )
            if sentence is None:
                return None
            return {**unit, "id": f"{para_id}-sentence-{parsed.sentence}", "sentence": sentence}
        canonical = normalize_id(raw_id, self._units)
        return self._units.get(canonical) if canonical else None

    def citation(self, raw_id: str) -> dict | None:
        """The citation-event fields for an id, from the manual itself."""
        unit = self.resolve(raw_id)
        if unit is None:
            return None
        sentence = unit.get("sentence")
        text = sentence["text"] if sentence else unit.get("text")
        spans = (sentence.get("spans") if sentence else unit.get("spans")) or []
        page = spans[0]["page"] if spans else (unit.get("pdf_pages") or [None])[0]
        return {
            "id": unit["id"],
            "label": label_for(unit["id"]),
            "ptype": unit.get("ptype"),
            "page_label": _page_label(unit, page),
            "pdf_page": page,
            "spans": [{"page": s["page"], "bbox": s["bbox"]} for s in spans],
            "text": text,
        }

    def unit(self, raw_id: str) -> dict | None:
        """The GET /api/units/{id} payload for an id, or None when unknown."""
        resolved = self.resolve(raw_id)
        if resolved is None:
            return None
        sentence = resolved.get("sentence")
        text = sentence["text"] if sentence else resolved.get("text")
        spans = (sentence.get("spans") if sentence else resolved.get("spans")) or []
        page = spans[0]["page"] if spans else (resolved.get("pdf_pages") or [None])[0]
        payload = {
            "id": resolved["id"],
            "kind": "sentence" if sentence else resolved.get("kind"),
            "label": label_for(resolved["id"]),
            "ptype": resolved.get("ptype"),
            "section": resolved.get("section"),
            "section_title": resolved.get("section_title"),
            "text": text,
            "page_label": _page_label(resolved, page),
            "pdf_page": page,
            "spans": [{"page": s["page"], "bbox": s["bbox"]} for s in spans],
        }
        if resolved.get("caption") is not None:
            payload["caption"] = resolved["caption"]
        return payload


def _page_label(unit: dict, page: int | None) -> str | None:
    """The printed page label for a PDF page: page_labels tracks pdf_pages by index."""
    pages = unit.get("pdf_pages") or []
    labels = unit.get("page_labels") or []
    if page is not None and page in pages and pages.index(page) < len(labels):
        return labels[pages.index(page)]
    return labels[0] if labels else None
