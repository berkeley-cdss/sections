"""Students staff remove from a section waiting to join that type again."""

import time
from unittest.mock import patch

from flask import g

from server.import_sheet import import_enrollment, parse_time_string
from server.models import CourseConfig, Offering, RejoinBlock, Section, User, db
from tests.unit.support import CS61A, CourseTestCase, lab


class RejoinBlockTests(CourseTestCase):
    def setUp(self):
        super().setUp()
        self.make_staff_admin()
        self.api("refresh_state")  # creates the course's settings, as loading any page does
        other_lab = lab("cs61a", location="Other room")
        tutoring = lab("cs61a", location="Tutoring room")
        tutoring.name = "Tutoring"
        known = db.session.get(User, self.known_id)
        known.sections.append(db.session.get(Section, self.section_id))
        known.sections.append(tutoring)
        db.session.add_all([other_lab, tutoring])
        db.session.commit()
        self.other_lab_id, self.tutoring_id = other_lab.id, tutoring.id

    def settings(self, **settings):
        body = self.api("update_config", **settings).get_json()
        self.assertTrue(body["success"], body)
        return body["data"]["config"]

    def remove_from_lab(self):
        body = self.api("remove_student", student="known@test", section_id=str(self.section_id)).get_json()
        self.assertTrue(body["success"], body)

    def join_as_known(self, section_id):
        self.sign_in(db.session.get(User, self.known_id))
        body = self.api("join_section", target_section_id=str(section_id)).get_json()
        self.sign_in(db.session.get(User, self.staff_id))
        return body

    def test_off_until_an_admin_turns_it_on(self):
        config = self.api("refresh_state").get_json()["data"]["config"]
        self.assertFalse(config["blockRejoinLab"])
        self.assertEqual(config["rejoinBlockHours"], 48)
        self.remove_from_lab()
        self.assertTrue(self.join_as_known(self.other_lab_id)["success"])

    def test_staff_removal_blocks_joining_that_type(self):
        self.settings(block_rejoin_lab=True)
        self.remove_from_lab()
        body = self.join_as_known(self.other_lab_id)
        self.assertFalse(body["success"])
        self.assertIn("Course staff removed you from a lab", body["message"])
        self.assertIn("until", body["message"])

    def test_the_student_is_told_up_front(self):
        self.settings(block_rejoin_lab=True)
        now = time.time()
        with patch("server.state.time.time", return_value=now):
            self.remove_from_lab()
        self.assertEqual(self.api("refresh_state").get_json()["data"]["rejoinBlockedUntil"], {})  # staff
        self.sign_in(db.session.get(User, self.known_id))
        state = self.api("refresh_state").get_json()["data"]
        self.assertEqual(state["rejoinBlockedUntil"], {"Lab": int(now) + 48 * 3600})
        self.sign_in(db.session.get(User, self.staff_id))
        self.settings(block_rejoin_lab=False)
        self.sign_in(db.session.get(User, self.known_id))
        self.assertEqual(self.api("refresh_state").get_json()["data"]["rejoinBlockedUntil"], {})

    def test_other_types_stay_open(self):
        self.settings(block_rejoin_lab=True, block_rejoin_tutoring=True)
        self.remove_from_lab()
        tutoring = Section(course="cs61a", name="Tutoring", location="More tutoring", description="",
                           capacity=30, can_self_enroll=True, start_time=0, end_time=3600)
        db.session.add(tutoring)
        db.session.commit()
        self.assertTrue(self.join_as_known(tutoring.id)["success"])

    def test_leaving_on_their_own_doesnt_block(self):
        self.settings(block_rejoin_lab=True)
        self.sign_in(db.session.get(User, self.known_id))
        body = self.api("leave_section", target_section_id=str(self.section_id)).get_json()
        self.assertTrue(body["success"], body)
        self.assertTrue(self.join_as_known(self.other_lab_id)["success"])

    def test_staff_can_still_add_them(self):
        self.settings(block_rejoin_lab=True)
        self.remove_from_lab()
        body = self.api("add_students", emails="known@test", section_id=str(self.other_lab_id)).get_json()
        self.assertTrue(body["success"], body)
        self.assertIn(self.other_lab_id, [s.id for s in db.session.get(User, self.known_id).sections])

    def test_a_staff_add_ends_that_types_block(self):
        # e.g. a TA removed the wrong student and put them back
        self.settings(block_rejoin_lab=True, block_rejoin_tutoring=True)
        self.remove_from_lab()
        self.api("remove_students_from_tutoring", students="known@test")
        self.add_students("known@test")
        self.assertTrue(self.join_as_known(self.other_lab_id)["success"])
        self.assertEqual([b.section_type for b in RejoinBlock.query.all()], ["Tutoring"])

    def test_an_enrollment_import_ends_that_types_block(self):
        self.settings(block_rejoin_lab=True, block_rejoin_tutoring=True)
        self.remove_from_lab()
        self.api("remove_students_from_tutoring", students="known@test")
        db.session.get(Section, self.section_id).start_time = parse_time_string("M", "10:00a")
        db.session.commit()
        with self.app.test_request_context():
            g.offering = Offering.query.filter_by(canvas_id=CS61A).one()
            import_enrollment(iter([
                ["Student Email", "Student Name", "Staff Email", "Location", "Day", "Start", "Type"],
                ["known@test", "Known", "staff@test", "Room", "M", "10:00a", "Lab"],
            ]))
        db.session.remove()
        self.assertTrue(self.join_as_known(self.other_lab_id)["success"])
        self.assertEqual([b.section_type for b in RejoinBlock.query.all()], ["Tutoring"])

    def test_ends_after_the_hours_set_when_removed(self):
        self.settings(block_rejoin_lab=True, rejoin_block_hours=2)
        now = time.time()
        with patch("server.state.time.time", return_value=now):
            self.remove_from_lab()
        # A later change doesn't move a block that's already set.
        self.settings(rejoin_block_hours=100)
        with patch("server.state.time.time", return_value=now + 2 * 3600 - 60):
            self.assertFalse(self.join_as_known(self.other_lab_id)["success"])
        with patch("server.state.time.time", return_value=now + 2 * 3600):
            self.assertTrue(self.join_as_known(self.other_lab_id)["success"])

    def test_turning_the_setting_off_lets_them_in(self):
        self.settings(block_rejoin_lab=True)
        self.remove_from_lab()
        self.settings(block_rejoin_lab=False)
        self.assertTrue(self.join_as_known(self.other_lab_id)["success"])

    def test_turning_the_setting_back_on_doesnt_bring_blocks_back(self):
        self.settings(block_rejoin_lab=True, block_rejoin_tutoring=True)
        self.remove_from_lab()
        self.api("remove_students_from_tutoring", students="known@test")
        self.settings(block_rejoin_lab=False)
        self.settings(block_rejoin_lab=True)
        self.assertTrue(self.join_as_known(self.other_lab_id)["success"])
        # Only the lab's blocks were ended.
        self.assertEqual([b.section_type for b in RejoinBlock.query.all()], ["Tutoring"])

    def test_admin_removals_block_too(self):
        self.settings(block_rejoin_lab=True, block_rejoin_tutoring=True)
        body = self.api("remove_students_from_tutoring", students="known@test").get_json()
        self.assertTrue(body["success"], body)
        self.assertEqual([b.section_type for b in RejoinBlock.query.all()], ["Tutoring"])
        body = self.api("remove_students", students="known@test").get_json()
        self.assertTrue(body["success"], body)
        # Only the lab was left to remove them from.
        self.assertEqual(sorted(b.section_type for b in RejoinBlock.query.all()), ["Lab", "Tutoring"])
        self.assertFalse(self.join_as_known(self.tutoring_id)["success"])

    def test_hours_must_be_a_whole_number_in_range(self):
        for hours in [0, -1, 1.5, "48", True, None, 16 * 7 * 24 + 1]:
            with self.subTest(hours=hours):
                body = self.api("update_config", rejoin_block_hours=hours).get_json()
                self.assertFalse(body["success"])
        self.assertEqual(CourseConfig.query.one().rejoin_block_hours, 48)
        self.assertEqual(self.settings(rejoin_block_hours=16 * 7 * 24)["rejoinBlockHours"], 16 * 7 * 24)

    def test_merging_students_keeps_the_block(self):
        self.settings(block_rejoin_lab=True)
        self.remove_from_lab()
        into = User(email="into@test", name="Known")
        into.set_role("cs61a", is_staff=False)
        db.session.add(into)
        db.session.commit()
        into.take_course_records(db.session.get(User, self.known_id), "cs61a")
        db.session.commit()
        self.assertEqual([b.user_id for b in RejoinBlock.query.all()], [into.id])
