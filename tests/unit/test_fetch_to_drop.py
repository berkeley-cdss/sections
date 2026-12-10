"""Listing the students to drop from tutoring (the Admin page's "Copy Students To Drop")."""

from server.models import Attendance, AttendanceStatus, Section, Session, User, db
from tests.unit.support import DATA8, CourseTestCase

ABSENT, EXCUSED, PRESENT = AttendanceStatus.absent, AttendanceStatus.excused, AttendanceStatus.present


def tutoring(course):
    return Section(course=course, name="Tutoring", location="T", description="",
                   capacity=5, can_self_enroll=True, start_time=0, end_time=3600)


class FetchToDropTests(CourseTestCase):
    def setUp(self):
        super().setUp()
        self.make_staff_admin()
        self.tutoring = tutoring("cs61a")
        db.session.add(self.tutoring)
        db.session.commit()

    def student(self, email, *sections, is_staff=False):
        student = User(email=email, name=email)
        student.set_role("cs61a", is_staff=is_staff)
        student.sections.extend(sections)
        db.session.add(student)
        db.session.commit()
        return student

    def record(self, student, section, *statuses):
        """One session of ``section`` per status, with ``student``'s attendance in it."""
        for week, status in enumerate(statuses):
            session = Session(course=section.course, start_time=week * 604800, section=section)
            db.session.add_all([session, Attendance(course=section.course, status=status,
                                                    session=session, student=student)])
        db.session.commit()

    def to_drop(self, canvas_course_id=None):
        args = {} if canvas_course_id is None else {"canvas_course_id": canvas_course_id}
        body = self.api("fetch_to_drop", **args).get_json()
        self.assertTrue(body["success"], body)
        return body["data"]["custom"]["students"]

    def test_lists_one_absence_or_three_excused(self):
        self.record(self.student("absent@test", self.tutoring), self.tutoring, ABSENT)
        self.record(self.student("excused3@test", self.tutoring), self.tutoring, EXCUSED, EXCUSED, EXCUSED)
        self.record(self.student("excused2@test", self.tutoring), self.tutoring, EXCUSED, EXCUSED, PRESENT)
        self.record(self.student("present@test", self.tutoring), self.tutoring, PRESENT, PRESENT)
        self.student("none@test", self.tutoring)
        self.assertEqual(self.to_drop(), "absent@test, excused3@test")

    def test_empty_when_no_one_qualifies(self):
        self.record(self.student("present@test", self.tutoring), self.tutoring, PRESENT)
        self.assertEqual(self.to_drop(), "")

    def test_only_counts_the_tutoring_section_theyre_in(self):
        lab = db.session.get(Section, self.section_id)
        old_tutoring = tutoring("cs61a")
        db.session.add(old_tutoring)
        student = self.student("moved@test", self.tutoring, lab)
        # Absences in a lab, or in tutoring they've since left, don't count.
        self.record(student, lab, ABSENT)
        self.record(student, old_tutoring, ABSENT)
        self.assertEqual(self.to_drop(), "")

    def test_leaves_other_offerings_out(self):
        known = self.enroll_known_in_data8()
        data8_tutoring = tutoring(str(DATA8))
        db.session.add(data8_tutoring)
        known.sections.append(data8_tutoring)
        db.session.commit()
        self.record(known, data8_tutoring, ABSENT)
        self.assertEqual(self.to_drop(), "")

    def test_adds_up_across_tutoring_sections_in_the_course(self):
        second = tutoring("cs61a")
        db.session.add(second)
        student = self.student("split@test", self.tutoring, second)
        # 2 excused absences in each section make 4 for the course.
        self.record(student, self.tutoring, EXCUSED, EXCUSED)
        self.record(student, second, EXCUSED, EXCUSED)
        self.assertEqual(self.to_drop(), "split@test")

    def test_counts_each_session_once(self):
        student = self.student("twice@test", self.tutoring)
        self.record(student, self.tutoring, EXCUSED, EXCUSED)
        # The same session recorded again (e.g. a retried save) is still one absence.
        session = Session.query.filter_by(section=self.tutoring).first()
        db.session.add(Attendance(course="cs61a", status=EXCUSED, session=session, student=student))
        db.session.commit()
        self.assertEqual(self.to_drop(), "")

    def test_leaves_staff_out(self):
        self.record(self.student("tutor@test", self.tutoring, is_staff=True), self.tutoring, ABSENT)
        self.assertEqual(self.to_drop(), "")
