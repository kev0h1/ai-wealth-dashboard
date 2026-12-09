"""G521: cumulative spend ledger. The cap is for the WHOLE item across every run and rerun, so the
ledger is a file that persists between invocations and is read before any paid call.

One JSON line per paid model message: {ts, model, case, turn, cost_usd, cum_usd}. `cum_usd` is the
running total over every line in the file, so a rerun starts from where the last run stopped.
"""
import json
import time
from pathlib import Path

CAP_USD = 5.0
STOP_MARGIN_USD = 0.60  # never start a message when cum + worst case + this margin would pass the cap


class CapReached(RuntimeError):
    pass


class Ledger:
    def __init__(self, path, cap_usd: float = CAP_USD):
        self.path = Path(path)
        self.cap = float(cap_usd)
        self.rows = []
        self.reload()

    def reload(self) -> None:
        """Re-read the file, so parallel invocations (G524 runs one process per model) all see each other's spend."""
        self.rows = []
        if self.path.exists():
            for line in self.path.read_text().splitlines():
                if line.strip():
                    self.rows.append(json.loads(line))

    @property
    def total(self) -> float:
        return round(sum(float(r["cost_usd"]) for r in self.rows), 6)

    def by_model(self) -> dict:
        out: dict = {}
        for r in self.rows:
            out[r["model"]] = round(out.get(r["model"], 0.0) + float(r["cost_usd"]), 6)
        return out

    def check_can_spend(self, worst_case_usd: float) -> None:
        """Raise before a call that could take the total over the cap (with a safety margin)."""
        self.reload()
        if self.total + float(worst_case_usd) + STOP_MARGIN_USD > self.cap:
            raise CapReached(f"cumulative ${self.total:.4f} + worst case ${worst_case_usd:.4f} + margin ${STOP_MARGIN_USD:.2f} would pass the ${self.cap:.2f} cap")

    def record(self, model: str, case: str, turn: int, cost_usd: float, **extra) -> dict:
        row = {"ts": round(time.time()), "model": model, "case": case, "turn": turn,
               "cost_usd": round(float(cost_usd), 6), **extra}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.reload()
        self.rows.append(row)
        row["cum_usd"] = self.total
        with self.path.open("a") as f:  # one short line per write: O_APPEND keeps parallel writers from interleaving
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        return row
