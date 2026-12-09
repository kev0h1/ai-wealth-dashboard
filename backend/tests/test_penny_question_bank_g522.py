"""G522: the Claude question bank (JSON) loads and validates offline (no LLM, no database, no PyYAML)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from penny_eval_g521 import bank
from app.services import penny_tools

PATH = bank.BANK_DIR / "claude-g522.json"


def _schemas():
    return list(penny_tools.TOOL_SCHEMAS) + list(penny_tools.PROPOSE_TOOL_SCHEMAS)


def test_bank_validates():
    b = bank.load_bank(PATH)
    assert bank.validate_bank(b, _schemas()) == []


def test_bank_size_and_every_category_present():
    qs = bank.load_bank(PATH)["questions"]
    assert len(qs) >= 100
    assert {q["category"] for q in qs} == bank.CATEGORIES


def test_validator_catches_problems():
    b = {"questions": [{"id": "X", "category": "nope", "answerable_today": False,
                        "turns": [{"user": "a — b", "expected_tools": [{"tool": "no_such_tool"}], "must_include": [{"kind": "wat"}]}]}]}
    errs = bank.validate_bank(b, _schemas(), min_questions=1)
    assert any("bad category" in e for e in errs) and any("gap" in e for e in errs)
    assert any("unknown tool" in e for e in errs) and any("em dash" in e for e in errs) and any("unknown check kind" in e for e in errs)


def test_resolve_path_selectors():
    d = {"a": {"b": {"raw": 1}}, "x": [{"name": "Foxglove Lettings", "v": 2}, {"name": "Other", "v": 3}], "n": None}
    assert bank.resolve_path(d, "a.b.raw") == [1]
    assert bank.resolve_path(d, "x[*].v") == [2, 3]
    assert bank.resolve_path(d, "x[name~foxglove].v") == [2]
    assert bank.resolve_path(d, "x[1].name") == ["Other"]
    assert bank.resolve_path(d, "n") == [] and bank.resolve_path(d, "x[name~zzz].v") == []


def test_every_tool_path_is_well_formed():
    for q in bank.load_bank(PATH)["questions"]:
        for t in q["turns"]:
            for c in t["must_include"]:
                if c["kind"].endswith("_from_tool"):
                    assert bank.resolve_path({}, c["path"]) == []  # parses without raising
