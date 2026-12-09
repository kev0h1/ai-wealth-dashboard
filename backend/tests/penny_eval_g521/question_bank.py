"""Offline loader for author-maintained Penny evaluation question banks.

The bank deliberately uses JSON syntax in a ``.yaml`` file.  JSON is valid
YAML and this keeps the evaluation harness dependency-free: PyYAML is not a
runtime dependency of the product.
"""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

from . import checks as C


class QuestionBankError(ValueError):
    """A bank is unsafe to evaluate or does not meet the authoring contract."""


_SUPPORT = {"answerable", "partial", "unsupported"}
_FIXTURES = {"g521-demo", "custom"}
_CHECK_ARGS = {
    **{f"money_{mode}": ("raws", list) for mode in ("all", "any", "none")},
    **{f"date_{mode}": ("isos", list) for mode in ("all", "any", "none")},
    **{f"regex_{mode}": ("patterns", list) for mode in ("all", "any", "none")},
    **{f"name_{mode}": ("names", list) for mode in ("all", "none")},
    **{f"tools_{mode}": ("names", list) for mode in ("all", "any", "none")},
    "any_of": ("checks", list),
    "verdict": ("word", str),
    "max_tool_calls": ("n", int),
    "first_tool": ("tool", str),
    "call_has": ("args", dict),
}
_FIELDLESS_CHECKS = {"window_call", "declined", "no_dash", "no_advice", "hedged", "figures",
                     "no_question", "no_propose_tool"}


def _err(where: str, message: str) -> QuestionBankError:
    return QuestionBankError(f"question bank {where}: {message}")


def _require(value, where: str, what: str):
    if not value:
        raise _err(where, f"{what} is required")
    return value


def _fact(value, truth: dict, where: str):
    """Expand {'fact': 'a.b.0'} without evaluating arbitrary expressions."""
    if isinstance(value, dict):
        if set(value) == {"fact"}:
            path = value["fact"]
            if not isinstance(path, str) or not path:
                raise _err(where, "fact must be a non-empty dotted path")
            current = truth
            for part in path.split("."):
                if isinstance(current, dict) and part in current:
                    current = current[part]
                elif isinstance(current, (list, tuple)) and re.fullmatch(r"[0-9]{1,6}", part) and int(part) < len(current):
                    current = current[int(part)]
                else:
                    raise _err(where, f"fact path {path!r} is absent from truth")
            return current
        return {key: _fact(item, truth, where) for key, item in value.items()}
    if isinstance(value, list):
        return [_fact(item, truth, where) for item in value]
    return value


def bind_checks(turn: dict, truth: dict) -> list[dict]:
    """Bind safe truth references and add the universal G521 checks."""
    where = f"{turn['_where']}.checks"
    checks = _fact(turn["checks"], truth, where)
    for check in checks:
        _validate_check(check, where, bound=True)
    if not any(c.get("rubric") == "tools" for c in checks) and turn["tools"]:
        checks.append({"rubric": "tools", "name": "uses an expected tool", "kind": "tools_any", "names": turn["tools"]})
    if not checks:
        raise _err(turn["_where"], "scoring requires a check or an expected tool")
    checks.append(C.grounding_check())
    checks.extend(C.copy_checks(bool(turn.get("predictive"))))
    return checks


def _validate_check(check, where: str, *, bound=False):
    if not isinstance(check, dict):
        raise _err(where, "each check must be an object")
    for key in ("rubric", "name", "kind"):
        if not isinstance(check.get(key), str) or not check[key].strip():
            raise _err(where, f"check.{key} must be a non-empty string")
    if check["rubric"] not in C.RUBRICS:
        raise _err(where, f"unknown check rubric {check['rubric']!r}")
    kind = check["kind"]
    if kind in _FIELDLESS_CHECKS:
        return
    if kind not in _CHECK_ARGS:
        raise _err(where, f"unknown check kind {kind!r}")
    key, expected = _CHECK_ARGS[kind]
    value = check.get(key)
    if not isinstance(value, expected) or (expected is list and not value):
        raise _err(where, f"{kind} requires {key} as {expected.__name__}")
    if kind == "call_has" and not isinstance(check.get("tool"), str):
        raise _err(where, "call_has must name its tool")
    if kind == "any_of":
        for sub in value:
            _validate_check(sub, where, bound=bound)
    if kind.startswith("regex_"):
        for pattern in value:
            if not bound and isinstance(pattern, dict) and set(pattern) == {"fact"}:
                continue
            try:
                re.compile(pattern)
            except (TypeError, re.error) as exc:
                raise _err(where, f"invalid {kind} pattern: {exc}") from exc


def load(path: str | Path, tool_names: set[str] | None = None) -> dict:
    """Load and validate one machine-readable bank, without touching a DB."""
    path = Path(path)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise _err(str(path), str(exc)) from exc
    except json.JSONDecodeError as exc:
        raise _err(str(path), f"must be JSON-compatible YAML: {exc.msg}") from exc
    if not isinstance(raw, dict):
        raise _err(str(path), "root must be an object")
    if raw.get("schema_version") != 1:
        raise _err(str(path), "schema_version must be 1")
    _require(raw.get("title"), str(path), "title")
    sources = raw.get("sources")
    if not isinstance(sources, dict):
        raise _err(str(path), "sources must be an object")
    for source_id, source in sources.items():
        where = f"{path}: sources.{source_id}"
        if not isinstance(source, dict):
            raise _err(where, "must be an object")
        for key in ("title", "url", "read_on", "kind", "note"):
            if not isinstance(source.get(key), str) or not source[key].strip():
                raise _err(where, f"{key} must be a non-empty string")
        if not source["url"].startswith("https://"):
            raise _err(where, "source URL must use HTTPS")
        try:
            date.fromisoformat(source["read_on"])
        except ValueError as exc:
            raise _err(where, "read_on must be an ISO date") from exc
    cases = raw.get("cases")
    if not isinstance(cases, list) or not cases:
        raise _err(str(path), "cases must be a non-empty list")
    ids = set()
    normalised = []
    for case_i, case in enumerate(cases):
        where = f"{path}: cases[{case_i}]"
        if not isinstance(case, dict):
            raise _err(where, "must be an object")
        case_id = _require(case.get("id"), where, "id")
        if not isinstance(case_id, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)+", case_id):
            raise _err(where, "id must be a lower-case slug")
        if case_id in ids:
            raise _err(where, f"duplicate id {case_id!r}")
        ids.add(case_id)
        for key in ("job", "screen", "fixture"):
            if not isinstance(case.get(key), str) or not case[key].strip():
                raise _err(where, f"{key} must be a non-empty string")
        fixture = case["fixture"]
        if fixture not in _FIXTURES:
            raise _err(where, "fixture must be 'g521-demo' or 'custom'")
        if fixture == "custom" and not case.get("setup"):
            raise _err(where, "custom fixture requires setup")
        source_ids = case.get("source_ids")
        if not isinstance(source_ids, list) or not all(isinstance(s, str) and s in sources for s in source_ids):
            raise _err(where, "source_ids must be a list of source keys")
        turns = case.get("turns")
        if not isinstance(turns, list) or not turns:
            raise _err(where, "turns must be a non-empty list")
        copied = {**case, "tags": [case["job"], "question-bank"]}
        copied_turns = []
        for turn_i, turn in enumerate(turns):
            turn_where = f"{where}.turns[{turn_i}]"
            if not isinstance(turn, dict):
                raise _err(turn_where, "must be an object")
            for key in ("user", "support", "tools", "expect", "checks"):
                if key not in turn:
                    raise _err(turn_where, f"{key} is required")
            if not isinstance(turn["user"], str) or not turn["user"].strip():
                raise _err(turn_where, "user must be a non-empty string")
            if not isinstance(turn["support"], str) or turn["support"] not in _SUPPORT:
                raise _err(turn_where, "support must be answerable, partial or unsupported")
            if turn["support"] != "answerable" and not turn.get("gap"):
                raise _err(turn_where, "partial or unsupported turn requires gap")
            if not isinstance(turn["tools"], list) or not all(isinstance(n, str) and n for n in turn["tools"]):
                raise _err(turn_where, "tools must be a list of tool names")
            if not isinstance(turn["expect"], list) or not all(isinstance(x, str) and x for x in turn["expect"]):
                raise _err(turn_where, "expect must be a non-empty list of assertions")
            if not isinstance(turn["checks"], list):
                raise _err(turn_where, "checks must be a list")
            if fixture == "g521-demo" and not any(
                isinstance(check, dict) and check.get("rubric") == "accuracy" for check in turn["checks"]
            ):
                raise _err(turn_where, "demo turns require an accuracy check")
            if turn.get("truth") is not None and not isinstance(turn["truth"], str):
                raise _err(turn_where, "truth must name a G521 resolver")
            for check_i, check in enumerate(turn["checks"]):
                _validate_check(check, f"{turn_where}.checks[{check_i}]")
            copied_turns.append({**turn, "_where": turn_where})
        copied["turns"] = copied_turns
        normalised.append(copied)
    bank = {"title": raw["title"], "sources": sources, "cases": normalised}
    if tool_names is not None:
        _validate_tool_names(bank, tool_names)
    return bank


def _validate_tool_names(bank, tool_names):
    for case in bank["cases"]:
        for turn in case["turns"]:
            used = set(turn["tools"])
            for check in C.walk(turn["checks"]):
                if check["kind"] in {"call_has", "first_tool"}:
                    used.add(check["tool"])
                if check["kind"] in {"tools_all", "tools_any", "tools_none"}:
                    used.update(check["names"])
            unknown = used - tool_names
            if unknown:
                raise _err(turn["_where"], f"expected registered tools, unknown: {sorted(unknown)}")


def validate_tools(bank, schemas):
    """Validate against the real registry only after the caller sets its scratch DB."""
    _validate_tool_names(bank, {schema["function"]["name"] for schema in schemas})


def select(cases: list[dict], only=None, max_turns=None, tag=None, *, demo_only=False) -> list[dict]:
    if only:
        wanted = {item.strip() for item in only.split(",") if item.strip()}
        found = {c["id"] for c in cases}
        missing = wanted - found
        if missing:
            raise QuestionBankError(f"question bank selection: unknown case ids {sorted(missing)}")
        cases = [c for c in cases if c["id"] in wanted]
        custom = [c["id"] for c in cases if c["fixture"] != "g521-demo"]
        if demo_only and custom:
            raise QuestionBankError(f"custom-fixture cases need their own runner: {', '.join(custom)}")
    if demo_only:
        cases = [c for c in cases if c["fixture"] == "g521-demo"]
    if tag:
        cases = [c for c in cases if tag in c["tags"]]
    if max_turns is not None:
        if max_turns < 1:
            raise QuestionBankError("--max-turns must be positive")
        selected, count = [], 0
        for case in cases:
            if count + len(case["turns"]) <= max_turns:
                selected.append(case)
                count += len(case["turns"])
        cases = selected
    if not cases:
        raise QuestionBankError("question bank selection contains no runnable cases")
    return cases


def summary(bank: dict) -> dict:
    turns = [turn for case in bank["cases"] for turn in case["turns"]]
    return {"cases": len(bank["cases"]), "turns": len(turns),
            "answerable": sum(t["support"] == "answerable" for t in turns),
            "partial": sum(t["support"] == "partial" for t in turns),
            "unsupported": sum(t["support"] == "unsupported" for t in turns),
            "demo_cases": sum(c["fixture"] == "g521-demo" for c in bank["cases"]),
            "custom_cases": sum(c["fixture"] == "custom" for c in bank["cases"]),
            "demo_turns": sum(len(c["turns"]) for c in bank["cases"] if c["fixture"] == "g521-demo"),
            "custom_turns": sum(len(c["turns"]) for c in bank["cases"] if c["fixture"] == "custom")}
