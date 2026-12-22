import csv
import hmac
import inspect
import math
import re
import time
from canvasapi.exceptions import Forbidden, InvalidAccessToken, Unauthorized

from io import StringIO
from datetime import datetime
from functools import wraps
from json import dumps
from urllib.parse import urlparse
from typing import List, Optional, Union
from zoneinfo import ZoneInfo
from server.import_sheet import DAYS, parse_section_times

import flask
from flask import Blueprint, abort, g, jsonify, render_template, request, current_app
from flask_login import current_user, login_required
from sqlalchemy import func
from sqlalchemy.orm import joinedload, lazyload, noload

from server import c1c_service, canvas_service
from server.canvas_tokens import current_token
from server.api_keys import (
    FailureLimiter, audit_log, authenticate, create_key, init_api_keys, record_use, using_api_key,
)
from server.login import sync_offering_role
from server.course_staff import StaffCheck, can_teach_here
from server.offering import OFFERING_URL_PREFIX, get_canvas_course_id, get_course, get_course_name, load_offering
from server.import_sheet import (check_capacity, enrolled_count, import_sections_from_url, import_enrollment_from_url,
                                 lock_sections, parse_capacity)

from server.models import (
    ApiKey,
    Attendance,
    AttendanceStatus,
    CourseConfig,
    Failure,
    RejoinBlock,
    Section,
    Session,
    User,
    check_fits,
    db,
    find_or_add_person,
    offering_member,
    set_contains,
    user_section,
    with_email,
)


def staff_required(func):
    @wraps(func)
    @login_required
    def wrapped(**kwargs):
        if not current_user.is_staff:
            raise Failure("Only staff can perform this action")
        return func(**kwargs)

    return wrapped


def session_only(func):
    """Refuse requests made with an API key, e.g. so a leaked key can't make
    more keys that outlive revoking it."""
    @wraps(func)
    def wrapped(**kwargs):
        if using_api_key():
            raise Failure("This can't be done with an API key. Sign in to Sections instead.")
        return func(**kwargs)

    return wrapped


def admin_required(func):
    @wraps(func)
    @staff_required
    def wrapped(**kwargs):
        if not current_user.is_admin:
            raise Failure("Only course admins can perform this action.")
        return func(**kwargs)

    return wrapped


def check_can_edit(section: Section) -> None:
    """Only a section's TA and the course's admins may change it."""
    if section.staff_id != current_user.id and not current_user.is_admin:
        raise Failure("Only this section's TA or a course admin can change this section.")


def section_sorter(
    section: Section, enrollment_count: int, current_section_ids
) -> int:
    score = 0
    big = 10000
    if current_user.is_staff and section.staff_id is None:
        score -= big * 100
    if (
        section.staff_id == current_user.id
        or section.id in current_section_ids
    ):
        score -= big * 10
    spare_capacity = max(0, section.capacity - enrollment_count)
    if spare_capacity:
        score -= big * spare_capacity
    score += section.id
    return score


def parse_emails(emails):
    return re.split(r"[\s,]+", emails.strip())


def get_config() -> CourseConfig:
    return CourseConfig.query.filter_by(course=get_course()).one()


# The CourseConfig columns update_config may change: not its id or course.
CONFIG_TOGGLES = {column.name for column in CourseConfig.__table__.columns
                  if column.name.startswith(("show_", "can_", "block_rejoin_"))}
CONFIG_SETTINGS = CONFIG_TOGGLES | {"message", "staff_url", "rejoin_block_hours"}

# Each section type's on/off setting, and the settings that let students and
# tutors change who is in its sections. Turning the type off turns those off.
SECTION_TYPE_PERMISSIONS = {
    f"show_{kind}": [f"can_students_join_{kind}", f"can_students_change_{kind}",
                     f"can_tutors_change_{kind}", f"can_tutors_reassign_{kind}"]
    for kind in ("lab", "disc", "tutoring")
}
SECTION_TYPE_NAMES = {"show_lab": "Lab", "show_disc": "Discussion", "show_tutoring": "Tutoring"}


class ConfirmUnavailable(Failure):
    """update_config would let people change sections of a type that's off, and
    the request didn't say that's intended. Its code has the Admin page ask."""
    code = "confirm_unavailable"


def failure_response(failure: Failure):
    body = {"success": False, "message": str(failure)}
    if isinstance(failure, ConfirmUnavailable):
        body["code"] = failure.code
    return jsonify(body)


# Each section type's setting to keep students staff remove from joining that
# type again on their own.
REJOIN_BLOCK_SETTINGS = {
    "Lab": "block_rejoin_lab",
    "Discussion": "block_rejoin_disc",
    "Tutoring": "block_rejoin_tutoring",
}
# The longest an admin may keep removed students out, in hours: a 16-week
# semester. MAX_REJOIN_BLOCK_HOURS in src/AdminPage.tsx too.
MAX_REJOIN_BLOCK_HOURS = 16 * 7 * 24


def clean_url(label: str, value, column) -> str | None:
    """The URL to store, or None for no link. Only http(s) URLs, since the page
    links to it (a javascript: URL would run in the course's page). ``label``
    names it in error messages, and it must fit ``column``."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise Failure(f"{label} must be text")
    value = value.strip()
    if not value:
        return None
    check_fits(label, value, column)
    try:
        parsed = urlparse(value)
        ok = parsed.scheme.lower() in ("http", "https") and bool(parsed.hostname)
    except ValueError:  # e.g. an unclosed [ in the host
        ok = False
    if not ok or re.search(r"\s", value):
        raise Failure(f"{label} must be a web address starting with https:// or http://")
    return value


# Wrong enrollment codes one student may try in a course before join_section
# refuses their codes for a while, so codes can't be guessed. Kept per server
# instance, like API key failures; overridable with the config values
# ENROLLMENT_CODE_FAILURE_LIMIT and ENROLLMENT_CODE_FAILURE_WINDOW (seconds).
ENROLLMENT_CODE_FAILURE_LIMIT = 5
ENROLLMENT_CODE_FAILURE_WINDOW = 15 * 60


def check_enrollment_code(section: Section, code) -> None:
    """Fail unless ``code`` is ``section``'s enrollment code and the current
    user hasn't tried too many wrong ones in its course lately. A blank code
    isn't counted against them: it's a student who didn't type one, not a guess.
    The right code clears their earlier wrong ones."""
    limiter = current_app.extensions["enrollment_code_failures"]
    student = f"{section.course}:{current_user.id}"
    if limiter.is_limited(student):
        minutes = max(1, math.ceil(limiter.seconds_left(student) / 60))
        raise Failure(f"Too many wrong enrollment codes. Wait {minutes} minute{'' if minutes == 1 else 's'} "
                      "and try again, or ask your TA for the code.")
    # Spaces around a code are ignored, since they're easy to paste by mistake.
    # Compared in constant time, so response times don't hint at a code's characters.
    if isinstance(code, str) and hmac.compare_digest(code.strip().encode(),
                                                     section.enrollment_code.strip().encode()):
        # Earlier mistypes shouldn't count against their next code in this course.
        limiter.reset(student)
        return
    if isinstance(code, str) and code.strip():
        limiter.record(student)
        if limiter.is_limited(student):
            current_app.logger.warning("%s reached the limit of wrong enrollment codes in %s (section %s)",
                                       current_user.email, section.course, section.id)
    raise Failure("Invalid enrollment code; cannot join section.")


def find_on_roster(roster: list[dict], email: str) -> dict | None:
    """The student on a bCourses ``roster`` (canvas_service.get_roster) whose
    email is ``email``, ignoring case, or None if there's none.

    Fails rather than guess if several students there have that email, and
    if bCourses didn't share some students' emails, since then not finding it
    doesn't mean they aren't there."""
    wanted = email.strip().lower()
    matches = [entry for entry in roster if wanted and (entry["email"] or "").strip().lower() == wanted]
    if len(matches) > 1:
        raise Failure(f"{len(matches)} students in this course on bCourses have the email {email}, so "
                      "Sections can't tell which one to add. Contact the Sections maintainers.")
    if matches:
        return matches[0]
    hidden = [entry["name"] for entry in roster if not (entry["email"] or "").strip()]
    if not hidden:
        return None
    # bCourses hides the email of students who haven't accepted their
    # invitation, and of every student from some roles.
    shown = ", ".join(hidden[:NAMES_SHOWN]) + (f" and {len(hidden) - NAMES_SHOWN} more"
                                               if len(hidden) > NAMES_SHOWN else "")
    if len(hidden) == len(roster):
        raise Failure(f"bCourses doesn't show your account any of this course's students' emails, so Sections "
                      f"can't look up {email} there. If they haven't accepted their bCourses invitation yet, ask "
                      "them to accept it, then add them again. Otherwise your bCourses role may not see "
                      "students' emails, so ask someone whose role does to add them.")
    who = "1 student who hasn't" if len(hidden) == 1 else f"{len(hidden)} students who haven't"
    raise Failure(f"No student on bCourses shows the email {email}, but bCourses doesn't show the email of "
                  f"{who} accepted their bCourses invitation yet ({shown}). If {email} is one of them, ask "
                  "them to accept it, then add them again.")


# How many students without an email find_on_roster names.
NAMES_SHOWN = 10


# The namespace of join_section's advisory locks, one per student (the first of
# pg_advisory_xact_lock's two keys, which don't overlap the migrations' one key).
JOIN_LOCK_NAMESPACE = 72450


def lock_joins_by(student: User):
    """Make ``student``'s joins take turns: until the commit, any other join by
    them waits here. Then read their sections again, with any join that was
    committed while this one waited.

    An advisory lock, not a lock on their users row, so nothing else waits for
    it, and it can't deadlock with requests that add them to sections or update
    their row (Add Students, imports, a bCourses sync, signing in). Only on
    Postgres: SQLite lets one transaction write at a time anyway."""
    if db.session.get_bind().dialect.name == "postgresql":
        db.session.execute(db.text("SELECT pg_advisory_xact_lock(:namespace, :student_id)"),
                           {"namespace": JOIN_LOCK_NAMESPACE, "student_id": student.id})
    # Sections are loaded with the user (lazy="joined"), maybe before the lock.
    db.session.expire(student, ["sections"])


def add_student_helper(student: User, target_section: Section):
    # Only the target's offering matters; the person may be in other offerings too.
    sections = student.sections_in(target_section.course)
    if target_section in sections:
        return  # already in it; leaving and rejoining it would add their row twice
    if len(set([s.name for s in sections])) != len(sections):
        raise Failure("Student has multiple sections of the same type")

    # If user is already in a section of the same type, remove it and add target section
    for s in sections:
        if s.name == target_section.name:
            student.sections.remove(s)
            break
    student.sections.append(target_section)
    # SQLAlchemy 2.0 no longer cascades new objects into the session through backrefs.
    db.session.add(student)


SECTION_TYPE_ORDER = {"Lab": 0, "Discussion": 1, "Tutoring": 2}
# Every student is expected to be in one of each of these; tutoring is opt-in.
FLOATING_TYPES = {"Lab", "Discussion"}
FLOATING = "Floating"
STUDENT_SEARCH_LIMIT = 25
# fetch_to_drop lists students with this many unexcused absences, or this many
# excused ones, added up across the tutoring sections they're in for the course.
# The Admin page describes the same rule.
TUTORING_ABSENCES_TO_DROP = 1
TUTORING_EXCUSED_TO_DROP = 3


def block_rejoining(student: User, section_types) -> None:
    """Staff just removed ``student`` from sections of these types: keep them
    from joining sections of each type the course's settings say to on their
    own, for the course's rejoin_block_hours from now. Also forgets every
    block that has ended."""
    config = CourseConfig.query.filter_by(course=get_course()).one_or_none()
    if config is None:
        return
    now = int(time.time())
    RejoinBlock.query.filter(RejoinBlock.until <= now).delete(synchronize_session=False)
    until = now + config.rejoin_block_hours * 3600
    for section_type in sorted(set(section_types)):
        setting = REJOIN_BLOCK_SETTINGS.get(section_type)
        if setting is not None and getattr(config, setting):
            db.session.add(RejoinBlock(course=get_course(), user_id=student.id,
                                       section_type=section_type, until=until))


def rejoin_blocked_until(student: User, section_type: str, config: CourseConfig) -> int | None:
    """When ``student`` may join sections of this type on their own again, in
    Unix seconds, or None if they may now."""
    setting = REJOIN_BLOCK_SETTINGS.get(section_type)
    if setting is None or not getattr(config, setting):
        return None
    return db.session.query(func.max(RejoinBlock.until)).filter(
        RejoinBlock.course == get_course(),
        RejoinBlock.user_id == student.id,
        RejoinBlock.section_type == section_type,
        RejoinBlock.until > int(time.time()),
    ).scalar()


def rejoin_blocks(student: User, config: CourseConfig) -> dict[str, int]:
    """Each section type ``student`` can't join on their own now, with when
    they may again (rejoin_blocked_until for every type at once)."""
    rows = db.session.query(RejoinBlock.section_type, func.max(RejoinBlock.until)).filter(
        RejoinBlock.course == get_course(),
        RejoinBlock.user_id == student.id,
        RejoinBlock.until > int(time.time()),
    ).group_by(RejoinBlock.section_type).all()
    return {section_type: until for section_type, until in rows
            if section_type in REJOIN_BLOCK_SETTINGS and getattr(config, REJOIN_BLOCK_SETTINGS[section_type])}


def berkeley_time(seconds: int) -> str:
    """e.g. "Fri, Dec 18 at 3:05 PM", in Berkeley."""
    dt = datetime.fromtimestamp(seconds, tz=ZoneInfo("America/Los_Angeles"))
    return f"{dt:%a, %b} {dt.day} at {dt.hour % 12 or 12}:{dt:%M} {'AM' if dt.hour < 12 else 'PM'}"


def section_day_and_start(section: Section) -> tuple[str, str]:
    """The section's weekday ("M", "Th") and start time ("08:00a", or "08:00:15a"
    if it has seconds) in Berkeley."""
    if not isinstance(section.start_time, (int, float)):
        return "", str(section.start_time or "")
    try:
        dt = datetime.fromtimestamp(section.start_time, tz=ZoneInfo("America/Los_Angeles"))
    except (OverflowError, OSError, ValueError):
        return "", str(section.start_time)
    day = DAYS[dt.weekday()] if dt.weekday() < len(DAYS) else ""
    time_format = "%I:%M:%S%p" if dt.second else "%I:%M%p"
    return day, dt.strftime(time_format).lower().replace("m", "")


def describe_section(section: Section) -> str:
    """e.g. "Alice Smith, Th 08:00a, Soda 271" """
    day, start = section_day_and_start(section)
    parts = [section.staff.name if section.staff else "No TA", f"{day} {start}".strip(), section.location or ""]
    return ", ".join(part for part in parts if part)


def csv_safe(value) -> str:
    """The value as a CSV cell that a spreadsheet won't run as a formula: one
    that starts with =, +, -, @, a tab or a carriage return gets a leading
    apostrophe (OWASP's advice for CSV injection), so it opens as text."""
    text = "" if value is None else str(value)
    if text[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def term_slug(start_at: str | None) -> str:
    """e.g. "fa26" for a term starting 2026-08-19: Berkeley's spring starts in
    January, summer in May or June, and fall in August. "" if unknown."""
    match = re.match(r"(\d{2})(\d{2})-(\d{2})", start_at or "")
    if match is None:
        return ""
    month = int(match.group(3))
    season = "sp" if month <= 4 else "su" if month <= 7 else "fa"
    return season + match.group(2)


def term_start(start_at: str | None) -> int | None:
    """The offering's ``start_at`` (ISO 8601, from Canvas) in Unix seconds, or
    None if it's unknown, e.g. for an offering linked from the monorepo that
    no member has opened the offerings page for since. A date or time without
    a timezone is Berkeley's, not the server's (UTC in the container)."""
    try:
        start = datetime.fromisoformat(start_at) if start_at else None
    except ValueError:
        return None
    if start is None:
        return None
    if start.tzinfo is None:
        start = start.replace(tzinfo=ZoneInfo("America/Los_Angeles"))
    return int(start.timestamp())


def export_file_name(name: str) -> str:
    """e.g. "cs61a-fa26-rosters.csv" for CS 61A in Fall 2026: the course code,
    lowercased with anything but letters and digits dropped, then the term, so
    exports from different courses and semesters don't overwrite each other in
    a downloads folder."""
    course = re.sub(r"[^a-z0-9]", "", get_course_name().lower())
    prefix = "-".join(part for part in (course, term_slug(g.offering.start_at)) if part)
    return f"{prefix}-{name}" if prefix else name


def write_csv_row(writer, row) -> None:
    writer.writerow([csv_safe(cell) for cell in row])


def create_state_client(app: flask.Flask):
    # Every offering page and API lives under /offerings/<canvas course id>/.
    bp = Blueprint("offering", __name__, url_prefix=OFFERING_URL_PREFIX)
    init_api_keys(app)
    app.extensions["enrollment_code_failures"] = FailureLimiter(
        app.config.get("ENROLLMENT_CODE_FAILURE_LIMIT", ENROLLMENT_CODE_FAILURE_LIMIT),
        app.config.get("ENROLLMENT_CODE_FAILURE_WINDOW", ENROLLMENT_CODE_FAILURE_WINDOW),
    )

    @bp.url_value_preprocessor
    def pull_course(endpoint, values):
        load_offering(values.pop("canvas_course_id"))

    @bp.url_defaults
    def add_course(endpoint, values):
        if "offering" in g:
            values.setdefault("canvas_course_id", g.offering.canvas_id)

    def check_args(handler, args) -> None:
        """Abort with a 400 saying what's wrong unless ``args`` are
        ``handler``'s keyword arguments."""
        try:
            # Follows the decorators (functools.wraps) to the function's own parameters.
            inspect.signature(handler).bind(**args)
        except TypeError as error:
            abort(400, f"Wrong arguments for {handler.__name__}: {error}.")

    def call_checked(handler, args: dict):
        """``handler(**args)``, but with a 400 for wrong arguments. They're
        checked only once its sign-in and staff checks have passed (the
        decorators pass any arguments through), so a caller who may not use it
        hears that rather than what its parameters are."""
        try:
            return handler(**args)
        except TypeError:
            # Wrong arguments fail before the function's body runs; a TypeError
            # from right arguments is a bug, and stays a server error.
            check_args(handler, args)
            raise

    def api(handler):
        def wrapped():
            args = request.get_json(silent=True)
            if not isinstance(args, dict):
                abort(400, f"Send {handler.__name__}'s arguments as a JSON object.")
            try:
                result = call_checked(handler, args)
                if isinstance(result, Failure):
                    return failure_response(result)
                return jsonify({"success": True, "data": result})
            except Failure as failure:
                return failure_response(failure)

        bp.add_url_rule(
            f"/api/{handler.__name__}", handler.__name__, wrapped, methods=["POST"]
        )

        def sudo_wrapped():
            api_key = authenticate()
            data = request.get_json(silent=True)
            if not isinstance(data, dict):
                abort(400, 'Send a JSON object: {"email": ..., "args": {...}}.')
            email, args = data.get("email"), data.get("args", {})
            if not isinstance(args, dict) or not (email is None or isinstance(email, str)):
                abort(400, '"args" must be an object, and "email" the email of a course member.')
            # The key's owner is an admin, so they may see what the arguments
            # should be; check before syncing their role or recording the use.
            check_args(handler, args)

            # The key's owner is an admin here (authenticate checked), so they
            # can act as anyone in this course, and no one outside it.
            sync_offering_role(api_key.owner)
            user = api_key.owner if email is None else offering_member(email=email)
            if user is None:
                abort(404, f"{email} isn't a member of this course.")
            # Act as this user for this request only, without touching the session.
            g._login_user = user
            g.api_key = api_key
            record_use(api_key, user, handler.__name__)
            try:
                return jsonify({"success": True, "data": handler(**args)})
            except Failure as failure:
                return failure_response(failure)

        bp.add_url_rule(
            f"/api/sudo/{handler.__name__}",
            "sudo_" + handler.__name__,
            sudo_wrapped,
            methods=["POST"],
        )

        return handler

    @bp.route("/", endpoint="index")
    @bp.route("/history/")
    @bp.route("/lab/")
    @bp.route("/disc/")
    @bp.route("/tutoring/")
    @bp.route("/admin/")
    @bp.route("/section/<path:path>")
    @bp.route("/user/<path:path>")
    def generic(**_):
        # Loading the user here shows a signed-in visitor who isn't enrolled a
        # clear 403 page, instead of a broken app.
        current_user.is_authenticated
        return render_template("index.html", course=get_course_name())

    @api
    def refresh_state():
        """
        Returns overall information about the section in json.

        Backend API functions calling refresh_state should be called
        using the useAPI hook in frontend.
        """
        refresh_started_at = time.perf_counter()
        config = CourseConfig.query.filter_by(course=get_course()).one_or_none()

        out = {
            "enrolledSections": None,
            "taughtSections": None,
            "sections": [],
            "currentUser": None,
            "course": get_course_name(),
            "termStart": term_start(g.offering.start_at),
            # Signed out, only what the sign-in page and its nav bar show.
            "config": {
                "message": config.message if config else "",
                "showLab": config.show_lab if config else True,
                "showDiscussion": config.show_disc if config else True,
                "showTutoring": config.show_tutoring if config else True,
            },
            "serviceAccountEmail": None,
            # Section type: when the student may join it on their own again.
            "rejoinBlockedUntil": {},
            "custom": None,
        }

        if current_user.is_authenticated:
            if config is None:
                config = CourseConfig(course=get_course())
                db.session.add(config)
                db.session.commit()
            out["config"] = config.json
            if not current_user.is_staff:
                out["rejoinBlockedUntil"] = rejoin_blocks(current_user, config)
            out["serviceAccountEmail"] = current_app.config.get("GOOGLE_SERVICE_ACCOUNT_EMAIL")

            course = get_course()
            enrolled_sections = current_user.sections_in(course)
            taught_sections = [s for s in current_user.sections_taught if s.course == course]
            current_section_ids = {section.id for section in enrolled_sections}

            counts_started_at = time.perf_counter()
            enrollment_counts = dict(
                db.session.query(
                    user_section.c.section_id,
                    func.count(user_section.c.user_id),
                )
                .join(Section, Section.id == user_section.c.section_id)
                .filter(Section.course == course)
                .group_by(user_section.c.section_id)
                .all()
            )
            counts_ms = (time.perf_counter() - counts_started_at) * 1000

            def sort_key(section):
                return section_sorter(
                    section,
                    enrollment_counts.get(section.id, 0),
                    current_section_ids,
                )

            out["enrolledSections"] = [
                section.to_json(reveal_roster=True)
                for section in sorted(enrolled_sections, key=sort_key)
            ]
            out["taughtSections"] = [
                section.to_json(reveal_roster=True)
                for section in sorted(taught_sections, key=sort_key)
            ]
            sections_started_at = time.perf_counter()
            all_sections = (
                Section.query.options(noload(Section.students))
                .filter_by(course=course)
                .all()
            )
            sections_query_ms = (time.perf_counter() - sections_started_at) * 1000
            out["sections"] = [
                section.to_json(
                    include_students=False,
                    enrollment_count=enrollment_counts.get(section.id, 0),
                )
                for section in sorted(
                    all_sections,
                    key=sort_key,
                )
            ]
            # Keep attendance details without repeating full section rosters.
            out["currentUser"] = current_user.simple_json
            current_app.logger.info(
                "refresh_state role=%s sections=%d enrollments=%d "
                "counts_ms=%.1f sections_query_ms=%.1f total_ms=%.1f",
                "staff" if current_user.is_staff else "student",
                len(all_sections),
                sum(enrollment_counts.values()),
                counts_ms,
                sections_query_ms,
                (time.perf_counter() - refresh_started_at) * 1000,
            )

        return out

    @api
    @staff_required
    def fetch_section(section_id: Union[int, str]):
        """
        Returns info about a specific section in json.

        Backend API functions calling fetch_section should be
        called using the useSectionAPI hook in frontend.
        """
        # Any ID that isn't a section of this offering, e.g. one since deleted
        # or reset, or a mistyped section page URL. Postgres refuses to compare
        # the 32-bit id column with a bigger number, so those aren't queried.
        # Only whole numbers count: int() would turn 12.9 into 12 and true into 1.
        if isinstance(section_id, int) and not isinstance(section_id, bool):
            number = section_id
        elif isinstance(section_id, str) and re.fullmatch(r"[0-9]+", section_id):
            number = int(section_id)
        else:
            number = None
        section = Section.query.filter_by(id=number, course=get_course()) \
            .options(*Section.with_attendance()).one_or_none() \
            if number is not None and 0 < number <= 2**31 - 1 else None
        if section is None:
            raise Failure(f"Section #{section_id} doesn't exist in this course. It may have been deleted.")
        return section.full_json

    @api
    @login_required
    def join_section(target_section_id: str, enrollment_code: str = ""):
        target_section_id = int(target_section_id)
        # Joining a section they're already in (a stale page, a retry) changes
        # nothing. Checked before the lock below, so it isn't held meanwhile.
        if db.session.query(user_section).join(Section, Section.id == user_section.c.section_id).filter(
            user_section.c.user_id == current_user.id,
            Section.id == target_section_id,
            Section.course == get_course(),
        ).first():
            return refresh_state()

        # One student's joins take turns: otherwise two for different sections of
        # one type (two labs) could each find no section of that type to leave,
        # and both get in. Taken before the section's lock, and nothing else takes
        # it, so it can't deadlock.
        student: User = current_user._get_current_object()
        lock_joins_by(student)

        # Locks the section's row until the commit below, so students joining it
        # at the same moment take turns, and each counts the others who got in
        # first: otherwise two could both see the last seat free.
        target_section: Section = Section.query.filter_by(
            id=target_section_id, course=get_course()
        ).with_for_update(of=Section).populate_existing().one()
        # populate_existing: if the section was already loaded, its capacity is
        # re-read as of the lock, e.g. after an admin lowered it meanwhile.

        # Checked again: staff may have added them to it while this waited for
        # the section's lock. Leaving and rejoining it would add their row twice.
        if target_section in student.sections:
            return refresh_state()

        config = get_config()
        # Each type's settings, and what to call one and several of its sections.
        rules = {
            "Lab": (config.can_students_join_lab, config.can_students_change_lab, "lab", "labs"),
            "Discussion": (config.can_students_join_disc, config.can_students_change_disc,
                           "discussion", "discussions"),
            "Tutoring": (config.can_students_join_tutoring, config.can_students_change_tutoring,
                         "tutoring section", "tutoring sections"),
        }
        can_join, can_change, one, several = rules.get(target_section.name, (True, True, "section", "sections"))
        # Whether they'd be leaving a section of the same type for this one.
        changing = any(section.name == target_section.name for section in student.sections_in(get_course()))
        if changing and not (can_join and can_change):
            raise Failure(f"Students can't change their enrolled {one}.")
        if not can_join:
            raise Failure(f"Students can't add themselves to {several}.")
        # Staff may join a section, as when trying the app; only students are kept out.
        blocked_until = None if student.is_staff else \
            rejoin_blocked_until(student, target_section.name, config)
        if blocked_until is not None:
            raise Failure(f"Course staff removed you from a {one}, so you can't join {several} yourself "
                          f"until {berkeley_time(blocked_until)}. Ask course staff if you need to join one "
                          "before then.")

        # Counted after the lock is held, not from target_section.students, which
        # the query above read before it waited for the lock.
        enrolled = enrolled_count(target_section.id)
        if target_section.capacity <= enrolled:
            raise Failure(f"This {one} is already full.")
        # Checked before the code, so the reply doesn't reveal whether a code
        # for a section they can't join is right.
        if not target_section.can_self_enroll:
            raise Failure("Cannot self-join this section.")
        if target_section.needs_enrollment_code:
            check_enrollment_code(target_section, enrollment_code)
        # remove them from *all* old_sections for now

        add_student_helper(student, target_section)
        db.session.commit()

        return refresh_state()

    @api
    @login_required
    def leave_section(target_section_id: str):
        target_section_id = int(target_section_id)

        target_section: Section = Section.query.filter_by(
            id=target_section_id, course=get_course()
        ).with_for_update(of=Section).one()

        # TODO: Really shouldn't be hard coded, but has to be with the code right now
        config = get_config()
        if target_section.name == "Discussion" and not config.can_students_change_disc:
            raise Failure("Students cannot remove themselves from discussions!")
        if target_section.name == "Lab" and not config.can_students_change_lab:
            raise Failure("Students cannot remove themselves from labs!")
        if target_section.name == "Tutoring" and not config.can_students_change_tutoring:
            raise Failure("Students cannot remove themselves from tutorials!")

        try:
            current_user.sections.remove(target_section)
        except:
            raise Failure("Removing student from section failed")
        db.session.commit()
        return refresh_state()

    @api
    @staff_required
    def claim_section(section_id: str):
        section_id = int(section_id)
        section = Section.query.filter_by(id=section_id, course=get_course()).one()
        if section.name == "Lab":
            if not get_config().can_tutors_change_lab:
                raise Failure("Tutors cannot add themselves to labs!")
        elif section.name == "Discussion":
            if not get_config().can_tutors_change_disc:
                raise Failure("Tutors cannot add themselves to discussions!")
        elif section.name == "Tutoring":
            if not get_config().can_tutors_change_tutoring:
                raise Failure("Tutors cannot add themselves to tutoring sections!")

        if section.staff:
            raise Failure("Section is already claimed!")
        section.staff = current_user
        db.session.commit()
        return refresh_state()

    @api
    @staff_required
    def unassign_section(section_id: str):
        section_id = int(section_id)
        section = Section.query.filter_by(id=section_id, course=get_course()).one()
        if section.staff is None:
            raise Failure("Section is already unassigned!")
        if section.staff.email == current_user.email:
            if (section.name == "Lab" and not get_config().can_tutors_change_lab) or \
               (section.name == "Discussion" and not get_config().can_tutors_change_disc) or \
               (section.name == "Tutoring" and not get_config().can_tutors_change_tutoring):
                raise Failure("Tutors cannot remove themselves from sections!")
        else:
            if (section.name == "Lab" and not get_config().can_tutors_reassign_lab) or \
               (section.name == "Discussion" and not get_config().can_tutors_reassign_disc) or \
               (section.name == "Tutoring" and not get_config().can_tutors_reassign_tutoring):
                raise Failure("Tutors cannot remove other tutors from sections!")
        section.staff = None
        db.session.commit()
        return refresh_state()

    @api
    @staff_required
    def update_section_description(section_id: str, description: str):
        section_id = int(section_id)
        section = Section.query.filter_by(id=section_id, course=get_course()).one()
        check_can_edit(section)
        check_fits("Your introduction", description, Section.description)
        section.description = description
        db.session.commit()
        return refresh_state()

    @api
    @staff_required
    def update_section_call_link(section_id: str, call_link: str):
        section_id = int(section_id)
        section = Section.query.filter_by(id=section_id, course=get_course()).one()
        check_can_edit(section)
        section.call_link = clean_url("The call link", call_link, Section.call_link)
        db.session.commit()
        return refresh_state()

    @api
    @staff_required
    def update_section_enrollment_code(section_id: str, enrollment_code: str):
        section_id = int(section_id)
        section = Section.query.filter_by(id=section_id, course=get_course()).one()
        check_can_edit(section)
        check_fits("The enrollment code", enrollment_code, Section.enrollment_code)
        section.enrollment_code = enrollment_code
        db.session.commit()
        return refresh_state()

    @api
    @admin_required
    def update_section_location(section_id: str, new_location: str):
        section_id = int(section_id)
        section = Section.query.filter_by(id=section_id, course=get_course()).one()
        check_fits("Location", new_location, Section.location)
        section.location = new_location
        db.session.commit()
        return fetch_section(section_id=section_id)

    @api
    @admin_required
    def update_section_time(section_id: str, day: str, start_time: str, end_time: str):
        section_id = int(section_id)
        section = Section.query.filter_by(id=section_id, course=get_course()).one()
        section.start_time, section.end_time = parse_section_times(day, start_time, end_time)
        db.session.commit()
        return fetch_section(section_id=section_id)

    @api
    @admin_required
    def update_section_tags(section_id: str, tags: str):
        section_id = int(section_id)
        section = Section.query.filter_by(id=section_id, course=get_course()).one()
        section.tags = tags.split(",")
        check_fits("Tags", section.tag_string, Section.tag_string)
        db.session.commit()
        return fetch_section(section_id=section_id)

    @api
    @admin_required
    def update_section_capacity(section_id: str, capacity: str):
        section_id = int(section_id)
        section = Section.query.filter_by(id=section_id, course=get_course()).one()
        capacity = parse_capacity(str(capacity))
        check_capacity(section, capacity)
        section.capacity = capacity
        db.session.commit()
        return fetch_section(section_id=section_id)

    @api
    @admin_required
    def list_staff():
        """Everyone who can be assigned a section here: by can_teach_here, plus
        anyone in Sections whom Canvas lists as staff now. If Canvas can't be
        asked (e.g. no current Canvas token), only the former."""
        canvas_key = f'"{get_canvas_course_id()}"'
        candidates = User.query.filter(
            set_contains(User.staff_offerings, get_course())
            # Narrows the search to people with this course in their Canvas
            # courses; can_teach_here checks their role there.
            | db.cast(User.canvas_courses, db.Text).contains(canvas_key, autoescape=True)
        ).all()
        staff = {user for user in candidates if can_teach_here(user)}
        try:
            canvas_staff = StaffCheck().canvas_staff()
        except Failure:
            canvas_staff = {}  # e.g. no current Canvas token; StaffCheck logs unexpected errors
        if canvas_staff:
            staff.update(User.query.filter(User.canvas_id.in_(list(canvas_staff))).all())
        return [
            {"id": str(user.id), "name": user.name, "email": user.email}
            for user in sorted(staff, key=lambda user: user.name.lower())
        ]

    @api
    @admin_required
    def update_section_staff(section_id: str, staff_id: str):
        """Assign the section to the staff member with this id, one of those
        list_staff offers, or leave it unassigned if the id is blank."""
        section_id = int(section_id)
        section = Section.query.filter_by(id=section_id, course=get_course()).one()
        if staff_id:
            staff = db.session.get(User, int(staff_id))
            if staff is None:
                raise Failure("That person isn't on staff in this course.")
            # Not given their email: the id may be anyone's in Sections.
            StaffCheck().check(staff)
            section.staff = staff
        else:
            section.staff = None
        db.session.commit()
        return fetch_section(section_id=section_id)

    @api
    @staff_required
    def start_session(section_id: str, start_time: int):
        section_id = int(section_id)
        check_can_edit(Section.query.filter_by(id=section_id, course=get_course()).one())
        existing_session = Session.query.filter_by(
            start_time=start_time, section_id=section_id
        ).first()
        if existing_session is None:
            db.session.add(
                Session(
                    start_time=start_time,
                    section_id=section_id,
                    course=get_course(),
                )
            )
            db.session.commit()
        return fetch_section(section_id=section_id)

    @api
    @staff_required
    def set_attendance(session_id: str, students: str, status: Optional[str]):
        session_id = int(session_id)
        # Only the section's TA is needed here, not its roster.
        session = Session.query.filter_by(id=session_id, course=get_course()) \
            .options(joinedload(Session.section).lazyload(Section.students)).one()
        check_can_edit(session.section)
        # None clears the students' attendance in the session.
        if status is not None:
            try:
                status = AttendanceStatus[status]
            except (KeyError, TypeError):
                raise Failure("Attendance status must be present, excused or absent.")
        for email in parse_emails(students):
            student = offering_member(email=email)
            if student is None:
                raise Failure(f"Student {email} is not enrolled")
            Attendance.query.filter_by(session_id=session_id, student=student).delete()
            if status is not None:
                db.session.add(
                    Attendance(
                        status=status,
                        session_id=session_id,
                        student=student,
                        course=get_course(),
                    )
                )
        db.session.commit()
        return fetch_section(section_id=session.section_id)

    @api
    @staff_required
    def delete_session(session_id: str):
        """Delete a session, e.g. one started by mistake, and the attendance
        taken in it."""
        session_id = int(session_id)
        session = Session.query.filter_by(id=session_id, course=get_course()).one()
        check_can_edit(session.section)
        section_id = session.section_id
        Attendance.query.filter_by(session_id=session_id).delete()
        Session.query.filter_by(id=session_id).delete()
        db.session.commit()
        return fetch_section(section_id=section_id)

    @api
    @admin_required
    def update_config(confirm_unavailable: bool = False, **kwargs):
        # Locked until the commit below, so a section type can't be turned off
        # between checking that it's on and saving.
        config = CourseConfig.query.filter_by(course=get_course()).with_for_update().populate_existing().one()
        if not isinstance(confirm_unavailable, bool):
            raise Failure("confirm_unavailable must be true or false.")
        unknown = set(kwargs) - CONFIG_SETTINGS
        if unknown:
            raise Failure(f"Unknown setting: {', '.join(sorted(unknown))}")
        for key, value in kwargs.items():
            if key in CONFIG_TOGGLES and not isinstance(value, bool):
                raise Failure(f"The setting {key} must be true or false.")
        if "rejoin_block_hours" in kwargs:
            hours = kwargs["rejoin_block_hours"]
            if isinstance(hours, bool) or not isinstance(hours, int) or not 1 <= hours <= MAX_REJOIN_BLOCK_HOURS:
                raise Failure(f"How long removed students wait must be a whole number of hours from 1 to "
                              f"{MAX_REJOIN_BLOCK_HOURS}.")
        if "message" in kwargs and not isinstance(kwargs["message"], str):
            raise Failure("The welcome message must be text.")
        check_fits("The welcome message", kwargs.get("message"), CourseConfig.message)
        if "staff_url" in kwargs:
            kwargs["staff_url"] = clean_url("The staff page URL", kwargs["staff_url"], CourseConfig.staff_url)
        # Turning a section type off also stops people changing its sections. An
        # admin can still turn those settings on while it's off, if they confirm,
        # and turning the type on again leaves them as they are.
        for setting, permissions in SECTION_TYPE_PERMISSIONS.items():
            was_on = getattr(config, setting)
            if not kwargs.get(setting, was_on) and not confirm_unavailable:
                # One that was confirmed before, and is still on, needn't be again.
                turned_on = [permission for permission in permissions
                             if kwargs.get(permission) and (was_on or not getattr(config, permission))]
                if turned_on:
                    raise ConfirmUnavailable(
                        f"{SECTION_TYPE_NAMES[setting]} sections are turned off for this course. To turn on "
                        f"{', '.join(turned_on)} anyway, send confirm_unavailable: true.")
            # Not if it was off already (a stale page, a script): that would undo
            # what an admin has confirmed since.
            if was_on and kwargs.get(setting) is False:
                for permission in permissions:
                    kwargs.setdefault(permission, False)
        for key, value in kwargs.items():
            setattr(config, key, value)
        # Turning a type's setting off lets the students waiting to join it in
        # for good: their blocks don't come back if it's turned on again.
        for section_type, setting in REJOIN_BLOCK_SETTINGS.items():
            if kwargs.get(setting) is False:
                RejoinBlock.query.filter_by(course=get_course(), section_type=section_type).delete()
        db.session.commit()
        return refresh_state()

    @api
    @staff_required
    def remove_student(student: str, section_id: str):
        section_id = int(section_id)
        student = offering_member(email=student)
        if student is None:
            raise Failure("That student is not enrolled in this course")
        section = Section.query.filter_by(id=section_id, course=get_course()).one()
        check_can_edit(section)
        if section not in student.sections:
            raise Failure(f"{student.email} isn't in this section.")
        student.sections.remove(section)
        block_rejoining(student, [section.name])
        db.session.commit()
        return fetch_section(section_id=section_id)

    @api
    @admin_required
    def remove_students(students: str):
        for s in parse_emails(students):
            student = offering_member(email=s)
            if student:
                removed = student.sections_in(get_course())
                # Only this offering's sections; the person may be in others.
                student.sections = [sec for sec in student.sections if sec.course != get_course()]
                block_rejoining(student, [sec.name for sec in removed])
        db.session.commit()
        return refresh_state()

    @api
    @admin_required
    def remove_students_from_tutoring(students: str):
        for s in parse_emails(students):
            student = offering_member(email=s)
            if student:
                kept = [
                    sec for sec in student.sections
                    if not (sec.course == get_course() and sec.name == "Tutoring")
                ]
                if len(kept) < len(student.sections):
                    block_rejoining(student, ["Tutoring"])
                student.sections = kept
        db.session.commit()
        return refresh_state()

    def bcourses_roster(doing: str = "sync students") -> list[dict]:
        """The course's students on bCourses (canvas_service.get_roster), or a
        Failure saying why they can't be read in order to do ``doing``."""
        sign_in_again = Failure(f"To {doing}, Sections needs a recent Canvas sign-in in this browser. "
                                "Log out and sign in with Canvas again, then retry.")
        access_token = current_token(current_user)
        if access_token is None:
            raise sign_in_again
        try:
            roster = canvas_service.get_roster(access_token)
        except InvalidAccessToken:
            raise sign_in_again
        except (Unauthorized, Forbidden) as e:
            # Canvas says why: "Insufficient scopes on access token" (the developer
            # key) or "user not authorized to perform that action" (their role).
            current_app.logger.warning("Canvas refused the course's students: %s", e)
            raise Failure(f"Your bCourses account can't see this course's students, so Sections can't {doing}.")
        except Exception:
            current_app.logger.exception("Couldn't get the course's students from Canvas")
            raise Failure(f"Sections couldn't reach bCourses to {doing}. Try again in a few minutes.")
        if not roster:
            # More likely a problem in bCourses than a course with no students;
            # syncing would remove everyone.
            raise Failure(f"bCourses listed no students in this course, so Sections can't {doing}. "
                          "Nothing was changed.")
        return roster

    def sync_bcourses_changes():
        """Make this offering's students the course's students on bCourses,
        without committing, and update the emails of people whose bCourses email
        has changed. Returns a dict of lists: the emails of students ``added``
        and ``removed``; ``"old → new"`` for each email ``updated``; the emails
        of students on the roster who weren't added because the email belongs
        to someone here with another bCourses account (``skipped``); and the
        names of students who weren't added because bCourses didn't share their
        email (``no_email``)."""
        course = get_course()
        canvas_key = str(get_canvas_course_id())
        started_at = time.perf_counter()
        roster = bcourses_roster()
        fetched_at = time.perf_counter()

        # Everyone the roster could match, in two queries rather than one or two per student.
        by_canvas_id = {user.canvas_id: user for user in
                        User.query.filter(User.canvas_id.in_([entry["canvas_id"] for entry in roster]))}
        emails = {entry["email"].strip().lower() for entry in roster if entry["email"]}
        by_email = {user.email.lower(): user for user in User.query.filter(func.lower(User.email).in_(emails))}

        on_roster = set()
        changes = {"added": [], "removed": [], "updated": [], "conflicts": [], "skipped": [], "no_email": []}
        for entry in roster:
            person = by_canvas_id.get(entry["canvas_id"])
            if person is not None:
                unmerged = update_email(person, (entry["email"] or "").strip(), by_email, changes)
                if unmerged is not None:
                    # The same student under the email bCourses has for them:
                    # keep them, with their sections, for an admin to merge.
                    on_roster.add(unmerged)
            else:
                email = (entry["email"] or "").strip()
                if not email:
                    changes["no_email"].append(entry["name"])
                    continue
                person = by_email.get(email.lower())
                if person is not None and person.canvas_id is not None:
                    # Someone else here has this email, linked to another bCourses
                    # account; whether they're the same person is for a person to say.
                    changes["skipped"].append(email)
                    continue
                if person is None:
                    person = User(email=email, name=entry["name"])
                    db.session.add(person)
                    by_email[email.lower()] = person
                # Imported from a spreadsheet or added by email: link them to
                # their bCourses account, as signing in would.
                person.canvas_id = entry["canvas_id"]
                by_canvas_id[entry["canvas_id"]] = person
            # For their Cal 1 Card photo; keep the SID we have if Canvas hid it.
            person.sid = entry.get("sid") or person.sid
            on_roster.add(person)
            if course in person.staff_offerings:
                continue  # roles on staff come from their own sign-in
            if course not in person.student_offerings:
                person.set_role(course, is_staff=False)
                changes["added"].append(person.email)

        for student in User.query.filter(set_contains(User.student_offerings, course)).all():
            if student in on_roster:
                continue
            student.student_offerings = student.student_offerings - {course}
            # Out of this offering's sections; their attendance records stay.
            student.sections = [section for section in student.sections if section.course != course]
            if canvas_key in (student.canvas_courses or {}):
                # Otherwise their next request (sync_offering_role) would add
                # them back from the roles saved at their last sign-in. A new
                # dict, so SQLAlchemy sees the JSON column change.
                student.canvas_courses = {k: v for k, v in student.canvas_courses.items() if k != canvas_key}
            changes["removed"].append(student.email)

        current_app.logger.info("bCourses sync in %s: %d students on the roster, read from Canvas in %.1fs, "
                                "matched in %.1fs", course, len(roster), fetched_at - started_at,
                                time.perf_counter() - fetched_at)
        return {key: sorted(values) for key, values in changes.items()}

    def has_course_records(user: User, course: str) -> bool:
        """Whether ``user`` is a student in ``course``, or has sections or
        attendance there (kept after a sync removes them)."""
        return (course in user.student_offerings
                or any(section.course == course for section in user.sections)
                or any(attendance.course == course for attendance in user.attendances))

    def update_email(person: User, email: str, by_email: dict, changes: dict):
        """Give ``person`` their email on bCourses, as signing in would, if it
        has changed. If someone else in Sections already has that email, it's
        left alone and added to ``changes["conflicts"]``, saying what to do.
        Returns the record with that email if no one has signed in with it,
        which is the same person, to merge; otherwise None."""
        if not email or email.lower() == person.email.lower():
            return
        owner = by_email.get(email.lower())
        if owner is not None and owner is not person:
            if owner.canvas_id is not None:
                changes["conflicts"].append(
                    f"bCourses user {person.canvas_id} ({person.email}) has {email} on bCourses, but in "
                    f"Sections it belongs to bCourses user {owner.canvas_id}. Contact the Sections maintainers")
            elif has_course_records(owner, get_course()):
                # Imported or added by staff under the new email before the
                # student signed in again: the same person, for an admin to merge.
                changes["conflicts"].append(
                    f"bCourses user {person.canvas_id} ({person.email}) has {email} on bCourses, but in "
                    f"Sections it belongs to someone who hasn't signed in. Use Merge Students to merge "
                    f"{email} into {person.email}, then sync again")
                return owner
            else:
                # Only in other courses, so there's nothing to merge here.
                # Signing in merges them everywhere (complete_login).
                changes["conflicts"].append(
                    f"bCourses user {person.canvas_id} ({person.email}) has {email} on bCourses, but in "
                    f"Sections it belongs to someone in another course who hasn't signed in. It'll be "
                    f"updated when {person.email} next signs in to Sections")
            return None
        changes["updated"].append(f"{person.email} → {email}")
        by_email.pop(person.email.lower(), None)
        person.email = email
        by_email[email.lower()] = person

    @api
    @admin_required
    @session_only
    def preview_bcourses_sync():
        """What sync_bcourses would change now, changing nothing."""
        try:
            return sync_bcourses_changes()
        finally:
            db.session.rollback()

    @api
    @admin_required
    @session_only
    def sync_bcourses():
        """Add the course's students on bCourses (including invited ones) to this
        offering, and remove students no longer there from it and its sections."""
        changes = sync_bcourses_changes()
        db.session.commit()
        added, removed, updated, conflicts, skipped, no_email = (
            changes[key] for key in ("added", "removed", "updated", "conflicts", "skipped", "no_email"))
        for conflict in conflicts:
            current_app.logger.warning("bCourses sync in %s didn't update an email: %s", get_course(), conflict)
        current_app.logger.info("bCourses sync in %s by %s: added %d, removed %d (%s), updated %d emails (%s), "
                                "skipped %d, no email %d", get_course(), current_user.email, len(added),
                                len(removed), ", ".join(removed), len(updated), ", ".join(updated),
                                len(skipped), len(no_email))
        message = f"Added {len(added)} students and removed {len(removed)}."
        if updated:
            message += f" Updated {len(updated)} emails: " + ", ".join(updated) + "."
        if conflicts:
            message += (f" Didn't update {len(conflicts)} emails that belong to someone else in Sections: "
                        + "; ".join(conflicts) + ".")
        if skipped:
            message += (f" Didn't add {len(skipped)} whose email belongs to a different bCourses account "
                        "in Sections: " + ", ".join(skipped) + ".")
        if no_email:
            message += (f" Didn't add {len(no_email)} whose email bCourses didn't share, usually because "
                        "they haven't accepted their bCourses invitation yet: " + ", ".join(no_email) + ".")
        return {**refresh_state(), "custom": {"message": message, "changes": changes}}

    @api
    @admin_required
    @session_only
    def merge_students(from_email: str, into_email: str):
        """Move a student's sections, attendance and student role in this course
        from a record no one has signed in with (imported, or added by staff) to
        the same student's other record, e.g. when their email changed before
        they first signed in, so signing in added them again under the new one.
        Nothing in other courses moves; the first record is deleted if that
        leaves nothing of it."""
        course = get_course()
        source = with_email(from_email)
        target = with_email(into_email)
        if source is None:
            raise Failure(f"No one in Sections has the email {from_email.strip()}.")
        if target is None:
            raise Failure(f"No one in Sections has the email {into_email.strip()}.")
        if source is target:
            raise Failure("Those are the same student.")
        if source.canvas_id is not None:
            raise Failure(f"{source.email} has signed in to Sections with bCourses, so it's a different account "
                          f"from {target.email}. Only an email no one has signed in with can be merged.")
        if course in source.staff_offerings:
            raise Failure(f"{source.email} is on staff in this course, so it can't be merged into a student.")
        if not has_course_records(source, course):
            raise Failure(f"{source.email} isn't a student in this course.")
        if course not in target.student_offerings:
            raise Failure(f"{target.email} isn't a student in this course.")
        source_email = source.email
        deleted = target.take_course_records(source, course)
        db.session.commit()
        current_app.logger.info("Merged %s into %s in %s by %s (%s)", source_email, target.email, course,
                                current_user.email, "deleted" if deleted else "kept for other courses")
        message = f"Moved {source_email}'s sections and attendance in this course to {target.email}"
        message += (f" and removed {source_email}." if deleted
                    else f". {source_email} still has records outside this course, so it's kept.")
        return {**refresh_state(), "custom": {"message": message}}

    def staff_role(person: User) -> str:
        """Why ``person``, who is staff here (User.is_staff), isn't a student."""
        if get_course() in person.staff_offerings:
            return "is on staff in this course"
        return "is a Sections admin, with staff access to every course"

    def take_bcourses_email(person: User, email: str):
        """Give ``person`` (found by bCourses account) their email on bCourses,
        which differs from the one Sections has, as a sync would. Fails if
        that email is someone else's that matters here; if it's someone's in
        another course only, their email updates when they next sign in."""
        owner = with_email(email)
        if owner is None:
            current_app.logger.info("Add Students in %s updated %s to %s", get_course(), person.email, email)
            person.email = email
        elif owner.canvas_id is not None:
            raise Failure(f"bCourses has {email} as the email of {person.email} in Sections, but in Sections "
                          f"{email} belongs to a different bCourses account, so Sections can't tell who to add. "
                          "Contact the Sections maintainers.")
        elif has_course_records(owner, get_course()):
            raise Failure(f"bCourses has {email} as the email of {person.email} in Sections, but {email} also "
                          "has records in this course from before they signed in, so they'd be in it twice. "
                          "Ask a course admin to run Sync bCourses Students, which says how to merge them.")

    @api
    @staff_required
    def add_students(emails: str, section_id: str):
        section_id = int(section_id)
        section = Section.query.filter_by(id=section_id, course=get_course()).one()
        check_can_edit(section)
        # People already in the course need nothing from bCourses. For anyone
        # else, the course's bCourses students are read once, as a sync reads
        # them, and matched by email (a bCourses login is a CalNet UID).
        roster = None
        emails = [email for email in parse_emails(emails) if email]
        if not emails:
            raise Failure("Enter the email of at least one student to add.")
        # Ask bCourses first, if anyone isn't in the course here, before the
        # section is locked below.
        if any(offering_member(email=email) is None for email in emails):
            roster = bcourses_roster("look up students who aren't in Sections yet")
        # Then lock it before writing to anyone's row: saving a bCourses email
        # (a unique column) locks their row, which a student joining the section
        # waits for, holding the section's lock, to add theirs.
        lock_sections([section])
        # What was read above, such as students' sections, as of the lock: a
        # student may have just joined the section. Nothing is written yet.
        db.session.expire_all()
        for email in emails:
            student = offering_member(email=email)
            if student is not None and student.is_staff:
                raise Failure(f"{student.email} {staff_role(student)}, so they can't be added as a student.")
            if student is None:
                if roster is None:
                    roster = bcourses_roster("look up students who aren't in Sections yet")
                found = find_on_roster(roster, email)
                if found is None:
                    raise Failure(f"No student in this course on bCourses has the email {email}.")
                # Their email as bCourses has it, as a sync or their sign-in would save it.
                roster_email = found["email"].strip()
                student = find_or_add_person(roster_email, found["name"], canvas_id=found["canvas_id"])
                student.sid = found["sid"] or student.sid
                # Matched by bCourses account, so this may be someone already
                # here under another email: never turn staff into a student.
                if student.is_staff:
                    raise Failure(f"{email} is {student.email} in Sections, who {staff_role(student)}, "
                                  "so they can't be added as a student.")
                if student.email.lower() != roster_email.lower():
                    take_bcourses_email(student, roster_email)
                if not student.is_member_of(get_course()):
                    student.set_role(get_course(), is_staff=False)
            add_student_helper(student, section)
            # Staff put them back, as after removing the wrong student: they
            # may switch sections of this type on their own again.
            RejoinBlock.query.filter_by(course=get_course(), user_id=student.id,
                                        section_type=section.name).delete()
        db.session.commit()
        return fetch_section(section_id=section_id)

    @api
    @admin_required
    def delete_section(section_id: str):
        section_id = int(section_id)
        section = Section.query.filter_by(id=section_id, course=get_course()).one()
        if section.students:
            raise Failure("Cannot delete a non-empty section")
        db.session.delete(section)
        db.session.commit()

        return refresh_state()

    @api
    @admin_required
    def export_attendance():
        return export_helper()

    def export_helper():
        stringify = dumps
        attendances = dict()
        emails = set()
        course = get_course()
        for user in (
            # Students no longer in the course (e.g. removed by a bCourses sync)
            # keep their attendance, so they're included too.
            User.query.filter(set_contains(User.student_offerings, course)
                              | User.attendances.any(Attendance.course == course))
            .options(joinedload(User.attendances).joinedload(Attendance.session))
            .all()
        ):
            emails.add(user.email)
            for attendance in [a for a in user.attendances if a.course == course]:
                try:
                    section_name = attendance.session.section.name
                except AttributeError:
                    section_name = "Session not associated with a section"
                if section_name not in attendances:
                    attendances[section_name] = {}
                if user.email not in attendances[section_name]:
                    attendances[section_name][user.email] = []
                attendances[section_name][user.email].append(
                    {
                        "section_id": attendance.session.section_id,
                        "start_time": attendance.session.start_time,
                        "status": attendance.status.name,
                    }
                )
        for email in emails:
            for attendance in attendances.values():
                if email not in attendance:
                    attendance[email] = []

        return {
            **refresh_state(),
            "custom": {
                "fileName": export_file_name("attendances.json"),
                "attendances": stringify(
                    [{"type": k, "attendances": v} for k, v in attendances.items()]
                ),
            },
        }

    def api_keys_json():
        keys = ApiKey.query.filter_by(course=get_course(), revoked_at=None).order_by(ApiKey.created_at)
        return [api_key.json for api_key in keys]

    def find_api_key(key_id) -> ApiKey:
        api_key = ApiKey.query.filter_by(id=int(key_id), course=get_course(), revoked_at=None).one_or_none()
        if api_key is None:
            raise Failure("That API key doesn't exist or was already revoked.")
        return api_key

    @api
    @admin_required
    @session_only
    def list_api_keys():
        return api_keys_json()

    @api
    @admin_required
    @session_only
    def create_api_key(name: str):
        name = name.strip() if isinstance(name, str) else ""
        if not name:
            raise Failure("Give the key a name, e.g. what it's for.")
        check_fits("The key's name", name, ApiKey.name)
        _, key = create_key(current_user, name)
        db.session.commit()
        return {"key": key, "name": name, "keys": api_keys_json()}

    @api
    @admin_required
    @session_only
    def revoke_api_key(key_id: str):
        # Any admin may revoke any key in the course, e.g. a departed TA's.
        api_key = find_api_key(key_id)
        api_key.revoked_at = int(time.time())
        db.session.commit()
        audit_log.info("key %d (%r, owner %s) in %s revoked by %s", api_key.id, api_key.name,
                       api_key.owner.email, api_key.course, current_user.email)
        return api_keys_json()

    @api
    @admin_required
    @session_only
    def rotate_api_key(key_id: str):
        """Replace one of your keys with a new one with the same name."""
        old = find_api_key(key_id)
        if old.owner_id != current_user.id:
            raise Failure("You can only rotate your own API keys. Revoke this one instead.")
        old.revoked_at = int(time.time())
        new, key = create_key(current_user, old.name)
        db.session.commit()
        audit_log.info("key %d (%r, owner %s) in %s rotated to key %d", old.id, old.name,
                       current_user.email, old.course, new.id)
        return {"key": key, "name": new.name, "keys": api_keys_json()}

    @api
    @admin_required
    def export_rosters():
        """A row per student per section, with the columns import_enrollment
        reads, so that an export can be imported again. Staff Email is blank for
        a section with no TA, and Section ID tells apart sections that are
        otherwise the same."""
        out = StringIO()
        writer = csv.writer(out)
        writer.writerow(["Student Email", "Student Name", "Staff Email", "Location", "Day", "Start", "Type",
                         "Section ID"])

        for section in Section.query.filter_by(course=get_course()).all():
            staff_email = section.staff.email if section.staff else ""
            day, start = section_day_and_start(section)
            for student in section.students:
                write_csv_row(writer, [student.email, student.name, staff_email, section.location or "",
                                       day, start, section.name or "", section.id])

        csv_text = out.getvalue()
        return {
            **refresh_state(),
            "custom": {"fileName": export_file_name("rosters.csv"), "rosters": csv_text},
        }

    @api
    @admin_required
    def export_students():
        """Every student in the offering, with their section of each type, or
        "Floating" for a lab or discussion they aren't in."""
        course = get_course()
        sections = Section.query.filter_by(course=course).all()
        types = sorted({section.name for section in sections if section.name},
                       key=lambda name: (SECTION_TYPE_ORDER.get(name, len(SECTION_TYPE_ORDER)), name))
        students = (
            User.query.filter(set_contains(User.student_offerings, course))
            .options(joinedload(User.sections).joinedload(Section.staff))
            .all()
        )

        out = StringIO()
        writer = csv.writer(out)
        writer.writerow(["Name", "Email", *types])
        for student in sorted(students, key=lambda student: (student.name.lower(), student.email.lower())):
            by_type = {}
            for section in student.sections_in(course):
                by_type.setdefault(section.name, []).append(describe_section(section))
            write_csv_row(writer, [
                student.name,
                student.email,
                *("; ".join(by_type[name]) if name in by_type
                  else FLOATING if name in FLOATING_TYPES else ""
                  for name in types),
            ])

        return {"custom": {"fileName": export_file_name("students.csv"), "students": out.getvalue()}}

    @api
    @staff_required
    def search_students(query: str):
        """Students in the offering whose name or email contains `query`, with
        their sections here."""
        query = query.strip().lower()
        if not query:
            return []
        course = get_course()
        students = (
            User.query.filter(set_contains(User.student_offerings, course))
            .filter(func.lower(User.name).contains(query, autoescape=True)
                    | func.lower(User.email).contains(query, autoescape=True))
            .options(joinedload(User.sections).joinedload(Section.staff))
            .order_by(User.name, User.email)
            .limit(STUDENT_SEARCH_LIMIT)
            .all()
        )
        return [
            {
                **student.identity_json,
                "sections": [
                    {
                        "id": str(section.id),
                        "name": section.name,
                        "startTime": section.start_time,
                        "endTime": section.end_time,
                        "location": section.location,
                        "staff": section.staff.identity_json if section.staff is not None else None,
                    }
                    for section in sorted(student.sections_in(course),
                                          key=lambda section: SECTION_TYPE_ORDER.get(section.name, 99))
                ],
            }
            for student in students
        ]

    @api
    @staff_required
    def fetch_user(user_id: str):
        user_id = int(user_id)
        user = offering_member(id=user_id)
        if user is None:
            raise Failure(f"No user found with id {user_id}")
        return user.simple_json

    # Input: user_id, the student whose photo to show.
    # Output: their Cal 1 Card photo; a redirect to the placeholder if they have
    # none; or 503 with Retry-After if C1C couldn't say just now.
    # Description: A plain GET, not @api, so an <img> tag can load it. Staff
    # see anyone in this course; a student sees only their own, on their
    # History page. get_photo keeps photos in the
    # server's cache; "private" keeps shared caches from storing them. An <img>
    # can't see a response's status, only whether it got an image: "no photo"
    # loads the placeholder, so StudentPhoto.tsx stops there, and "try later"
    # fails to load, so it tries again.
    @bp.route("/api/students/<int:user_id>/photo")
    @login_required
    def student_photo(user_id: int):
        if not current_user.is_staff and user_id != current_user.id:
            abort(403)
        student = offering_member(id=user_id)
        try:
            photo = c1c_service.get_photo(student.sid) if student is not None and student.sid else None
        except c1c_service.TryLater as later:
            response = flask.Response("Photo not available yet; try again.", status=503, mimetype="text/plain")
            response.headers["Retry-After"] = str(later.retry_after)
            response.headers["Cache-Control"] = "no-store"
            return response
        if photo is None:
            # public/photo-placeholder.png. Kept for an hour: the student may get
            # a photo, or an SID from a bCourses sync, later.
            response = flask.redirect("/photo-placeholder.png", 303)
            response.headers["Cache-Control"] = "private, max-age=3600"
            return response
        image, content_type = photo
        response = flask.Response(image, mimetype=content_type)
        response.headers["Cache-Control"] = "private, max-age=604800"
        # Browsers use the type sent, and never guess a script or page from the bytes.
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @api
    @staff_required
    def get_userid(email: str):
        user = offering_member(email=email)
        if user is None:
            raise Failure(f"No user found with email {email}")
        return user.id

    @api
    @admin_required
    def import_sections_from_sheet(url: str):
        added, updated = import_sections_from_url(url)
        return {
            **refresh_state(),
            "custom": {"message": f"Added {added} sections and updated {updated} existing ones."},
        }

    @api
    @admin_required
    def import_enrollment_from_sheet(url: str):
        import_enrollment_from_url(url)
        return refresh_state()

    @api
    @admin_required
    def reset_sections():
        course = get_course()
        for section in Section.query.filter_by(course=course).all():
            section.staff = None
        Attendance.query.filter_by(course=course).delete()
        Session.query.filter_by(course=course).delete()
        RejoinBlock.query.filter_by(course=course).delete()

        # Remove the offering's sections and everyone's assignments to them, but
        # keep the people and their roles in the offering.
        course_section_ids = [s.id for s in Section.query.filter_by(course=course)]
        db.session.execute(
            user_section.delete().where(user_section.c.section_id.in_(course_section_ids))
        )
        Section.query.filter_by(course=course).delete()
        db.session.commit()
        return refresh_state()

    @api
    @admin_required
    def fetch_to_drop():
        """The emails of students to drop from tutoring, comma-separated: those
        with TUTORING_ABSENCES_TO_DROP unexcused absences, or
        TUTORING_EXCUSED_TO_DROP excused ones, added up across this course's
        tutoring sections they're in now. Each session counts once, even if it
        has more than one attendance row for the student."""
        course = get_course()
        counts = (
            db.session.query(Attendance.student_id, Attendance.status,
                             func.count(func.distinct(Attendance.session_id)))
            .join(Session, Session.id == Attendance.session_id)
            .join(Section, Section.id == Session.section_id)
            # Only sections the student is still in, not tutoring they've left.
            .join(user_section, (user_section.c.section_id == Section.id)
                  & (user_section.c.user_id == Attendance.student_id))
            .filter(Section.course == course, Section.name == "Tutoring",
                    Attendance.status.in_([AttendanceStatus.absent, AttendanceStatus.excused]))
            .group_by(Attendance.student_id, Attendance.status)
            .all()
        )
        thresholds = {AttendanceStatus.absent: TUTORING_ABSENCES_TO_DROP,
                      AttendanceStatus.excused: TUTORING_EXCUSED_TO_DROP}
        to_drop = {student_id for student_id, status, count in counts if count >= thresholds[status]}
        emails = sorted(email for (email,) in db.session.query(User.email).filter(
            User.id.in_(to_drop), set_contains(User.student_offerings, course))) if to_drop else []
        return {
            **refresh_state(),
            "custom": {"students": ", ".join(emails)},
        }

    @api
    @admin_required
    def get_student_section_ids(email: str):
        student = offering_member(email=email)
        if (student is None):
            return {email: []}
        section_ids = [section.id for section in student.sections_in(get_course())]
        return {email: section_ids}

    @api
    @admin_required
    def get_student_discussion_attendance(email:str):
        student = offering_member(email=email)
        discussion_present_days = []
        if student:
            attendances = (Attendance.query.join(Attendance.session).join(Session.section)
            .filter(
                Attendance.student_id == student.id,
                Attendance.status == AttendanceStatus.present,
                Section.name == 'Discussion',
                Section.course == get_course()
            )
            # Only each session's start time: not its section and roster, nor the student.
            .options(joinedload(Attendance.session).lazyload(Session.section), lazyload(Attendance.student))
            .all()
            )
            discussion_present_days = [attendance.session.start_time for attendance in attendances]
        return {"attendance": discussion_present_days}


    @api
    @admin_required
    def get_student_lab_attendance(email:str):
        student = offering_member(email=email)
        lab_present_days = []
        if student:
            attendances = (Attendance.query.join(Attendance.session).join(Session.section)
            .filter(
                Attendance.student_id == student.id,
                Attendance.status == AttendanceStatus.present,
                Section.name == 'Lab',
                Section.course == get_course()
            )
            # Only each session's start time: not its section and roster, nor the student.
            .options(joinedload(Attendance.session).lazyload(Session.section), lazyload(Attendance.student))
            .all()
            )
            lab_present_days = [attendance.session.start_time for attendance in attendances]
        return {"attendance": lab_present_days}

    @api
    @admin_required
    def get_student_tutoring_attendance(email:str):
        student = offering_member(email=email)
        tutoring_present_days = []
        if student:
            attendances = (Attendance.query.join(Attendance.session).join(Session.section)
            .filter(
                Attendance.student_id == student.id,
                Attendance.status == AttendanceStatus.present,
                Section.name == 'Tutoring',
                Section.course == get_course()
            )
            # Only each session's start time: not its section and roster, nor the student.
            .options(joinedload(Attendance.session).lazyload(Session.section), lazyload(Attendance.student))
            .all()
            )
            tutoring_present_days = [attendance.session.start_time for attendance in attendances]
        return {"attendance": tutoring_present_days}

    app.register_blueprint(bp)
