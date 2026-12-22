from __future__ import annotations

import re
from datetime import datetime
from typing import List, Iterator

from zoneinfo import ZoneInfo

from flask import current_app
from sqlalchemy import func
from sqlalchemy.orm import lazyload

from server.course_staff import StaffCheck
from server.offering import get_course
from server.google_sheets import read_spreadsheet
from dataclasses import dataclass, field, fields
from server.models import Failure, RejoinBlock, Section, User, check_fits, db, find_or_add_person, user_section, with_email

# Sample Spreadsheet Link: https://docs.google.com/spreadsheets/d/1WL7gXiBxPe6aUFBKfEOVS6iY27ITy9mARupLoJX-ouE/edit?usp=sharing
pst = ZoneInfo("US/Pacific")


def sheet_read_error(sheet_name: str) -> str:
    email = current_app.config.get("GOOGLE_SERVICE_ACCOUNT_EMAIL")
    account = f"the app's service account ({email})" if email else "the app's service account"
    return (
        f"Unable to read spreadsheet. Make sure to put your data in a sheet named '{sheet_name}' "
        f"and share the sheet with {account}. Viewer access is enough."
    )


def log_sheet_read_error(sheet_name: str) -> None:
    """Log the exception being handled. Staff see only sheet_read_error's advice
    about sharing, which is wrong when the cause is elsewhere: a Sheets API that
    isn't enabled in the project, say, or a missing sheet."""
    current_app.logger.exception("Couldn't read the '%s' sheet", sheet_name)


DAYS = ["M", "T", "W", "Th", "F"]
# 08:30a, as the Settings tab shows times, or 8:30 AM, as Google Sheets shows
# them (seconds optional, any case). am or pm is required: 10:00 is ambiguous.
TIME_FORMAT = re.compile(r"(\d\d?):(\d\d)(?::(\d\d))?\s?([ap])m?", re.IGNORECASE)


def parse_time_string(day, time, label="Time"):
    """Seconds since the epoch of ``time`` (e.g. "08:30a" or "8:30 AM") on
    ``day`` (e.g. "Th") in a fixed week. ``label`` names the time in error messages."""
    if day not in DAYS:
        raise Failure(f"Day must be one of {', '.join(DAYS)}, not '{day}'.")
    match = TIME_FORMAT.fullmatch(time.strip())
    if match is None:
        raise Failure(f"{label} must be a time with am or pm, like 8:30 AM, 2:15pm or 08:30a, not '{time}'.")
    hour, min, sec, ampm = int(match[1]), int(match[2]), int(match[3] or 0), match[4].lower()
    if not (1 <= hour <= 12 and min <= 59 and sec <= 59):
        raise Failure(f"{label} '{time}' isn't a time on a 12-hour clock.")

    day_offset = DAYS.index(day)
    # 12:30a is just after midnight and 12:30p just after noon.
    hour_offset = 12 if ampm == "p" else 0

    # Section times are Integer columns; Postgres rejects a float like 1629817200.0.
    return int(datetime(
        year=2021,
        month=8,
        day=23 + day_offset,
        hour=hour % 12 + hour_offset,
        minute=min,
        second=sec,
        tzinfo=pst
    ).timestamp())


def row_email(row: list, index: int, label: str, row_number: int) -> str:
    """The email in a row's ``label`` column, without surrounding spaces.
    Fails, naming the row, if it's blank or isn't an email address: either
    would otherwise make someone with that "email" a TA or student here."""
    email = row[index].strip()
    if not email:
        raise Failure(f"Row {row_number}: {label} is blank.")
    check_is_email(email, label, row_number)
    return email


def check_is_email(email: str, label: str, row_number: int):
    if "@" not in email:
        raise Failure(f"Row {row_number}: {label} '{email}' isn't an email address.")


def section_staff(email: str, name: str, row_number: int, staff_check: StaffCheck) -> User:
    """The staff member a row of the Sections sheet assigns its section to."""
    user = with_email(email)
    if user is None or (user.canvas_id is None and not user.is_member_of(get_course())):
        # Nobody has signed in with this email, and it isn't in this course, so
        # there's no role to check: take the sheet's word for it.
        user = find_or_add_person(email, name)
        user.set_role(get_course(), is_staff=True)
        return user
    try:
        staff_check.check(user, email)
    except Failure as failure:
        raise Failure(f"Row {row_number}: {failure}")
    return user


def parse_section_times(day, start, end):
    """``(start, end)`` times of a section, which must end after it starts."""
    start_time = parse_time_string(day, start, "Start time")
    end_time = parse_time_string(day, end, "End time")
    if end_time <= start_time:
        raise Failure(f"End time {end} must be after start time {start}.")
    return start_time, end_time


def header_field(col_name: str, optional: bool = False):
    return field(default=None, metadata=dict(col_name=col_name, optional=optional))


def try_assign(model, name, index):
    for f in fields(model):
        if "col_name" in f.metadata:
            if f.metadata["col_name"] == name:
                if getattr(model, f.name) is not None:
                    raise Failure(f"Duplicate attribute: {name}")
                setattr(model, f.name, index)
                return True
    return False

@dataclass
class SectionsHeader:
    email_index: int = header_field("Email")
    name_index: int = header_field("Name")
    capacity_index: int = header_field("Capacity")
    tags_index: int = header_field("Tags")
    self_enroll_index: int = header_field("Can Self Enroll")
    location_index: int = header_field("Location")
    day_index: int = header_field("Day")
    start_index: int = header_field("Start")
    end_index: int = header_field("End")
    type_index: int = header_field("Type")

@dataclass
class EnrollmentHeader:
    student_email_index: int = header_field("Student Email")
    student_name_index: int = header_field("Student Name")
    staff_email_index: int = header_field("Staff Email")
    location_index: int = header_field("Location")
    day_index: int = header_field("Day")
    start_index: int = header_field("Start")
    type_index: int = header_field("Type")
    section_id_index: int | None = header_field("Section ID", optional=True)


def process_header(model, header: List):
    for i, entry in enumerate(header):
        success = try_assign(model, entry, i)
        if not success:
            raise Failure(f"Unable to process column header '{entry}'")

    for f in fields(model):
        if getattr(model, f.name) is None and not f.metadata["optional"]:
            raise Failure(f"Unable to find column corresponding to attribute '{f.name}'")

    return model


def parse_capacity(capacity: str) -> int:
    try:
        capacity = int(capacity)
    except ValueError:
        raise Failure(f"Capacity must be a whole number, not '{capacity}'")
    if capacity < 0:
        raise Failure(f"Capacity can't be negative: {capacity}")
    return capacity


def enrolled_count(section_id: int) -> int:
    """How many students are in the section, as the database has it now."""
    return db.session.query(func.count()).select_from(user_section) \
        .filter(user_section.c.section_id == section_id).scalar()


def lock_sections(sections):
    """Lock ``sections``' rows until the caller commits, as join_section locks the
    section it joins, in id order, so two requests can't deadlock. A student who
    joined one of them before this returns is in it, as the database has it, but
    maybe not in the sections loaded with them (lazy="joined"): read those again.
    Call it after any lookups that ask Canvas, so joins wait as little as possible."""
    ids = sorted({section.id for section in sections})
    db.session.query(Section.id).filter(Section.id.in_(ids)).order_by(Section.id).with_for_update().all()


def check_capacity(section: Section, capacity: int):
    """Fail if ``section`` already has more students than ``capacity``.

    Locks the section's row until the caller commits, as join_section does, so
    a student can't join between this check and the new capacity being saved.
    """
    db.session.query(Section.id).filter(Section.id == section.id).with_for_update().one()
    enrolled = enrolled_count(section.id)  # counted after the lock, not from section.students
    if capacity < enrolled:
        raise Failure(
            f"Can't set the capacity to {capacity}, "
            f"because {enrolled} students are already enrolled in this section."
        )


def section_key(section_type, start_time, end_time, location):
    """What identifies a section when sections are re-imported: its type, time and place."""
    return section_type, start_time, end_time, location


def import_sections(data: Iterator):
    """Add the sheet's sections to the offering. A row that matches an existing
    section (same type, time and place, plus the same staff email when that
    alone is ambiguous) updates that section instead of adding a copy of it.
    Sections missing from the sheet are left alone.

    Returns ``(added, updated)``, the number of sections of each."""
    model = SectionsHeader()
    header = process_header(model, next(data))
    rows = list(data)

    existing = {}
    for section in Section.query.filter_by(course=get_course()):
        key = section_key(section.name, section.start_time, section.end_time, section.location)
        existing.setdefault(key, []).append(section)
    row_keys = []
    # Row numbers as in the spreadsheet, after the header in row 1.
    for row_number, row in enumerate(rows, start=2):
        try:
            start_time, end_time = parse_section_times(
                row[header.day_index], row[header.start_index], row[header.end_index])
        except Failure as failure:
            raise Failure(f"Row {row_number}: {failure}")
        row_keys.append(section_key(row[header.type_index], start_time, end_time, row[header.location_index]))
    rows_per_key = {key: row_keys.count(key) for key in row_keys}
    matched = set()
    staff_check = StaffCheck()
    # First work out every row's section and staff member, which can ask Canvas,
    # before changing any section: a capacity check locks its section until the
    # commit below, and students joining it wait for that lock.
    plan = []

    for row_number, (row, key) in enumerate(zip(rows, row_keys), start=2):
        try:
            check_fits("Type", row[header.type_index], Section.name)
            check_fits("Location", row[header.location_index], Section.location)
            check_fits("Tags", row[header.tags_index], Section.tag_string)
        except Failure as failure:
            raise Failure(f"Row {row_number}: {failure}")
        email = row_email(row, header.email_index, "Email", row_number)
        name = row[header.name_index]
        capacity = parse_capacity(row[header.capacity_index])
        tags = row[header.tags_index]
        can_self_enroll = row[header.self_enroll_index].lower()
        if can_self_enroll not in ("false", "true"):
            raise Failure(f"Unknown boolean value: {can_self_enroll}")
        can_self_enroll = can_self_enroll == "true"

        staff = section_staff(email, name, row_number, staff_check)

        candidates = [s for s in existing.get(key, []) if s.id not in matched]
        if len(existing.get(key, [])) > 1 or rows_per_key[key] > 1:
            # Several sections meet at this time and place (e.g. online), so
            # only the one with this staff member is the same section.
            candidates = [s for s in candidates if s.staff is not None and s.staff.id == staff.id]
        section = candidates[0] if len(candidates) == 1 else None
        if section is not None:
            matched.add(section.id)
        plan.append((row_number, key, section, capacity, can_self_enroll, staff, tags))

    # In id order, so two imports locking the same sections can't deadlock.
    for row_number, _, section, capacity, *_ in sorted(
            (entry for entry in plan if entry[2] is not None), key=lambda entry: entry[2].id):
        try:
            check_capacity(section, capacity)
        except Failure as failure:
            raise Failure(f"Row {row_number}: {failure}")

    added = updated = 0
    for row_number, key, section, capacity, can_self_enroll, staff, tags in plan:
        if section is None:
            section_type, start_time, end_time, location = key
            section = Section(
                course=get_course(),
                name=section_type,  # In models.py, name refers to the type of section (Lab/Discussion/Custom)
                start_time=start_time,
                end_time=end_time,
                location=location,
            )
            db.session.add(section)
            added += 1
        else:
            updated += 1

        section.capacity = capacity
        section.can_self_enroll = can_self_enroll
        section.staff = staff
        section.tags = tags.split(",")

    db.session.commit()
    return added, updated


def import_sections_from_url(url: str):
    try:
        reader = read_spreadsheet(
            url=url,
            sheet_name="Sections",
        )
    except Exception:
        log_sheet_read_error("Sections")
        raise Failure(sheet_read_error("Sections"))

    return import_sections(iter(reader))


def import_enrollment(data: Iterator):
    """Put each student on the sheet in their row's section, out of any other
    section of its type here, adding them to the offering (and to Sections) if
    they're new. A blank Staff Email names a section with no TA. Fails, naming
    the row, if no section here matches a row, or more than one does and its
    Section ID doesn't say which. A section's own TA matches it even if they've
    since left the course's staff, so that an export can be imported again.

    Everyone and every section the sheet names is read up front, in two
    queries, rather than a few queries per row."""
    course = get_course()
    rows = enrollment_rows(data)
    people = people_by_email({email for row in rows for email in (row.student_email, row.staff_email) if email})
    sections = sections_by_key(course)
    staff_check = StaffCheck()
    # Each section type's students, whose blocks on joining it end (as with
    # Add Students): staff have put them in a section of the type.
    placed = {}
    moves = []
    for row in rows:
        student = people.get(row.student_email.lower())
        if student is None or not student.is_member_of(course):
            # Someone whose email bCourses didn't share is saved with their
            # login instead (complete_login), so only check new people's.
            check_is_email(row.student_email, "Student Email", row.number)
        if student is None:
            # New to Sections (find_or_add_person, without looking them up again).
            student = people[row.student_email.lower()] = new_student(row)
        if not student.is_member_of(course):
            student.set_role(course, is_staff=False)
        staff = people.get(row.staff_email.lower()) if row.staff_email else None
        matches = []
        if staff is not None or not row.staff_email:
            matches = matching_sections(row, staff, sections)
        if row.staff_email and not matches:
            # Say so if the staff member is the problem, rather than the section.
            check_is_email(row.staff_email, "Staff Email", row.number)
            if staff is None or not staff.is_member_of(course):
                raise Failure(f"Row {row.number}: {row.staff_email} isn't on staff in this course.")
            try:
                staff_check.check(staff, row.staff_email)
            except Failure as failure:
                raise Failure(f"Row {row.number}: {failure}")
        section = row_section(row, matches)
        moves.append((student, section))
        placed.setdefault(section.name, []).append(student)
    # The writes above (new students, roles) don't change a unique column, so
    # they don't hold a lock on anyone's row that a join's insert (FOR KEY
    # SHARE on its student) would wait for while holding its section.
    lock_sections([section for _, section in moves])
    # Their sections again, in one query, with any joins committed meanwhile.
    User.query.filter(User.id.in_({student.id for student, _ in moves})).populate_existing().all()
    for student, section in moves:
        move_to_section(student, section, course)
    db.session.flush()  # gives new students their ids
    for section_type, students in placed.items():
        RejoinBlock.query.filter(
            RejoinBlock.course == course,
            RejoinBlock.section_type == section_type,
            RejoinBlock.user_id.in_({student.id for student in students}),
        ).delete(synchronize_session=False)
    db.session.commit()


@dataclass
class EnrollmentRow:
    number: int
    student_email: str
    student_name: str
    staff_email: str  # "" for a section with no TA
    location: str
    start_time: int
    section_type: str
    section_id: str  # "" if the sheet doesn't say


def undo_csv_safe(cell: str) -> str:
    """The cell without the apostrophe that csv_safe (server/state.py) puts before
    text a spreadsheet would run as a formula, such as the location "-1 Evans"."""
    return cell[1:] if re.match(r"'[=+\-@\t\r]", cell) else cell


def enrollment_rows(data: Iterator) -> List[EnrollmentRow]:
    """The Enrollment sheet's rows, checked: fails, naming the row, on a blank
    student email or a time that can't be read."""
    header = process_header(EnrollmentHeader(), next(data))
    rows = []
    for number, row in enumerate(data, start=2):
        row = [undo_csv_safe(cell) for cell in row]
        student_email = row[header.student_email_index].strip()
        if not student_email:
            raise Failure(f"Row {number}: Student Email is blank.")
        staff_email = row[header.staff_email_index].strip()
        section_id = row[header.section_id_index].strip() if header.section_id_index is not None else ""
        try:
            start_time = parse_time_string(row[header.day_index], row[header.start_index], "Start time")
        except Failure as failure:
            raise Failure(f"Row {number}: {failure}")
        rows.append(EnrollmentRow(number, student_email, row[header.student_name_index], staff_email,
                                  row[header.location_index], start_time, row[header.type_index], section_id))
    return rows


def people_by_email(emails) -> dict:
    """The people with these emails, by lowercased email, in one query.
    Emails are matched ignoring case, as with_email does."""
    lowered = {email.lower() for email in emails}
    if not lowered:
        return {}
    return {user.email.lower(): user for user in User.query.filter(func.lower(User.email).in_(lowered))}


def sections_by_key(course: str) -> dict:
    """The offering's sections, in one query, by what an Enrollment row names:
    staff, type, start time and location. Their rosters aren't read: a student
    put in one is just added."""
    sections = {}
    for section in Section.query.filter_by(course=course).options(lazyload(Section.students)):
        # A blank Location on the sheet is a section with none, as some moved from the monorepo are.
        sections.setdefault((section.staff_id, section.name, section.start_time, section.location or ""), []) \
            .append(section)
    return sections


def new_student(row: EnrollmentRow) -> User:
    """Someone new to Sections, as ``row`` names them, or a Failure naming the
    row if their name or email doesn't fit, which Postgres would refuse."""
    try:
        check_fits("Student Email", row.student_email, User.email)
        check_fits("Student Name", row.student_name, User.name)
    except Failure as failure:
        raise Failure(f"Row {row.number}: {failure}")
    student = User(email=row.student_email, name=row.student_name)
    db.session.add(student)
    return student


def matching_sections(row: EnrollmentRow, staff: User | None, sections: dict) -> List[Section]:
    """The sections with ``row``'s TA (or none), type, start time and location.
    Its Section ID only picks between several: if someone edits a row's other
    columns to move a student, or the sections were made again, those count."""
    matches = sections.get((staff.id if staff else None, row.section_type, row.start_time, row.location), [])
    if len(matches) > 1:
        return [section for section in matches if str(section.id) == row.section_id] or matches
    return matches


def row_section(row: EnrollmentRow, matches: List[Section]) -> Section:
    """The one section that ``row`` names, or a Failure naming the row."""
    if len(matches) != 1:
        problem = "No section matches" if not matches else f"{len(matches)} sections match"
        raise Failure(f"Row {row.number}: {problem} {row.staff_email or 'no TA'} | {row.location} | "
                      f"{row_start(row.start_time)} | {row.section_type}, so {row.student_email} can't be put in it.")
    return matches[0]


def move_to_section(student: User, section: Section, course: str):
    """Put ``student`` in ``section``, out of any other section of its type here."""
    if section in student.sections:
        return  # already in it; leaving and rejoining it would add their row twice
    for other in student.sections_in(course):
        if other.name == section.name:
            student.sections.remove(other)
            break
    student.sections.append(section)


def row_start(start_time: int) -> str:
    """A section's start, as a person reads it, e.g. "Mon 09:00 AM", with its
    seconds if it has any, so a time a few seconds off doesn't look like a match."""
    time_format = "%a %I:%M:%S %p" if start_time % 60 else "%a %I:%M %p"
    return datetime.fromtimestamp(start_time, tz=pst).strftime(time_format)


def import_enrollment_from_url(url: str):
    try:
        reader = read_spreadsheet(
            url=url,
            sheet_name="Enrollment",
        )
    except Exception:
        log_sheet_read_error("Enrollment")
        raise Failure(sheet_read_error("Enrollment"))

    import_enrollment(iter(reader))