"""Admins changing the course's settings, including its staff page link (#25)."""

from server.models import CourseConfig, db
from tests.unit.support import CS61A, CourseTestCase


class StaffUrlTests(CourseTestCase):
    def course_config(self):
        return self.api("refresh_state").get_json()["data"]["config"]

    def test_no_link_until_an_admin_sets_one(self):
        self.assertIsNone(self.course_config()["staffUrl"])

    def test_admins_set_and_clear_the_link(self):
        self.make_staff_admin()
        self.course_config()  # creates the row, as loading any page does
        body = self.api("update_config", staff_url="  https://cs61a.org/staff/ ").get_json()
        self.assertTrue(body["success"], body)
        self.assertEqual(body["data"]["config"]["staffUrl"], "https://cs61a.org/staff/")
        body = self.api("update_config", staff_url="").get_json()
        self.assertIsNone(body["data"]["config"]["staffUrl"])

    def test_only_web_addresses(self):
        self.make_staff_admin()
        self.course_config()
        for url in ["javascript:alert(1)", "JavaScript://x/%0aalert(1)", "data:text/html,hi", "cs61a.org/staff",
                    "https://", "https://cs61a.org/st aff", "http://[oops", 5, "https://x/" + "a" * 1024]:
            with self.subTest(url=url):
                body = self.api("update_config", staff_url=url).get_json()
                self.assertFalse(body["success"])
        self.assertIsNone(self.course_config()["staffUrl"])
        self.assertTrue(self.api("update_config", staff_url="HTTP://Example.com").get_json()["success"])

    def test_only_admins(self):
        body = self.api("update_config", staff_url="https://cs61a.org/staff/").get_json()
        self.assertFalse(body.get("success", False))
        self.assertIsNone(self.course_config()["staffUrl"])

    def test_cannot_change_which_course_the_settings_belong_to(self):
        self.make_staff_admin()
        self.course_config()  # creates the row
        body = self.api("update_config", course="data8").get_json()
        self.assertFalse(body["success"])
        self.assertIn("Unknown setting: course", body["message"])
        self.assertEqual(CourseConfig.query.filter_by(course="cs61a").count(), 1)

    def test_toggles_still_save(self):
        self.make_staff_admin()
        self.course_config()
        body = self.api("update_config", can_students_join_lab=False).get_json()
        self.assertFalse(body["data"]["config"]["canStudentsJoinLab"])

    def test_admins_turn_section_types_off_and_on(self):
        self.make_staff_admin()
        keys = {"show_lab": "showLab", "show_disc": "showDiscussion", "show_tutoring": "showTutoring"}
        config = self.course_config()
        for setting, key in keys.items():
            with self.subTest(setting=setting):
                self.assertIs(config[key], True)  # on until an admin turns it off
                self.assertFalse(self.api("update_config", **{setting: "no"}).get_json()["success"])
                self.api("update_config", **{setting: False})
                self.assertEqual({k for k in keys.values() if not self.course_config()[k]}, {key})
                self.api("update_config", **{setting: True})
                self.assertIs(self.course_config()[key], True)

    def test_turning_a_section_type_off_stops_changes_to_its_sections(self):
        self.make_staff_admin()
        self.course_config()
        for setting, name in {"show_lab": "Lab", "show_disc": "Discussion", "show_tutoring": "Tutoring"}.items():
            with self.subTest(setting=setting):
                permissions = {f"{who}{name}" for who in ("canStudentsJoin", "canStudentsChange",
                                                          "canTutorsChange", "canTutorsReassign")}
                before = self.course_config()
                self.assertTrue(all(before[key] for key in permissions))
                after = self.api("update_config", **{setting: False}).get_json()["data"]["config"]
                # Only this type's settings change.
                self.assertEqual({key for key in after if after[key] != before[key]}, permissions | {f"show{name}"})
                # Turning the type on again doesn't let people change its sections until an admin says so.
                after = self.api("update_config", **{setting: True}).get_json()["data"]["config"]
                self.assertFalse(any(after[key] for key in permissions))

    def test_admins_can_let_people_change_sections_of_a_type_thats_off(self):
        self.make_staff_admin()
        self.course_config()
        self.api("update_config", show_lab=False)
        config = self.api("update_config", can_students_join_lab=True,
                          confirm_unavailable=True).get_json()["data"]["config"]
        self.assertTrue(config["canStudentsJoinLab"])
        self.assertFalse(config["showLab"])
        self.assertFalse(config["canStudentsChangeLab"])
        # It's on already, so saying so again needs no confirmation; another setting does.
        self.assertTrue(self.api("update_config", can_students_join_lab=True).get_json()["success"])
        self.assertFalse(self.api("update_config", can_students_change_lab=True).get_json()["success"])

    def test_changing_sections_of_a_type_thats_off_must_be_confirmed(self):
        self.make_staff_admin()
        self.course_config()
        for setting, kind in {"show_lab": "lab", "show_disc": "disc", "show_tutoring": "tutoring"}.items():
            self.api("update_config", **{setting: False})
            before = self.course_config()
            for permission in (f"can_students_join_{kind}", f"can_students_change_{kind}",
                               f"can_tutors_change_{kind}", f"can_tutors_reassign_{kind}"):
                with self.subTest(permission=permission):
                    # Nothing in the request is saved, whatever else it changes.
                    body = self.api("update_config", message="Hi", **{permission: True}).get_json()
                    self.assertFalse(body["success"])
                    self.assertEqual(body["code"], "confirm_unavailable")
                    self.assertIn(f"To turn on {permission} anyway, send confirm_unavailable: true.",
                                  body["message"])
                    self.assertEqual(self.course_config(), before)
                    self.assertTrue(self.api("update_config", **{permission: False}).get_json()["success"])

    def test_confirmation_depends_on_the_type_after_the_request(self):
        self.make_staff_admin()
        self.course_config()
        body = self.api("update_config", show_lab=False, can_students_join_lab=True).get_json()
        self.assertEqual(body.get("code"), "confirm_unavailable")
        self.assertTrue(self.course_config()["showLab"])
        self.api("update_config", show_lab=False)
        # Not another type's settings, nor when the same request turns the type on.
        self.assertTrue(self.api("update_config", can_students_join_disc=True).get_json()["success"])
        self.assertTrue(self.api("update_config", show_lab=True, can_students_join_lab=True).get_json()["success"])

    def test_turning_a_type_off_again_keeps_what_was_confirmed(self):
        self.make_staff_admin()
        self.course_config()
        self.api("update_config", show_lab=False)
        self.api("update_config", can_students_join_lab=True, confirm_unavailable=True)
        self.assertTrue(self.api("update_config", show_lab=False).get_json()["success"])
        self.assertTrue(self.course_config()["canStudentsJoinLab"])

    def test_confirmation_must_be_true_or_false(self):
        self.make_staff_admin()
        self.course_config()
        self.api("update_config", show_lab=False)
        body = self.api("update_config", can_students_join_lab=True, confirm_unavailable="no").get_json()
        self.assertFalse(body["success"])
        self.assertFalse(self.course_config()["canStudentsJoinLab"])


class SignedOutTests(CourseTestCase):
    """Signed out, a course shows only what its sign-in page needs (#51)."""

    def sign_out(self):
        with self.client.session_transaction() as browser:
            browser.clear()

    def test_only_the_name_welcome_message_and_section_types(self):
        self.make_staff_admin()
        self.course_config()
        self.api("update_config", message="Welcome!", staff_url="https://cs61a.org/staff/",
                 can_students_join_lab=False, show_lab=False)
        self.app.config["GOOGLE_SERVICE_ACCOUNT_EMAIL"] = "sheets@test"
        self.sign_out()
        state = self.api("refresh_state").get_json()["data"]
        self.assertEqual(state["config"], {
            "message": "Welcome!", "showLab": False, "showDiscussion": True, "showTutoring": True})
        self.assertIsNone(state["serviceAccountEmail"])
        self.assertIsNone(state["currentUser"])
        self.assertEqual(state["sections"], [])
        self.assertEqual(state["course"], "CS 61A")

    def test_does_not_create_the_settings_row(self):
        self.sign_out()
        state = self.api("refresh_state").get_json()["data"]
        self.assertEqual(state["config"], {
            "message": "", "showLab": True, "showDiscussion": True, "showTutoring": True})
        self.assertEqual(CourseConfig.query.count(), 0)

    def test_no_debug_page(self):
        self.sign_out()
        self.assertEqual(self.get(f"/offerings/{CS61A}/debug").status_code, 404)
        self.assertEqual(CourseConfig.query.count(), 0)

    def course_config(self):
        return self.api("refresh_state").get_json()["data"]["config"]
