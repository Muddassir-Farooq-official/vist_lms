"""The admission portal inside the bot: its setup (one JSON on the bot's settings), and the plain rules it runs on.

Setup (BotSettings.admission), every key optional; setup() fills the defaults:
    on            the portal's own switch (off: the bot is the simple question-and-answer bot it was before)
    deadline      last date to apply, "2027-01-31" or ""
    fee           processing fee in rupees for programs without their own
    accounts      how to pay: jazzcash {number, title}, easypaisa {number, title}, bank {bank, title, account, iban}
    programs      {program id: {min_matric, min_inter, w_matric, w_inter, w_test, subjects, fee}}
    scholarships  {merit: [[80, 25], [90, 50]], hafiz, sibling, employee, need_note, applies_to: tuition|total, combine: largest|add}
    documents     [{key, label, required}]
    live          {on, days: [0..6 Monday=0], from: "09:00", to: "16:00"}
    visits        {on, days, times: ["10:00", "12:00"], per_slot, ahead (days)}
    campaigns     [{slug, name}]
Nothing here touches the database.
"""
from __future__ import annotations

import copy
import re
from datetime import date, datetime, time, timedelta

DOCUMENTS = (
    {"key": "photo", "label": "Passport-size photo", "required": True},
    {"key": "cnic", "label": "CNIC / B-form", "required": True},
    {"key": "matric", "label": "Matric result card", "required": True},
    {"key": "inter", "label": "FSc / Inter result card", "required": True},
    {"key": "domicile", "label": "Domicile", "required": True},
    {"key": "father_cnic", "label": "Father's / guardian's CNIC", "required": True},
)
DEFAULTS: dict = {
    "on": False, "deadline": "", "fee": 0,
    "accounts": {"jazzcash": {"number": "", "title": ""}, "easypaisa": {"number": "", "title": ""},
                 "bank": {"bank": "", "title": "", "account": "", "iban": ""}},
    "programs": {},
    "scholarships": {"merit": [], "hafiz": 0, "sibling": 0, "employee": 0, "need_note": "", "applies_to": "tuition", "combine": "largest"},
    "documents": [dict(d) for d in DOCUMENTS],
    "live": {"on": False, "days": [0, 1, 2, 3, 4, 5], "from": "09:00", "to": "16:00"},
    "visits": {"on": False, "days": [0, 1, 2, 3, 4, 5], "times": ["10:00", "12:00"], "per_slot": 5, "ahead": 14},
    "campaigns": [],
    # entry tests and interviews: slots applicants pick in the chat once their fee is confirmed
    "tests": {"on": False, "roll_prefix": "", "slots": []},     # slot: {id, kind: test|interview, day, time, venue, capacity, programs: [ids] or []}
    "offer_days": 3,                                           # days to accept a seat from a merit list
    "challan_days": 7,                                         # the bank challan is due this many days after applying
}
RULE_DEFAULT = {"min_matric": 0, "min_inter": 0, "w_matric": 0, "w_inter": 100, "w_test": 0, "subjects": "", "fee": None,
                "seats": 0, "quotas": []}                      # quota: {key, name, seats}; open merit = seats - every quota
UPLOAD_TYPES = {"image/jpeg", "image/png", "application/pdf"}
UPLOAD_MAX = 5 * 1024 * 1024
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def setup(raw: dict | None) -> dict:
    """The saved setup with every default filled in (a deep copy, safe to change)."""
    out = copy.deepcopy(DEFAULTS)
    raw = raw or {}
    for k, v in raw.items():
        if k in ("accounts", "scholarships", "live", "visits", "tests") and isinstance(v, dict):
            for kk, vv in v.items():
                if k == "accounts" and isinstance(vv, dict):
                    out[k].setdefault(kk, {}).update(vv)
                else:
                    out[k][kk] = vv
        elif k in out:
            out[k] = copy.deepcopy(v)
    return out


def rule(s: dict, program_id: str) -> dict:
    return {**RULE_DEFAULT, **((s.get("programs") or {}).get(str(program_id)) or {})}


def fee_for(s: dict, program_id: str | None) -> int:
    if program_id:
        r = (s.get("programs") or {}).get(str(program_id)) or {}
        if r.get("fee") not in (None, ""):
            return max(0, int(r["fee"]))
    return max(0, int(s.get("fee") or 0))


# ------------------------------------------------------------------ formatting (what is stored and shown)
def phone(v: str) -> str | None:
    """Pakistani numbers in one shape: mobiles 0300-1234567, landlines 0992-383838 / 051-1234567; +92 becomes 0.
    Other countries keep their + and digits. None when it can't be a phone number."""
    d = re.sub(r"\D", "", v or "")
    plus = (v or "").strip().startswith("+") or (v or "").strip().startswith("00")
    if d.startswith("0092"):
        d = d[2:]
    if d.startswith("92") and len(d) == 12 and (plus or d[2] == "3"):
        d = "0" + d[2:]
    elif plus and not d.startswith("92"):
        d = d.lstrip("0")
        return "+" + d if 8 <= len(d) <= 15 else None
    if len(d) == 10 and d[0] == "3":
        d = "0" + d
    if len(d) == 11 and d.startswith("03"):
        return f"{d[:4]}-{d[4:]}"
    if 10 <= len(d) <= 11 and d.startswith("0") and d[1] != "3":
        cut = 3 if d[:3] in AREA3 else 4                     # 051-1234567, 021-12345678; 0992-383838
        return f"{d[:cut]}-{d[cut:]}"
    return None


AREA3 = {"021", "022", "041", "042", "044", "046", "047", "048", "051", "052", "053", "055", "061", "062", "071", "081", "091"}


def cnic(v: str) -> str | None:
    d = re.sub(r"\D", "", v or "")
    return f"{d[:5]}-{d[5:12]}-{d[12]}" if len(d) == 13 else None


EMAIL = re.compile(r"[a-z0-9._%+'-]+@[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}")
TYPOS = {"gmial.com": "gmail.com", "gmal.com": "gmail.com", "gmail.co": "gmail.com", "gamil.com": "gmail.com", "gmail.con": "gmail.com",
         "yahoo.co": "yahoo.com", "yaho.com": "yahoo.com", "hotmial.com": "hotmail.com", "outlok.com": "outlook.com"}


def email(v: str) -> str | None:
    e = (v or "").strip().lower().replace(" ", "")
    if not EMAIL.fullmatch(e):
        return None
    user, dom = e.rsplit("@", 1)
    return f"{user}@{TYPOS.get(dom, dom)}"


def masked(e: str) -> str:
    user, _, dom = (e or "").partition("@")
    return (user[:2] + "•" * max(1, len(user) - 2) + "@" + dom) if dom else e


def marks(v: str) -> float | None:
    """A percentage from "870/1100", "870 out of 1100", "79%", "79.5" or "A grade"-free text. None when unclear."""
    t = (v or "").lower().replace(",", "")
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:/|out of|of)\s*(\d+(?:\.\d+)?)", t)
    if m:
        got, tot = float(m.group(1)), float(m.group(2))
        return round(100 * got / tot, 2) if 0 < tot and 0 <= got <= tot else None
    m = re.search(r"(\d+(?:\.\d+)?)\s*%?", t)
    if m:
        p = float(m.group(1))
        return round(p, 2) if 0 <= p <= 100 else None
    return None


def rs(n: float | int) -> str:
    return f"Rs {float(n):,.0f}"


def pct(p: float) -> str:
    return f"{p:.2f}".rstrip("0").rstrip(".") + "%"


# ------------------------------------------------------------------ merit
def merit(r: dict, matric: float | None, inter: float | None, test: float | None) -> dict:
    """Eligibility and aggregate for one program's rule. Weights are percentages of the aggregate."""
    why = []
    if r["min_matric"] and matric is not None and matric < float(r["min_matric"]):
        why.append(f"Matric needs at least {pct(float(r['min_matric']))} (you have {pct(matric)})")
    if r["min_inter"] and inter is not None and inter < float(r["min_inter"]):
        why.append(f"FSc / Inter needs at least {pct(float(r['min_inter']))} (you have {pct(inter)})")
    parts, total_w, agg = [], 0.0, 0.0
    for key, label, val in (("w_matric", "Matric", matric), ("w_inter", "FSc / Inter", inter), ("w_test", "Entry test", test)):
        w = float(r.get(key) or 0)
        if w <= 0:
            continue
        if val is None:
            parts.append((label, w, None))
            continue
        parts.append((label, w, val))
        total_w += w
        agg += val * w / 100
    missing_test = any(p[0] == "Entry test" and p[2] is None for p in parts)
    return {"eligible": not why, "why": why, "aggregate": round(agg, 2), "counted_weight": total_w, "parts": parts,
            "missing_test": missing_test}


def merit_text(program: str, r: dict, m: dict) -> str:
    lines = [f"{program}:"]
    need = [f"Matric {pct(float(r['min_matric']))}" for _ in [0] if r["min_matric"]] + \
           [f"FSc / Inter {pct(float(r['min_inter']))}" for _ in [0] if r["min_inter"]]
    if need:
        lines.append("Minimum: " + " and ".join(need) + (f" ({r['subjects']})" if r.get("subjects") else "") + ".")
    elif r.get("subjects"):
        lines.append(f"Required: {r['subjects']}.")
    lines.append("")
    lines.append("✓ You are eligible to apply." if m["eligible"] else "✕ Not eligible yet: " + "; ".join(m["why"]) + ".")
    if m["parts"]:
        calc = " + ".join(f"{label} {pct(val)} × {pct(w)}" if val is not None else f"{label} ({pct(w)}, not taken yet)"
                          for label, w, val in m["parts"])
        lines.append("")
        if m["missing_test"]:
            test_w = next(w for label, w, val in m["parts"] if label == "Entry test")
            lines.append(f"Your aggregate so far: {pct(m['aggregate'])} out of {pct(m['counted_weight'])}; the entry test adds up to {pct(test_w)} more.")
        else:
            lines.append(f"Your aggregate: {pct(m['aggregate'])}")
        lines.append(f"({calc})")
    return "\n".join(lines)


# ------------------------------------------------------------------ scholarships
def scholarship(sch: dict, *, marks_pct: float | None, hafiz: bool, family: str) -> tuple[float, list[str], str]:
    """(discount %, the reasons, how they combine). family: "sibling" | "employee" | ""."""
    found: list[tuple[float, str]] = []
    tiers = sorted(((float(a), float(b)) for a, b in (sch.get("merit") or []) if b), reverse=True)
    if marks_pct is not None:
        hit = next(((m, p) for m, p in tiers if marks_pct >= m), None)
        if hit:
            found.append((hit[1], f"Merit scholarship ({pct(hit[0])}+ marks): {pct(hit[1])}"))
    if hafiz and float(sch.get("hafiz") or 0):
        found.append((float(sch["hafiz"]), f"Hafiz-e-Quran: {pct(float(sch['hafiz']))}"))
    if family in ("sibling", "employee") and float(sch.get(family) or 0):
        label = "Sibling studying here" if family == "sibling" else "Parent works here"
        found.append((float(sch[family]), f"{label}: {pct(float(sch[family]))}"))
    if not found:
        return 0.0, [], ""
    if sch.get("combine") == "add":
        return min(100.0, sum(p for p, _ in found)), [r for _, r in found], "add"
    best = max(found, key=lambda x: x[0])
    return best[0], [r for _, r in found], "largest"


def apply_discount(items: list[tuple[str, int]], off: float, applies_to: str) -> tuple[list[tuple[str, int, int]], int, int]:
    """[(label, amount, discount)], total before, total after. applies_to "tuition": only fees named tuition (all when none is)."""
    tuition = [i for i, (label, _) in enumerate(items) if "tuition" in label.lower()]
    on = set(tuition) if applies_to == "tuition" and tuition else set(range(len(items)))
    out = [(label, amt, round(amt * off / 100) if i in on else 0) for i, (label, amt) in enumerate(items)]
    before = sum(a for _, a, _ in out)
    return out, before, before - sum(d for _, _, d in out)


# ------------------------------------------------------------------ time: live chat hours, visit slots, the deadline
def hours_text(live: dict) -> str:
    days = sorted(int(d) for d in live.get("days") or [])
    if not days:
        return ""
    if days == list(range(days[0], days[-1] + 1)) and len(days) > 2:
        d = f"{DAYS[days[0]]} to {DAYS[days[-1]]}"
    else:
        d = ", ".join(DAYS[i] for i in days)
    return f"{d}, {live.get('from', '09:00')} to {live.get('to', '16:00')}"


def _hm(v: str) -> time:
    h, m = (v or "0:0").split(":")[:2]
    return time(int(h), int(m))


def live_open(live: dict, now: datetime) -> bool:
    if not live.get("on"):
        return False
    return now.weekday() in [int(d) for d in live.get("days") or []] and _hm(live.get("from", "09:00")) <= now.time() < _hm(live.get("to", "16:00"))


def visit_slots(v: dict, today: date, booked: dict[tuple[date, str], int], *, now: datetime | None = None) -> list[dict]:
    """Free slots from tomorrow on (today too, for times still 2 hours away): [{day, time, left, label}]."""
    if not v.get("on"):
        return []
    out = []
    days, per = [int(d) for d in v.get("days") or []], max(1, int(v.get("per_slot") or 1))
    for i in range(0, max(1, int(v.get("ahead") or 14)) + 1):
        d = today + timedelta(days=i)
        if d.weekday() not in days:
            continue
        for t in sorted(v.get("times") or []):
            if i == 0 and (now is None or datetime.combine(d, _hm(t)) < now.replace(tzinfo=None) + timedelta(hours=2)):
                continue
            left = per - booked.get((d, t), 0)
            if left > 0:
                out.append({"day": d.isoformat(), "time": t, "left": left, "label": f"{d.strftime('%a %d %b')}, {nice_time(t)}"})
    return out


def nice_time(t: str) -> str:
    try:
        return datetime.combine(date.today(), _hm(t)).strftime("%I:%M %p").lstrip("0")
    except ValueError:
        return t


def deadline_text(s: dict, today: date) -> tuple[str, int | None]:
    try:
        d = date.fromisoformat(s.get("deadline") or "")
    except ValueError:
        return "", None
    return d.strftime("%d %B %Y").lstrip("0"), (d - today).days


SLUG = re.compile(r"[a-z0-9][a-z0-9-]{1,38}")


# ------------------------------------------------------------------ tests, interviews, seats
def slot_label(slot: dict) -> str:
    try:
        d = date.fromisoformat(slot["day"]).strftime("%a %d %b %Y")
    except (KeyError, ValueError):
        d = slot.get("day", "")
    return f"{d}, {nice_time(slot.get('time', ''))}" + (f", {slot['venue']}" if slot.get("venue") else "")


def slots_for(s: dict, kind: str, program_id: str | None) -> list[dict]:
    """The test (or interview) slots a program's applicants may pick: those for every program, or naming this one."""
    t = s.get("tests") or {}
    if not t.get("on"):
        return []
    return [x for x in t.get("slots") or [] if x.get("kind") == kind and (not x.get("programs") or str(program_id) in [str(p) for p in x["programs"]])]


def needs_test(s: dict, program_id: str | None) -> bool:
    return bool(slots_for(s, "test", program_id))


def needs_interview(s: dict, program_id: str | None) -> bool:
    return bool(slots_for(s, "interview", program_id))


def seat_plan(r: dict) -> dict[str, int]:
    """{"": open merit seats, quota key: seats}. Open merit is what the quotas leave."""
    quotas = {q["key"]: max(0, int(q.get("seats") or 0)) for q in r.get("quotas") or [] if q.get("key")}
    return {"": max(0, int(r.get("seats") or 0) - sum(quotas.values())), **quotas}


def quota_names(r: dict) -> dict[str, str]:
    return {q["key"]: q.get("name") or q["key"] for q in r.get("quotas") or [] if q.get("key")}
