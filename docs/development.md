# Development

How the code fits together. To set up the app on your computer, see [Developing Sections](developers.md). To get a change merged, see [Contributing](../CONTRIBUTING.md).

## Architecture

Sections is a Flask app (`server/`) and a React app (`src/`), with a Postgres database (SQLite in development). Flask renders the pages outside a course, such as the landing page and the list of courses, from `server/templates/`. Everything under `/offerings/<bCourses course id>/` is the React app: Flask sends the same nearly empty page (the build's `index.html`) for each of those URLs, and React Router picks what to show. In development, Vite's dev server serves those pages instead, and passes to Flask only the paths listed under `server.proxy` in `vite.config.ts`. A new page that Flask renders has to be added there, or Vite shows the React app in its place.

### How the page gets its data

The React app sends each request as a POST to `/offerings/<bCourses course id>/api/<name>`, with the function's arguments as a JSON object. The answer is `{"success": true, "data": ...}`, or `{"success": false, "message": ...}` with a message to show.

- **Loading.** The page calls `refresh_state` once, and gets what the course's pages need: its sections, its settings, and who's signed in. A section's own page also calls `fetch_section`, for its roster and attendance.
- **Actions.** Everything else, such as `join_section`, is sent when someone does something. Most of these functions return the new state, by ending with `return refresh_state()` or `return fetch_section(...)`, so the page updates from the answer.
- **No polling.** Someone else's change shows only after the page is reloaded, or after an action of your own.

Three hooks send requests. Which one to use depends on what the function returns:

| Hook | For functions that return | What it does with the answer |
| --- | --- | --- |
| `useStateAPI` | `refresh_state()` | Replaces the course's state (`StateContext`) |
| `useSectionAPI` | `fetch_section(...)` | Replaces the section page's state (`SectionStateContext`) |
| `useAPI` | anything else | Only passes it to your callback |

Many files import `useStateAPI` under the name `useAPI`, so check the import. All three show the server's message if the request fails.

### API functions

The page's functions are in `server/state.py`, marked `@api`:

```python
@api
@admin_required
def update_section_location(section_id: str, new_location: str):
```

- `@api` goes first, then who may call it: `@login_required` (anyone in the course), `@staff_required` or `@admin_required`. Without one of those, anyone can call it, signed in or not.
- **Scripts can call it too.** `@api` also makes the function available to API keys, at `/api/sudo/<name>` (see [API](api.md)). Add `@session_only` last if a leaked key shouldn't be able to use it.
- Filter every query by course (`course=get_course()`), so one course can't reach another's rows. To find a person, use `offering_member`, which only finds people in the course.
- To refuse a request, raise `Failure` with a message for the person. Any other exception is a server error, or a 404 if a query's `.one()` found nothing.
- Use `check_can_edit(section)` for changes that only the section's TA and admins may make, and `check_fits` for text, since Postgres refuses text that's longer than its column and SQLite doesn't.
- What a student may see of other students is decided in `User.json` and `Section.to_json`. A field added there may go to everyone in the course.

### Courses

Each course that's been set up is an `Offering`. Other tables' rows belong to one through their `course` column, which holds the offering's `key`. That's the bCourses course ID, as text (`"1234567"`), except for courses moved from the monorepo, which keep their old keys, such as `cs61a`. So don't treat `course` as a bCourses ID, or build a URL from it: use `Offering.canvas_id`.

People are the exception. A `User` is one person across every course, with sets of the keys of the courses they're staff, admins or students in. Their `canvas_id` says who they are. It's blank for someone staff imported who hasn't signed in yet, who is matched by email when they do.

### Sections, sessions and attendance

- A `Section` meets weekly. Its `name` is its type: `Lab`, `Discussion` or `Tutoring`. Its `start_time` and `end_time` are in Unix seconds, but in one fixed week, so only their weekday and time mean anything.
- A `Session` is one meeting of a section, on a real date. It's added when staff start it.
- An `Attendance` is one student's status in one session. A student removed from a section or the course keeps theirs.

A student is in at most one section of each type in a course: joining another moves them.

### Signing in and roles

People sign in with bCourses, which is when their courses and roles are read (`server/login.py`). Someone added to a course, or given a new role, usually has to log out and sign in again before Sections knows. If they were invited to the course, they have to accept the invitation in bCourses first. A sign-in lasts 12 hours, or 2 hours without a request.

| In bCourses | In Sections |
| --- | --- |
| Teacher, Lead TA | staff and admin |
| TA | staff |
| Student | student |
| Member of the course `ADMIN_OVERRIDE_CANVAS_COURSE_ID` | staff and admin in every course |

Some actions ask bCourses again as the person signed in: syncing students, adding students who aren't in the course yet, and checking whether someone is on staff. Those use the access token from their sign-in, which Sections keeps only for staff, on the server (`server/canvas_tokens.py`). It lasts about an hour, so after that these actions ask them to sign in again.

Staff can also change someone's saved role without that person signing in again:

- Giving a section to someone, on the site or with a sheet import, makes them staff here if bCourses lists them as staff now (`StaffCheck` in `server/course_staff.py`). A sheet import also makes someone staff if they aren't in the course here and nobody has signed in with their email.
- Syncing with bCourses adds and removes students (`sync_bcourses_changes` in `server/state.py`).
- Adding students to a section, by email or with a sheet import, makes them students in the course.

### Settings

A course's settings are the columns of `CourseConfig` in `server/models.py`. To add one:

1. Add the column and a [migration](migrations.md). Unless it can be blank, give the column `nullable=False`, a `default` for new courses, and a matching `server_default`, which fills in the courses that already have settings. Without the `server_default`, the migration fails on Postgres if any course has settings. Add it to `CourseConfig.json` too, which goes to everyone signed in to the course.
2. If it's on or off, start its name with `show_`, `can_` or `block_rejoin_`, and `update_config` accepts it. Otherwise, add it to `CONFIG_SETTINGS` in `server/state.py`, and check its value in `update_config`.
3. Add it to the `CourseConfig` type in `src/models.tsx` and the defaults in `src/StateContext.ts`, then add a control for it in `src/AdminPage.tsx`.

### Where things are

| Path | What it has |
| --- | --- |
| `server/state.py` | The course pages' API |
| `server/models.py` | The database's tables |
| `server/offerings.py` | The list of courses, and importing and hiding them |
| `server/login.py`, `canvas_service.py` | Signing in, and the calls to bCourses |
| `server/course_staff.py` | Who can be given a section |
| `server/import_sheet.py`, `google_sheets.py` | Importing sections and students from Google Sheets |
| `server/c1c_service.py` | Roster photos, from the Cal 1 Card API |
| `server/fake_canvas.py`, `dev_login.py` | The stand-in for bCourses in development |
| `server/api_keys.py` | API keys for scripts |
| `server/schema_check.py`, `migrations/` | Database migrations (see [Database Migrations](migrations.md)) |
| `server/config.py`, `.env.example` | Settings from environment variables |
| `src/App.tsx` | The React app's state and routes |
| `src/AdminPage.tsx`, `SectionPage.tsx`, `SectionTypePage.tsx` | The Admin page, a section's page, and the Lab, Discussion and Tutoring pages |
| `tests/` | Server tests, with browser tests in `tests/e2e` and `tests/a11y` (see [Testing](testing.md)) |

A new page needs a route in both `src/App.tsx` and `server/state.py`, and has to be added to the [accessibility audit](a11y.md).
