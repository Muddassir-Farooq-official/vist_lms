"""Editable institute policy.

The values live on the global `settings` object (app/core/config.py), which every
module already reads. Defaults come from .env; an administrator's saved value
(table policy_settings) overrides it. Each worker re-reads the table at most
every REFRESH_SECONDS (see refresh_if_stale, called by a middleware), so a change
reaches every worker within a minute and the one that saved it immediately.
Only keys this module has itself overridden are ever restored, so nothing else
that adjusts `settings` is disturbed.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import ValidationAppError

REFRESH_SECONDS = 60


@dataclass(frozen=True)
class Policy:
    key: str
    label: str
    group: str
    kind: type
    minimum: float
    maximum: float
    help: str


POLICY: tuple[Policy, ...] = (
    Policy("attendance_eligibility_threshold_percent", "Minimum attendance to pass (%)", "Attendance", float, 0, 100,
           "Below this, a student cannot pass the course even with good marks."),
    Policy("attendance_fine_threshold_percent", "Fine at or below (%)", "Attendance", float, 0, 100,
           "At attendance lock, a student at or below this is fined."),
    Policy("attendance_drop_threshold_percent", "Drop from course at or below (%)", "Attendance", float, 0, 100,
           "At attendance lock, a student at or below this is withdrawn from the course."),
    Policy("attendance_fine_amount", "Attendance fine (Rs.)", "Attendance", float, 0, 1_000_000, "Amount of each attendance fine."),
    Policy("two_factor_required_for_admins", "Administrators must use two-step sign-in", "Sign-in security", int, 0, 1,
           "After the password, a 6-digit code from an authenticator app on their phone. It also applies to anyone given money or control "
           "rights on Access control. Turning this off lets them sign in with the password alone; their set-up is kept for when it is turned back on."),
    Policy("two_factor_remember_days", "Remember a device for", "Sign-in security", int, 1, 90,
           "When 'remember this device' is ticked, the code is not asked again on that browser or phone for this many days. A new device always asks."),
    Policy("attendance_fine_mode", "How attendance fines work", "Attendance", int, 0, 1,
           "Per subject by band: each short subject is fined by its band before final exams; paying lets marks decide; below the lowest band "
           "an administrator decides. One per term: the older rule (one fine at lock, automatic drop)."),
    Policy("attendance_band1_from", "Band 1 starts at (%)", "Attendance", float, 0, 100, "From here up to the minimum to pass."),
    Policy("attendance_band1_amount", "Band 1 fine per subject (Rs.)", "Attendance", float, 0, 1_000_000, ""),
    Policy("attendance_band2_from", "Band 2 starts at (%)", "Attendance", float, 0, 100, "From here up to band 1."),
    Policy("attendance_band2_amount", "Band 2 fine per subject (Rs.)", "Attendance", float, 0, 1_000_000, ""),
    Policy("attendance_band3_from", "Band 3 starts at (%)", "Attendance", float, 0, 100,
           "From here up to band 2. Below it the student is listed for an administrator's decision (drop, allow with a fine, or excuse)."),
    Policy("attendance_band3_amount", "Band 3 fine per subject (Rs.)", "Attendance", float, 0, 1_000_000, ""),
    Policy("attendance_weekly_warnings", "Weekly warning when a subject is in a fine band", "Attendance", int, 0, 1,
           "Every Monday: an app notification to the student (and an SMS if that is on under SMS messages) naming the subject, the attendance and the fine it would mean."),
    Policy("attendance_warning_min_classes", "Warn only after this many classes", "Attendance", int, 1, 100,
           "So one absence in the first week does not set off a warning."),
    Policy("attendance_marking_window_minutes", "Teacher marking window (minutes)", "Attendance", int, 5, 1440,
           "How long after a class ENDS the teacher can still mark it; after that it needs a correction request."),
    Policy("attendance_late_after_days", "Late attendance after (days)", "Attendance", int, 0, 60,
           "A register sent this many days after the class is late: the teacher is warned, it still needs approval, and once approved the penalty below is taken on their next payslip. 0 = never."),
    Policy("attendance_late_penalty", "Penalty per class marked late (Rs.)", "Attendance", float, 0, 100_000,
           "Per class. 0 = no penalty (it is still shown as late)."),
    Policy("missed_class_alerts", "Alert when a teacher on campus misses a class", "Attendance", int, 0, 1,
           "When a class's marking window closes with no attendance although its teacher had checked in, every administrator gets a notification (Attendance -> Teachers)."),
    Policy("withdrawal_deadline_days", "Course withdrawal deadline (days after the term starts)", "Attendance", int, 0, 200,
           "Before it a withdrawal leaves no mark; after it the course shows as W on the transcript and only the office can withdraw a student."),
    Policy("promotion_max_courses_to_clear", "Promotion: max failed courses still to clear", "Promotion", int, 0, 20,
           "Advance Semester holds back a student with more failed (not yet passed) courses than this."),
    Policy("promotion_min_cgpa", "Promotion: minimum CGPA", "Promotion", float, 0, 4,
           "Advance Semester holds back a student whose CGPA is below this."),
    Policy("admit_card_requires_fees_cleared", "Withhold admit card while fees are overdue (1 = yes, 0 = no)", "Exams", int, 0, 1,
           "With 1, a student with any overdue fee instalment gets an admit card marked WITHHELD until it is paid."),
    Policy("exam_students_per_invigilator", "Exam duty: one teacher on duty for every ... students", "Exams", int, 1, 500,
           "Used to suggest how many teachers each paper needs, e.g. 30 means 2 teachers for 45 students."),
    Policy("supplementary_max_grade_points", "Supplementary: highest grade points a pass can earn (0 = no cap)", "Exams", float, 0, 4,
           "Many universities cap a supplementary pass, e.g. 2.0 means at most a C. With no cap the normal grade applies."),
    Policy("sms_on_attendance_fine", "SMS when an attendance fine is issued (1 = yes, 0 = no)", "SMS", int, 0, 1, "Each SMS costs money."),
    Policy("sms_on_attendance_warning", "SMS the weekly attendance warning", "SMS", int, 0, 1, "At most one SMS a week per student, only while a subject is in a fine band."),
    Policy("sms_on_datesheet", "SMS when a datesheet is published (1 = yes, 0 = no)", "SMS", int, 0, 1, "Each SMS costs money."),
    Policy("sms_on_results", "SMS when results are published (1 = yes, 0 = no)", "SMS", int, 0, 1, "One SMS per student per course published."),
    Policy("sms_on_fee_overdue", "SMS weekly reminder for overdue fees (1 = yes, 0 = no)", "SMS", int, 0, 1, "At most once a week per student."),
    Policy("sms_on_fee_reminder", "SMS fee reminder before the due date (1 = yes, 0 = no)", "SMS", int, 0, 1,
           "7 days and 3 days before a challan is due, and on the due date; only while it is unpaid. The app message is always sent."),
    Policy("sms_on_parent_weekly", "SMS parents on Monday when a child needs attention (1 = yes, 0 = no)", "SMS", int, 0, 1,
           "Only when something changed since the last note: attendance below 75%, low marks so far, or missed assignments."),
    Policy("sms_on_school_absence", "School: message the guardian when a child is absent or late (1 = yes, 0 = no)", "SMS", int, 0, 1,
           "Sent as soon as the morning roll call is saved; a correction to Present is sent too."),
    Policy("sms_on_homework", "School: send the guardian the day's homework in the evening (1 = yes, 0 = no)", "SMS", int, 0, 1,
           "One message per child with every subject's homework of the day."),
    Policy("sms_on_ptm", "School: tell the guardian when a parent-teacher meeting day is set (1 = yes, 0 = no)", "SMS", int, 0, 1,
           "Parents then book a time in the parent portal."),
    Policy("sms_on_reg_no_reminder", "SMS a student whose university Reg No is missing before the batch's deadline (1 = yes, 0 = no)", "SMS", int, 0, 1,
           "Once a week, at most every 3 days in the last week. Affiliated programs only."),
    Policy("school_weight_first_term", "School: weight of the 1st Term exam in the year's result (%)", "Exams", float, 0, 100,
           "The three weights are shared out among the exams actually held, so they need not add up to 100."),
    Policy("school_weight_mid_term", "School: weight of the Mid-Term exam in the year's result (%)", "Exams", float, 0, 100, "See the 1st Term weight."),
    Policy("school_weight_final", "School: weight of the Final exam in the year's result (%)", "Exams", float, 0, 100, "See the 1st Term weight."),
    Policy("school_pass_percent", "School: pass marks overall (%)", "Exams", float, 0, 100, "A student passes with at least this % overall ..."),
    Policy("school_subject_pass_percent", "School: pass marks in each subject (%)", "Exams", float, 0, 100, "... and at least this % in every subject."),
    Policy("school_fee_due_day", "School: monthly fee vouchers are due on this day of the month (1-28)", "Fees", int, 1, 28,
           "Vouchers are made on the 1st; a voucher paid after this day gets the late fine."),
    Policy("school_late_fine", "School: late fine on a monthly voucher paid after its due date (Rs., once)", "Fees", float, 0, 100000,
           "Charged once, not per day. 0 = no late fine. Counts for vouchers not yet paid."),
    Policy("school_sibling_discount_second", "School: sibling discount for the 2nd child (% off tuition)", "Fees", float, 0, 100,
           "Brothers and sisters are matched by the guardian's CNIC; the eldest pays in full."),
    Policy("school_sibling_discount_third", "School: sibling discount for the 3rd and later children (% off tuition)", "Fees", float, 0, 100,
           "See the 2nd child."),
    Policy("school_admission_due_days", "School: days to pay an admission voucher", "Fees", int, 1, 60,
           "Also for a month's voucher made after its due date (a student who joined late in the month)."),
    Policy("sms_on_school_fee", "School: message the guardian when a fee voucher is ready (1 = yes, 0 = no)", "SMS", int, 0, 1,
           "Once a month, and for an admission voucher. Reminders before the due date are sent as for every fee."),
    Policy("homework_digest_hour", "School: hour of the evening homework message (0-23)", "Institute", int, 0, 23,
           "Families get one message with all of the day's homework from this hour."),
    Policy("sms_on_exam_duty", "Message a teacher when they are put on or taken off exam duty (1 = yes, 0 = no)", "SMS", int, 0, 1,
           "To the teacher's own mobile. By WhatsApp when it is set up."),
    Policy("sms_on_warning", "Message the guardian when a student is given a warning (1 = yes, 0 = no)", "SMS", int, 0, 1,
           "Also when the action on a final warning is decided. By WhatsApp when it is set up."),
    Policy("sms_on_fee_paid", "Message when a fee payment is received (1 = yes, 0 = no)", "SMS", int, 0, 1,
           "To the student and guardian, for every payment however it was paid. On WhatsApp the receipt is attached."),
    Policy("sms_on_certificate_ready", "Message when a requested certificate is ready (1 = yes, 0 = no)", "SMS", int, 0, 1,
           "On WhatsApp the certificate itself is attached."),
    Policy("sms_on_security_alert", "SMS administrators on a security alert (1 = yes, 0 = no)", "SMS", int, 0, 1,
           "Sent to administrators' own mobile numbers (their employee record) and the institute phone if it is a mobile. "
           "At most once per half hour for the same kind of attack."),
    Policy("sms_to_guardian", "Also send each SMS to the guardian (1 = yes, 0 = no)", "SMS", int, 0, 1,
           "Uses the guardian's contact number on the student record."),
    Policy("sms_quiet_from_hour", "No messages from (hour, 0-23)", "SMS", int, 0, 23,
           "Ordinary messages wait in the queue until the morning. Security alerts, password resets and payment receipts still go at once."),
    Policy("sms_quiet_to_hour", "...until (hour, 0-23)", "SMS", int, 0, 23, "The same hour in both = no quiet time."),
    Policy("sms_daily_limit", "Most messages a day (0 = no limit)", "SMS", int, 0, 1_000_000,
           "A guard against a mistake costing a lot: once reached, the rest wait for the next day."),
    Policy("notify_sound_tone", "Tone for a new notification (0 = off)", "Notifications", int, 0, 6,
           "Plays in the portal (also in a background tab) when a notification arrives. Browsers play sound only after the page was clicked once."),
    Policy("notify_sound_urgent_tone", "Tone for urgent notices and final warnings (0 = same as normal)", "Notifications", int, 0, 7,
           "Urgent announcements and final warnings."),
    Policy("notify_sound_volume", "Notification volume (%)", "Notifications", int, 5, 100, "How loud the tone is."),
    Policy("notify_sound_repeat", "How many times the tone plays", "Notifications", int, 1, 5, "Urgent notices play at least twice."),
    Policy("phone_alert_vibrate", "Vibrate on Android phones (1 = yes, 0 = no)", "Notifications", int, 0, 1,
           "A longer pattern for urgent notices. iPhones always use their own setting."),
    Policy("phone_alert_keep_urgent", "Urgent alerts stay until tapped (1 = yes, 0 = no)", "Notifications", int, 0, 1,
           "On computers and many Android phones the alert stays on screen until it is opened."),
    Policy("student_card_valid_months", "Student ID cards are valid for (months)", "Certificates", int, 1, 36,
           "From the day the card is printed; usually a term (4 to 6 months). The online check shows 'Expired' after it. Staff cards: 1 year."),
    Policy("certificate_fee_bonafide", "Bonafide certificate fee (Rs., 0 = free)", "Certificates", float, 0, 1_000_000,
           "Charged when the office approves a student's request; the student downloads it once the challan is paid."),
    Policy("certificate_fee_character", "Character certificate fee (Rs., 0 = free)", "Certificates", float, 0, 1_000_000,
           "Charged when the office approves a student's request; the student downloads it once the challan is paid."),
    Policy("certificate_fee_completion", "Completion certificate fee (Rs., 0 = free)", "Certificates", float, 0, 1_000_000,
           "Charged when the office approves a student's request; the student downloads it once the challan is paid."),
    Policy("certificate_fee_provisional", "Provisional certificate (result) fee (Rs., 0 = free)", "Certificates", float, 0, 1_000_000,
           "Charged when the office approves a student's request; the student downloads it once the challan is paid."),
    Policy("certificate_fee_migration", "Migration certificate / NOC fee (Rs., 0 = free)", "Certificates", float, 0, 1_000_000,
           "Charged when the office approves a student's request; the student downloads it once the challan is paid."),
    Policy("certificate_fee_fee_clearance", "Fee clearance letter fee (Rs., 0 = free)", "Certificates", float, 0, 1_000_000,
           "Charged when the office approves a student's request; the student downloads it once the challan is paid."),
    Policy("notify_family_absence", "Tell the student and parents (on their phones) when a student is marked absent in a class (1 = yes, 0 = no)", "Reports", int, 0, 1,
           "A portal notification, pushed to phones that allowed notifications. Once per class."),
    Policy("hostel_mess_fee", "Monthly mess fee for a new hostel resident (Rs., 0 = no mess)", "Fees & fines", float, 0, 1_000_000,
           "Given to each student checked in from now on; the warden can change it for one student. Charged through the month's hostel draft."),
    Policy("notify_hostel_absence", "Tell the student and parents when a hostel resident is absent at the night roll call (1 = yes, 0 = no)", "Reports", int, 0, 1,
           "A portal notification, pushed to phones that allowed notifications. Once per night."),
    Policy("notify_family_results", "Tell the student and parents (on their phones) when a course result is published (1 = yes, 0 = no)", "Reports", int, 0, 1,
           "A portal notification, pushed to phones that allowed notifications."),
    Policy("morning_summary", "Send administrators a morning summary at 8 AM, Monday to Saturday (1 = yes, 0 = no)", "Reports", int, 0, 1,
           "Money, attendance, work waiting and problems; as a notification, emailed to anyone with email notices on."),
    Policy("monthly_report_notice", "Tell the principal on the 1st that last month's report is ready (1 = yes, 0 = no)", "Reports", int, 0, 1,
           "Fees, class attendance, results, staff attendance and leave for the month, with a PDF. Always on the Monthly report page."),
    Policy("activity_remind_after_days", "Activity records: remind the coordinators this many days after an activity if evidence is missing (0 = never)",
           "Reports", int, 0, 60, "Photos, files or the report still missing (the type's evidence checklist). Once per activity."),
    Policy("activity_escalate_after_days", "Activity records: tell the principal this many days after, if evidence is still missing (0 = never)",
           "Reports", int, 0, 90, "Everyone who verifies activities is told. Once per activity."),
    Policy("activity_approval_reminder_days", "Activity records: remind approvers this many days before a proposed activity not yet decided (0 = never)",
           "Reports", int, 0, 30, "Once per activity."),
    Policy("fee_backdated_grace_days", "Late fee grace for backdated instalments (days)", "Fees", int, 0, 90,
           "An instalment created after its due date accrues a late fee only this many days after creation."),
    Policy("purchase_over_estimate_percent", "Purchases: re-approve the price when it is more than this % over the estimate", "Accounts", float, 0, 1000,
           "The goods are received, but cannot be paid until an administrator approves the higher price."),
    Policy("fee_late_fee_cap", "Late fee: most one instalment can build up (Rs., 0 = no cap)", "Fees", float, 0, 1_000_000,
           "Stops a forgotten instalment from growing a late fee without limit."),
    Policy("school_mode", "Institute type: 0 = college / university, 1 = school", "Institute", int, 0, 1,
           "A school gets classes (Playgroup to Class 12, O / A Levels), sections and class teachers, and school words in the menus."),
    Policy("fee_late_fee_grace_days", "Late fee: grace days after the due date", "Fees", int, 0, 60,
           "No late fee is charged for this many days after an instalment falls due; after that it counts from the end of the grace days. "
           "It never runs while a student is suspended or after they leave."),
    Policy("fee_late_fee_auto_post", "Late fee: add it to Fines when a late instalment is paid", "Fees", int, 0, 1,
           "When on, the moment a late instalment is paid (at the counter, by challan or online), its late fee is added to the student's Fines, "
           "so it shows in Fines and is collected. When off, late fees are only shown, and become fines when someone posts them."),
    Policy("fee_late_fee_double_every_days", "Late fee: double the daily rate every ... days (0 = never)", "Fees", int, 0, 365,
           "E.g. every week with a Rs. 50 daily late fee: Rs. 50 a day in the first week late, Rs. 100 a day in the second, Rs. 200 in the third, and so on. "
           "It applies to every overdue instalment, counting its late days from the due date."),
    Policy("fee_late_fee_max_per_day", "Late fee: highest daily rate (Rs., 0 = no limit)", "Fees", float, 0, 1_000_000,
           "The doubling stops at this daily rate. Together with the cap on one instalment's total late fee, it keeps a forgotten fee from growing without limit."),
    Policy("purchase_second_approval_above", "Purchases: flag in the activity log above (Rs., 0 = never)", "Accounts", float, 0, 100_000_000,
           "One approval is final. A purchase above this amount that one person both asked for (or recorded) and approved is flagged in the activity log."),
    Policy("one_bill_convenience_fixed", "1Bill: charge added to each online payment (Rs.)", "Fees", float, 0, 10_000,
           "Added to what the student pays through 1Bill (bank app, JazzCash, Easypaisa), to cover the bank's charge. 0 = none."),
    Policy("one_bill_convenience_percent", "1Bill: charge added to each online payment (% of the challan)", "Fees", float, 0, 10,
           "Added on top of the fixed charge, as a percentage of the challan. 0 = none."),
    Policy("fee_payment_max_backdate_days", "Payments may be dated back at most (days)", "Fees", int, 1, 365,
           "Staff cannot record a payment dated earlier than this."),
    Policy("payroll_default_working_days", "Working days in a month (0 = each person's own working days)", "Payroll", int, 0, 31,
           "A day's pay = basic salary / working days. Off: each person's own working days in the month, from their timing in Staff attendance "
           "(someone who works 8 days a month earns basic / 8 a day). On: one number for everyone, e.g. 26. Can also be changed per payroll and per person."),
    Policy("payroll_attendance_deductions", "Deduct absences and late arrivals from pay (1 = yes, 0 = no)", "Payroll", int, 0, 1,
           "Uses Staff attendance: every working day with no mark is an absence, as Staff attendance shows it. Someone with no marks at all "
           "in a month is flagged in the payroll draft, so the absent days can be set to 0 for anyone who does not mark attendance. "
           "In a month when nobody's attendance was recorded at all, nothing is deducted."),
    Policy("payroll_casual_leaves_staff", "Casual leaves per month: non-teaching staff", "Payroll", int, 0, 10,
           "Absences up to this many in a month are not deducted."),
    Policy("payroll_sick_leaves_per_year", "Sick leave a year", "Payroll", int, 0, 60,
           "Paid sick leave per calendar year, given through leave applications. Beyond it, leave can be approved as unpaid."),
    Policy("payroll_short_leave_minutes", "Short leave a month", "Payroll", int, 0, 480,
           "Minutes of approved short leave a month (arriving late or leaving early by arrangement) not counted as late / early. Beyond it, a late mark."),
    Policy("payroll_casual_leaves_teacher", "Casual leaves per month: teachers", "Payroll", int, 0, 10,
           "Set it to 0 to deduct every absence."),
    Policy("payroll_income_tax", "Deduct income tax on salary (1 = yes, 0 = no)", "Payroll", int, 0, 1,
           "Off until you turn it on. Uses the tax slabs and each person's tax setting in Payroll -> Income tax: basic plus taxable "
           "allowances, less absence and late deductions, taxed as a twelfth of the year's tax; bonuses at what they add. "
           "Remove any income tax you added by hand as a deduction item first, or it is taken twice."),
    Policy("payroll_probation_months", "Probation after joining (months): no casual leave", "Payroll", int, 0, 24,
           "During probation every absence is deducted and casual leave cannot be applied for. Counted from the joining date "
           "(joined 15 September, 3 months: casual leave from 15 December). 0 = no probation."),
    Policy("payroll_late_marks_per_day", "Late arrivals / early leavings that equal one day's pay", "Payroll", int, 1, 31,
           "E.g. 4: four late arrivals or early check-outs in a month cut one day's pay (eight cut two)."),
    Policy("payroll_missing_checkout_counts", "A day with no check-out counts as leaving early (1 = yes, 0 = no)", "Payroll", int, 0, 1,
           "Stops people from simply not marking out."),
    Policy("payroll_security_percent", "Security deposit: % of basic held each month", "Payroll", float, 0, 100,
           "Held from each payslip until the total equals one basic salary. Set it to 0 to hold nothing. Can be changed per employee."),
    Policy("payroll_advance_max_salary_multiple", "Salary advance: most one employee may owe (x basic salary)", "Payroll", float, 0.1, 6,
           "1 means at most one month's basic salary outstanding in advances, including the one being asked for. Every advance needs administrator approval."),
    Policy("pay_clearance_on", "Hold the salary of anyone whose duties are not done (1 = yes, 0 = no)", "Pay clearance", int, 0, 1,
           "When payroll is prepared, recalculated or sent for approval, the payslip of anyone not clear for that month is held with the reason, "
           "and the rest are paid as usual. Once they are clear the hold comes off (or the held payslip is paid on its own). Only an administrator "
           "can excuse someone, with a reason. See Payroll -> Pay clearance."),
    Policy("pay_clearance_warn_from_day", "Warn staff from this day of the month", "Pay clearance", int, 1, 28,
           "From this day, anyone with something still to do sees a dialog once a day after signing in: their salary can be held until they complete it."),
    Policy("pay_clearance_tasks", "Check: tasks completed (1 = yes, 0 = no)", "Pay clearance", int, 0, 1,
           "Staff and teachers: tasks due in or before the month still not done. A task waiting for the assigner to confirm counts as done."),
    Policy("pay_clearance_class_attendance", "Check: class attendance marked (1 = yes, 0 = no)", "Pay clearance", int, 0, 1,
           "Teachers: classes of the month with no attendance taken. A correction request already sent counts as done; a substitute answers for the class they covered."),
    Policy("pay_clearance_lesson_topics", "Check: lesson topics filled in (1 = yes, 0 = no)", "Pay clearance", int, 0, 1,
           "Teachers: classes held in the month with no topic in the lesson plan."),
    Policy("pay_clearance_results", "Check: results submitted for ended terms (1 = yes, 0 = no)", "Pay clearance", int, 0, 1,
           "Teachers: courses whose term has ended (plus the grace days below) with marks not yet submitted for approval. Ongoing and future terms are not checked."),
    Policy("pay_clearance_results_grace_days", "Days after a term ends to submit results", "Pay clearance", int, 0, 90,
           "E.g. 7: a term that ended on the 10th needs its results submitted by the 17th before they count against pay."),
    Policy("pay_clearance_results_lookback_days", "Results: only terms that ended in the last ... days", "Pay clearance", int, 30, 730,
           "Older terms are left out, so results from before the portal was used (or long settled on paper) never hold a salary."),
    Policy("todo_reminder_hour", "Remind staff with no to-do list today, from this hour (0 = never)", "Tasks", int, 0, 23,
           "E.g. 15: at 3 pm, staff who have not written today's list get a notification (once a day, not on Sundays). "
           "Their list then shows in the monthly to-do report."),
    Policy("amount_display", "Amounts on dashboard cards", "Display", int, 0, 2,
           "Full (Rs. 4,045,000), K / M (Rs. 4.05M) or lakh / crore (Rs. 40.45 lakh). Only the summary cards change; tables, receipts, "
           "challans, reports and downloads always show the full amount. Hover or tap a card to see the exact figure."),
    Policy("teacher_load_min_credit_hours", "Teacher load: at least (credit hours a week)", "Teaching load", int, 0, 60,
           "A teacher below this is shown as under-loaded on Timetable -> Teachers. Each teacher can have their own range."),
    Policy("teacher_load_max_credit_hours", "Teacher load: at most (credit hours a week)", "Teaching load", int, 1, 60,
           "Giving a teacher a section that takes them above this is refused, unless an administrator gives a reason (kept in the activity log)."),
    Policy("graduation_min_cgpa", "Lowest CGPA that can graduate", "Exams", float, 0, 4,
           "The degree audit asks for every curriculum course passed and at least this CGPA before a student is marked graduated."),
)
BY_KEY = {p.key: p for p in POLICY}

_defaults: dict[str, object] = {}
_applied: set[str] = set()
_last_refresh = 0.0


def _default(key: str):
    if key not in _defaults:
        _defaults[key] = getattr(settings, key)
    return _defaults[key]


def current() -> list[dict]:
    from app.policy.ui import UI, ui_for

    from app import edition

    order = {k: i for i, k in enumerate(UI)}
    ed = edition.cached()
    out = sorted([{"key": p.key, "label": p.label, "group": p.group, "type": p.kind.__name__, "min": p.minimum, "max": p.maximum,
                   "help": p.help, "value": getattr(settings, p.key), "default": _default(p.key), "overridden": p.key in _applied,
                   "ui": ui_for(p.key, p.group, p.label, p.minimum, p.maximum)}
                  for p in POLICY], key=lambda r: order.get(r["key"], len(order)))      # in the order Settings shows them
    if ed["locked"]:                                 # the owner console chose the edition: the type is fixed here
        for r in out:
            if r["key"] == "school_mode":
                r["ui"] = {**r["ui"], "locked": f"Set by your portal provider: this is the {ed['label']} edition."}
    return out


def sections() -> list[dict]:
    from app.policy.ui import SECTIONS

    return [{"name": n, "about": a} for n, a in SECTIONS]


def _coerce(p: Policy, raw) -> float | int:
    try:
        v = p.kind(raw)
        if p.kind is int and float(raw) != int(float(raw)):
            raise ValueError
    except (TypeError, ValueError):
        raise ValidationAppError(f"{p.label}: must be a {'whole number' if p.kind is int else 'number'}.")
    if not (p.minimum <= v <= p.maximum):
        raise ValidationAppError(f"{p.label}: must be between {p.minimum:g} and {p.maximum:g}.")
    return v


def _check_consistency(values: dict) -> None:
    drop, fine, elig = (values["attendance_drop_threshold_percent"], values["attendance_fine_threshold_percent"],
                        values["attendance_eligibility_threshold_percent"])
    if not (drop < fine <= elig):
        raise ValidationAppError(
            f"Attendance thresholds must satisfy drop ({drop:g}%) < fine ({fine:g}%) <= minimum to pass ({elig:g}%).")
    lo, hi = values.get("teacher_load_min_credit_hours", 0), values.get("teacher_load_max_credit_hours", 60)
    if lo > hi:
        raise ValidationAppError(f"Teacher load: the least ({lo:g}) cannot be more than the most ({hi:g}) credit hours.")
    b1, b2, b3 = values["attendance_band1_from"], values["attendance_band2_from"], values["attendance_band3_from"]
    if not (b3 < b2 < b1 < elig):
        raise ValidationAppError(
            f"Attendance bands must go down in order: band 1 from {b1:g}% < minimum to pass ({elig:g}%), band 2 from {b2:g}% below that, "
            f"band 3 from {b3:g}% below that.")


async def apply_from_db(session: AsyncSession) -> None:
    global _last_refresh
    from app.policy.models import PolicySetting

    rows = {r.key: r.value for r in (await session.execute(select(PolicySetting))).scalars()}
    for p in POLICY:
        _default(p.key)
        if p.key in rows:
            setattr(settings, p.key, p.kind(float(rows[p.key])) if p.kind is int else p.kind(rows[p.key]))
            _applied.add(p.key)
        elif p.key in _applied:
            setattr(settings, p.key, _default(p.key))
            _applied.discard(p.key)
    # The institute's name, logos, colour and bank details (Settings -> Institute) are refreshed the same way.
    try:
        from app.branding.service import apply_from_db as apply_branding

        async with session.begin_nested():
            await apply_branding(session)
    except Exception:  # noqa: BLE001 - before its migration the table does not exist; keep the current values
        pass
    try:                                      # the product (edition) name the pages show, read with the rest
        from app import edition

        async with session.begin_nested():
            await edition.get(session, fresh=True)
    except Exception:  # noqa: BLE001
        pass
    _last_refresh = time.monotonic()


async def refresh_if_stale() -> None:
    if time.monotonic() - _last_refresh < REFRESH_SECONDS:
        return
    from app.core.database import AsyncSessionLocal

    try:
        async with AsyncSessionLocal() as session:
            await apply_from_db(session)
    except Exception:  # the table may not exist yet (before migrations); keep the current values
        globals()["_last_refresh"] = time.monotonic()


async def update(session: AsyncSession, changes: dict, *, actor_id: uuid.UUID) -> list[dict]:
    from app.audit.service import AuditService
    from app.policy.models import PolicySetting

    unknown = [k for k in changes if k not in BY_KEY]
    if unknown:
        raise ValidationAppError(f"Unknown setting(s): {', '.join(unknown)}.")
    if "school_mode" in changes:
        from app import edition

        e = await edition.get(session, fresh=True)
        if e["locked"] and changes["school_mode"] is not None and int(float(changes["school_mode"])) != (1 if e["kind"] == "school" else 0):
            raise ValidationAppError(f"This portal is the {e['label']} edition. Only your portal provider can change the institute type.")
    await apply_from_db(session)
    new = {p.key: getattr(settings, p.key) for p in POLICY}
    reset = [k for k, v in changes.items() if v is None]
    for k, v in changes.items():
        new[k] = _default(k) if v is None else _coerce(BY_KEY[k], v)
    _check_consistency(new)

    before = {k: getattr(settings, k) for k in changes}
    now = datetime.now(timezone.utc)
    for k, v in changes.items():
        row = await session.get(PolicySetting, k)
        if k in reset:
            if row is not None:
                await session.delete(row)
            continue
        if row is None:
            session.add(PolicySetting(key=k, value=str(new[k]), updated_by=actor_id, updated_at=now))
        else:
            row.value, row.updated_by, row.updated_at = str(new[k]), actor_id, now
    await session.flush()
    await AuditService(session).log(actor_user_id=actor_id, action="policy.updated", entity_type="policy", entity_id=None,
                                    before={k: before[k] for k in changes}, after={k: new[k] for k in changes})
    await apply_from_db(session)
    return current()


def reset_for_tests() -> None:
    """Put back every value this module overrode and force a re-read on the next request."""
    global _last_refresh
    for k in list(_applied):
        setattr(settings, k, _defaults[k])
    _applied.clear()
    from app.branding.service import reset_for_tests as reset_branding

    reset_branding()
    _last_refresh = 0.0