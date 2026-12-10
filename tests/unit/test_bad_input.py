"""Requests the course pages wouldn't send, and requests that can't be done,
get a message saying what's wrong rather than a server error, and messages
name what actually stopped the request."""

import time
from unittest.mock import patch

from server.models import ApiKey, Attendance, AttendanceStatus, CourseConfig, Section, Session, User, db
from tests.unit.support import CS61A, CourseTestCase, lab


class ArgumentTests(CourseTestCase):
    def post_json(self, path, body):
        return self.post(path, json=body)

    def test_a_body_that_isnt_a_json_object_is_a_bad_request(self):
        for body in ([1, 2], "refresh", None):
            with self.subTest(body=body):
                response = self.post_json(f"/offerings/{CS61A}/api/refresh_state", body)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.get_json(), {
                    "success": False, "message": "Send refresh_state's arguments as a JSON object."})

    def test_unknown_or_missing_arguments_are_a_bad_request(self):
        for args, says in (({"section_id": "1", "nope": 1}, "got an unexpected keyword argument 'nope'"),
                           ({}, "missing a required argument: 'section_id'")):
            with self.subTest(args=args):
                response = self.api("fetch_section", **args)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.get_json()["message"], f"Wrong arguments for fetch_section: {says}.")

    def test_api_key_requests_are_checked_too(self):
        self.make_staff_admin()
        staff = db.session.get(User, self.staff_id)
        staff.canvas_synced_at = int(time.time())
        db.session.commit()
        key = self.api("create_api_key", name="Script").get_json()["data"]["key"]
        with patch("server.state.sync_offering_role") as sync:
            response = self.post(f"/offerings/{CS61A}/api/sudo/fetch_section", json={"args": {"nope": 1}},
                                 headers={"Authorization": f"Bearer {key}"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("Wrong arguments for fetch_section: missing a required argument", response.get_json()["message"])
        # Refused before syncing the owner's role or counting it as a use.
        sync.assert_not_called()
        self.assertIsNone(ApiKey.query.one().last_used_at)

    def test_callers_who_may_not_call_it_arent_told_its_arguments(self):
        self.sign_in(db.session.get(User, self.known_id))
        body = self.api("fetch_section", nope=1).get_json()
        self.assertEqual((body["success"], body["message"]), (False, "Only staff can perform this action"))
        with self.client.session_transaction() as browser:
            browser.clear()
        self.assertEqual(self.api("fetch_section", nope=1).status_code, 401)

    def test_a_type_error_inside_a_handler_is_still_a_server_error(self):
        with patch("server.state.get_course", side_effect=TypeError("bug")):
            response = self.api("fetch_section", section_id=str(self.section_id))
        self.assertEqual(response.status_code, 500)
        self.assertNotIn("Wrong arguments", response.get_data(as_text=True))

    def test_good_arguments_still_work(self):
        self.assertTrue(self.api("fetch_section", section_id=str(self.section_id)).get_json()["success"])
        self.assertTrue(self.api("refresh_state").get_json()["success"])


class EndpointInputTests(CourseTestCase):
    def test_update_config_checks_value_types(self):
        self.make_staff_admin()
        self.api("refresh_state")  # creates the course config
        for args, message in (
            ({"can_students_join_lab": "yes"}, "The setting can_students_join_lab must be true or false."),
            ({"can_tutors_change_disc": 1}, "The setting can_tutors_change_disc must be true or false."),
            ({"message": 5}, "The welcome message must be text."),
        ):
            with self.subTest(args=args):
                body = self.api("update_config", **args).get_json()
                self.assertEqual((body["success"], body["message"]), (False, message))
        self.assertTrue(self.api("update_config", can_students_join_lab=False, message="Hi").get_json()["success"])
        db.session.remove()
        config = CourseConfig.query.filter_by(course="cs61a").one()
        self.assertEqual((config.can_students_join_lab, config.message), (False, "Hi"))

    def test_removing_a_student_who_isnt_in_the_section(self):
        body = self.api("remove_student", student="known@test", section_id=str(self.section_id)).get_json()
        self.assertEqual((body["success"], body["message"]), (False, "known@test isn't in this section."))

    def test_set_attendance_with_no_status_clears_it(self):
        session = Session(course="cs61a", start_time=0, section_id=self.section_id)
        db.session.add(session)
        db.session.commit()
        session_id = str(session.id)

        def statuses():
            db.session.remove()
            return [a.status for a in Attendance.query.all()]

        self.assertTrue(self.api("set_attendance", session_id=session_id, students="known@test",
                                 status="absent").get_json()["success"])
        self.assertEqual(statuses(), [AttendanceStatus.absent])
        self.assertTrue(self.api("set_attendance", session_id=session_id, students="known@test",
                                 status=None).get_json()["success"])
        self.assertEqual(statuses(), [])
        for status in ("late", 3, ["present"]):
            with self.subTest(status=status):
                body = self.api("set_attendance", session_id=session_id, students="known@test",
                                status=status).get_json()
                self.assertEqual((body["success"], body["message"]),
                                 (False, "Attendance status must be present, excused or absent."))


class JoinMessageTests(CourseTestCase):
    def setUp(self):
        super().setUp()
        self.sign_in(db.session.get(User, self.known_id))
        self.api("refresh_state")  # creates the course config

    def configure(self, **settings):
        config = CourseConfig.query.filter_by(course="cs61a").one()
        for key, value in settings.items():
            setattr(config, key, value)
        db.session.commit()

    def join(self, section_id):
        return self.api("join_section", target_section_id=str(section_id)).get_json()

    def add_section(self, name, capacity=30):
        section = lab("cs61a", location=f"Another {name}")
        section.name, section.capacity = name, capacity
        db.session.add(section)
        db.session.commit()
        return section.id

    def put_known_in(self, section_id):
        db.session.get(User, self.known_id).sections.append(db.session.get(Section, section_id))
        db.session.commit()

    def test_joining_is_off_for_a_type_theyre_not_in(self):
        # In a discussion, not a lab: joining a lab isn't changing it.
        self.put_known_in(self.add_section("Discussion"))
        self.configure(can_students_join_lab=False)
        self.assertEqual(self.join(self.section_id)["message"], "Students can't add themselves to labs.")

    def test_changing_is_off_for_a_type_theyre_in(self):
        self.put_known_in(self.add_section("Lab"))
        for settings in ({"can_students_change_lab": False}, {"can_students_join_lab": False}):
            with self.subTest(settings=settings):
                self.configure(**{"can_students_join_lab": True, "can_students_change_lab": True, **settings})
                self.assertEqual(self.join(self.section_id)["message"], "Students can't change their enrolled lab.")

    def test_full_sections_say_what_kind_of_section(self):
        for name, says in (("Lab", "This lab is already full."), ("Discussion", "This discussion is already full."),
                           ("Tutoring", "This tutoring section is already full.")):
            with self.subTest(name=name):
                self.assertEqual(self.join(self.add_section(name, capacity=0))["message"], says)
