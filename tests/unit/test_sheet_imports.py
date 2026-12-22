"""Importing sections and enrollment from a spreadsheet, and importing sections again."""

import csv
import re
from io import StringIO
from unittest.mock import patch

from sqlalchemy import event

from canvasapi.exceptions import Forbidden, InvalidAccessToken, Unauthorized

from flask import g

from server.import_sheet import (
    import_enrollment, import_enrollment_from_url, import_sections, import_sections_from_url, parse_time_string,
)
from server.models import Failure, Offering, Section, User, db
from tests.unit.support import CS61A, DATA8, CourseTestCase, canvas_course, lab


class SheetImportsTests(CourseTestCase):
    def test_enrollment_import_keeps_same_type_sections_in_other_offerings(self):
        self.enroll_known_in_data8()  # in DATA 8's Lab
        cs61a_lab = db.session.get(Section, self.section_id)
        cs61a_lab.staff = db.session.get(User, self.staff_id)
        cs61a_lab.start_time = parse_time_string("M", "10:00a")
        db.session.commit()
        with self.app.test_request_context():
            g.offering = Offering.query.filter_by(canvas_id=CS61A).one()
            import_enrollment(iter([
                ["Student Email", "Student Name", "Staff Email", "Location", "Day", "Start", "Type"],
                ["known@test", "Known", "staff@test", "Room", "M", "10:00a", "Lab"],
            ]))
        db.session.remove()
        sections = {s.id for s in db.session.get(User, self.known_id).sections}
        self.assertEqual(sections, {self.section_id, self.data8_section_id})

    def test_times_can_be_written_as_google_sheets_shows_them(self):
        eight_thirty = parse_time_string("M", "08:30a")
        for time in ("8:30a", "8:30 AM", "8:30am", "08:30 am", "8:30 A", " 8:30 AM "):
            with self.subTest(time=time):
                self.assertEqual(parse_time_string("M", time), eight_thirty)
        self.assertEqual(parse_time_string("M", "8:30:00 AM"), eight_thirty)
        self.assertEqual(parse_time_string("M", "8:30:15 AM"), eight_thirty + 15)
        self.assertEqual(parse_time_string("M", "2:15 PM"), parse_time_string("M", "02:15p"))
        # 12 AM is midnight and 12 PM is noon.
        self.assertEqual(parse_time_string("M", "12:30 PM") - parse_time_string("M", "12:30 AM"), 12 * 3600)
        self.assertEqual(parse_time_string("M", "12:30 AM"), eight_thirty - 8 * 3600)
        for time in ("10:00", "10am", "8:30 AMX", "8:30  AM", "13:00 PM", "0:30 AM", "8:30:60 AM"):
            with self.subTest(time=time), self.assertRaises(Failure):
                parse_time_string("M", time)

    def test_sheet_times_are_integers(self):
        # Section times are Integer columns. Postgres rejects a float such as
        # 1629817200.0; SQLite silently stores it, so check before it's saved.
        self.assertEqual(parse_time_string("T", "08:00a"), 1629817200)  # Tue 2021-08-24 8am PDT
        with self.app.test_request_context(), patch.object(db.session, "commit"):
            g.offering = Offering.query.filter_by(canvas_id=CS61A).one()
            import_sections(iter([
                ["Email", "Name", "Capacity", "Location", "Day", "Start", "End", "Tags", "Can Self Enroll", "Type"],
                ["staff@test", "Staff", "35", "The Moon", "T", "08:00a", "09:30p", "", "TRUE", "Lab"],
            ]))
            [section] = [s for s in db.session.new if isinstance(s, Section)]
            self.assertEqual((section.start_time, section.end_time), (1629817200, 1629865800))
            self.assertIs(type(section.start_time), int)
            self.assertIs(type(section.end_time), int)

    def test_reimporting_sections_updates_them_instead_of_duplicating(self):
        rows = [
            ["staff@test", "Staff", "30", "Room A", "M", "10:00a", "11:00a", "", "TRUE", "Lab"],
            ["staff@test", "Staff", "30", "Room B", "M", "10:00a", "11:00a", "", "TRUE", "Lab"],
        ]
        self.assertEqual(self.import_cs61a_sections(*rows), (2, 0))
        room_a = Section.query.filter_by(course="cs61a", location="Room A").one()
        room_a.students.append(db.session.get(User, self.known_id))
        db.session.commit()
        room_a_id = room_a.id

        # A new TA, a bigger room, and a new section.
        rows[0] = ["new@test", "New TA", "40", "Room A", "M", "10:00a", "11:00a", " Scholars, ", "FALSE", "Lab"]
        rows.append(["staff@test", "Staff", "30", "Room C", "T", "10:00a", "11:00a", "", "TRUE", "Lab"])
        self.assertEqual(self.import_cs61a_sections(*rows), (1, 2))
        self.assertEqual(Section.query.filter_by(course="cs61a", location="Room A").count(), 1)
        room_a = db.session.get(Section, room_a_id)
        self.assertEqual((room_a.staff.email, room_a.capacity, room_a.tags, room_a.can_self_enroll),
                         ("new@test", 40, ["Scholars"], False))
        self.assertEqual([s.id for s in room_a.students], [self.known_id])
        # The section from setUp, at another time, is left alone.
        self.assertIsNotNone(db.session.get(Section, self.section_id))

    def test_reimport_tells_sections_at_the_same_time_and_place_apart_by_staff(self):
        other = User(email="other@test", name="Other")
        other.set_role("cs61a", is_staff=True)
        db.session.add(other)
        db.session.commit()
        rows = [
            ["staff@test", "Staff", "30", "Online", "M", "10:00a", "11:00a", "", "TRUE", "Discussion"],
            ["other@test", "Other", "30", "Online", "M", "10:00a", "11:00a", "", "TRUE", "Discussion"],
        ]
        self.assertEqual(self.import_cs61a_sections(*rows), (2, 0))
        rows[1][2] = "50"
        self.assertEqual(self.import_cs61a_sections(*rows), (0, 2))
        capacities = {s.staff.email: s.capacity for s in Section.query.filter_by(location="Online")}
        self.assertEqual(capacities, {"staff@test": 30, "other@test": 50})

    def test_reimport_cannot_shrink_a_section_below_its_enrollment(self):
        section = db.session.get(Section, self.section_id)
        section.students.append(db.session.get(User, self.known_id))
        db.session.commit()
        with self.assertRaisesRegex(Exception, "^Row 2: .*1 students are already enrolled"):
            # setUp's lab is in Room from 0 to 3600, which isn't a weekday time,
            # so match it directly.
            with patch("server.import_sheet.parse_time_string", side_effect=[0, 3600]):
                self.import_cs61a_sections(
                    ["staff@test", "Staff", "0", "Room", "M", "10:00a", "11:00a", "", "TRUE", "Lab"])
        db.session.remove()
        self.assertEqual(db.session.get(Section, self.section_id).capacity, 30)

    def test_sheet_time_errors_name_the_row(self):
        with self.assertRaisesRegex(Exception, "^Row 3: End time 09:00a must be after start time 10:00a."):
            self.import_cs61a_sections(
                ["staff@test", "Staff", "30", "Room A", "M", "10:00a", "11:00a", "", "TRUE", "Lab"],
                ["staff@test", "Staff", "30", "Room B", "M", "10:00a", "09:00a", "", "TRUE", "Lab"])
        self.assertEqual(Section.query.filter_by(location="Room A").count(), 0)


ENROLLMENT_HEADER = ["Student Email", "Student Name", "Staff Email", "Location", "Day", "Start", "Type"]


class SheetReadErrorTests(CourseTestCase):
    def test_a_sheet_that_cant_be_read_logs_why(self):
        # Staff are told to share the sheet; the log keeps the real cause.
        for import_from_url, sheet in ((import_sections_from_url, "Sections"), (import_enrollment_from_url, "Enrollment")):
            with self.subTest(sheet=sheet), self.app.test_request_context(), \
                    patch("server.import_sheet.read_spreadsheet", side_effect=RuntimeError("SERVICE_DISABLED")), \
                    self.assertLogs(self.app.logger, "ERROR") as logs:
                with self.assertRaisesRegex(Failure, f"sheet named '{sheet}'"):
                    import_from_url("https://docs.google.com/spreadsheets/d/abc/edit")
            self.assertIn(f"Couldn't read the '{sheet}' sheet", logs.output[0])
            self.assertIn("SERVICE_DISABLED", logs.output[0])


class EnrollmentImportTests(CourseTestCase):
    """Importing enrollment: who ends up where, and how much it asks the database."""

    def setUp(self):
        super().setUp()
        # Two of the staff member's labs at the same time, in Room and Room 2.
        first = db.session.get(Section, self.section_id)
        first.start_time = parse_time_string("M", "10:00a")
        second = lab("cs61a", location="Room 2")
        second.staff, second.start_time = first.staff, first.start_time
        db.session.add(second)
        db.session.commit()
        self.second_id = second.id

    def import_rows(self, *rows, header=ENROLLMENT_HEADER):
        with self.app.test_request_context():
            g.offering = Offering.query.filter_by(canvas_id=CS61A).one()
            import_enrollment(iter([header, *rows]))
        db.session.remove()

    def selects_for(self, students):
        """How many SELECTs importing ``students`` new students runs."""
        selects = []

        def count(conn, cursor, statement, *args):
            if statement.lstrip().upper().startswith("SELECT"):
                selects.append(statement)

        rows = [[f"student{i}-{students}@test", "New", "staff@test", "Room", "M", "10:00a", "Lab"]
                for i in range(students)]
        event.listen(db.engine, "before_cursor_execute", count)
        try:
            self.import_rows(*rows)
        finally:
            event.remove(db.engine, "before_cursor_execute", count)
        return len(selects)

    def test_reads_people_and_sections_once_however_many_rows(self):
        self.assertEqual(self.selects_for(30), self.selects_for(3))
        self.assertEqual(len(db.session.get(Section, self.section_id).students), 33)

    def test_a_new_student_listed_twice_is_added_once_and_moved(self):
        self.import_rows(["new@test", "New", "staff@test", "Room", "M", "10:00a", "Lab"],
                         ["NEW@test", "New", "staff@test", "Room 2", "M", "10:00a", "Lab"])
        student = User.query.filter(User.email.ilike("new@test")).one()
        self.assertEqual(student.email, "new@test")
        self.assertEqual([s.id for s in student.sections], [self.second_id])
        self.assertIn("cs61a", student.student_offerings)

    def test_an_export_can_be_imported_again(self):
        self.make_staff_admin()
        known = db.session.get(User, self.known_id)
        with_ta = db.session.get(Section, self.section_id)
        # No TA, a location that's exported with an apostrophe before it, and a start with seconds.
        no_ta = Section(course="cs61a", name="Discussion", location="-1 Evans", description="", capacity=30,
                        can_self_enroll=True, start_time=parse_time_string("Th", "2:15:30 PM"),
                        end_time=parse_time_string("Th", "3:00 PM"))
        no_location = Section(course="cs61a", name="Tutoring", location=None, description="", capacity=5,
                              can_self_enroll=True, start_time=parse_time_string("F", "12:00 PM"),
                              end_time=parse_time_string("F", "1:00 PM"))
        no_location.staff = with_ta.staff
        known.sections.extend([with_ta, no_ta, no_location])
        db.session.add_all([no_ta, no_location])
        db.session.commit()
        expected = {with_ta.id, no_ta.id, no_location.id}

        exported = self.api("export_rosters").get_json()["data"]["custom"]["rosters"]
        header, *rows = csv.reader(StringIO(exported))
        self.assertEqual(header, [*ENROLLMENT_HEADER, "Section ID"])
        self.assertEqual(len(rows), 3)
        db.session.get(User, self.known_id).sections = []
        db.session.commit()

        self.import_rows(*rows, header=header)
        self.assertEqual({s.id for s in db.session.get(User, self.known_id).sections}, expected)

    def reimport_export(self):
        """Export CS 61A's assignments, take "known" out of their sections, and import the file."""
        exported = self.api("export_rosters").get_json()["data"]["custom"]["rosters"]
        header, *rows = csv.reader(StringIO(exported))
        db.session.get(User, self.known_id).sections = []
        db.session.commit()
        self.import_rows(*rows, header=header)
        return [s.id for s in db.session.get(User, self.known_id).sections]

    def test_an_export_can_be_imported_after_a_ta_leaves(self):
        self.make_staff_admin()
        # Once a TA, and no longer in the course on bCourses.
        gone = User(email="gone@test", name="Gone", canvas_id="77", canvas_courses={})
        section = db.session.get(Section, self.second_id)
        section.staff = gone
        section.students.append(db.session.get(User, self.known_id))
        db.session.add(gone)
        db.session.commit()
        self.assertEqual(self.reimport_export(), [self.second_id])
        self.assertEqual(User.query.filter_by(email="gone@test").one().staff_offerings, set())

    def test_an_export_can_be_imported_with_logins_for_emails(self):
        # As complete_login saves people whose email bCourses doesn't share.
        self.make_staff_admin()
        known = db.session.get(User, self.known_id)
        known.email = "1234567"
        section = db.session.get(Section, self.section_id)
        section.staff.email = "7654321"
        section.students.append(known)
        db.session.commit()
        self.assertEqual(self.reimport_export(), [self.section_id])

    def test_the_section_id_tells_apart_sections_that_are_otherwise_the_same(self):
        self.make_staff_admin()
        first, second = (db.session.get(Section, i) for i in (self.section_id, self.second_id))
        first.staff = second.staff = None
        first.location = second.location = "Zoom"
        second.students.append(db.session.get(User, self.known_id))
        db.session.commit()
        self.assertEqual(self.reimport_export(), [self.second_id])

        header = [*ENROLLMENT_HEADER, "Section ID"]
        for section_id in ("", "999999"):  # none, and one that's been deleted
            with self.subTest(section_id=section_id), \
                    self.assertRaisesRegex(Failure, "^Row 2: 2 sections match no TA"):
                self.import_rows(["known@test", "Known", "", "Zoom", "M", "10:00a", "Lab", section_id], header=header)
            db.session.remove()

    def test_editing_an_exported_row_moves_the_student(self):
        # The Section ID still names the section they were in, but the location is another's.
        self.import_rows(["known@test", "Known", "staff@test", "Room 2", "M", "10:00a", "Lab", str(self.section_id)],
                         header=[*ENROLLMENT_HEADER, "Section ID"])
        self.assertEqual([s.id for s in db.session.get(User, self.known_id).sections], [self.second_id])

    def test_a_row_must_match_exactly_one_section(self):
        # A copy of the second lab: same staff, type, time and place.
        copy = lab("cs61a", location="Room 2")
        copy.staff_id, copy.start_time = self.staff_id, parse_time_string("M", "10:00a")
        db.session.add(copy)
        db.session.commit()
        for location, problem in (("Room 9", "No section matches"), ("Room 2", "2 sections match")):
            message = f"Row 3: {problem} staff@test | {location} | Mon 10:00 AM | Lab, so new@test can't be put in it."
            with self.subTest(location), self.assertRaisesRegex(Failure, "^" + re.escape(message)):
                self.import_rows(["known@test", "Known", "staff@test", "Room", "M", "10:00a", "Lab"],
                                 ["new@test", "New", "staff@test", location, "M", "10:00a", "Lab"])
            db.session.rollback()
            db.session.remove()
        # Nothing was saved, not even the first row.
        self.assertEqual(db.session.get(Section, self.section_id).students, [])
        self.assertIsNone(User.query.filter_by(email="new@test").one_or_none())

    def test_a_blank_location_matches_a_section_without_one(self):
        # Some sections moved from the monorepo have no location.
        section = db.session.get(Section, self.section_id)
        section.location = None
        db.session.commit()
        self.import_rows(["new@test", "New", "staff@test", "", "M", "10:00a", "Lab"])
        self.assertEqual([s.id for s in User.query.filter_by(email="new@test").one().sections], [self.section_id])

    def test_a_new_students_name_and_email_must_fit(self):
        long_email = "x" * 251 + "@test"
        for row, message in (([long_email, "New", "staff@test", "Room", "M", "10:00a", "Lab"],
                              "Row 2: Student Email must be at most 255 characters, but it's 256."),
                             (["new@test", "N" * 256, "staff@test", "Room", "M", "10:00a", "Lab"],
                              "Row 2: Student Name must be at most 255 characters, but it's 256.")):
            with self.subTest(message), self.assertRaisesRegex(Failure, "^" + re.escape(message)):
                self.import_rows(row)
            db.session.rollback()
            db.session.remove()
        self.assertEqual(User.query.filter(User.email.in_([long_email, "new@test"])).count(), 0)

    def test_a_start_that_cant_be_read_names_the_row(self):
        with self.assertRaisesRegex(Failure, "^" + re.escape("Row 3: Start time must be a time with am or pm")):
            self.import_rows(["known@test", "Known", "staff@test", "Room", "M", "10:00a", "Lab"],
                             ["new@test", "New", "staff@test", "Room", "M", "10:00", "Lab"])
        db.session.rollback()
        db.session.remove()
        self.assertEqual(db.session.get(Section, self.section_id).students, [])

    def test_a_sheet_with_only_its_header_changes_nothing(self):
        self.import_rows()
        self.assertEqual(User.query.count(), 2)  # the staff member and known
        self.assertEqual(db.session.get(Section, self.section_id).students, [])

    def test_a_start_a_few_seconds_off_says_so(self):
        message = "Row 2: No section matches staff@test | Room | Mon 10:00:15 AM | Lab"
        with self.assertRaisesRegex(Failure, "^" + re.escape(message)):
            self.import_rows(["new@test", "New", "staff@test", "Room", "M", "10:00:15 AM", "Lab"])


class SheetImportStaffTests(CourseTestCase):
    """Imports only make course staff a section's TA."""

    def setUp(self):
        super().setUp()
        # Canvas's current CS 61A staff, {canvas user id: is_admin}, for the
        # importing admin's token. None: the admin has no current token.
        self.canvas_staff = {}
        self.token = "token"
        self.canvas_lookups = 0

        def get_course_staff(access_token):
            self.assertEqual(access_token, "token")
            self.canvas_lookups += 1
            return self.canvas_staff

        for patcher in (patch("server.course_staff.canvas_service.get_course_staff", get_course_staff),
                        patch("server.course_staff.admin_canvas_token", lambda: self.token)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def lab_row(self, email, name="Someone", location="Room Z"):
        return [email, name, "30", location, "M", "10:00a", "11:00a", "", "TRUE", "Lab"]

    def add_user(self, email, *, canvas_courses=None, staff_in=(), student_in=()):
        user = User(email=email, name=email, canvas_id=email if canvas_courses is not None else None,
                    canvas_courses=canvas_courses)
        for key in staff_in:
            user.set_role(key, is_staff=True)
        for key in student_in:
            user.set_role(key, is_staff=False)
        db.session.add(user)
        db.session.commit()
        return user.id

    def add_last_semesters_student(self, email="returning@test"):
        """Signed in last semester as a student in an old course, not CS 61A."""
        return self.add_user(email, canvas_courses={"999": canvas_course("CS 10", student=True)},
                             student_in=["cs10-old"])

    def assert_refused(self, email, message=None):
        message = message or f"{email} isn't on staff in this course."
        with self.assertRaisesRegex(Failure, "^Row 3: " + re.escape(message)):
            self.import_cs61a_sections(self.lab_row("staff@test", location="Room Y"), self.lab_row(email))
        db.session.remove()
        self.assertEqual(Section.query.filter(Section.location.in_(["Room Y", "Room Z"])).count(), 0)

    def import_enrollment_with_staff(self, staff_email):
        with self.app.test_request_context():
            g.offering = Offering.query.filter_by(canvas_id=CS61A).one()
            import_enrollment(iter([
                ["Student Email", "Student Name", "Staff Email", "Location", "Day", "Start", "Type"],
                ["new-student@test", "New", staff_email, "Room", "M", "10:00a", "Lab"],
            ]))

    def test_students_are_refused(self):
        self.assert_refused("known@test")  # a student in Canvas
        # Imported as a student, and hasn't signed in: no Canvas account to ask about.
        self.add_user("imported@test", student_in=["cs61a"])
        self.assert_refused("imported@test", "imported@test isn't on staff in this course. If they're on "
                                             "staff in bCourses now, they need to sign in to Sections once first.")
        self.assertEqual(self.canvas_lookups, 1)  # only for known@test

    def test_people_not_on_staff_here_in_canvas_are_refused(self):
        # Signed in for DATA 8, where they're on staff, but not in CS 61A.
        self.add_user("data8@test", canvas_courses={str(DATA8): canvas_course("DATA 8", staff=True)},
                      staff_in=[str(DATA8)])
        self.assert_refused("data8@test")
        # Staff here in Sections, but no longer in Canvas.
        self.add_user("former@test", canvas_courses={str(CS61A): canvas_course("CS 61A", student=True)},
                      staff_in=["cs61a"])
        self.assert_refused("former@test")
        self.add_last_semesters_student()
        self.assert_refused("returning@test")

    def test_last_semesters_students_on_staff_now_become_staff(self):
        # Their saved Canvas courses are from last semester, before CS 61A.
        ta_id = self.add_last_semesters_student("returning-ta@test")
        lead_id = self.add_last_semesters_student("returning-lead@test")
        self.canvas_staff = {"returning-ta@test": False, "returning-lead@test": True}
        self.assertEqual(self.import_cs61a_sections(
            self.lab_row("returning-ta@test"), self.lab_row("returning-lead@test", location="Room Y")), (2, 0))
        ta, lead = db.session.get(User, ta_id), db.session.get(User, lead_id)
        self.assertIn("cs61a", ta.staff_offerings)
        self.assertNotIn("cs61a", ta.admin_offerings)
        self.assertIn("cs61a", lead.admin_offerings)
        self.assertEqual(Section.query.filter_by(location="Room Z").one().staff_id, ta_id)
        self.assertEqual(self.canvas_lookups, 1)  # once per import, not per row

    def test_canvas_is_only_asked_when_saved_roles_do_not_show_staff(self):
        self.add_user("new-ta@test", canvas_courses={str(CS61A): canvas_course("CS 61A", staff=True)})
        self.assertEqual(self.import_cs61a_sections(
            self.lab_row("new-ta@test"), self.lab_row("staff@test", location="Room Y"),
            self.lab_row("brand-new@test", location="Room X")), (3, 0))
        self.assertEqual(self.canvas_lookups, 0)

    def test_without_a_canvas_token_the_import_asks_to_sign_in_again(self):
        self.add_last_semesters_student()
        self.canvas_staff = {"returning@test": False}
        sign_in_again = "Checking with bCourses whether someone is on staff needs a recent Canvas sign-in"
        self.token = None
        self.assert_refused("returning@test", sign_in_again)
        self.assertEqual(self.canvas_lookups, 0)
        self.token = "token"
        with patch("server.course_staff.canvas_service.get_course_staff", side_effect=InvalidAccessToken("revoked")):
            self.assert_refused("returning@test", sign_in_again)

    def test_canvas_errors_say_what_went_wrong(self):
        self.add_last_semesters_student()
        # Canvas answers 401 without WWW-Authenticate, or 403, when the admin's
        # account can't see the course's enrollments: signing in again won't help.
        for error in (Unauthorized("not authorized"), Forbidden("forbidden")):
            with self.subTest(error=error), \
                    patch("server.course_staff.canvas_service.get_course_staff", side_effect=error):
                self.assert_refused("returning@test", "Your bCourses account can't see this course's TAs")
        with patch("server.course_staff.canvas_service.get_course_staff", side_effect=ConnectionError("down")), \
                self.assertLogs(self.app.logger, "ERROR"):
            self.assert_refused("returning@test", "Sections couldn't reach bCourses")

    def test_staff_found_in_canvas_stay_staff(self):
        ta_id = self.add_last_semesters_student("returning-ta@test")
        self.canvas_staff = {"returning-ta@test": True}
        self.import_cs61a_sections(self.lab_row("returning-ta@test"))
        # Saved with their roles from sign-in, so their next request (which
        # brings their role here in line with those) keeps them on staff...
        ta = db.session.get(User, ta_id)
        self.assertEqual(ta.canvas_roles_in(CS61A), (True, True))
        self.assertEqual(ta.canvas_courses["999"]["code"], "CS 10")  # other courses kept
        self.sign_in(ta)
        self.assertTrue(self.api("refresh_state").get_json()["data"]["currentUser"]["isStaff"])
        # ...and importing again doesn't ask Canvas, so it works without a token.
        self.token = None
        self.assertEqual(self.import_cs61a_sections(self.lab_row("returning-ta@test")), (0, 1))
        self.assertEqual(self.canvas_lookups, 1)

    def test_staff_in_canvas_who_have_not_opened_the_course_become_staff(self):
        user_id = self.add_user("new-ta@test", canvas_courses={str(CS61A): canvas_course("CS 61A", staff=True)})
        self.assertEqual(self.import_cs61a_sections(self.lab_row("new-ta@test")), (1, 0))
        user = db.session.get(User, user_id)
        self.assertIn("cs61a", user.staff_offerings)
        self.assertNotIn("cs61a", user.admin_offerings)
        self.assertEqual(Section.query.filter_by(location="Room Z").one().staff_id, user_id)

    def test_emails_nobody_has_signed_in_with_become_staff(self):
        # A new email, and one imported for another course.
        other_id = self.add_user("other-course@test", staff_in=[str(DATA8)])
        self.assertEqual(self.import_cs61a_sections(
            self.lab_row("brand-new@test"), self.lab_row("other-course@test", location="Room Y")), (2, 0))
        for email in ("brand-new@test", "other-course@test"):
            self.assertIn("cs61a", User.query.filter_by(email=email).one().staff_offerings)
        self.assertIn(str(DATA8), db.session.get(User, other_id).staff_offerings)

    def test_blank_or_malformed_emails_are_refused(self):
        # Before, a blank Email made a staff member whose email was "".
        for email, message in (("", "Email is blank."), ("   ", "Email is blank."),
                               ("Oski Bear", "Email 'Oski Bear' isn't an email address.")):
            with self.subTest(email=email):
                self.assert_refused(email, message)
        self.assertEqual(User.query.filter(~User.email.contains("@")).count(), 0)

    def test_spaces_around_emails_are_dropped(self):
        self.assertEqual(self.import_cs61a_sections(self.lab_row("  brand-new@test ")), (1, 0))
        self.assertIn("cs61a", User.query.filter_by(email="brand-new@test").one().staff_offerings)

    def test_enrollment_emails_are_checked(self):
        section = db.session.get(Section, self.section_id)
        section.start_time = parse_time_string("M", "10:00a")
        db.session.commit()
        for student, staff, message in (("", "staff@test", "Student Email is blank."),
                                        # Blank is a section with no TA, and this one has a TA.
                                        ("new-student@test", " ", "No section matches no TA | Room |"),
                                        ("new-student@test", "Staff", "Staff Email 'Staff' isn't an email address."),
                                        ("New Student", "staff@test",
                                         "Student Email 'New Student' isn't an email address.")):
            with self.subTest(student=student, staff=staff), \
                    self.assertRaisesRegex(Failure, "^Row 2: " + re.escape(message)):
                with self.app.test_request_context():
                    g.offering = Offering.query.filter_by(canvas_id=CS61A).one()
                    import_enrollment(iter([
                        ["Student Email", "Student Name", "Staff Email", "Location", "Day", "Start", "Type"],
                        [student, "New", staff, "Room", "M", "10:00a", "Lab"],
                    ]))
            db.session.remove()
        self.assertEqual(User.query.filter(~User.email.contains("@")).count(), 0)
        self.assertEqual(db.session.get(Section, self.section_id).students, [])

    def test_enrollment_staff_email_must_be_on_staff(self):
        for email in ("known@test", "nobody@test"):  # a student, and someone not in the course
            with self.subTest(email=email), \
                    self.assertRaisesRegex(Failure, f"^Row 2: {email} isn't on staff in this course."):
                self.import_enrollment_with_staff(email)

    def test_enrollment_accepts_last_semesters_students_on_staff_now(self):
        # In CS 61A from a sections import, while their saved roles say they aren't staff here.
        ta_id = self.add_last_semesters_student()
        ta = db.session.get(User, ta_id)
        ta.set_role("cs61a", is_staff=False)
        section = db.session.get(Section, self.section_id)
        section.staff, section.start_time = ta, parse_time_string("M", "10:00a")
        db.session.commit()
        self.canvas_staff = {"returning@test": False}
        self.import_enrollment_with_staff("returning@test")
        db.session.remove()
        self.assertEqual([s.id for s in User.query.filter_by(email="new-student@test").one().sections],
                         [self.section_id])


class SheetImportCanvasTokenTests(CourseTestCase):
    """The import endpoint asks Canvas with the signed-in admin's own token."""

    def import_through_the_api(self, *rows):
        sheet = [CourseTestCase.SECTIONS_HEADER, *rows]
        with patch("server.import_sheet.read_spreadsheet", return_value=sheet):
            return self.api("import_sections_from_sheet", url="https://docs.google.com/spreadsheets/d/x").get_json()

    def test_returning_ta_through_the_api(self):
        self.make_staff_admin()
        returning = User(email="returning@test", name="Returning", canvas_id="77",
                         canvas_courses={"999": canvas_course("CS 10", student=True)})
        db.session.add(returning)
        db.session.commit()
        row = ["returning@test", "Returning", "30", "Room Z", "M", "10:00a", "11:00a", "", "TRUE", "Lab"]

        body = self.import_through_the_api(row)
        self.assertFalse(body["success"])
        self.assertIn("needs a recent Canvas sign-in", body["message"])

        self.authorize(handle="admin-handle")
        with patch("server.course_staff.canvas_service.get_course_staff", return_value={"77": False}) as lookup:
            body = self.import_through_the_api(row)
        self.assertTrue(body["success"], body)
        self.assertEqual(lookup.call_args.args, ("access",))
        self.assertIn("cs61a", User.query.filter_by(email="returning@test").one().staff_offerings)

