"""Modules an institute's plan can switch on or off. Everything not listed here is the core and always on.

Each module names what belongs to it:
  pages   -- the page name after the portal, /dashboard/<portal>/<page>... (e.g. "payroll" covers /dashboard/admin/payroll
             and /dashboard/accounts/payroll)
  portals -- whole portals, /dashboard/<portal>... (e.g. the library's own portal)
  api     -- the first part of the API path, /api/v1/<api>/...
A switched-off module disappears from the menus and the server refuses its pages and API (app/licence/guard.py).
The console (console/plans.py) uses the same keys.
"""
from __future__ import annotations

MODULES: dict[str, dict] = {
    "fees": {"label": "Fees & accounts", "about": "Fee plans, challans, payments, fines, refunds, monthly charges, OneBill, the books.",
             "pages": ["fees", "fee-defaulters", "fines", "refunds", "monthly-charges", "onebill", "finance", "finance-reports"],
             "portals": [], "api": ["fees", "fee-defaulters", "fines", "monthly-charges", "onebill", "finance-reports", "accounts"]},
    "payroll": {"label": "HR & payroll", "about": "Monthly payroll, payslips, advances, staff attendance and leave pay rules.",
                "pages": ["payroll", "payslips", "staff-attendance"], "portals": [], "api": ["payroll", "staff-attendance"]},
    "library": {"label": "Library", "about": "Catalogue, issue and return, requests, overdue books, library fines.",
                "pages": ["library", "library-books"], "portals": ["library"], "api": ["library"]},
    "hostel": {"label": "Hostel", "about": "Rooms, allotments, the warden's portal.", "pages": ["hostel"], "portals": ["warden"], "api": ["hostel"]},
    "transport": {"label": "Transport", "about": "Routes, buses and students on them.", "pages": ["transport"], "portals": [], "api": ["transport"]},
    "store": {"label": "Store & purchases", "about": "Inventory, assets and purchase requests.", "pages": ["inventory", "assets", "purchases"],
              "portals": [], "api": ["inventory", "assets", "purchases"]},
    "exams": {"label": "Exams office", "about": "Date sheets, seating plans, paper files, admit cards and supplementary exams.",
              "pages": ["datesheets", "seating", "paper-files", "supplementary"], "portals": [], "api": ["exam-paper-files", "supplementary"]},
    "clinical": {"label": "Clinical & internship", "about": "Clinical rotations, logbooks and internships.", "pages": ["clinical", "internship"],
                 "portals": [], "api": ["clinical", "internship"]},
    "alumni": {"label": "Alumni", "about": "Graduates, their news and the alumni portal.", "pages": ["alumni"], "portals": ["alumni"], "api": ["alumni"]},
    "obe": {"label": "Outcome-based education (OBE)", "about": "CLOs, PLOs and their attainment.", "pages": ["obe"], "portals": [], "api": ["obe"]},
    "messaging": {"label": "SMS & WhatsApp", "about": "Messages to students, parents and staff by SMS and WhatsApp.", "pages": ["sms"],
                  "portals": [], "api": ["sms", "wa"]},
    "gate": {"label": "Gate & visitors", "about": "The gate log book, visitors and gate passes.", "pages": ["gate"], "portals": ["gate"], "api": ["gate"]},
    "quality": {"label": "Quality & feedback", "about": "Course feedback, self-assessment, mentoring and teacher performance.",
                "pages": ["feedback", "self-assessments", "mentoring", "performance"], "portals": [],
                "api": ["feedback", "self-assessments", "mentoring", "performance"]},
    "parents": {"label": "Parents' portal", "about": "Parents sign in to see their children's attendance, marks and fees.", "pages": [],
                "portals": ["parent"], "api": ["parents"]},
}
ALL = tuple(MODULES)


def disabled_parts(enabled: list[str] | None) -> dict:
    """Pages, portals and API prefixes of the modules that are off. enabled = None means every module is on."""
    if enabled is None:
        return {"modules": [], "pages": set(), "portals": set(), "api": set()}
    off = [k for k in MODULES if k not in set(enabled)]
    return {"modules": off,
            "pages": {p for k in off for p in MODULES[k]["pages"]},
            "portals": {p for k in off for p in MODULES[k]["portals"]},
            "api": {p for k in off for p in MODULES[k]["api"]}}


def module_of(kind: str, part: str, enabled: list[str] | None) -> str | None:
    """The switched-off module a page / portal / API part belongs to, or None."""
    if enabled is None:
        return None
    for k, m in MODULES.items():
        if k not in enabled and part in m[kind]:
            return k
    return None
