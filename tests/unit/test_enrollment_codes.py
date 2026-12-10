"""Joining a section that needs an enrollment code, and the limit on wrong
codes that keeps a student from guessing one."""

from unittest.mock import patch

from server.models import Section, User, db
from tests.unit.support import CourseTestCase

LIMIT, WINDOW = 3, 600
# The patched clock's start: a whole number, not the real clock, whose values
# can make started + WINDOW - (started + elapsed) round to a hair over
# WINDOW - elapsed, so the wait rounds up a minute.
START = 10_000.0


class EnrollmentCodeTests(CourseTestCase):
    config = {"ENROLLMENT_CODE_FAILURE_LIMIT": LIMIT, "ENROLLMENT_CODE_FAILURE_WINDOW": WINDOW}

    def setUp(self):
        super().setUp()
        db.session.get(Section, self.section_id).enrollment_code = "s3cret"
        db.session.commit()
        self.sign_in(db.session.get(User, self.known_id))
        self.api("refresh_state")  # the app loads state (and the course config) first

    def join(self, code):
        return self.api("join_section", target_section_id=str(self.section_id), enrollment_code=code).get_json()

    def enrolled(self, user_id=None):
        db.session.remove()
        return [s.id for s in db.session.get(User, user_id or self.known_id).sections] == [self.section_id]

    def guess_wrong(self, times):
        for _ in range(times):
            result = self.join("wrong")
            self.assertEqual(result["message"], "Invalid enrollment code; cannot join section.")

    def test_the_right_code_joins(self):
        self.assertTrue(self.join("s3cret")["success"])
        self.assertTrue(self.enrolled())

    def test_too_many_wrong_codes_refuse_even_the_right_one(self):
        self.guess_wrong(LIMIT)
        result = self.join("s3cret")
        self.assertFalse(result["success"])
        self.assertEqual(result["message"], "Too many wrong enrollment codes. Wait 10 minutes and try again, "
                                            "or ask your TA for the code.")
        self.assertFalse(self.enrolled())

    def test_a_few_wrong_codes_are_fine(self):
        self.guess_wrong(LIMIT - 1)
        self.assertTrue(self.join("s3cret")["success"])

    def test_blank_codes_dont_count(self):
        for _ in range(LIMIT + 2):
            self.assertFalse(self.join("  ")["success"])
            self.assertFalse(self.join("")["success"])
        self.assertTrue(self.join("s3cret")["success"])

    def test_the_limit_is_per_student(self):
        self.guess_wrong(LIMIT)
        other = User(email="other@test", name="Other", canvas_id="30",
                     canvas_courses=db.session.get(User, self.known_id).canvas_courses)
        other.set_role("cs61a", is_staff=False)
        db.session.add(other)
        db.session.commit()
        other_id = other.id
        self.sign_in(other)
        self.assertTrue(self.join("s3cret")["success"])
        self.assertTrue(self.enrolled(other_id))

    def test_the_limit_wears_off(self):
        started = START
        with patch("server.api_keys.time.monotonic", return_value=started):
            self.guess_wrong(LIMIT)
            self.assertFalse(self.join("s3cret")["success"])
        with patch("server.api_keys.time.monotonic", return_value=started + WINDOW + 1):
            self.assertTrue(self.join("s3cret")["success"])

    def test_reaching_the_limit_is_logged(self):
        with self.assertLogs(self.app.logger, "WARNING") as logs:
            self.guess_wrong(LIMIT)
        self.assertEqual(len(logs.records), 1)
        self.assertIn("known@test reached the limit of wrong enrollment codes in cs61a", logs.output[0])

    def test_a_code_that_isnt_text_is_wrong(self):
        for code in (None, 123, ["s3cret"]):
            with self.subTest(code=code):
                self.assertEqual(self.join(code)["message"], "Invalid enrollment code; cannot join section.")

    def test_spaces_around_the_code_are_ignored(self):
        self.assertTrue(self.join("  s3cret\n")["success"])
        self.assertTrue(self.enrolled())

    def test_the_right_code_clears_earlier_wrong_ones(self):
        self.guess_wrong(LIMIT - 1)
        self.assertTrue(self.join("s3cret")["success"])
        # Out again, as joining a section you're already in checks no code.
        db.session.get(Section, self.section_id).students.clear()
        db.session.commit()
        self.guess_wrong(LIMIT - 1)
        self.assertNotEqual(self.join("wrong")["message"][:9], "Too many ")

    def test_the_wait_counts_from_the_oldest_wrong_code(self):
        started = START
        with patch("server.api_keys.time.monotonic", return_value=started):
            self.guess_wrong(LIMIT)
        for elapsed, wait in ((WINDOW - 4 * 60, "4 minutes"), (WINDOW - 61, "2 minutes"), (WINDOW - 30, "1 minute ")):
            with self.subTest(elapsed=elapsed), patch("server.api_keys.time.monotonic", return_value=started + elapsed):
                self.assertIn(f"Wait {wait}", self.join("s3cret")["message"])

    def test_a_section_without_self_join_doesnt_reveal_its_code(self):
        db.session.get(Section, self.section_id).can_self_enroll = False
        db.session.commit()
        for code in ("s3cret", "wrong", "wrong", "wrong", "wrong"):
            self.assertEqual(self.join(code)["message"], "Cannot self-join this section.")
        db.session.get(Section, self.section_id).can_self_enroll = True
        db.session.commit()
        self.assertTrue(self.join("s3cret")["success"])  # those guesses didn't count
