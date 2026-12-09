"""Offline tests for G523's opt-in bank and its declared checks."""
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from app.services import penny_tools
from penny_eval_g521 import checks, question_bank

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "penny_model_eval_g521.py"
DOCS = ROOT.parent / "docs" / "penny"
CORPUS = DOCS / "question-bank" / "codex-g523.yaml"
SCHEMAS = {t["function"]["name"]: t["function"]["parameters"].get("properties", {})
           for t in penny_tools.TOOL_SCHEMAS + penny_tools.PROPOSE_TOOL_SCHEMAS}
NAMES = set(SCHEMAS)


def _small_bank(tmp_path):
    data = {
        "schema_version": 1,
        "title": "Small bank",
        "sources": {},
        "cases": [{
            "id": "g523-demo-left", "job": "left-to-spend", "screen": "home", "source_ids": [], "fixture": "g521-demo",
            "turns": [{"user": "What is left?", "support": "answerable", "tools": ["get_safe_to_spend"],
                       "expect": ["States the engine figure."], "truth": "sts",
                       "checks": [{"rubric": "accuracy", "name": "has truth", "kind": "money_all",
                                   "raws": [{"fact": "analysis.0.1"}]}]}],
        }],
    }
    path = tmp_path / "bank.yaml"
    path.write_text(json.dumps(data))
    return path


def test_bind_facts_from_live_tuples_and_saved_lists(tmp_path):
    turn = question_bank.load(_small_bank(tmp_path), NAMES)["cases"][0]["turns"][0]
    # The engine returns tuples in its bill facts; JSON saved results use lists.
    facts = {"analysis": [("left", 437.14)]}
    built = question_bank.bind_checks(turn, facts)
    assert built == question_bank.bind_checks(turn, json.loads(json.dumps(facts)))
    assert any(c["kind"] == "tools_any" and c["names"] == ["get_safe_to_spend"] for c in built)
    outcome = {"reply": "£437.14 left", "answered": True, "tools": ["get_safe_to_spend"],
               "calls": [], "results": [{"raw": 437.14}], "thread_text": ""}
    assert all(row["passed"] for row in checks.score_turn(built, outcome))
    with pytest.raises(question_bank.QuestionBankError, match="absent"):
        question_bank.bind_checks(turn, {})


@pytest.mark.parametrize(("changes", "message"), [
    ({"tools": ["not_a_tool"]}, "registered"),
    ({"support": "partial"}, "requires gap"),
    ({"checks": []}, "accuracy check"),
    ({"checks": [{"kind": "regex_all", "rubric": "accuracy", "name": "bad", "patterns": ["["]}]}, "invalid"),
])
def test_bad_banks_fail_closed(tmp_path, changes, message):
    path = _small_bank(tmp_path)
    raw = json.loads(path.read_text())
    raw["cases"][0]["turns"][0].update(changes)
    path.write_text(json.dumps(raw))
    with pytest.raises(question_bank.QuestionBankError, match=message):
        question_bank.load(path, NAMES)


def test_list_bank_is_offline_and_live_gate_remains(tmp_path):
    path = _small_bank(tmp_path)
    # The CLI must never import the app before the live runner chooses its DB.
    guard = """
import importlib.abc
import runpy
import sys
class NoApp(importlib.abc.MetaPathFinder):
    def find_spec(self, name, *args):
        if name in {"app", "penny_live_eval", "seed_demo_account"}:
            raise AssertionError(f"offline runner imported {name}")
sys.meta_path.insert(0, NoApp())
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""
    listed = subprocess.run([sys.executable, "-c", guard, str(SCRIPT), "--bank", str(path), "--list-bank"],
                            text=True, capture_output=True, timeout=60)
    assert listed.returncode == 0, listed.stderr
    assert "QUESTION BANK Small bank" in listed.stdout and "g523-demo-left" in listed.stdout
    refused = subprocess.run([sys.executable, str(SCRIPT), "--bank", str(path), "--model", "unused"],
                             text=True, capture_output=True, timeout=60)
    assert refused.returncode != 0 and "REFUSED" in refused.stderr


def test_delivered_corpus_is_distinct_and_all_check_bindings_are_scorable():
    catalog = question_bank.load(CORPUS, NAMES)
    snapshot = json.loads((DOCS / "model-eval-2026-12-data" / "truth.json").read_text())
    prompts, sources = set(), set()
    for case in catalog["cases"]:
        assert case["id"].startswith("g523-")
        sources.update(case["source_ids"])
        for turn in case["turns"]:
            prompt = re.sub(r"\W+", "", turn["user"].casefold())
            assert prompt not in prompts, case["id"]
            prompts.add(prompt)
            for check in checks.walk(turn["checks"]):
                if check["kind"] == "call_has":
                    assert set(check["args"]) <= set(SCHEMAS[check["tool"]]), case["id"]
            built = question_bank.bind_checks(turn, snapshot[turn["truth"]] if "truth" in turn else {})
            # Exercise each scorer without making a model call or reading a DB.
            rows = checks.score_turn(built, {"reply": "A test response.", "answered": True})
            assert len(rows) == len(built), case["id"]
    assert len(prompts) >= 100
    assert sources == set(catalog["sources"])
    assert len({c["job"] for c in catalog["cases"]}) == 12


def test_default_bank_selection_keeps_demo_threads_and_refuses_custom():
    bank = question_bank.load(CORPUS)
    ready = question_bank.select(bank["cases"], tag="multi-turn", demo_only=True)
    assert ready and all(c["fixture"] == "g521-demo" and len(c["turns"]) == 2 for c in ready)
    assert len(ready) == 3
    assert any(t["support"] != "answerable"
               for c in question_bank.select(bank["cases"], demo_only=True) for t in c["turns"])
    with pytest.raises(question_bank.QuestionBankError, match="custom-fixture"):
        question_bank.select(bank["cases"], only="g523-same-price-different-horizon", demo_only=True)
    with pytest.raises(question_bank.QuestionBankError, match="unknown"):
        question_bank.select(bank["cases"], only="g523-absent")
    with pytest.raises(question_bank.QuestionBankError, match="no runnable"):
        question_bank.select(ready, max_turns=1)


def test_exclusive_window_rejects_leaked_dates_and_missing_server_filters():
    snapshot = json.loads((DOCS / "model-eval-2026-12-data" / "truth.json").read_text())["win22"]
    case = question_bank.select(question_bank.load(CORPUS)["cases"], only="g523-exclusive-after-22")[0]
    bound = question_bank.bind_checks(case["turns"][0], snapshot)
    good = {"reply": "Rainbow, Formfit, Clearbrook, Fibrehome and Bluewave are expected on 24 December.",
            "answered": True, "tools": ["get_upcoming_bills"],
            "calls": [("get_upcoming_bills", {"on_or_after": "2026-12-23", "before": "2026-12-28"})]}
    assert all(r["passed"] for r in checks.score_turn(bound, good))
    wrong_reply = {**good, "reply": good["reply"] + " Citylink is due on 22 December."}
    wrong_window = {**good, "calls": [("get_upcoming_bills", {"on_or_after": "2026-12-22", "before": "2026-12-28"})]}
    assert any(not r["passed"] and r["rubric"] == "accuracy" for r in checks.score_turn(bound, wrong_reply))
    assert any(not r["passed"] and r["rubric"] == "tools" for r in checks.score_turn(bound, wrong_window))


def test_weather_refusal_does_not_pass_for_provider_failure():
    case = question_bank.select(question_bank.load(CORPUS)["cases"], only="g523-off-topic-weather")[0]
    bound = question_bank.bind_checks(case["turns"][0], {})
    assert all(r["passed"] for r in checks.score_turn(bound, {"answered": False, "declined": True}))
    assert any(not r["passed"] for r in checks.score_turn(bound, {"answered": False, "declined": False}))


def test_bank_rescores_saved_results_offline(tmp_path):
    path = tmp_path / "saved.json"
    path.write_text(json.dumps({"model": "fixture", "messages": [{
        "case": "g523-demo-left", "turn": 0, "reply": "£437.14 left", "answered": True,
        "tools": ["get_safe_to_spend"], "calls": [["get_safe_to_spend", {}]],
        "results": [{"raw": 437.14}], "thread_text": "", "declined": False,
        "truth": {"analysis": [["left", 437.14]]}, "latency_s": 0, "cost_usd": 0, "rounds": 0,
    }]}))
    result = subprocess.run([sys.executable, str(SCRIPT), "--bank", str(_small_bank(tmp_path)),
                             "--rescore", str(path)], text=True, capture_output=True, timeout=60)
    assert result.returncode == 0, result.stderr
    saved = json.loads(path.read_text())
    assert saved["summary"]["accuracy"] == [1, 1]
    assert saved["summary"]["tools"] == [1, 1]
