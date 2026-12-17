"""Students joining a section at the same moment can't overfill it.

Only on Postgres, as in production: the other unit tests use SQLite, which lets
one transaction write at a time, so the race can't happen there. Set
TEST_POSTGRES_URL (e.g. postgresql://user@localhost/sections_test) to run these;
CI does. They create and drop the app's tables in that database.
"""

import os
import re
import threading
import time
import unittest
from contextlib import ExitStack
from unittest.mock import patch

from server import state
from server.models import CourseConfig, Section, User, db
from tests.unit.support import CS61A, CourseTestCase, canvas_course

POSTGRES_URL = os.getenv("TEST_POSTGRES_URL")
# Long enough that both requests have checked the section's capacity before
# either commits, which is when the race happens.
RACE_WINDOW = 0.5


@unittest.skipUnless(POSTGRES_URL, "set TEST_POSTGRES_URL to run the Postgres tests")
class ConcurrentJoinTests(CourseTestCase):
    # As server/config.py reads DATABASE_URL.
    config = {"SQLALCHEMY_DATABASE_URI": POSTGRES_URL and re.sub(
        r"^postgres(ql)?://", "postgresql+psycopg2://", POSTGRES_URL)}

    def setUp(self):
        super().setUp()
        db.session.add(CourseConfig(course="cs61a"))
        db.session.get(Section, self.section_id).capacity = 1
        students = [User(email=f"s{n}@test", name=f"S{n}", canvas_id=f"10{n}",
                         canvas_courses={str(CS61A): canvas_course("CS 61A", student=True)}) for n in (1, 2)]
        for student in students:
            student.set_role("cs61a", is_staff=False)
        db.session.add_all(students)
        db.session.commit()
        self.student_ids = [student.id for student in students]
        db.session.remove()
        self.hung = False

    def tearDown(self):
        if self.hung:
            # The hung request still holds its locks, so drop_all would wait on
            # it forever: end its connection (and any other on this database).
            db.session.execute(db.text(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
                " WHERE datname = current_database() AND pid <> pg_backend_pid()"))
            db.session.commit()
        super().tearDown()

    def at_once(self, requests, slow=(), delays=None):
        """Post each (user ID, API method, arguments) at the same moment; their
        responses. Each (module, name) in ``slow`` is patched to pause after it
        runs, between a request's capacity check and its commit. ``delays``, if
        given, holds each request back that many seconds first."""
        clients = []
        for user_id, _, _ in requests:
            client = self.app.test_client()
            with client.session_transaction() as browser:
                browser["_user_id"] = f"{User.SESSION_ID_PREFIX}{user_id}"
                browser["signed_in_at"] = time.time()
            clients.append(client)

        start = threading.Barrier(len(clients))
        responses = [None] * len(clients)

        def post(n):
            _, method, args = requests[n]
            start.wait()
            if delays:
                time.sleep(delays[n])
            responses[n] = clients[n].post(f"/offerings/{CS61A}/api/{method}", json=args).get_json()

        def pausing(original):
            def wrapper(*args, **kwargs):
                result = original(*args, **kwargs)
                time.sleep(RACE_WINDOW)
                return result
            return wrapper

        with ExitStack() as patches:
            for module, name in slow:
                patches.enter_context(patch.object(module, name, pausing(getattr(module, name))))
            threads = [threading.Thread(target=post, args=(n,), daemon=True) for n in range(len(clients))]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=30)
        self.hung = any(thread.is_alive() for thread in threads)
        self.assertFalse(self.hung, "a request hung")
        self.assertNotIn(None, responses, "a request failed without a response")
        return responses

    def join(self, user_id):
        return user_id, "join_section", {"target_section_id": str(self.section_id)}

    def enrolled(self):
        db.session.remove()
        return len(db.session.get(Section, self.section_id).students)

    def test_only_one_of_two_gets_the_last_seat(self):
        responses = self.at_once([self.join(user_id) for user_id in self.student_ids],
                                 slow=[(state, "add_student_helper")])
        self.assertEqual(sorted(response["success"] for response in responses), [False, True], responses)
        [refused] = [response for response in responses if not response["success"]]
        self.assertIn("already full", refused["message"])
        self.assertEqual(self.enrolled(), 1)

    def test_lowering_capacity_while_a_student_joins_keeps_it_within_capacity(self):
        # Two seats, one taken: the admin lowers it to one as the other student joins.
        self.make_staff_admin()
        section = db.session.get(Section, self.section_id)
        section.capacity = 2
        section.students.append(db.session.get(User, self.student_ids[0]))
        db.session.commit()
        db.session.remove()
        responses = self.at_once(
            [self.join(self.student_ids[1]),
             (self.staff_id, "update_section_capacity", {"section_id": str(self.section_id), "capacity": "1"})],
            slow=[(state, "add_student_helper"), (state, "check_capacity")])
        self.assertEqual(sorted(response["success"] for response in responses), [False, True], responses)
        db.session.remove()
        section = db.session.get(Section, self.section_id)
        self.assertLessEqual(len(section.students), section.capacity)

    def staff_add_s2_as_they_join(self, staff_request):
        """s2 joins the lab, and pauses before committing, while staff add them
        to it with ``staff_request`` (API method, arguments): the responses.
        Staff read s2's sections before the join commits."""
        db.session.get(Section, self.section_id).capacity = 30
        db.session.commit()
        db.session.remove()
        s2 = self.student_ids[1]
        responses = self.at_once([self.join(s2), (self.staff_id, *staff_request)],
                                 slow=[(state, "add_student_helper")], delays=[0, RACE_WINDOW / 2])
        self.assertEqual([response["success"] for response in responses], [True, True], responses)
        db.session.remove()
        self.assertEqual([student.id for student in db.session.get(Section, self.section_id).students], [s2])

    def test_add_students_waits_for_a_join_to_the_section_and_adds_them_once(self):
        self.staff_add_s2_as_they_join(("add_students", {"emails": "s2@test", "section_id": str(self.section_id)}))

    def test_add_students_saving_a_bcourses_email_does_not_deadlock_with_their_join(self):
        # Staff give s2's bCourses email, which differs from the one Sections has,
        # so Add Students saves it: an UPDATE of a unique column, which locks s2's
        # row. The join, holding the lab, needs FOR KEY SHARE on that row to add
        # s2, so staff mustn't hold it while waiting for the lab.
        roster = [{"canvas_id": "102", "email": "s2-bcourses@test", "name": "S2", "sid": None}]
        with patch.object(state, "current_token", return_value="access"), \
                patch.object(state.canvas_service, "get_roster", return_value=roster):
            self.staff_add_s2_as_they_join(
                ("add_students", {"emails": "s2-bcourses@test", "section_id": str(self.section_id)}))
        self.assertEqual(db.session.get(User, self.student_ids[1]).email, "s2-bcourses@test")

    def test_enrollment_import_waits_for_a_join_to_the_section_and_adds_them_once(self):
        self.make_staff_admin()
        section = db.session.get(Section, self.section_id)
        section.start_time, _ = state.parse_section_times("M", "10:00a", "11:00a")
        db.session.commit()
        sheet = [["Student Email", "Student Name", "Staff Email", "Location", "Day", "Start", "Type"],
                 ["s2@test", "S2", "staff@test", "Room", "M", "10:00a", "Lab"]]
        with patch("server.import_sheet.read_spreadsheet", return_value=sheet):
            self.staff_add_s2_as_they_join(("import_enrollment_from_sheet", {"url": "https://docs.google.com/x"}))
