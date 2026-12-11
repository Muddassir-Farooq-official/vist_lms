"""Mark Attendance (design 1B): the class is chosen on a calendar -- red days still need attendance, green are done --
on both the administration's and the teachers' page; the hidden <select> stays the source of truth."""
from pathlib import Path


def test_the_class_picker_is_a_calendar_on_both_pages():
    js = Path("static/js/attendance-common.js").read_text()
    assert "function buildCalendar(select, sessions, c)" in js and "buildCalendar(select, sessions, c);" in js
    assert 'select.dispatchEvent(new Event("change", { bubbles: true }))' in js       # the pages' own code runs as before
    assert "box._sync" in js                                                          # "Mark Now" and links move the calendar
    assert 'aria-pressed="' in js and "aria-label=" in js                            # days and classes are buttons with names
    css = Path("static/css/dashboard.css").read_text()
    for k in (".att-cal-native { display: none !important; }", ".att-cal-day.missing", ".att-cal-day.done", ".att-cal-class.on"):
        assert k in css
    for page in ("static/js/admin-attendance.js", "static/js/faculty-attendance.js"):
        assert "AU.fillSessionSelect(sessionSelect" in Path(page).read_text()
