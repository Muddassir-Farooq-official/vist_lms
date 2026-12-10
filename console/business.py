"""The business at a glance (the Business page): money in by month, recurring revenue, what is still to come in,
renewals coming up, institutes at risk, plans, and growth.

Money in = payments recorded on subscription invoices (Billing) + payments on invoices made under Documents + receipts
made there on their own (a receipt made from an invoice's payment is not counted twice).
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal

from console import billing, service, trends
from console.db import DB


def _months(today: date, n: int = 12) -> list[date]:
    out, m = [], today.replace(day=1)
    for _ in range(n):
        out.append(m)
        m = (m - timedelta(days=1)).replace(day=1)
    return list(reversed(out))


def money_in(db: DB, today: date) -> list[dict]:
    months = _months(today)
    first = months[0].isoformat()
    by: dict[str, dict] = {m.strftime("%Y-%m"): {"subscriptions": Decimal(0), "other": Decimal(0)} for m in months}
    for p in db.all("SELECT received_on, amount FROM payments WHERE received_on >= ?", first):
        k = p["received_on"][:7]
        if k in by:
            by[k]["subscriptions"] += Decimal(p["amount"])
    for d in db.all("SELECT kind, issued_on, paid, payments, lines, discount_type, discount_value, tax_percent, from_id, status FROM documents "
                    "WHERE status != 'CANCELLED' AND kind IN ('INVOICE', 'RECEIPT')"):
        if d["kind"] == "RECEIPT":
            if d["from_id"]:
                continue                              # made from an invoice's payment: counted with the invoice
            k = d["issued_on"][:7]
            if k in by:
                from console.documents import totals

                by[k]["other"] += Decimal(totals({**d, "lines": json.loads(d["lines"] or "[]")})["total"])
            continue
        pays = json.loads(d["payments"] or "[]")
        for p in pays:
            k = (p.get("received_on") or "")[:7]
            if k in by:
                by[k]["other"] += Decimal(str(p.get("amount") or 0))
        rest = Decimal(d["paid"] or 0) - sum((Decimal(str(p.get("amount") or 0)) for p in pays), Decimal(0))
        if rest > 0 and d["issued_on"][:7] in by:      # marked paid when it was made
            by[d["issued_on"][:7]]["other"] += rest
    return [{"month": m.strftime("%b %Y"), "subscriptions": str(by[m.strftime("%Y-%m")]["subscriptions"]),
             "other": str(by[m.strftime("%Y-%m")]["other"]),
             "total": str(by[m.strftime("%Y-%m")]["subscriptions"] + by[m.strftime("%Y-%m")]["other"])} for m in months]


def overview(db: DB, today: date | None = None) -> dict:
    today = today or date.today()
    insts = db.all("SELECT * FROM institutes ORDER BY name")
    owes = billing.owes(db, today)
    owing = {r["id"]: r for r in owes["institutes"]}
    plans = {p["code"]: p["name"] for p in db.all("SELECT code, name FROM plans")}
    year0 = date(today.year, 1, 1).isoformat()
    paid_year = {r["institute_id"]: Decimal(str(r["s"])) for r in db.all(
        "SELECT institute_id, sum(CAST(amount AS REAL)) AS s FROM payments WHERE received_on >= ? GROUP BY institute_id", year0)}
    rows, by_plan = [], {}
    mrr_total = Decimal(0)
    for i in insts:
        p = billing.profile(db, i["id"])
        mrr = (Decimal(p["amount"]) / int(p["cycle_months"] or 1)).quantize(Decimal("0.01")) if p["set"] and Decimal(p["amount"]) > 0 else Decimal(0)
        s = service.summary(db, i)
        students = (s["counts"] or {}).get("students") or 0
        signed = (s["counts"] or {}).get("signed_in_last_7_days")
        exp = date.fromisoformat(i["expires_on"]) if i.get("expires_on") else None
        risk = []
        o = owing.get(i["id"]) or {}
        if o.get("overdue"):
            risk.append(f"{o['overdue']} overdue invoice{'s' if o['overdue'] > 1 else ''} ({o['days_overdue']} days)")
        if i.get("read_only") or (s.get("licence_state") or "").upper() in ("READ_ONLY", "EXPIRED"):
            risk.append("read-only")
        elif exp and exp < today:
            risk.append(f"licence ended {(today - exp).days} days ago")
        if not s["up"] and s["checked_at"]:
            risk.append("not answering")
        if signed == 0:
            risk.append("nobody signed in for 7 days")
        plan = plans.get(i.get("plan_code") or "", "Every module" if not i.get("plan_code") else i["plan_code"])
        bp = by_plan.setdefault(plan, {"plan": plan, "institutes": 0, "mrr": Decimal(0), "students": 0})
        bp["institutes"] += 1
        bp["mrr"] += mrr
        bp["students"] += students
        mrr_total += mrr
        rows.append({"id": i["id"], "name": i["name"], "plan": plan, "mrr": str(mrr), "students": students, "staff": (s["counts"] or {}).get("staff"),
                     "per_student": str((mrr / students).quantize(Decimal("0.01"))) if students and mrr else None,
                     "paid_this_year": str(paid_year.get(i["id"], Decimal(0)).quantize(Decimal("0.01"))),
                     "left": o.get("left", "0"), "expires_on": i.get("expires_on"),
                     "days_left": (exp - today).days if exp else None, "signed_in_7d": signed, "risk": risk})
    renewals = sorted([r for r in rows if r["days_left"] is not None and r["days_left"] <= 90], key=lambda r: r["days_left"])
    flow = money_in(db, today)
    this_m, last_m = Decimal(flow[-1]["total"]), Decimal(flow[-2]["total"])
    return {"currency": owes["currency"], "today": today.isoformat(),
            "kpis": {"mrr": str(mrr_total), "arr": str(mrr_total * 12), "institutes": len(insts),
                     "students": sum(r["students"] for r in rows),
                     "in_this_month": str(this_m), "in_last_month": str(last_m),
                     "in_last_12": str(sum((Decimal(f["total"]) for f in flow), Decimal(0))),
                     "to_collect": owes["totals"]["left"], "overdue": owes["totals"]["overdue"],
                     "renew_30": sum(1 for r in renewals if r["days_left"] <= 30), "at_risk": sum(1 for r in rows if r["risk"])},
            "money_in": flow,
            "renewals": [{**r, "window": "Ended" if r["days_left"] < 0 else ("30 days" if r["days_left"] <= 30 else ("60 days" if r["days_left"] <= 60 else "90 days"))}
                         for r in renewals],
            "at_risk": [r for r in rows if r["risk"]],
            "by_plan": sorted(({**v, "mrr": str(v["mrr"])} for v in by_plan.values()), key=lambda v: -Decimal(v["mrr"])),
            "institutes": sorted(rows, key=lambda r: -Decimal(r["mrr"])),
            "growth": trends.growth(db, 12, today)}
