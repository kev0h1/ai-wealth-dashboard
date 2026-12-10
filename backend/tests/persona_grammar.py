"""G541: a small, seeded, deterministic grammar of synthetic personas.

Payment link step 2 (docs design /tmp/g530, section 4). The grammar is
PERSONA x DESCRIPTOR FORMAT x EVENTS, and every case is generated, never copied
from anyone's real data. `generate_case` returns:

  spec   a scenario fixture in the H140 shape (tests/scenarios/README.md), minus
         `expected` (the invariants and goldens replace the hand-computed numbers)
  truth  what the generator KNOWS, independent of the engine: which rows are
         genuine, which are own-account moves, loan proceeds, income, which bills
         were paid this period and by what, which card repayments were made.

Nothing here touches the database or the app. Same seed, same case, byte for byte.

Sizes: `cases("fast")` is nine cases (every persona once; descriptor formats and
events rotate so each appears at least once). `cases("full")` is the opt-in
persona x descriptor x event-window sweep (PERSONA_SIZE=full).
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date, timedelta

TODAY = date(2026, 11, 18)
PAY_CONFIG = {"type": "last_friday"}
PERIOD_START = date(2026, 10, 30)  # the last Friday of October; the next payday is 27 Nov

PERSONAS = [
    "single_current_no_cards",
    "two_current_one_card",
    "joint_account_two_cards_one_issuer",
    "student_loan_drawdown_and_slc",
    "self_employed_business_account",
    "two_cards_and_a_plan_on_one",
    "pot_heavy_user",
    "salary_split_across_two_accounts",
    "eur_card_beside_gbp_accounts",
]

DESCRIPTOR_FORMATS = [
    "trailing_codes_and_dates",
    "from_ac_sort_code_number",
    "pot_suffix_no_running_balance",
    "bank_codes_only",
    "counterparty_fields_no_narrative",
    "amex_pan_forms",
    "issuer_alone",
]

EVENTS = [
    "re_pull_new_ids",
    "backfilled_balance_and_id",
    "pending_then_booked",
    "bounced_direct_debit",
    "direct_debit_retry",
    "partial_card_payment",
    "overpayment",
    "refund_after_close",
    "two_unrelated_11_same_reference_same_day",
]


@dataclass
class Case:
    case_id: str
    persona: str
    descriptor: str
    events: list[str]
    seed: int
    spec: dict = field(default_factory=dict)
    truth: dict = field(default_factory=dict)


class _Builder:
    def __init__(self, seed: int, descriptor: str):
        self.rng = random.Random(seed)
        self.descriptor = descriptor
        self.accounts: list[dict] = []
        self.txns: list[dict] = []
        self.card_terms: list[dict] = []
        self.commitments: list[dict] = []
        self.cache_spend: list[dict] = []
        self.cache_income: list[dict] = []
        self.n = 0
        self.truth: dict = {
            "genuine_ids": [], "spend_ids": [], "refund_ids": [], "income_ids": [], "own_moves": [],
            "loan_proceeds_ids": [], "card_repayments": [], "bills": [], "duplicates": [], "twin_ids": [],
            "card_ids": [], "no_balance_ids": [],
        }

    # ---- accounts -------------------------------------------------------
    def account(self, aid, name, provider, *, card=False, balance=1000.0, currency="GBP", sort_code=None, number=None,
                savings=False, include=True):
        doc = {"_id": aid, "name": name, "provider": provider, "type": "CREDIT" if card else "BANK",
               "subtype": "CREDIT_CARD" if card else ("SAVINGS" if savings else "TRANSACTION"),
               "balance": float(balance), "currency": currency, "status": "connected",
               "include_in_safe_to_spend": bool(include) and not savings}
        if sort_code:
            doc["sort_code"] = sort_code
            doc["account_number"] = number
        self.accounts.append(doc)
        if card:
            self.truth["card_ids"].append(aid)
        return doc

    # ---- descriptors ----------------------------------------------------
    def describe(self, kind: str, base: str, when: date, *, sort_code=None, number=None, pan=None, issuer=None) -> dict:
        """One bank's way of printing a line, by descriptor format. `kind` is one of
        merchant, bill, salary, own_move, card_repayment."""
        fmt = self.descriptor
        rng = self.rng
        extra: dict = {}
        if fmt == "trailing_codes_and_dates":
            desc = f"{base} {when.strftime('%d%b%y').upper()} {rng.choice(['BCC', 'CD', 'FPO', 'DDR'])}"
        elif fmt == "from_ac_sort_code_number":
            if sort_code and number:
                desc = f"FROM A/C {sort_code} {number}"
                extra = {"party_sort_code": sort_code.replace("-", ""), "party_number": number}
            else:
                desc = base
        elif fmt == "pot_suffix_no_running_balance":
            desc = f"{base} POT"
            extra = {"_no_balance": True}
        elif fmt == "bank_codes_only":
            desc = {"bill": "DD", "salary": "BGC", "own_move": "FPO", "card_repayment": "DD", "merchant": "POS"}[kind]
            extra = {"bank_code": desc, "merchant_name": base}
        elif fmt == "counterparty_fields_no_narrative":
            desc = ""
            extra = {"merchant_name": base}
            if sort_code and number:
                extra |= {"party_sort_code": sort_code.replace("-", ""), "party_number": number}
        elif fmt == "amex_pan_forms":
            if kind == "card_repayment" and pan:
                desc = f"AMERICAN EXPRESS {pan[:4]}-{pan[4:10]}-{pan[10:]}"
            else:
                desc = base
        else:  # issuer_alone
            desc = (issuer or base).upper() if kind == "card_repayment" else base
        return {"description": desc, **extra}

    # ---- transactions ---------------------------------------------------
    def tx(self, account_id, when, amount, ttype, desc_fields: dict, category, *, ref=None, balance=None, bucket=None,
           genuine=True, **extra):
        self.n += 1
        tid = f"t{self.n:04d}"
        no_balance = desc_fields.pop("_no_balance", False)
        doc = {"_id": tid, "account_id": account_id, "date": when.isoformat(), "amount": round(float(amount), 2),
               "transaction_type": ttype, "category": category, **desc_fields, **extra}
        if "merchant_name" not in doc and doc.get("description"):
            doc["merchant_name"] = doc["description"]
        if ref:
            doc["reference"] = ref
        if balance is not None and not no_balance:
            doc["running_balance"] = round(float(balance), 2)
        if no_balance:
            self.truth["no_balance_ids"].append(tid)
        self.txns.append(doc)
        if genuine:
            self.truth["genuine_ids"].append(tid)
        if bucket:
            self.truth[bucket].append(tid)
        return doc

    def running(self, account_id):
        """A fresh, strictly different running balance per row, so two genuine rows never share one."""
        self.n_bal = getattr(self, "n_bal", 0) + 1
        return 5000.0 - 7.31 * self.n_bal

    # ---- building blocks ------------------------------------------------
    def months(self):
        """First-of-month anchors for the three history months plus the current one."""
        return [date(2026, 8, 1), date(2026, 9, 1), date(2026, 10, 1), date(2026, 11, 1)]

    def salary(self, account_id, base, amount, *, key_suffix=""):
        days = [date(2026, 7, 31), date(2026, 8, 28), date(2026, 9, 25), date(2026, 10, 30)]
        for d in days:
            self.tx(account_id, d, amount, "credit", self.describe("salary", base, d), "Income",
                    balance=self.running(account_id), bucket="income_ids")
        self.cache_income.append({"key": f"{base.lower()}|payroll::{account_id}{key_suffix}", "display_name": base,
                                  "avg_amount": float(amount), "avg_interval": 28, "next_date": "2026-11-27",
                                  "account_id": account_id, "category": "Income", "occurrences": 4,
                                  "amounts_recent": [float(amount)] * 3})

    def bill(self, account_id, name, amount, day, category="Bills", *, unpaid_this_month=False):
        """A monthly bill on `day`. Paid in each history month; this month's payment is made only when
        `day` has already passed, so a not-yet-due bill is "still due"."""
        paid_ids = []
        for m in self.months():
            d = m.replace(day=day)
            if d > TODAY or (unpaid_this_month and d.month == 11):
                continue
            doc = self.tx(account_id, d, amount, "debit", self.describe("bill", name, d), category,
                          balance=self.running(account_id), bucket="spend_ids")
            if d >= PERIOD_START:
                paid_ids.append(doc["_id"])
        next_due = date(2026, 11, day) if (date(2026, 11, day) > TODAY or unpaid_this_month) else date(2026, 12, day)
        self.cache_spend.append({"key": name, "avg_amount": float(amount), "avg_interval": 30, "next_date": next_due.isoformat(),
                                 "account_id": account_id, "account_name": account_id, "account_bank": "synthetic",
                                 "account_balance": 1000.0, "is_credit_card": False, "category": category})
        self.truth["bills"].append({"name": name, "account_id": account_id, "amount": float(amount), "day": day,
                                    "paid_ids": paid_ids, "paid_this_period": bool(paid_ids),
                                    "due_date": next_due.isoformat()})

    def spends(self, account_id, merchants, per_month=3, category="Groceries"):
        rng = self.rng
        for m in self.months():
            for _ in range(per_month):
                d = m.replace(day=rng.randint(2, 27))
                if d > TODAY:
                    continue
                self.tx(account_id, d, round(rng.uniform(4, 90), 2), "debit", self.describe("merchant", rng.choice(merchants), d),
                        category, balance=self.running(account_id), bucket="spend_ids")

    def own_move(self, src, dst, amount, day, src_sc=None, src_no=None, dst_sc=None, dst_no=None, label="TRANSFER"):
        for m in self.months():
            d = m.replace(day=day)
            if d > TODAY:
                continue
            out = self.tx(src, d, amount, "debit",
                          self.describe("own_move", label, d, sort_code=dst_sc, number=dst_no), "Transfer",
                          balance=self.running(src), **({"party_sort_code": dst_sc.replace("-", ""), "party_number": dst_no} if dst_sc and self.descriptor not in ("from_ac_sort_code_number",) else {}))
            inn = self.tx(dst, d, amount, "credit",
                          self.describe("own_move", label, d, sort_code=src_sc, number=src_no), "Transfer",
                          balance=self.running(dst), **({"party_sort_code": src_sc.replace("-", ""), "party_number": src_no} if src_sc and self.descriptor not in ("from_ac_sort_code_number",) else {}))
            self.truth["own_moves"].append({"debit": out["_id"], "credit": inn["_id"], "amount": float(amount), "date": d.isoformat()})

    def card_cycle(self, card_id, payer_id, issuer, pan, base_spend, *, close_day=3, due_day=28, repay_each=True):
        """Purchases on the card, a statement (close day / due day, full Direct Debit from the payer) and monthly
        repayments from the payer, each with its card-side credit leg."""
        rng = self.rng
        for m in self.months():
            for _ in range(2):
                d = m.replace(day=rng.randint(4, 26))
                if d > TODAY:
                    continue
                self.tx(card_id, d, round(base_spend * rng.uniform(0.4, 0.6), 2), "debit",
                        self.describe("merchant", rng.choice(["ELECTRONICS RETAILER", "FURNITURE SHOP", "GARAGE"]), d), "Shopping",
                        balance=self.running(card_id), bucket="spend_ids")
        if repay_each:
            for m in self.months()[:3]:
                d = m.replace(day=due_day if due_day < 28 else 24)
                amt = round(base_spend, 2)
                pay = self.tx(payer_id, d, amt, "debit", self.describe("card_repayment", f"{issuer} {pan[-5:]}", d, pan=pan, issuer=issuer),
                              "Debt", balance=self.running(payer_id))
                leg = self.tx(card_id, d, amt, "credit", self.describe("card_repayment", "PAYMENT RECEIVED - THANK YOU", d, pan=pan, issuer=issuer),
                              "Debt", balance=self.running(card_id))
                self.truth["card_repayments"].append({"card": card_id, "payer": payer_id, "debit": pay["_id"],
                                                      "credit": leg["_id"], "amount": amt, "date": d.isoformat()})
        self.card_terms.append({"account_id": card_id, "status": "confirmed", "apr_pct": 22.9, "promos": [], "bt_offers": [],
                                "statement_close_day": close_day, "payment_due_day": due_day, "payment_due_days_after_close": None,
                                "payment_method": "full", "payment_account_id": payer_id, "fixed_payment_amount": None,
                                "usage": "clear_monthly"})

    def loan_drawdown(self, account_id, lender, amount, when):
        d = self.tx(account_id, when, amount, "credit", self.describe("merchant", f"{lender} LOAN", when), "Loan proceeds",
                    balance=self.running(account_id), bucket="loan_proceeds_ids")
        return d


# ---------------------------------------------------------------------------
# Personas
# ---------------------------------------------------------------------------

def _build_persona(b: _Builder, persona: str) -> None:
    sc = lambda n: f"{20 + n}-00-0{n}"
    if persona == "single_current_no_cards":
        b.account("acc-main", "Synthetic Current", "barclays", balance=1450.0, sort_code=sc(1), number="10000001")
        b.salary("acc-main", "ACME LTD", 2400)
        b.bill("acc-main", "COUNCIL TAX", 150, 20)
        b.bill("acc-main", "BROADBAND CO", 32.5, 8)
        b.bill("acc-main", "RENT LANDLORD", 800, 1, "Rent")
        # G504 shape: GYM CLUB (50, due yesterday) is unpaid in the rows but the live balance already dropped by it.
        b.bill("acc-main", "GYM CLUB", 50, 17, "Fitness", unpaid_this_month=True)
        b.accounts[-1]["looks_paid"] = {"drop": 50.0, "balance": 1450.0, "detected_at": "2026-11-18T08:00:00", "items": None}
        b.truth["bills"][-1]["looks_paid"] = True
        b.spends("acc-main", ["SUPERMARKET", "CORNER CAFE", "FUEL STATION"])
    elif persona == "two_current_one_card":
        b.account("acc-a", "Synthetic Main", "barclays", balance=1800.0, sort_code=sc(1), number="10000001")
        b.account("acc-b", "Synthetic Bills", "hsbc", balance=500.0, sort_code=sc(2), number="10000002")
        b.account("acc-card", "Synthetic Rewards Card", "amex", card=True, balance=-640.0)
        b.salary("acc-a", "ACME LTD", 2800)
        b.own_move("acc-a", "acc-b", 600, 26, sc(1), "10000001", sc(2), "10000002")
        b.bill("acc-b", "COUNCIL TAX", 160, 20)
        b.bill("acc-b", "GYM CLUB", 45, 12, "Fitness")
        b.card_cycle("acc-card", "acc-a", "AMERICAN EXPRESS", "37990011110020", 320)
        b.spends("acc-a", ["SUPERMARKET", "BAKERY"])
    elif persona == "joint_account_two_cards_one_issuer":
        b.account("acc-joint", "Synthetic Joint", "nationwide", balance=2100.0, sort_code=sc(3), number="10000003")
        b.account("acc-cardx", "Synthetic Card X", "mbna", card=True, balance=-410.0)
        b.account("acc-cardy", "Synthetic Card Y", "mbna", card=True, balance=-260.0)
        b.salary("acc-joint", "ACME LTD", 3100)
        b.bill("acc-joint", "MORTGAGE LENDER", 950, 3, "Mortgage")
        b.bill("acc-joint", "ENERGY CO", 120, 15, "Bills")
        b.card_cycle("acc-cardx", "acc-joint", "MBNA", "55120011110010", 180, due_day=24)
        b.card_cycle("acc-cardy", "acc-joint", "MBNA", "55120011110020", 120, due_day=24)
        b.spends("acc-joint", ["SUPERMARKET", "PHARMACY"])
    elif persona == "student_loan_drawdown_and_slc":
        b.account("acc-stu", "Synthetic Student Current", "santander", balance=3400.0, sort_code=sc(4), number="10000004")
        b.salary("acc-stu", "PART TIME CAFE", 900)
        b.loan_drawdown("acc-stu", "STUDENT FINANCE", 2200, date(2026, 11, 2))
        for m in b.months():
            d = m.replace(day=17)
            if d <= TODAY:
                b.tx("acc-stu", d, 38.0, "debit", b.describe("bill", "SLC REPAYMENT", d), "Debt", balance=b.running("acc-stu"), bucket="spend_ids")
        b.bill("acc-stu", "HALLS RENT", 520, 1, "Rent")
        b.spends("acc-stu", ["CAMPUS SHOP", "TAKEAWAY"], per_month=4, category="Eating Out")
    elif persona == "self_employed_business_account":
        b.account("acc-pers", "Synthetic Personal", "monzo", balance=900.0, sort_code=sc(5), number="10000005")
        b.account("acc-biz", "Synthetic Business", "tide", balance=4200.0, sort_code=sc(6), number="10000006")
        for d, amt, client in ((date(2026, 8, 14), 1800, "CLIENT ONE"), (date(2026, 9, 12), 2100, "CLIENT TWO"), (date(2026, 10, 15), 1950, "CLIENT ONE"), (date(2026, 11, 13), 2300, "CLIENT TWO")):
            b.tx("acc-biz", d, amt, "credit", b.describe("salary", f"{client} INVOICE", d), "Income", balance=b.running("acc-biz"), bucket="income_ids")
        b.own_move("acc-biz", "acc-pers", 1200, 20, sc(6), "10000006", sc(5), "10000005", label="OWNER DRAWINGS")
        b.bill("acc-biz", "ACCOUNTING SOFTWARE", 28, 5, "Bills")
        b.bill("acc-pers", "STUDIO RENT", 380, 2, "Rent")
        b.spends("acc-pers", ["SUPERMARKET", "COFFEE BAR"])
    elif persona == "two_cards_and_a_plan_on_one":
        b.account("acc-bc", "Synthetic Current", "barclays", balance=2100.0, sort_code=sc(1), number="10000001")
        b.account("acc-ca", "Synthetic Card Alpha", "amex", card=True, balance=-1200.0)
        b.account("acc-cb", "Synthetic Card Beta", "barclaycard", card=True, balance=-500.0)
        b.salary("acc-bc", "ACME LTD", 2900)
        b.bill("acc-bc", "COUNCIL TAX", 150, 20)
        b.card_cycle("acc-ca", "acc-bc", "AMERICAN EXPRESS", "37990011110030", 400)
        b.card_cycle("acc-cb", "acc-bc", "BARCLAYCARD", "49290011110040", 140, due_day=26)
        b.commitments.append({"_id": "plan-alpha", "name": "Alpha repayment", "amount": 1800.0, "target_date": "2027-09-24", "status": "active",
                              "source": "manual", "contributed": 0.0, "created_at": "2026-10-01", "funding_pots": [], "plan_kind": "card_repayment",
                              "card_account_id": "acc-ca", "source_account_id": "acc-bc",
                              "schedule": {"type": "arithmetic", "start_pence": 15000, "step_pence": 0, "step_unit": "period",
                                           "start_date": "2026-10-12", "count": 12, "end_date": None}})
        b.spends("acc-bc", ["SUPERMARKET"])
    elif persona == "pot_heavy_user":
        b.account("acc-cur", "Synthetic Current", "monzo", balance=700.0, sort_code=sc(7), number="10000007")
        for i, nm in enumerate(("Holiday", "Rainy day", "Car", "Gifts"), start=1):
            b.account(f"acc-pot{i}", f"{nm} pot", "monzo", balance=300.0 * i, savings=True, sort_code=sc(7), number=f"2000000{i}")
        b.salary("acc-cur", "ACME LTD", 2200)
        for i, amt in enumerate((100, 80, 60, 40), start=1):
            b.own_move("acc-cur", f"acc-pot{i}", amt, 28 - i, sc(7), "10000007", sc(7), f"2000000{i}", label=f"POT {i}")
        b.bill("acc-cur", "STREAMING SERVICE", 11, 9, "Entertainment")
        b.spends("acc-cur", ["SUPERMARKET", "CORNER CAFE"])
    elif persona == "salary_split_across_two_accounts":
        b.account("acc-s1", "Synthetic Salary", "lloyds", balance=1600.0, sort_code=sc(8), number="10000008")
        b.account("acc-s2", "Synthetic Second", "halifax", balance=900.0, sort_code=sc(9), number="10000009")
        b.salary("acc-s1", "ACME LTD", 1900, key_suffix="")
        for d in (date(2026, 7, 31), date(2026, 8, 28), date(2026, 9, 25), date(2026, 10, 30)):
            b.tx("acc-s2", d, 700.0, "credit", b.describe("salary", "ACME LTD BONUSPOT", d), "Income", balance=b.running("acc-s2"), bucket="income_ids")
        b.bill("acc-s1", "COUNCIL TAX", 140, 20)
        b.bill("acc-s2", "CAR INSURANCE", 65, 14, "Insurance")
        b.spends("acc-s1", ["SUPERMARKET"])
        b.spends("acc-s2", ["FUEL STATION"], per_month=2, category="Transport")
    elif persona == "eur_card_beside_gbp_accounts":
        b.account("acc-gbp", "Synthetic Current", "barclays", balance=1900.0, sort_code=sc(1), number="10000001")
        b.account("acc-eur", "Synthetic EUR Card", "revolut", card=True, balance=-210.0, currency="EUR")
        b.salary("acc-gbp", "ACME LTD", 2600)
        b.bill("acc-gbp", "COUNCIL TAX", 150, 20)
        for m in b.months():
            for dd in (6, 19):
                d = m.replace(day=dd)
                if d <= TODAY:
                    b.tx("acc-eur", d, round(b.rng.uniform(8, 60), 2), "debit", b.describe("merchant", "BOULANGERIE", d), "Eating Out",
                         balance=b.running("acc-eur"), bucket="spend_ids", currency="EUR")
        b.spends("acc-gbp", ["SUPERMARKET"])
    else:
        raise ValueError(persona)


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------

def _some_row(b: _Builder, ids: list[str], rng) -> dict:
    pool = [t for t in b.txns if t["_id"] in ids and date.fromisoformat(t["date"]) >= date(2026, 10, 1)]
    return rng.choice(pool or [t for t in b.txns if t["_id"] in ids])


def _apply_event(b: _Builder, event: str) -> None:
    rng = b.rng
    if event == "re_pull_new_ids":
        row = _some_row(b, b.truth["spend_ids"], rng)
        b.n += 1
        dup = {**row, "_id": f"t{b.n:04d}", "duplicate_of": row["_id"]}
        b.txns.append(dup)
        b.truth["duplicates"].append(dup["_id"])
    elif event == "backfilled_balance_and_id":
        row = _some_row(b, b.truth["spend_ids"], rng)
        row.pop("running_balance", None)
        row["backfilled"] = True
        row["running_balance"] = round(4100.0 + rng.random(), 2)
        row["provider_id"] = f"bf-{row['_id']}"
    elif event == "pending_then_booked":
        row = _some_row(b, b.truth["spend_ids"], rng)
        d = date.fromisoformat(row["date"]) - timedelta(days=1)
        b.n += 1
        pend = {**row, "_id": f"t{b.n:04d}", "date": d.isoformat(), "pending": True, "duplicate_of": row["_id"]}
        pend.pop("running_balance", None)
        b.txns.append(pend)
        b.truth["duplicates"].append(pend["_id"])
    elif event in ("bounced_direct_debit", "direct_debit_retry"):
        eligible = [x for x in b.truth["bills"] if not x.get("looks_paid") and x["paid_ids"]]
        if not eligible:
            return  # nothing paid this period to bounce
        bill = rng.choice(eligible)
        acc, amt = bill["account_id"], bill["amount"]
        d = date(2026, 11, bill["day"]) if date(2026, 11, bill["day"]) <= TODAY else date(2026, 11, 12)
        if event == "bounced_direct_debit":
            # A debit and its same-day reversal, beside the bill's own successful payment: nets to nothing.
            b.tx(acc, d, amt, "debit", b.describe("bill", bill["name"], d), "Bills", balance=b.running(acc), bucket="spend_ids")
            b.tx(acc, d, amt, "credit", b.describe("bill", bill["name"] + " UNPAID", d), "Bills", balance=b.running(acc), bucket="refund_ids")
        else:
            # The period's own payment is the retry: bounce, reversal, then the successful debit three days on.
            gone = set(bill["paid_ids"])
            b.txns[:] = [t for t in b.txns if t["_id"] not in gone]
            for key in ("genuine_ids", "spend_ids"):
                b.truth[key][:] = [i for i in b.truth[key] if i not in gone]
            b.tx(acc, d, amt, "debit", b.describe("bill", bill["name"], d), "Bills", balance=b.running(acc), bucket="spend_ids")
            b.tx(acc, d, amt, "credit", b.describe("bill", bill["name"] + " UNPAID", d), "Bills", balance=b.running(acc), bucket="refund_ids")
            retry = b.tx(acc, d + timedelta(days=3), amt, "debit", b.describe("bill", bill["name"], d), "Bills", balance=b.running(acc),
                         bucket="spend_ids")
            bill["paid_ids"] = [retry["_id"]]
    elif event in ("partial_card_payment", "overpayment"):
        if not b.truth["card_repayments"]:
            return
        rep = b.truth["card_repayments"][-1]
        d = date(2026, 11, 10)
        amt = round(rep["amount"] * (0.4 if event == "partial_card_payment" else 1.6), 2)
        base = next(t for t in b.txns if t["_id"] == rep["debit"])
        pay = b.tx(rep["payer"], d, amt, "debit", {k: base[k] for k in ("description",) if k in base} | {"merchant_name": base.get("merchant_name")},
                   "Debt", balance=b.running(rep["payer"]))
        leg = b.tx(rep["card"], d, amt, "credit", {"description": "PAYMENT RECEIVED - THANK YOU"}, "Debt", balance=b.running(rep["card"]))
        b.truth["card_repayments"].append({"card": rep["card"], "payer": rep["payer"], "debit": pay["_id"], "credit": leg["_id"], "amount": amt,
                                           "date": d.isoformat(), "event": event})
    elif event == "refund_after_close":
        row = _some_row(b, b.truth["spend_ids"], rng)
        d = date(2026, 11, 9)
        b.tx(row["account_id"], d, round(row["amount"] / 2, 2), "credit", {"description": f"REFUND {row.get('merchant_name') or row['description']}",
             "merchant_name": row.get("merchant_name")}, row["category"], balance=b.running(row["account_id"]), bucket="refund_ids")
    elif event == "two_unrelated_11_same_reference_same_day":
        acc = next(a["_id"] for a in b.accounts if a["type"] == "BANK" and a["subtype"] == "TRANSACTION")
        d = date(2026, 11, 12)
        for who in ("PERSON A", "PERSON B"):
            row = b.tx(acc, d, 11.0, "debit", {"description": f"FASTER PAYMENT {who}", "merchant_name": who}, "Eating Out",
                       ref="LUNCH", balance=b.running(acc), bucket="spend_ids")
            b.truth["twin_ids"].append(row["_id"])
        # A monthly series of one of them, so the cadence detector sees the twins as evidence.
        for m in (date(2026, 9, 12), date(2026, 10, 12)):
            for who in ("PERSON A",):
                b.tx(acc, m, 11.0, "debit", {"description": f"FASTER PAYMENT {who}", "merchant_name": who}, "Eating Out", ref="LUNCH",
                     balance=b.running(acc), bucket="spend_ids")
    else:
        raise ValueError(event)


def generate_case(persona: str, descriptor: str, events: list[str], seed: int) -> Case:
    b = _Builder(seed, descriptor)
    _build_persona(b, persona)
    for e in events:
        _apply_event(b, e)
    case_id = f"{persona}__{descriptor}__{'+'.join(events) or 'none'}__s{seed}"
    spec = {
        "name": case_id,
        "today": TODAY.isoformat(),
        "pay_period_config": PAY_CONFIG,
        "confirmed_income_streams": [],
        "accounts": b.accounts,
        "manual_accounts": [],
        "cashflow_cache": {"recurring_spend": b.cache_spend, "recurring_income": b.cache_income, "bnpl_commitments": [], "avg_daily_spend": 0},
        "transactions": b.txns,
        "commitments": b.commitments,
        "allocations": [],
        "card_terms": b.card_terms,
    }
    return Case(case_id, persona, descriptor, list(events), seed, spec, b.truth)


def slug(case_id: str) -> str:
    return case_id.replace("+", "-").replace("__", "--").replace("_", "-")


def cases(size: str = "fast") -> list[Case]:
    """`fast`: nine cases, every persona once, descriptors and events rotating so each of the seven formats
    and nine events appears (events: three per case, offset by the case index). `full`: the opt-in sweep,
    every persona x every descriptor format x three event windows (189 cases)."""
    out: list[Case] = []
    if size == "full":
        i = 0
        for p_i, persona in enumerate(PERSONAS):
            for d_i, desc in enumerate(DESCRIPTOR_FORMATS):
                for w in range(3):
                    start = (p_i + d_i + 3 * w) % len(EVENTS)
                    evs = [EVENTS[(start + k * 3) % len(EVENTS)] for k in range(3)]
                    out.append(generate_case(persona, desc, evs, seed=1000 + i))
                    i += 1
        return out
    for i, persona in enumerate(PERSONAS):
        desc = DESCRIPTOR_FORMATS[i % len(DESCRIPTOR_FORMATS)]
        evs = [EVENTS[(i + k * 3) % len(EVENTS)] for k in range(3)]
        out.append(generate_case(persona, desc, evs, seed=100 + i))
    return out
