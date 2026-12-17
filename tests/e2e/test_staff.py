"""Staff taking attendance and managing a section's roster."""

import threading
import time

from server.models import Attendance, AttendanceStatus, Section, Session, User
from tests.browser import LAB_ID, OFFERING, STUDENT, STUDENT_ID, TA, TEACHER


def attendance_of(database, student_id=STUDENT_ID):
    with database():
        rows = (Attendance.query.filter_by(student_id=student_id).join(Session)
                .order_by(Session.start_time).all())
        return [row.status for row in rows]


def test_ta_takes_attendance_and_the_student_sees_it(site, database):
    site.visit(f"{OFFERING}/section/{LAB_ID}", TA)
    site.click("Start Session")
    site.wait(lambda: not site.has_text("(not started)"))
    # the new session's card comes first, above the seeded one
    site.click("Present", site.card("Jimmy Xu"))
    site.wait(lambda: "btn-success" in site.button("Present", site.card("Jimmy Xu")).get_attribute("class"))
    site.wait(lambda: attendance_of(database) == [AttendanceStatus.present, AttendanceStatus.present])

    site.click("Absent", site.card("Jimmy Xu"))
    site.wait(lambda: attendance_of(database) == [AttendanceStatus.present, AttendanceStatus.absent])

    site.visit(f"{OFFERING}/history", STUDENT)
    rows = site.driver.find_elements("css selector", "table tbody tr")
    statuses = sorted(row.find_element("css selector", ".btn-success, .btn-danger").text for row in rows)
    assert statuses == ["Absent", "Present"]


def slow_set_attendance(site, monkeypatch, delay=1.0):
    """Make the server wait ``delay`` seconds before each set_attendance, as a
    busy server might. Returns a function giving how many it hasn't answered."""
    view = site.app.view_functions["offering.set_attendance"]
    lock, waiting = threading.Lock(), [0]

    def slow(*args, **kwargs):
        with lock:
            waiting[0] += 1
        try:
            time.sleep(delay)
            return view(*args, **kwargs)
        finally:
            with lock:
                waiting[0] -= 1

    monkeypatch.setitem(site.app.view_functions, "offering.set_attendance", slow)
    return lambda: waiting[0]


def test_attendance_clicks_show_at_once_and_save_in_order(site, database, monkeypatch):
    site.visit(f"{OFFERING}/section/{LAB_ID}", TA)
    site.click("Start Session")
    site.wait(lambda: not site.has_text("(not started)"))
    unanswered = slow_set_attendance(site, monkeypatch)

    def shown():
        card = site.card("Jimmy Xu")
        return [status for status in ("Present", "Excused", "Absent")
                if "outline" not in site.button(status, card).get_attribute("class")]

    for status in ("Absent", "Excused", "Present", "Absent"):
        site.button(status, site.card("Jimmy Xu")).click()
    # Shown at once, though the server takes seconds to answer all four.
    assert shown() == ["Absent"]
    site.wait(lambda: unanswered() > 0)
    # Earlier clicks' answers, arriving meanwhile, don't show their status again.
    while unanswered() > 0:
        assert shown() == ["Absent"]
    site.wait(lambda: attendance_of(database) == [AttendanceStatus.present, AttendanceStatus.absent])
    time.sleep(0.5)  # for the last answer to reach the page
    assert shown() == ["Absent"]


def test_teacher_adds_and_removes_students_from_the_roster(site, database):
    site.visit(f"{OFFERING}/section/{LAB_ID}", TEACHER)
    site.click("Roster")
    site.card("jimmyxu@example.com")

    # Sharon Lovera is a student in the fake Canvas course, but hasn't signed in to Sections yet.
    site.click("Add Students", site.card("They will be moved here."))
    modal = site.find('//*[contains(@class, "modal-dialog")]')
    modal.find_element("css selector", "input").send_keys("sharon@berkeley.edu")
    site.click("Add Student(s)", modal)
    site.card("sharon@berkeley.edu")

    site.click("Remove", site.card("jimmyxu@example.com"))
    site.wait(lambda: not site.has_text("jimmyxu@example.com"))

    def roster():
        with database() as session:
            return ([student.email for student in session.get(Section, LAB_ID).students],
                    session.get(User, STUDENT_ID).sections)
    site.wait(lambda: roster() == (["sharon@berkeley.edu"], []))


def test_ta_deletes_a_session_started_by_mistake(site, database):
    def sessions():
        with database():
            return Session.query.filter_by(section_id=LAB_ID).count()

    site.visit(f"{OFFERING}/section/{LAB_ID}", TA)
    assert attendance_of(database) == [AttendanceStatus.present]
    # The seeded session is the only one started, so the only one with a Delete button.
    # Not site.click, which can't wait behind the confirm dialog.
    site.button("Delete").click()
    assert "Its attendance for 1 student will be deleted too." in site.driver.switch_to.alert.text
    site.driver.switch_to.alert.dismiss()
    site.settle()
    assert sessions() == 1

    site.button("Delete").click()
    site.driver.switch_to.alert.accept()
    site.settle()
    site.wait(lambda: not site.driver.find_elements("xpath", '//button[normalize-space()="Delete"]'))
    assert site.has_text("(not started)")
    assert sessions() == 0
    assert attendance_of(database) == []


def missing_session_choices(site):
    """The dates Add Missing Session lists, once its modal has faded in: until then
    Selenium reads each item's text as ""."""
    def shown():
        texts = [i.text for i in site.driver.find_elements("css selector", ".modal .list-group-item")]
        return texts if texts and all(texts) else None
    return site.wait(shown)


def test_add_missing_session_lists_only_this_terms_weeks(site):
    # The course's term started on Wednesday 2023-08-23 and the lab meets on Mondays, so
    # the list is the 20 Mondays from August 28, not every week since sections' 2021 base week.
    site.visit(f"{OFFERING}/section/{LAB_ID}", TA)
    site.click("Add Missing Session")
    items = missing_session_choices(site)
    assert len(items) == 20
    assert items[0].startswith("Monday, August 28, 2023")


def test_add_missing_session_dates_are_berkeleys_wherever_the_browser_is(site):
    # The lab meets Mondays at 9am in Berkeley, which is 1am Tuesday in Tokyo.
    site.driver.execute_cdp_cmd("Emulation.setTimezoneOverride", {"timezoneId": "Asia/Tokyo"})
    try:
        site.visit(f"{OFFERING}/section/{LAB_ID}", TA)
        site.click("Add Missing Session")
        assert missing_session_choices(site)[0].startswith("Monday, August 28, 2023")
    finally:
        site.driver.execute_cdp_cmd("Emulation.setTimezoneOverride", {"timezoneId": ""})


def test_a_deleted_sections_page_says_so_and_links_home(site):
    # e.g. a bookmark to a section that was deleted, or removed by Reset Sections
    site.visit(f"{OFFERING}/section/999999", TA)
    site.wait(lambda: site.has_text("Couldn't open section"))
    assert site.has_text("Section #999999 doesn't exist in this course. It may have been deleted.")
    site.click("Back to course home")
    site.wait(lambda: site.driver.current_url.rstrip("/") == f"{site.base_url}{OFFERING}")
    assert not site.has_text("Couldn't open section")
