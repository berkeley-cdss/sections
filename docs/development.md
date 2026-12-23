# Development

Setting up the app on your computer, and how the code fits together. To get a change merged, see [Contributing](../CONTRIBUTING.md). For releases, see [Deploying](deploying.md).

## Setup

Requires Python 3.14 and Node 24 (`mise install` picks both up from `mise.toml`), Yarn 1, which doesn't come with Node (`npm install --global yarn`), and Chrome for the browser tests. The frontend is React 19 and TypeScript, built with Vite.

The commands below are for macOS and Linux. On Windows, use [WSL](https://learn.microsoft.com/en-us/windows/wsl/install) and run them in its Linux shell.

1. Copy `.env.example` to `.env`. Never commit `.env`. By default the app mocks Canvas, so no Canvas credentials are needed (see [Mock Canvas](#mock-canvas)); to use the [Canvas sandbox](#canvas-sandbox) instead, set `MOCK_CANVAS=false` and fill in its `CANVAS_CLIENT_ID` and `CANVAS_CLIENT_SECRET` (ask a maintainer on Slack).
2. Create a virtual environment and install the server dependencies:
   ```
   python3 -m venv venv
   source venv/bin/activate
   pip install -r server/requirements.txt
   ```
3. Install the frontend dependencies with `yarn install`.
4. Create or update the local database with `flask --app server.main db upgrade` from the repository root. `server/` is a package, so run the app's commands from the root, as below.
5. Start the backend and the frontend together with `yarn dev`, or separately: the backend with `python3 -m server.main` (port 8000) and the frontend with `yarn start` (the Vite dev server on port 3000, which forwards API calls, the login routes and `/offerings` to port 8000).
6. Install the development dependencies (pytest, flake8, pip-audit, selenium) with `pip install -r requirements-dev.txt`, then run the backend tests with `pytest` from the repository root (see [Testing](testing.md)).
7. Optionally, check the frontend with `yarn typecheck` (TypeScript) and `yarn lint` (ESLint); CI runs both.

## Canvas

Locally, Canvas is either mocked (the default) or the Canvas sandbox (`MOCK_CANVAS=false`). Mocking is easiest for most work. If you are making changes that require a change to the Canvas key, you should ensure the changes work locally using the Canvas sandbox before requesting a change to the production key (see [Canvas API Keys](../README.md#canvas-api-keys)).

### Canvas in Each Environment

| Environment | Canvas |
| --- | --- |
| Production and staging | bCourses |
| PR previews | test bCourses, [ucberkeley.test.instructure.com](https://ucberkeley.test.instructure.com/) |
| Local development | [mocked](#mock-canvas), or the [Canvas sandbox](#canvas-sandbox) with `MOCK_CANVAS=false` |

Test bCourses is a separate copy of bCourses, which Instructure overwrites with bCourses' data once a month ([on the third Saturday](https://community.instructure.com/en/kb/articles/664262)). So a course, enrollment or role changed in bCourses since then doesn't show on a preview. To try something with one, change it in test bCourses, which doesn't affect bCourses and lasts until the next overwrite, then sign in to the preview again. Test bCourses has real student data, so treat it as you would bCourses.

### Mock Canvas

Development mocks Canvas unless `MOCK_CANVAS=false`, so a fresh checkout can be signed into without any Canvas credentials, and tests can sign in without reaching Canvas. Logging in goes to `/dev_login/`, which lists the mock Canvas's users and their roles in each course; pick one to sign in as them. To try the staff, admin or student views, sign in as a user with that role. The users, courses and enrollments are in `server/fake_canvas_data/`, and `server/fake_canvas.py` answers the Canvas calls in `server/canvas_service.py` from them. Staff can import those courses with "Import courses from Canvas" and add their students by email as usual. Staging and production never mock Canvas, whatever `MOCK_CANVAS` says, and `/dev_login/` redirects home whenever Canvas isn't mocked.

To fill a course with sections, see [Sample Sections](#sample-sections).

### Canvas Sandbox

The production Sections app is deployed on GCP Cloud Run and talks to bCourses, UC Berkeley's Canvas. The Canvas sandbox, [ucberkeleysandbox.instructure.com](https://ucberkeleysandbox.instructure.com/), is a separate, real Canvas instance for testing, with its own developer keys, so local development never needs the production bCourses key. Ask the maintainers on Slack to be added to the Canvas sandbox. You'll be an admin there, so you can create developer keys and make your own courses. The sandbox must not hold real student data.

You can do anything you'd like in the sandbox to simulate your desired testing environment (create courses, add students, specify user roles, etc.). To try the staff, admin or student views, give your sandbox account that role in a course. You can make your own course, but we currently have a course set up with users, which you can find (after signing in) by clicking the "Admin" button on the sidebar, then "UC Berkeley Sandbox". Search through the courses for the one titled "Mango 101 (Deokpy Section)".

To sign in locally against the sandbox, open `localhost:3000/offerings` and log in. This works on port 3000 if the sandbox developer key allows `http://localhost:3000/authorized/` as a redirect URI. Otherwise, log in at `localhost:8000/login/` instead, then go back to `localhost:3000`. A "template not found" error for course pages on port 8000 is expected: in development, the course pages are served by the Vite dev server on port 3000, not by the backend.

## Sample Sections

There are two ways to fill a local course with sections. Both run from the repository root, without the server running, and both add to the same course if you use both:

- **Demo data:** `python3 -m server.seed <canvas course id>` sets up the course in Sections if it isn't already (naming it "Demo 101"), then adds 100 discussion and 100 lab sections and 200 made-up students. It does nothing outside development.
- **Example CSVs:** `python3 -m server.import_locally` imports the sections and enrollment in `server/test_csvs/`, as staff would from a spreadsheet. The course must be set up in Sections first, with "Import courses from Canvas" or the seed.

### With the mock Canvas

Use COMPSCI 169A (Canvas course `1234567`), where Oski Bear is a teacher.

1. Set up the course: sign in as Oski Bear and use "Import courses from Canvas" on `localhost:3000/offerings`, or run `python3 -m server.seed 1234567`.
2. Optionally, import the example CSVs:

   ```
   python3 -m server.import_locally --course 1234567 --type sections --file server/test_csvs/test_sections.csv
   python3 -m server.import_locally --course 1234567 --type enrollment --file server/test_csvs/disc_enrollment.csv
   python3 -m server.import_locally --course 1234567 --type enrollment --file server/test_csvs/lab_enrollment.csv
   ```

3. Signed in as Oski Bear, open `localhost:3000/offerings/1234567/`; you should see the sections.

### With the Canvas sandbox

Use "Mango 101 (Deokpy Section)" (Canvas course `157` on the sandbox), with `MOCK_CANVAS=false`. Your sandbox account needs a role in that course to open it. Once you've been added to the sandbox, you should be able to grant yourself this role.

1. Set up the course: sign in and use "Import courses from Canvas" on `localhost:3000/offerings`, or run `python3 -m server.seed 157`.
2. Optionally, import the example CSVs, as above with `--course 157`.
3. Open `localhost:3000/offerings/157/`; you should see the sections.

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

Course staff set up a course with "Import courses from Canvas" (`/offerings/new`). Hiding one (the eye icon on `/offerings`, for course admins) only marks it hidden, so importing it again brings it back under the same key, with its data. A maintainer can also show it again, or link a course moved from the monorepo to its bCourses course, with `flask --app server.main link-offering <canvas id> <key> "<name>"`, run from the repository root against that database.

### Sections, sessions and attendance

- A `Section` meets weekly. Its `name` is its type: `Lab`, `Discussion` or `Tutoring`. Its `start_time` and `end_time` are in Unix seconds, but in one fixed week, so only their weekday and time mean anything.
- A `Session` is one meeting of a section, on a real date. It's added when staff start it.
- An `Attendance` is one student's status in one session. A student removed from a section or the course keeps theirs.

A student is in at most one section of each type in a course: joining another moves them.

### Signing in and roles

People sign in with bCourses, through Canvas OAuth (`/login/`, which returns to `/authorized/`), which is when their courses and roles are read (`server/login.py`). Someone added to a course, or given a new role, usually has to log out and sign in again before Sections knows. If they were invited to the course, they have to accept the invitation in bCourses first. A sign-in lasts 12 hours, or 2 hours without a request.

| In bCourses | In Sections |
| --- | --- |
| Teacher, Lead TA | staff and admin |
| TA | staff |
| Student | student |
| Member of the course `ADMIN_OVERRIDE_CANVAS_COURSE_ID` | staff and admin in every course |

Students don't have to sign in to be added. "Sync bCourses Students", on the Admin page's Roster Management tab, adds everyone on the course's bCourses roster, including students who haven't accepted their invitation. It removes students no longer on it from the course and its sections, keeping their attendance records.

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
| `server/sentry.py` | Reporting errors to Sentry (see [operations.md](operations.md#errors)) |
| `server/schema_check.py`, `migrations/` | Database migrations (see [Database Migrations](migrations.md)) |
| `server/config.py`, `.env.example` | Settings from environment variables |
| `src/App.tsx` | The React app's state and routes |
| `src/AdminPage.tsx`, `SectionPage.tsx`, `SectionTypePage.tsx` | The Admin page, a section's page, and the Lab, Discussion and Tutoring pages |
| `tests/` | Server tests, with browser tests in `tests/e2e` and `tests/a11y` (see [Testing](testing.md)) |

A new page needs a route in both `src/App.tsx` and `server/state.py`, and has to be added to the [accessibility audit](a11y.md).
