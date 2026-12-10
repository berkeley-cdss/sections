"""The course pages' queries read about as many rows as they show.

Loading attendance used to join each session's other attendances, each with
its student and their sections, so a student's page read every classmate's
attendance and a section page read rows by the thousand as the semester went
on. These tests count the rows the database returns, which a relationship
loaded with lazy="joined" in the wrong place multiplies."""

from contextlib import contextmanager

from sqlalchemy import event

from server.models import Attendance, AttendanceStatus, Section, Session, User, db
from tests.unit.support import CourseTestCase, lab

CLASSMATES = 6
# The offering, the signed-in user, and the like: rows any request reads.
OVERHEAD = 10


class QuerySizeTests(CourseTestCase):
    def setUp(self):
        super().setUp()
        section = db.session.get(Section, self.section_id)
        # A second section for everyone, as with a lab and a discussion, so a
        # join through students' sections would multiply the rows.
        other = lab("cs61a", location="Other")
        other.name = "Discussion"
        db.session.add(other)
        self.students = [db.session.get(User, self.known_id)]
        for i in range(CLASSMATES):
            student = User(email=f"classmate{i}@test", name=f"Classmate {i}", canvas_id=f"c{i}")
            student.set_role("cs61a", is_staff=False)
            self.students.append(student)
        for student in self.students:
            student.sections = [section, other]
        db.session.add_all(self.students)
        db.session.commit()
        self.student_ids = [student.id for student in self.students]
        self.sessions = 0

    def add_sessions(self, count):
        students = [db.session.get(User, id) for id in self.student_ids]
        for _ in range(count):
            session = Session(course="cs61a", section_id=self.section_id, start_time=self.sessions * 604800)
            self.sessions += 1
            db.session.add(session)
            db.session.add_all(Attendance(course="cs61a", session=session, student=student,
                                          status=AttendanceStatus.present) for student in students)
        db.session.commit()

    @contextmanager
    def counting_rows(self):
        """Yields a list that holds, afterwards, the number of rows returned by
        the queries run meanwhile. Each is counted just before it runs, on its
        own cursor, so against the data as that query sees it."""
        counts = []

        def count(conn, cursor, statement, parameters, context, executemany):
            if statement.lstrip().upper().startswith(("SELECT", "WITH")):
                cursor.execute(f"SELECT count(*) FROM ({statement}) AS q", parameters)
                counts.append(cursor.fetchone()[0])

        event.listen(db.engine, "before_cursor_execute", count)
        result = []
        try:
            yield result
        finally:
            event.remove(db.engine, "before_cursor_execute", count)
        result.append(sum(counts))

    def rows_for(self, method, **args):
        db.session.remove()
        with self.counting_rows() as rows:
            body = self.api(method, **args).get_json()
        self.assertTrue(body["success"], body)
        return rows[0]

    def test_a_students_page_doesnt_read_classmates_attendance(self):
        self.sign_in(db.session.get(User, self.known_id))
        self.add_sessions(2)
        before = self.rows_for("refresh_state")
        self.add_sessions(4)
        # Their own 4 new attendances, not their classmates'.
        self.assertLessEqual(self.rows_for("refresh_state") - before, 4)

    def test_a_section_page_reads_its_roster_sessions_and_attendance(self):
        self.add_sessions(4)
        shown = len(self.student_ids) + self.sessions + self.sessions * len(self.student_ids)
        self.assertLessEqual(self.rows_for("fetch_section", section_id=self.section_id), shown + OVERHEAD)

    def test_taking_attendance_reads_the_section_once(self):
        self.add_sessions(4)
        session_id = Session.query.order_by(Session.id.desc()).first().id
        shown = len(self.student_ids) + self.sessions + self.sessions * len(self.student_ids)
        rows = self.rows_for("set_attendance", session_id=str(session_id), students="known@test", status="absent")
        self.assertLessEqual(rows, shown + OVERHEAD)

    def test_a_students_history_reads_only_their_attendance(self):
        self.add_sessions(4)
        self.assertLessEqual(self.rows_for("fetch_user", user_id=str(self.known_id)), self.sessions + OVERHEAD)

    def test_an_admins_attendance_lookup_reads_only_the_students_attendance(self):
        self.make_staff_admin()
        self.add_sessions(4)
        self.assertLessEqual(self.rows_for("get_student_lab_attendance", email="known@test"),
                             self.sessions + OVERHEAD)
