"""Students joining a section."""

from server.models import Section, User, db
from tests.unit.support import CourseTestCase


class JoinSectionTests(CourseTestCase):
    def test_joining_a_full_section_youre_already_in_changes_nothing(self):
        # e.g. from a page that hadn't refreshed since they joined, or a retry
        section = db.session.get(Section, self.section_id)
        section.capacity = 1
        section.students.append(db.session.get(User, self.known_id))
        db.session.commit()
        self.sign_in(db.session.get(User, self.known_id))
        self.api("refresh_state")  # the app loads state (and the course config) first
        result = self.api("join_section", target_section_id=str(self.section_id)).get_json()
        self.assertTrue(result["success"], result)
        db.session.remove()
        self.assertEqual([s.id for s in db.session.get(User, self.known_id).sections], [self.section_id])
