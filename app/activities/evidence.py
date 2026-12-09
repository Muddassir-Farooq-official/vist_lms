"""What each activity needs as evidence, and whether it has it.

A type's checklist is a list of evidence kind codes. Most kinds are a file labelled with that kind (attendance sheet,
notification...). Three are written on the record itself: REPORT (the report text, or a file labelled Report),
RESOURCE_PERSON (at least one guest speaker / resource person) and STUDENTS (the students who took part are picked).
Photos are counted against the type's minimum.
"""
from __future__ import annotations

# code -> label, in the order they are offered; seeded as built-in evidence kinds
BUILT_IN: tuple[tuple[str, str], ...] = (
    ("NOTIFICATION", "Notification / permission letter"),
    ("ATTENDANCE_SHEET", "Attendance sheet"),
    ("REPORT", "Report"),
    ("RESOURCE_PERSON", "Resource person's details"),
    ("FEEDBACK", "Feedback forms"),
    ("CERTIFICATE", "Certificates"),
    ("PARENT_CONSENT", "Parents' consent"),
    ("TRAVEL_LIST", "Travelling students list"),
    ("PROGRAMME", "Programme of events"),
    ("BILL", "Bill / budget"),
    ("STUDENTS", "Students who took part (picked)"),
    ("OTHER", "Other"),
)
WRITTEN_ON_RECORD = {"REPORT", "RESOURCE_PERSON", "STUDENTS"}   # met by the record itself (REPORT also by a file)
NOT_A_CHECK = {"OTHER"}                                          # a file kind only, never asked for

# name, checklist, min photos, needs approval first, shown on portals once verified
DEFAULT_TYPES: tuple[tuple[str, tuple[str, ...], int, bool, bool], ...] = (
    ("Seminar", ("NOTIFICATION", "ATTENDANCE_SHEET", "REPORT", "RESOURCE_PERSON", "FEEDBACK"), 3, True, True),
    ("Workshop", ("NOTIFICATION", "ATTENDANCE_SHEET", "REPORT", "CERTIFICATE"), 5, True, True),
    ("Guest lecture", ("NOTIFICATION", "ATTENDANCE_SHEET", "RESOURCE_PERSON"), 3, False, True),
    ("Conference", ("NOTIFICATION", "ATTENDANCE_SHEET", "REPORT", "RESOURCE_PERSON"), 5, True, True),
    ("Student week", ("NOTIFICATION", "PROGRAMME", "ATTENDANCE_SHEET", "REPORT"), 10, True, True),
    ("Sports day", ("NOTIFICATION", "PROGRAMME", "REPORT"), 5, True, True),
    ("Competition", ("NOTIFICATION", "REPORT", "STUDENTS"), 3, True, True),
    ("Study tour / trip", ("NOTIFICATION", "PARENT_CONSENT", "TRAVEL_LIST", "REPORT"), 5, True, True),
    ("Community service", ("NOTIFICATION", "REPORT"), 3, True, True),
    ("Awareness walk", ("NOTIFICATION", "REPORT"), 3, True, True),
    ("Health / clinical camp", ("NOTIFICATION", "REPORT"), 5, True, False),
    ("Celebration", ("REPORT",), 3, False, True),
    ("Other", ("REPORT",), 3, True, True),
)


def check(*, checklist: list[str], min_photos: int, labels: dict[str, str], photos: int, file_kinds: set[str],
          has_report_text: bool, guests: int, participants: int) -> dict:
    """{"items": [{"code", "label", "done"}], "done": n, "total": n, "complete": bool, "missing": [labels]}"""
    items = []
    for code in checklist:
        if code in NOT_A_CHECK:
            continue
        if code == "REPORT":
            done = has_report_text or "REPORT" in file_kinds
        elif code == "RESOURCE_PERSON":
            done = guests > 0
        elif code == "STUDENTS":
            done = participants > 0
        else:
            done = code in file_kinds
        items.append({"code": code, "label": labels.get(code, code.replace("_", " ").title()), "done": done})
    if min_photos > 0:
        items.append({"code": "PHOTOS", "label": f"At least {min_photos} photo{'s' if min_photos != 1 else ''} ({photos})", "done": photos >= min_photos})
    done = sum(1 for i in items if i["done"])
    return {"items": items, "done": done, "total": len(items), "complete": done == len(items),
            "missing": [i["label"] for i in items if not i["done"]]}
