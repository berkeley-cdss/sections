# API

Functions marked with the `@api` decorator are also exposed at `/offerings/<canvas course id>/api/sudo/<name>`, for scripts. Each request needs an API key, which a course admin (an instructor or Lead TA in bCourses) makes on the course's Admin page, under API Keys. A key:

- works only in the course it was made in, and only while its owner is an admin there;
- stops working if its owner hasn't signed in to Sections for 7 days (`API_KEY_ROLE_MAX_AGE`, in seconds), because bCourses roles are only read at sign-in. Signing in again will make it work again;
- runs the function as its owner, or as the course member whose `email` the request names; never as anyone outside the course;
- can't list, create, revoke or rotate keys. Do that on the Admin page, where any admin can revoke any key in the course and rotate their own;
- can't sync the course with bCourses (`preview_bcourses_sync`, `sync_bcourses`) or merge students (`merge_students`). Do those on the Admin page too, under Roster Management.

Only a hash of each key is stored, so a key is shown once, when it's made. Every request made with a key is logged (`sections.api_keys`) with the key, its owner, the function and who it ran as. After 10 failed key attempts in 15 minutes, a client is refused (HTTP 429) until the window passes. Clients are told apart by `X-Forwarded-For`, so behind a load balancer set `TRUSTED_PROXY_HOPS=1` and close the service to everything else, as production does (see [Load Balancer](deploying.md#load-balancer)); otherwise every request looks like it came from the load balancer, and 10 bad attempts from anyone lock out everyone.

## Functions

These are the functions a key can call. "Who" is the least the request's `email` has to be: a **member** (anyone in the course, students included), **staff** (a TA or teacher) or **admin** (a teacher or Lead TA). A key's owner is an admin, so leaving `email` out works for all of them. Students' names, emails and attendance are in many of the responses, so treat them as student records.

IDs are numbers, or the same numbers as text. Times are in Unix seconds, except where a day and time are named. In lists of emails, separate them with spaces, commas or new lines. The two most common results are:

- **The course:** what `refresh_state` returns. `sections` has every section, with how many students it has but not who. `currentUser`, `enrolledSections` and `taughtSections` are about the person the request ran as, and `config` has the course's settings. Functions with something more to say put it in `custom`.
- **The section:** what `fetch_section` returns, which is one section with its `students`, and its `sessions` with each one's `attendances`.

A section's `startTime` and `endTime` give its weekday and time in one fixed week, not a real date.

### Reading

| Function | Arguments | Who | Returns |
| --- | --- | --- | --- |
| `refresh_state` | | member | The course |
| `fetch_section` | `section_id` | staff | The section |
| `search_students` | `query` | staff | Up to 25 students whose name or email contains `query`, with their sections |
| `get_userid` | `email` | staff | The person's ID in Sections |
| `fetch_user` | `user_id` | staff | The person, with their `attendanceHistory` in the course |
| `list_staff` | | admin | The `id`, `name` and `email` of everyone who can be given a section |
| `get_student_section_ids` | `email` | admin | `{"<email>": [<section IDs>]}` |
| `get_student_lab_attendance`, `get_student_discussion_attendance`, `get_student_tutoring_attendance` | `email` | admin | `{"attendance": [...]}`, the start times of the sessions of that type they were present at |
| `fetch_to_drop` | | admin | The course, with `custom.students`: the emails, separated by commas, of students with at least 1 unexcused or 3 excused absences in the tutoring sections they're in |

An `email` that isn't in the course gets an empty list from the `get_student_...` functions, not an error.

### Exporting

Each returns the file's contents as text in `custom`, next to its `fileName`. The first two also return the rest of the course.

| Function | Arguments | Who | Returns |
| --- | --- | --- | --- |
| `export_rosters` | | admin | `custom.rosters`: a CSV with a row for each student in each section, which "Import Section Assignments" can read from a Google Sheet. Its columns are `Student Email`, `Student Name`, `Staff Email` (blank if the section has no TA), `Location`, `Day`, `Start`, `Type` and `Section ID` |
| `export_attendance` | | admin | `custom.attendances`: JSON with every attendance record, by section type and then student, including students no longer in the course |
| `export_students` | | admin | `custom.students`: a CSV with a row for each student and their section of each type |

### Joining and Running Sections

`join_section`, `leave_section` and `claim_section` act on the person the request runs as, so name them in the request's `email`. All four follow the course's settings, as the pages do.

| Function | Arguments | Who | Does |
| --- | --- | --- | --- |
| `join_section` | `target_section_id`, `enrollment_code` (only if the section has one) | member | Joins the section, leaving any other of its type. Returns the course |
| `leave_section` | `target_section_id` | member | Leaves the section. Returns the course |
| `claim_section` | `section_id` | staff | Makes them the TA of a section that has none. Returns the course |
| `unassign_section` | `section_id` | staff | Removes the section's TA. Returns the course |

### Attendance

Only the section's TA or an admin can use these. Each returns the section.

| Function | Arguments | Who | Does |
| --- | --- | --- | --- |
| `start_session` | `section_id`, `start_time` | staff | Adds a session at `start_time`, unless there's one already |
| `set_attendance` | `session_id`, `students` (emails), `status` | staff | Sets the students' attendance to `"present"`, `"excused"` or `"absent"`, or clears it if `status` is `null` |
| `delete_session` | `session_id` | staff | **Deletes the session and its attendance** |

### Changing Sections

Staff can use the first three only on their own sections; admins can use them on any. The first three and `delete_section` return the course, and the rest return the section.

| Function | Arguments | Who | Does |
| --- | --- | --- | --- |
| `update_section_description` | `section_id`, `description` | staff | Sets the TA's introduction |
| `update_section_call_link` | `section_id`, `call_link` | staff | Sets the call link, or removes it if blank |
| `update_section_enrollment_code` | `section_id`, `enrollment_code` | staff | Sets the code students need to join, or removes it if blank |
| `update_section_location` | `section_id`, `new_location` | admin | Sets the location |
| `update_section_time` | `section_id`, `day`, `start_time`, `end_time` | admin | Sets the time. `day` is `M`, `T`, `W`, `Th` or `F`, and times are like `"8:30 AM"` or `"08:30a"` |
| `update_section_tags` | `section_id`, `tags` | admin | Replaces the tags with these, separated by commas |
| `update_section_capacity` | `section_id`, `capacity` | admin | Sets the capacity, which can't be less than the number of students in it |
| `update_section_staff` | `section_id`, `staff_id` (from `list_staff`) | admin | Sets the TA, or removes them if `staff_id` is blank |
| `delete_section` | `section_id` | admin | Deletes the section, if no students are in it |

### Rosters

| Function | Arguments | Who | Does |
| --- | --- | --- | --- |
| `add_students` | `emails`, `section_id` | staff (the section's TA) or admin | Moves the students into the section, out of any other of its type, even if it's full. Returns the section |
| `remove_student` | `student` (an email), `section_id` | staff (the section's TA) or admin | Removes the student from the section. Returns the section |
| `remove_students` | `students` (emails) | admin | Removes the students from all of their sections in the course. Returns the course |
| `remove_students_from_tutoring` | `students` (emails) | admin | Removes the students from their tutoring sections. Returns the course |

The last two skip emails that aren't in the course, without an error.

### The Whole Course

Each returns the course.

| Function | Arguments | Who | Does |
| --- | --- | --- | --- |
| `import_sections_from_sheet` | `url` | admin | Imports sections from a Google Sheet, as "Import Sections" does |
| `import_enrollment_from_sheet` | `url` | admin | Puts students in sections from a Google Sheet, as "Import Section Assignments" does. The sheet's tab has to be named "Enrollment", with the columns `export_rosters` writes. `Section ID` is optional, and only picks between sections with the same TA (or none), type, start time and location. The sections have to exist already |
| `update_config` | the settings to change | admin | Changes the course's settings (see [Settings](#settings)) |
| `reset_sections` | | admin | **Deletes every section in the course, with all of its sessions and attendance.** It doesn't ask first, and can't be undone |

### What Needs a Browser

Some things need to ask bCourses, which Sections can only do for someone signed in with a browser. With a key:

- `add_students` only works for people already in the course in Sections. Sync the course on the Admin page first.
- `list_staff`, `update_section_staff` and the two imports go by the roles from each person's last sign-in, so someone made staff since then has to sign in again first.

## Settings

`update_config` takes any of these, and leaves the rest as they are:

- `show_lab`, `show_disc`, `show_tutoring`: whether the course has that type of section.
- `can_students_join_<type>`, `can_students_change_<type>`: whether students can join sections of the type, and leave or switch them. `<type>` is `lab`, `disc` or `tutoring`, here and below.
- `can_tutors_change_<type>`, `can_tutors_reassign_<type>`: whether staff can claim or leave sections of the type, and remove other staff from them.
- `block_rejoin_<type>`, `rejoin_block_hours`: whether students whom staff remove from a section of the type have to wait before joining another themselves, and for how many hours (1 to 2688).
- `message`: the welcome message, in Markdown.
- `staff_url`: the staff page linked in the nav bar, or blank for no link.

All are `true` or `false` except the last two and `rejoin_block_hours`. In the course's `config`, their names are in camel case, with `disc` spelled out (`canStudentsJoinDiscussion`).

## Example Request

```
curl -X POST \
  -H "Authorization: Bearer $SECTIONS_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
        "email": "<admin>@berkeley.edu",
        "args": {
            "email": "<student>@berkeley.edu"
        }
      }' \
  "https://<sections site>/offerings/<canvas course id>/api/sudo/get_student_discussion_attendance"
```

`get_student_discussion_attendance` is only for admins, so `"email"` must name an admin, or be left out to run as the key's owner. Responses are `{"success": true, "data": ...}` on success. If the function itself fails (say, `"email"` names someone the function isn't allowed for, such as a non-admin here), the response is `{"success": false, "message": ...}` with HTTP 200. If the request is refused (a bad key, an `"email"` outside the course, a body that isn't JSON), it has the same shape with an HTTP error status. Check `success`, not only the status code.

## Section Types That Are Off

`update_config` changes the course's settings. Turning a type of section off (`show_lab`, `show_disc` or `show_tutoring`) also turns off the type's `can_students_join_`, `can_students_change_`, `can_tutors_change_` and `can_tutors_reassign_` settings. A request that turns one of those on for a type that's off changes nothing and fails with `"code": "confirm_unavailable"`, unless it says that's intended:

```
"args": {"can_students_join_lab": true, "confirm_unavailable": true}
```

This applies to that request only. It isn't needed if the same request turns the type on.
