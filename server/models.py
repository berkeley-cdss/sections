from enum import Enum
from random import randrange
from typing import List
from urllib.parse import quote

from flask import g
from flask_login import UserMixin, current_user
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import false, literal, true, types
from sqlalchemy.orm import DeclarativeBase, joinedload, lazyload, selectinload


class Base(DeclarativeBase):
    # The models use plain type hints rather than SQLAlchemy 2.0's Mapped[] annotations.
    __allow_unmapped__ = True


db = SQLAlchemy(model_class=Base)


class StringSet(types.TypeDecorator):
    """A set of strings stored as comma-separated text, as in seating."""

    impl = types.Text
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return ",".join(sorted(set(value or ())))

    def process_result_value(self, value, dialect):
        return set(value.split(",")) if value else set()


def set_contains(column, item: str):
    """SQL condition: the StringSet ``column`` contains ``item``."""
    # autoescape: keys like "cs61a_tutoring" contain "_", a LIKE wildcard.
    return (literal(",") + db.func.coalesce(column, "") + literal(",")).contains(f",{item},", autoescape=True)


def clean_tags(tags) -> List[str]:
    """``tags`` without surrounding spaces, blanks or repeats, in order. Tags are
    typed as "Regular, Scholars" (the Settings tab) or split from a sheet's
    cell, and the course pages color a tag by its exact name."""
    cleaned = []
    for tag in tags:
        tag = tag.strip()
        if tag and tag not in cleaned:
            cleaned.append(tag)
    return cleaned


def current_course_key():
    """The current offering's key, or None outside an offering's pages."""
    return g.offering.key if "offering" in g else None

# Association Table for User - Section Pairs because each user can have multiple sections
user_section = db.Table('user_section',
    db.Column('user_id', db.Integer, db.ForeignKey('users.id'), primary_key=True),
    # Indexed for looking up a section's students; the primary key covers user_id.
    db.Column('section_id', db.Integer, db.ForeignKey('section.id'), primary_key=True, index=True)
)


class Section(db.Model):
    id: int = db.Column(db.Integer, primary_key=True)
    course: str = db.Column(db.String(255), index=True)
    description: str = db.Column(db.String(255))
    capacity: int = db.Column(db.Integer)
    can_self_enroll: bool = db.Column(db.Boolean)
    enrollment_code: str = db.Column(db.String(255), nullable=True)
    staff_id: int = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True, index=True)
    staff: "User" = db.relationship(
        "User",
        backref=db.backref("sections_taught", lazy="joined"),
        lazy="joined",
        foreign_keys=[staff_id],
    )
    tag_string: str = db.Column(
        db.String(255), nullable=False, default=""
    )  # comma separated list of tags
    students: List["User"] = db.relationship('User', secondary=user_section, back_populates='sections', lazy='joined')
    # moved attributes from slots to section for decoupling
    name: str = db.Column(db.String(255)) # indicates section type e.g. lab or discussion
    start_time: int = db.Column(db.Integer)
    end_time: int = db.Column(db.Integer)
    # Some sections moved from the monorepo have no location.
    location: str = db.Column(db.String(255), nullable=True)
    call_link: str = db.Column(db.String(255), nullable=True)
    # sessions: List[Session] is a backref defined on Session

    @property
    def tags(self) -> List[str]:
        return clean_tags(self.tag_string.split(","))

    @tags.setter
    def tags(self, tags: List[str]):
        self.tag_string = ",".join(clean_tags(tags))

    @property
    def needs_enrollment_code(self):
        return self.enrollment_code not in ["", None]

    @property
    def json(self):
        return self.to_json()

    def to_json(
        self,
        include_students=True,
        enrollment_count=None,
        reveal_roster=False,
    ):
        if include_students:
            students = [
                student.identity_json if reveal_roster else student.json
                for student in sorted(self.students, key=lambda student: student.name)
            ]
            if enrollment_count is None:
                enrollment_count = len(students)
        else:
            if enrollment_count is None:
                raise ValueError("enrollment_count is required without a roster")
            # Clients loaded before this API change still use students.length for
            # capacity. Preserve that behavior without exposing or serializing the
            # course-wide roster. New clients use enrollmentCount directly.
            students = [None] * enrollment_count

        return {
            "id": str(self.id),
            "staff": self.staff.json if self.staff is not None else None,
            "students": students,
            "enrollmentCount": enrollment_count,
            "description": self.description,
            "capacity": self.capacity,
            "canSelfEnroll": self.can_self_enroll,
            "needsEnrollmentCode": self.needs_enrollment_code,
            "tags": self.tags,
            "enrollmentCode": self.enrollment_code if current_user.is_staff else None,

            # transfered attributes from slots for decoupling
            "name": self.name,
            "startTime": self.start_time,
            "endTime": self.end_time,
            "location": self.location,
            "callLink": self.call_link,
        }

    @staticmethod
    def with_attendance():
        """Query options that load what full_json shows, in three queries
        however many sessions there are: the roster, then the sessions, then
        their attendances with each student. Students' own sections aren't
        loaded, since staff see every student (User.json)."""
        return (
            joinedload(Section.students).lazyload(User.sections),
            # Each session's section is the one being loaded, already at hand.
            selectinload(Section.sessions).lazyload(Session.section),
            selectinload(Section.sessions)
            .selectinload(Session.attendances)
            .options(joinedload(Attendance.student).lazyload(User.sections), lazyload(Attendance.session)),
        )

    @property
    def full_json(self):
        return {
            **self.json,
            "sessions": [
                session.full_json
                for session in sorted(
                    self.sessions, key=lambda session: session.start_time
                )
            ],
        }


class Session(db.Model):
    id: int = db.Column(db.Integer, primary_key=True)
    course: str = db.Column(db.String(255), index=True)
    start_time: int = db.Column(db.Integer)
    section_id: int = db.Column(db.Integer, db.ForeignKey("section.id"), index=True)
    section: Section = db.relationship(lambda: Section, backref=db.backref("sessions"), lazy="joined")
    # attendances: List[Attendance] is a backref defined on Attendance

    @property
    def json(self):
        return {"id": self.id, "startTime": self.start_time}

    @property
    def full_json(self):
        return {
            **self.json,
            "attendances": [
                attendance.json
                for attendance in sorted(
                    self.attendances, key=lambda attendance: attendance.student.name
                )
            ],
        }


# note that the *keys* are persisted to the db, not the values
class AttendanceStatus(Enum):
    present = 1
    excused = 2
    absent = 3


class Attendance(db.Model):
    id: int = db.Column(db.Integer, primary_key=True)
    course: str = db.Column(db.String(255), index=True)
    status: AttendanceStatus = db.Column(db.Enum(AttendanceStatus, name="attendance_status"))
    session_id: int = db.Column(db.Integer, db.ForeignKey("session.id"), index=True)
    session: Session = db.relationship(
        lambda: Session,
        # Not joined: loading an attendance would then load every attendance in
        # its session, each with its student and their sections. Load a
        # session's attendances where needed (see Section.with_attendance).
        backref=db.backref("attendances"),
        lazy="joined",
        innerjoin=True,
    )
    student_id: int = db.Column(db.Integer, db.ForeignKey("users.id"), index=True)
    student: "User" = db.relationship(
       lambda: User, backref=db.backref("attendances"), lazy="joined", innerjoin=True
    )

    @property
    def json(self):
        if not current_user.is_staff and self.student_id != current_user.id:
            raise Failure("Attendance data of other users is staff-only")
        return {"student": self.student.json, "status": self.status.name}

    @property
    def full_json(self):
        return {
            **self.json,
            "session": self.session.json,
            "section": self.session.section.json if self.session.section else None
        }


class User(db.Model, UserMixin):
    """One person, across all offerings, like seating's User.

    Roles are per offering, in sets of offering keys (the value of each row's
    `course` column) rather than seating's Canvas IDs, because offerings moved
    from the monorepo aren't all linked to Canvas. Inside an offering's pages,
    `is_staff` and `is_admin` answer for that offering.
    """

    __tablename__ = "users"
    id: int = db.Column(db.Integer, primary_key=True)
    email: str = db.Column(db.String(255), unique=True, index=True, nullable=False)
    name: str = db.Column(db.String(255), nullable=False)
    # Set when the person first logs in; people added by staff or imported from
    # a spreadsheet may not have one.
    canvas_id: str = db.Column(db.String(255), unique=True, index=True, nullable=True)
    # Staff and admin in every offering (member of ADMIN_OVERRIDE_CANVAS_COURSE_ID).
    is_global_admin: bool = db.Column(db.Boolean, nullable=False, default=False)
    # As shared through CalCentral/UCPath and reported by Canvas at login; None if
    # the person hasn't shared any (or hasn't logged in).
    pronouns: str = db.Column(db.String(255), nullable=True)
    # Student ID number (Canvas's sis_user_id), used to look up their Cal 1 Card
    # photo. None until Canvas has shown it to us, at login or when staff add them.
    sid: str = db.Column(db.String(255), nullable=True)
    # Active Canvas courses at last login, keyed by str(canvas course id):
    # {"name", "code", "start_at", "is_staff", "is_admin", "is_student"}.
    canvas_courses: dict = db.Column(db.JSON, nullable=False, default=dict)
    # When canvas_courses (and is_global_admin) were last read from Canvas, in
    # Unix seconds; None if never. API keys stop working once this gets old,
    # since a role lost in bCourses only shows up here at the next sign-in.
    canvas_synced_at: int = db.Column(db.Integer, nullable=True)
    staff_offerings: set = db.Column(StringSet, nullable=False, default=set)
    admin_offerings: set = db.Column(StringSet, nullable=False, default=set)
    student_offerings: set = db.Column(StringSet, nullable=False, default=set)

    sections: List["Section"] = db.relationship(
        'Section', secondary=user_section, back_populates='students', lazy='joined'
    )
    # attendances: List[Attendance] is a backref defined on Attendance

    def __init__(self, **kwargs):
        # Column defaults only apply on insert; set_role needs real sets before then.
        for field in ("staff_offerings", "admin_offerings", "student_offerings"):
            kwargs.setdefault(field, set())
        kwargs.setdefault("canvas_courses", {})
        kwargs.setdefault("is_global_admin", False)
        super().__init__(**kwargs)

    # Session ids are prefixed so cookies from before this table existed, which
    # hold the id of a different table's row, can't be mistaken for a user id.
    SESSION_ID_PREFIX = "user-"

    def get_id(self):
        return f"{self.SESSION_ID_PREFIX}{self.id}"

    @classmethod
    def parse_session_id(cls, session_id: str):
        prefix, _, user_id = session_id.partition(cls.SESSION_ID_PREFIX)
        return int(user_id) if not prefix and user_id.isdigit() else None

    @property
    def is_staff(self) -> bool:
        key = current_course_key()
        return key is not None and (self.is_global_admin or key in self.staff_offerings)

    @property
    def is_admin(self) -> bool:
        key = current_course_key()
        return key is not None and (self.is_global_admin or key in self.admin_offerings)

    def is_member_of(self, key: str) -> bool:
        return self.is_global_admin or key in self.staff_offerings or key in self.student_offerings

    def set_role(self, key: str, *, is_staff: bool, is_admin: bool = False):
        """Make this person staff (optionally admin) or a student in an offering."""
        if is_staff:
            self.staff_offerings = self.staff_offerings | {key}
            self.student_offerings = self.student_offerings - {key}
        else:
            self.student_offerings = self.student_offerings | {key}
            self.staff_offerings = self.staff_offerings - {key}
        if is_admin:
            self.admin_offerings = self.admin_offerings | {key}
        else:
            self.admin_offerings = self.admin_offerings - {key}

    def absorb(self, other: "User"):
        """Merge ``other`` (the same person under another email) into this user,
        moving their sections, attendance, taught sections and roles, then
        delete ``other``."""
        # Through the relationships rather than bulk UPDATEs: deleting `other`
        # would otherwise null out references SQLAlchemy still holds in memory.
        # Keep this user's own section where both have one of the same type in
        # an offering, and their own attendance where both have one for a session.
        for section in other.sections:
            if not any(s.course == section.course and s.name == section.name for s in self.sections):
                self.sections.append(section)
        other.sections = []
        own_sessions = {a.session_id for a in self.attendances}
        for attendance in list(other.attendances):
            if attendance.session_id in own_sessions:
                db.session.delete(attendance)
            else:
                attendance.student = self
        for section in list(other.sections_taught):
            section.staff = self
        RejoinBlock.query.filter_by(user_id=other.id).update({"user_id": self.id})
        self.staff_offerings = self.staff_offerings | other.staff_offerings
        self.admin_offerings = self.admin_offerings | other.admin_offerings
        self.student_offerings = (self.student_offerings | other.student_offerings) - self.staff_offerings
        db.session.delete(other)
        db.session.flush()

    def take_course_records(self, other: "User", key: str) -> bool:
        """Move ``other``'s student records in offering ``key`` (its sections,
        attendance and student role) to this user, and nothing from any other
        offering. Keeps this user's own section where both have one of the same
        type, and their own attendance where both have one for a session.
        Deletes ``other`` if that leaves nothing of theirs, and returns whether
        it did."""
        for section in [s for s in other.sections if s.course == key]:
            if not any(s.course == key and s.name == section.name for s in self.sections):
                self.sections.append(section)
        other.sections = [s for s in other.sections if s.course != key]
        own_sessions = {a.session_id for a in self.attendances}
        for attendance in [a for a in other.attendances if a.course == key]:
            if attendance.session_id in own_sessions:
                other.attendances.remove(attendance)
                db.session.delete(attendance)
            else:
                attendance.student = self
        RejoinBlock.query.filter_by(user_id=other.id, course=key).update({"user_id": self.id})
        if key in other.student_offerings:
            other.student_offerings = other.student_offerings - {key}
            if key not in self.staff_offerings:
                self.student_offerings = self.student_offerings | {key}
        db.session.flush()
        still_used = (other.canvas_id is not None or other.sections or other.attendances or other.sections_taught
                      or other.student_offerings or other.staff_offerings or other.admin_offerings
                      or ApiKey.query.filter_by(owner_id=other.id).first() is not None
                      or RejoinBlock.query.filter_by(user_id=other.id).first() is not None
                      or CanvasToken.query.filter_by(user_id=other.id).first() is not None)
        if still_used:
            return False
        db.session.delete(other)
        db.session.flush()
        return True

    def sections_in(self, key: str) -> List["Section"]:
        return [section for section in self.sections if section.course == key]

    def canvas_roles_in(self, canvas_course_id: int):
        """``(is_staff, is_admin)`` in a Canvas course from the last login, or
        None if not enrolled there."""
        info = (self.canvas_courses or {}).get(str(canvas_course_id))
        if info is None or not (info["is_staff"] or info["is_student"]):
            return None
        return info["is_staff"], info["is_admin"]

    @property
    def identity_json(self):
        return {
            "id": self.id,
            "name": self.name,
            "pronouns": self.pronouns,
            "email": self.email,
            "isStaff": self.is_staff,
            "isAdmin": self.is_admin,
        }

    @property
    def json(self):
        can_see = (
            current_user.is_staff
            or self.is_staff
            or self.id == current_user.id
            or any([s in self.sections for s in current_user.sections])
        )
        if can_see:
            return self.identity_json
        else:
            return {
                "id": randrange(10**6),
                "name": "Anon Student",
                "pronouns": None,
                "email": "",
                "isStaff": False,
                "isAdmin": False,
            }

    @property
    def full_json(self):
        attendances = (
            Attendance.query.filter_by(student_id=self.id, course=current_course_key())
            .options(*attendance_history_options())
            .all()
        )
        return {
            **self.json,
            "isAdmin": self.is_admin,
            "attendanceHistory": [
                attendance.full_json
                for attendance in sorted(
                    attendances, key=lambda attendance: attendance.session.start_time
                )
            ],
        }

    @property
    def simple_json(self):
        attendances = (
            Attendance.query.filter_by(student_id=self.id, course=current_course_key())
            .options(*attendance_history_options())
            .all()
        )
        return {
            **self.json,
            "isAdmin": self.is_admin,
            "attendanceHistory": [
                {
                    "status": attendance.status.name,
                    "session": {
                        "id": attendance.session.id,
                        "startTime": attendance.session.start_time,
                    },
                    "section": {
                        "id": attendance.session.section.id,
                        "name": attendance.session.section.name,
                        "location": attendance.session.section.location,
                        "staff": attendance.session.section.staff.json
                            if attendance.session.section.staff is not None
                            else None,
                    } if attendance.session.section else None,
                }
                for attendance in sorted(
                    attendances, key=lambda attendance: attendance.session.start_time
                )
            ],
        }


def attendance_history_options():
    """Query options for a person's attendance history: each attendance's
    session and section, and the section's TA, but not the section's roster
    or the student again (it's the person whose history this is)."""
    section = joinedload(Attendance.session, innerjoin=True).joinedload(Session.section)
    return (
        section.lazyload(Section.students),
        section.joinedload(Section.staff).lazyload(User.sections),
        lazyload(Attendance.student),
    )


def with_email(email: str):
    """The person with this email, ignoring case (as the migration merged them)."""
    return User.query.filter(db.func.lower(User.email) == email.strip().lower()).one_or_none()


def offering_member(*, email: str | None = None, id: int | None = None):
    """The person with this email or id if they're in the current offering,
    otherwise None."""
    user = with_email(email) if email is not None else db.session.get(User, id)
    return user if user is not None and user.is_member_of(current_course_key()) else None


def find_or_add_person(email: str, name: str, canvas_id: str | None = None) -> User:
    """The person with this Canvas id or email, created (not yet in any offering)
    if new. Without a Canvas id (e.g. from a spreadsheet), email is all there is."""
    user = User.query.filter_by(canvas_id=canvas_id).one_or_none() if canvas_id else None
    if user is None:
        user = with_email(email)
        if user is not None and canvas_id and user.canvas_id not in (None, canvas_id):
            raise Failure(f"{email} belongs to a different bCourses account.")
    if user is None:
        user = User(email=email, name=name)
        db.session.add(user)
    if canvas_id:
        user.canvas_id = canvas_id
    return user


class CourseConfig(db.Model):
    id: int = db.Column(db.Integer, primary_key=True)
    course: str = db.Column(db.String(255), index=True)

    # Whether the course uses this type of section: if not, the nav bar has no
    # link to it. Turning it off turns off the type's can_ settings below
    # (update_config), but an admin may turn those on again.
    show_lab: bool = db.Column(db.Boolean, nullable=False, default=True, server_default=true())
    show_disc: bool = db.Column(db.Boolean, nullable=False, default=True, server_default=true())
    show_tutoring: bool = db.Column(db.Boolean, nullable=False, default=True, server_default=true())

    can_students_join_lab =  db.Column(db.Boolean, default=True)
    can_students_change_lab = db.Column(db.Boolean, default=True)
    can_tutors_change_lab = db.Column(db.Boolean, default=True)
    can_tutors_reassign_lab = db.Column(db.Boolean, default=True)
    can_students_join_disc = db.Column(db.Boolean, default=True)
    can_students_change_disc = db.Column(db.Boolean, default=True)
    can_tutors_change_disc = db.Column(db.Boolean, default=True)
    can_tutors_reassign_disc = db.Column(db.Boolean, default=True)
    can_students_join_tutoring = db.Column(db.Boolean, default=True)
    can_students_change_tutoring = db.Column(db.Boolean, default=True)
    can_tutors_change_tutoring = db.Column(db.Boolean, default=True)
    can_tutors_reassign_tutoring = db.Column(db.Boolean, default=True)

    # Whether a student staff remove from a section of this type is kept from
    # joining sections of the type on their own for rejoin_block_hours.
    block_rejoin_lab: bool = db.Column(db.Boolean, nullable=False, default=False, server_default=false())
    block_rejoin_disc: bool = db.Column(db.Boolean, nullable=False, default=False, server_default=false())
    block_rejoin_tutoring: bool = db.Column(db.Boolean, nullable=False, default=False, server_default=false())
    rejoin_block_hours: int = db.Column(db.Integer, nullable=False, default=48, server_default="48")

    message: str = db.Column(db.String(1024), default="")
    # The course staff page linked in the nav bar, if any (#25).
    staff_url: str | None = db.Column(db.String(1024), nullable=True)

    @property
    def json(self):
        return {
            "showLab": self.show_lab,
            "showDiscussion": self.show_disc,
            "showTutoring": self.show_tutoring,
            "canStudentsJoinLab": self.can_students_join_lab,
            "canStudentsChangeLab": self.can_students_change_lab,
            "canTutorsChangeLab": self.can_tutors_change_lab,
            "canTutorsReassignLab": self.can_tutors_reassign_lab,
            "canStudentsJoinDiscussion": self.can_students_join_disc,
            "canStudentsChangeDiscussion": self.can_students_change_disc,
            "canTutorsChangeDiscussion": self.can_tutors_change_disc,
            "canTutorsReassignDiscussion": self.can_tutors_reassign_disc,
            "canStudentsJoinTutoring": self.can_students_join_tutoring,
            "canStudentsChangeTutoring": self.can_students_change_tutoring,
            "canTutorsChangeTutoring": self.can_tutors_change_tutoring,
            "canTutorsReassignTutoring": self.can_tutors_reassign_tutoring,
            "blockRejoinLab": self.block_rejoin_lab,
            "blockRejoinDiscussion": self.block_rejoin_disc,
            "blockRejoinTutoring": self.block_rejoin_tutoring,
            "rejoinBlockHours": self.rejoin_block_hours,
            "message": self.message,
            "staffUrl": self.staff_url,
        }


class RejoinBlock(db.Model):
    """Staff removed a student from a section of one type, so until ``until``
    they can't join sections of that type on their own; staff can still add
    them. The end is fixed when they're removed, as oh-queue fixes a juggled
    ticket's rerequest_threshold, so changing the setting later doesn't move it.
    A student removed again gets another row: the latest end counts."""

    __tablename__ = "rejoin_blocks"
    id: int = db.Column(db.Integer, primary_key=True)
    course: str = db.Column(db.String(255), nullable=False)
    user_id: int = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    # Section.name: "Lab", "Discussion" or "Tutoring".
    section_type: str = db.Column(db.String(255), nullable=False)
    # Unix seconds.
    until: int = db.Column(db.Integer, nullable=False, index=True)


# offerings.canvas_id is a 32-bit integer. Canvas gives a course on another
# shard a global ID (shard * 10**13 + local ID, e.g. 30000002702310), which
# doesn't fit, so Sections skips those courses, as seating skips courses it
# can't use. Postgres refuses a query comparing the column with a bigger number.
MAX_OFFERING_CANVAS_ID = 2**31 - 1


def can_be_offering(canvas_id) -> bool:
    """Whether a Canvas course ID fits in offerings.canvas_id."""
    return int(canvas_id) <= MAX_OFFERING_CANVAS_ID


class Offering(db.Model):
    """One semester's bCourses course that has been set up in this app, like
    seating's Offering."""

    __tablename__ = "offerings"
    id: int = db.Column(db.Integer, primary_key=True)
    canvas_id: int = db.Column(db.Integer, unique=True, index=True, nullable=False)
    # The value of the `course` column on every other table. Offerings set up in
    # this app use str(canvas_id); offerings moved from the monorepo keep their
    # old key (e.g. "cs61a") so their existing rows don't need rewriting.
    key: str = db.Column(db.String(255), unique=True, nullable=False)
    # Canvas course name (e.g. "COMPSCI 61A - LEC 001") and code (e.g. "COMPSCI 61A").
    name: str = db.Column(db.String(255), nullable=False)
    code: str = db.Column(db.String(255), nullable=True)
    # ISO 8601 start of the course's term, as in seating.
    start_at: str = db.Column(db.String(255), nullable=True)
    # Taken off Sections by a course admin. The row stays so the Canvas course
    # keeps its key: importing it again un-hides it, with its data (#101).
    hidden: bool = db.Column(db.Boolean, nullable=False, default=False, server_default=false())

    @property
    def display_name(self) -> str:
        return self.code or self.name

    @property
    def start_month(self) -> str:
        return (self.start_at or "")[:7]

    def __str__(self):
        return f"{self.start_month} | {self.code} | {self.name}"

    def __repr__(self):
        return f"<Offering {self.name}>"


class ApiKey(db.Model):
    """A course admin's key for one offering's API at
    /offerings/<canvas course id>/api/sudo/<name> (see api_keys.py).

    It works only in its own offering, and only while its owner is an admin
    there. Only a hash of the key is stored; the key is shown once, when made."""

    __tablename__ = "api_keys"
    id: int = db.Column(db.Integer, primary_key=True)
    course: str = db.Column(db.String(255), nullable=False, index=True)
    owner_id: int = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    owner: "User" = db.relationship("User", lazy="joined")
    name: str = db.Column(db.String(255), nullable=False)
    # Hex SHA-256 of the key. Keys are random, so a plain hash is enough.
    key_hash: str = db.Column(db.String(64), nullable=False, unique=True, index=True)
    # The key's last few characters, to tell keys apart in the list.
    hint: str = db.Column(db.String(8), nullable=False)
    # Unix seconds.
    created_at: int = db.Column(db.Integer, nullable=False)
    last_used_at: int = db.Column(db.Integer, nullable=True)
    revoked_at: int = db.Column(db.Integer, nullable=True)

    @property
    def json(self):
        return {
            "id": self.id,
            "name": self.name,
            "hint": self.hint,
            "owner": {"name": self.owner.name, "email": self.owner.email},
            "isMine": self.owner_id == current_user.id,
            "createdAt": self.created_at,
            "lastUsedAt": self.last_used_at,
        }


class CanvasToken(db.Model):
    """A staff member's Canvas access token for one signed-in browser, used to
    look students up in bCourses (see canvas_tokens.py).

    Kept here rather than in the session cookie, which Flask signs but doesn't
    encrypt. The cookie holds only a random handle, stored here as a hash, so
    deleting the row cuts off every copy of the cookie at once."""

    __tablename__ = "canvas_tokens"
    id: int = db.Column(db.Integer, primary_key=True)
    user_id: int = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    # Hex SHA-256 of the handle in the session cookie.
    handle_hash: str = db.Column(db.String(64), nullable=False, unique=True, index=True)
    access_token: str = db.Column(db.Text, nullable=False)
    # Unix seconds, from the token's expires_in.
    expires_at: int = db.Column(db.Integer, nullable=False)


class Failure(Exception):
    pass


def check_fits(label: str, value: str | None, column):
    """Fail, naming the field, if ``value`` is longer than ``column`` holds.
    Postgres rejects such a value with a server error; SQLite would store it."""
    limit = column.type.length
    if value is not None and len(value) > limit:
        raise Failure(f"{label} must be at most {limit} characters, but it's {len(value)}.")
