"""The committed contract files equal a fresh export: the web types cannot drift."""

import importlib.util
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
WEB_API = REPO / "web" / "src" / "api"


def _export_module():
    path = REPO / "tools" / "export_contract.py"
    spec = importlib.util.spec_from_file_location("export_contract", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_committed_schema_matches_a_fresh_export():
    module = _export_module()
    schema_text, _ = module.generate()

    assert (WEB_API / "contract.schema.json").read_text(encoding="utf-8") == schema_text


def test_committed_typescript_matches_a_fresh_export():
    module = _export_module()
    _, ts_text = module.generate()

    assert (WEB_API / "contract.ts").read_text(encoding="utf-8") == ts_text


def test_committed_schema_is_the_versioned_contract():
    document = json.loads((WEB_API / "contract.schema.json").read_text(encoding="utf-8"))

    assert document["contract_version"] == "v0"
    # every event type appears as a const in the union's member schemas
    member_schemas = [
        document["chat_event"]["$defs"][part["$ref"].rsplit("/", 1)[-1]]
        for part in document["chat_event"]["anyOf"]
        if "$ref" in part
    ]
    consts = {s["properties"]["type"]["const"] for s in member_schemas}
    assert consts == {"run_started", "step", "answer_delta", "citation", "done", "error"}
    assert document["chat_request"]["properties"]["messages"]["type"] == "array"
