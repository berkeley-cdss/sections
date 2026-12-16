"""Adding students to a section by email, which looks students who aren't in
Sections yet up on the course's bCourses roster."""

from unittest.mock import patch

from canvasapi.exceptions import Forbidden, InvalidAccessToken

from server.models import Section, User, db
from tests.unit.support import CourseTestCase

GET_ROSTER = "server.state.canvas_service.get_roster"


def entry(canvas_id, email, name=None, sid=None):
    """A student as canvas_service.get_roster lists them."""
    return {"canvas_id": canvas_id, "email": email, "name": name or f"Student {canvas_id}", "sid": sid}


class AddStudentsTests(CourseTestCase):
    def section_emails(self):
        db.session.remove()
        return sorted(student.email for student in db.session.get(Section, self.section_id).students)

    def add_with_roster(self, emails, roster):
        self.authorize()
        with patch(GET_ROSTER, return_value=roster) as get_roster:
            result = self.add_students(emails)
        return result, get_roster

    def test_existing_students_need_no_canvas_token(self):
        with patch(GET_ROSTER) as get_roster:
            self.assertTrue(self.add_students("known@test")["success"])
        get_roster.assert_not_called()

    def test_email_lookups_ignore_case(self):
        with patch(GET_ROSTER) as get_roster:
            self.assertTrue(self.add_students("KNOWN@Test")["success"])
        get_roster.assert_not_called()  # found the existing person, no Canvas lookup
        self.assertEqual(User.query.count(), 2)

    def test_expired_or_missing_token_requests_reauthentication_without_partial_batch(self):
        for expires_in in (None, -1):
            with self.subTest(expires_in=expires_in):
                if expires_in is not None:
                    self.authorize(expires_in)
                with patch(GET_ROSTER) as get_roster:
                    result = self.add_students("known@test,new@test")
                self.assertFalse(result["success"])
                self.assertIn("sign in with Canvas again", result["message"])
                get_roster.assert_not_called()
                self.assertEqual(self.section_emails(), [])

    def test_revoked_token_requests_reauthentication(self):
        self.authorize()
        with patch(GET_ROSTER, side_effect=InvalidAccessToken("revoked")):
            result = self.add_students("new@test")
        self.assertFalse(result["success"])
        self.assertIn("sign in with Canvas again", result["message"])

    def test_new_student_is_matched_by_email_not_login(self):
        result, get_roster = self.add_with_roster("new@test", [entry("555", "new@test", "Display Name")])
        self.assertTrue(result["success"], result)
        get_roster.assert_called_once_with("access")
        new = User.query.filter_by(email="new@test").one()
        # Recorded by Canvas id, so a later email change still finds them.
        self.assertEqual((new.canvas_id, new.name, new.student_offerings), ("555", "Display Name", {"cs61a"}))
        self.assertEqual(self.section_emails(), ["new@test"])

    def test_saves_the_email_as_bcourses_has_it(self):
        result, _ = self.add_with_roster("New@Test", [entry("555", "new@test")])
        self.assertTrue(result["success"], result)
        self.assertEqual(self.section_emails(), ["new@test"])

    def test_reads_the_roster_once_for_several_new_students(self):
        roster = [entry("555", "a@test"), entry("556", "b@test"), entry("557", "c@test")]
        result, get_roster = self.add_with_roster("a@test, b@test known@test c@test", roster)
        self.assertTrue(result["success"], result)
        get_roster.assert_called_once()
        # Each is in one lab at a time, so this lab ends up with all of them.
        self.assertEqual(self.section_emails(), ["a@test", "b@test", "c@test", "known@test"])

    def test_saves_the_sid_from_the_roster(self):
        result, _ = self.add_with_roster("new@test", [entry("555", "new@test", sid="3030000000")])
        self.assertTrue(result["success"], result)
        db.session.remove()
        self.assertEqual(User.query.filter_by(email="new@test").one().sid, "3030000000")

    def test_a_missing_sid_keeps_the_one_already_saved(self):
        known = db.session.get(User, self.known_id)
        known.sid = "3030000001"
        db.session.commit()
        result, _ = self.add_with_roster("known-new@test", [entry("2", "known-new@test")])
        self.assertTrue(result["success"], result)
        db.session.remove()
        self.assertEqual(db.session.get(User, self.known_id).sid, "3030000001")

    def test_someone_not_on_the_roster_adds_no_one(self):
        result, _ = self.add_with_roster("a@test missing@test", [entry("555", "a@test")])
        self.assertFalse(result["success"])
        self.assertEqual(result["message"], "No student in this course on bCourses has the email missing@test.")
        self.assertEqual(self.section_emails(), [])
        self.assertIsNone(User.query.filter_by(email="a@test").one_or_none())

    def test_refuses_an_email_two_students_share(self):
        result, _ = self.add_with_roster("twin@test", [entry("555", "twin@test"), entry("556", "TWIN@test")])
        self.assertFalse(result["success"])
        self.assertIn("2 students in this course on bCourses have the email twin@test", result["message"])
        self.assertEqual(self.section_emails(), [])

    def test_says_so_when_bcourses_shares_no_emails(self):
        result, _ = self.add_with_roster("new@test", [entry("555", None), entry("556", None)])
        self.assertFalse(result["success"])
        self.assertIn("doesn't show your account any of this course's students' emails", result["message"])

    def test_says_who_bcourses_hides_the_email_of(self):
        roster = [entry("555", "a@test"), entry("556", None, "Invited Student")]
        result, _ = self.add_with_roster("invited@test", roster)
        self.assertFalse(result["success"])
        self.assertEqual(result["message"],
                         "No student on bCourses shows the email invited@test, but bCourses doesn't show the "
                         "email of 1 student who hasn't accepted their bCourses invitation yet (Invited Student). If "
                         "invited@test is one of them, ask them to accept it, then add them again.")
        self.assertEqual(self.section_emails(), [])

    def test_names_only_the_first_few_students_without_an_email(self):
        roster = [entry(str(n), None, f"S{n}") for n in range(12)] + [entry("99", "a@test")]
        result, _ = self.add_with_roster("invited@test", roster)
        self.assertIn("(S0, S1, S2, S3, S4, S5, S6, S7, S8, S9 and 2 more)", result["message"])

    def test_blank_input_matches_no_one(self):
        # Not the students bCourses shares no email for.
        result, get_roster = self.add_with_roster("  ", [entry("555", None), entry("556", "a@test")])
        self.assertFalse(result["success"])
        self.assertEqual(result["message"], "Enter the email of at least one student to add.")
        get_roster.assert_not_called()

    def test_canvas_refusing_or_down_is_a_failure_not_a_crash(self):
        self.authorize()
        for error, says in ((Forbidden("user not authorized"), "can't see this course's students"),
                            (ConnectionError("down"), "couldn't reach bCourses")):
            with self.subTest(error=error):
                with patch(GET_ROSTER, side_effect=error):
                    result = self.add_students("new@test")
                self.assertFalse(result["success"])
                self.assertIn(says, result["message"])
                self.assertIn("look up students who aren't in Sections yet", result["message"])

    def test_staff_cant_be_added_as_students(self):
        result = self.add_students("staff@test")
        self.assertFalse(result["success"])
        self.assertEqual(result["message"],
                         "staff@test is on staff in this course, so they can't be added as a student.")

    def test_staff_found_by_bcourses_account_arent_made_students(self):
        # On staff as staff@test, but on bCourses as a student with another email.
        result, _ = self.add_with_roster("tutor@test", [entry("1", "tutor@test")])
        self.assertFalse(result["success"])
        self.assertEqual(result["message"], "tutor@test is staff@test in Sections, who is on staff in this "
                                            "course, so they can't be added as a student.")
        db.session.remove()
        staff = db.session.get(User, self.staff_id)
        self.assertEqual((staff.email, staff.staff_offerings, staff.student_offerings), ("staff@test", {"cs61a"}, set()))
        self.assertEqual(self.section_emails(), [])

    def test_a_student_whose_bcourses_email_changed_gets_the_new_one(self):
        result, _ = self.add_with_roster("known-new@test", [entry("2", "known-new@test")])
        self.assertTrue(result["success"], result)
        self.assertEqual(self.section_emails(), ["known-new@test"])
        self.assertEqual(db.session.get(User, self.known_id).email, "known-new@test")
        self.assertEqual(User.query.count(), 2)

    def test_a_changed_email_someone_else_has_adds_no_one(self):
        db.session.add(User(email="known-new@test", name="Other", canvas_id="9"))
        db.session.commit()
        result, _ = self.add_with_roster("known-new@test", [entry("2", "known-new@test")])
        self.assertFalse(result["success"])
        self.assertEqual(result["message"],
                         "bCourses has known-new@test as the email of known@test in Sections, but in Sections "
                         "known-new@test belongs to a different bCourses account, so Sections can't tell who "
                         "to add. Contact the Sections maintainers.")
        self.assertEqual(self.section_emails(), [])
        self.assertEqual(db.session.get(User, self.known_id).email, "known@test")

    def test_a_changed_email_with_records_here_asks_for_a_merge(self):
        # Added before they signed in, then removed by a sync: their sections stay.
        other = User(email="known-new@test", name="Other")
        db.session.add(other)
        other.sections.append(db.session.get(Section, self.section_id))
        db.session.commit()
        result, _ = self.add_with_roster("known-new@test", [entry("2", "known-new@test")])
        self.assertFalse(result["success"])
        self.assertIn("Ask a course admin to run Sync bCourses Students", result["message"])
        self.assertEqual(db.session.get(User, self.known_id).email, "known@test")

    def test_a_changed_email_used_only_in_another_course_still_adds_them(self):
        other = User(email="known-new@test", name="Other")
        other.set_role("202", is_staff=False)
        db.session.add(other)
        db.session.commit()
        result, _ = self.add_with_roster("known-new@test", [entry("2", "known-new@test")])
        self.assertTrue(result["success"], result)
        # Under the email Sections has; signing in updates it everywhere.
        self.assertEqual(self.section_emails(), ["known@test"])

    def test_an_empty_roster_says_what_it_stopped(self):
        result, _ = self.add_with_roster("new@test", [])
        self.assertFalse(result["success"])
        self.assertEqual(result["message"], "bCourses listed no students in this course, so Sections can't look "
                                            "up students who aren't in Sections yet. Nothing was changed.")

    def test_a_sections_admin_isnt_called_staff_of_this_course(self):
        db.session.add(User(email="boss@test", name="Boss", canvas_id="7", is_global_admin=True))
        db.session.commit()
        result = self.add_students("boss@test")
        self.assertFalse(result["success"])
        self.assertEqual(result["message"], "boss@test is a Sections admin, with staff access to every course, "
                                            "so they can't be added as a student.")

    def test_saves_the_bcourses_email_without_spaces(self):
        result, _ = self.add_with_roster("new@test", [entry("555", " new@test ")])
        self.assertTrue(result["success"], result)
        self.assertEqual(self.section_emails(), ["new@test"])
