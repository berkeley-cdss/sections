"""The course's term start, which the section pages use to list only this
term's weeks (e.g. Add Missing Session)."""

from server.state import term_start
from tests.unit.support import CS61A, DATA8, CourseTestCase


class TermStartTests(CourseTestCase):
    def test_parses_canvas_start_dates(self):
        self.assertEqual(term_start("2026-08-19T07:00:00Z"), 1787122800)
        self.assertEqual(term_start("2026-08-19T00:00:00-07:00"), 1787122800)
        # Without a timezone, Berkeley's (PDT in August), whatever the server's is.
        self.assertEqual(term_start("2026-08-19T00:00:00"), 1787122800)
        self.assertEqual(term_start("2026-08-19"), 1787122800)
        for unknown in (None, "", "not a date"):
            with self.subTest(unknown=unknown):
                self.assertIsNone(term_start(unknown))

    def test_refresh_state_sends_it(self):
        # DATA 8 has Canvas details; CS 61A, linked from the monorepo, doesn't yet.
        known = self.enroll_known_in_data8()
        self.sign_in(known)
        self.assertEqual(self.api("refresh_state", DATA8).get_json()["data"]["termStart"], 1787122800)
        self.assertIsNone(self.api("refresh_state", CS61A).get_json()["data"]["termStart"])

    def test_signed_out_pages_get_it_too(self):
        self.client = self.app.test_client()  # no one signed in
        self.assertEqual(self.api("refresh_state", DATA8).get_json()["data"]["termStart"], 1787122800)
