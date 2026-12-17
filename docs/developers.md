# Developing Sections

## Local Development Set Up

Requires Python 3.14 and Node 24 (`mise install` picks both up from `mise.toml`), and Chrome for the browser tests. The frontend is React 19 and TypeScript, built with Vite.

The commands below are for macOS and Linux. On Windows, use [WSL](https://learn.microsoft.com/en-us/windows/wsl/install) and run them in its Linux shell.

1. Copy `.env.example` to `.env`. Never commit `.env`. By default the app mocks Canvas, so no Canvas credentials are needed (see [Mock Canvas](#mock-canvas)); to use the [Canvas sandbox](#canvas-sandbox) instead, set `MOCK_CANVAS=false` and fill in its `CANVAS_CLIENT_ID` and `CANVAS_CLIENT_SECRET` (ask a maintainer).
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

## Authentication

One deployment serves every bCourses course, with the same routes as seating. Users log in through Canvas OAuth (`/login/`, which returns to `/authorized/`), and `/offerings` lists their courses. Each course offering lives under `/offerings/<canvas course id>/`. Roles come from each Canvas enrollment at sign-in: Teachers and TAs are staff, and Teachers and Lead TAs are admins. Members of the `ADMIN_OVERRIDE_CANVAS_COURSE_ID` course are staff and admin everywhere. Someone added to a course after signing in needs to sign out and in again. Students are also added when an admin syncs the course with bCourses ("Sync bCourses Students" on the Admin page's Roster Management tab), which adds everyone on the course's bCourses roster, including students who haven't accepted their invitation, and removes students no longer on it from the course and its sections, keeping their attendance records.

Course staff set up Sections for a course with "Import courses from Canvas" (`/offerings/new`). Offerings moved from the monorepo store their data under an old key (`cs61a`, `data8`, ...) and have been already linked to their Canvas courses. Hiding an offering (the eye icon on `/offerings`, for course admins) only marks it hidden, so importing it again brings it back under the same key, with its data. A maintainer can also show it again with the `link-offering` command below, giving its existing key. If one ever needs relinking, run `flask --app server.main link-offering <canvas id> <key> "<name>"`, run from the repository root against that database.

Locally, Canvas is either mocked (the default) or the Canvas sandbox (`MOCK_CANVAS=false`). Mocking is easiest for most work. If you are making changes that require a change to the Canvas key, you should ensure the changes work locally using the Canvas sandbox before requesting a change to the production key (see [Canvas API Keys](../README.md#canvas-api-keys)).

### Mock Canvas

Development mocks Canvas unless `MOCK_CANVAS=false`, so a fresh checkout can be signed into without any Canvas credentials, and tests can sign in without reaching Canvas. Logging in goes to `/dev_login/`, which lists the mock Canvas's users and their roles in each course; pick one to sign in as them. To try the staff, admin or student views, sign in as a user with that role. The users, courses and enrollments are in `server/fake_canvas_data/`, and `server/fake_canvas.py` answers the Canvas calls in `server/canvas_service.py` from them. Staff can import those courses with "Import courses from Canvas" and add their students by email as usual. Staging and production never mock Canvas, whatever `MOCK_CANVAS` says, and `/dev_login/` redirects home whenever Canvas isn't mocked.

To fill a course with sections, see [Sample Sections](#sample-sections).

### Canvas Sandbox

The production Sections app is deployed on GCP Cloud Run and talks to bCourses, UC Berkeley's Canvas. The Canvas sandbox, [ucberkeleysandbox.instructure.com](https://ucberkeleysandbox.instructure.com/), is a separate, real Canvas instance for testing, with its own developer keys, so local development never needs the production bCourses key. Talk to maintainers to be added to the Canvas sandbox. You'll be an admin there, so you can view/edit the development key and create new keys as needed.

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

## Deploying

- **PR previews:** every PR deploys a preview (`.github/workflows/pr-staging.yml`) that uses the staging database. See [Migrations and PR Previews](migrations.md#migrations-and-pr-previews).
- **Staging:** every push to `main` is built and deployed to `sections-staging` by a Cloud Build trigger in `staging-cdss-web-apps`. Each image is tagged with its commit SHA.
- **Production:** pushing a `v*` tag, or publishing a GitHub Release that creates one, runs `.github/workflows/deploy-production.yml`. It waits for a reviewer's approval in the `production` environment. The first time a commit is released, it copies staging's image of that commit, with the same digest, into the `sections` repository in `production-cdss-web-apps`. It then deploys that image to the `sections` service, so production runs exactly what staging ran. Tag a commit on `main` that staging has built.
  - To roll back, run the workflow from an older tag ("Run workflow", then choose the tag). It deploys production's own copy of that image, so it works even after staging has deleted old images. A manual run doesn't run migrations: the older code keeps working on the newer database (see [Migrations](migrations.md)), and couldn't migrate it anyway.
  - **Don't deploy a new release by hand.** Run the workflow manually only to roll back or to redeploy what's already running. A release whose migrations the database doesn't have yet would start without migrating, and the schema check (`server/schema_check.py`) would return 503 for every page, API call and `/health` until someone migrated. So a manual run first compares the tag with the commit production's running revision was deployed from, and refuses the tag if it adds migrations that commit doesn't have. A tag's push run can miss its deploy: it may be rejected, or cancelled while waiting (see below). To deploy that tag, re-run its push run from the Actions tab ("Re-run all jobs"): a re-run counts as a push, so it runs migrations.
  - **Don't roll back by re-running an older tag's push run.** For the same reason, that re-run counts as a push, so the older code runs `flask db upgrade` on a database with migrations it doesn't know. Alembic fails ("Can't locate revision"), the new revision never starts, and production stays where it was. Roll back with "Run workflow" instead.
  - A rollback runs the workflow as it was in the tag you choose, not as it is on `main`. Since that file sets the service's whole configuration, rolling back also restores that tag's scaling flags, environment variables and secrets, and an older tag may lack checks added since (such as the migration check above). Tags from before the workflow existed can't be run at all. After a rollback, compare the tag's workflow with `main`'s, and fix anything production still needs in a new release.
  - Reject a deploy you won't approve before tagging again. A run waiting for approval holds up later ones, and a third tag silently cancels the second's run.
  - The workflow sets the service's whole configuration: a variable or secret removed from it is removed from the service.

### One-Time Setup

The workflow can't grant itself access, so these were done once, by hand. Production doesn't deploy, or can't be opened, without any one of them. seating and oh have the same setup under their own names. Redo a step only for a new project, account, secret or service.

1. **GitHub sends the repository's immutable subject.** Google Cloud only lets the deployer be used by `repo:berkeley-cdss@54645544/sections@1348774563:environment:production`, which names the org and repository by ID, so a repository later created under the same name can't use it. GitHub sends that form only once this repository setting is on; otherwise it sends `repo:berkeley-cdss/sections:...`, and the first `gcloud` command fails with `iam.serviceAccounts.getAccessToken` denied.

   ```
   gh api -X PUT repos/berkeley-cdss/sections/actions/oidc/customization/sub -F use_default=true -F use_immutable_subject=true
   ```
2. **Only the `production` environment can sign in as the deployer.**

   ```
   gcloud iam service-accounts add-iam-policy-binding sections-gh-actions-deployer@production-cdss-web-apps.iam.gserviceaccount.com --project=production-cdss-web-apps --role=roles/iam.workloadIdentityUser --member=principal://iam.googleapis.com/projects/272077945922/locations/global/workloadIdentityPools/github/subject/repo:berkeley-cdss@54645544/sections@1348774563:environment:production
   ```
3. **The deployer can deploy the service as `sections-app`, on the subnet.** The last command lets it put the service on `cloud-run-us-west1` (see [Outbound Network](#outbound-network)); without it, a deploy with `--subnet` is denied.

   ```
   gcloud projects add-iam-policy-binding production-cdss-web-apps --member=serviceAccount:sections-gh-actions-deployer@production-cdss-web-apps.iam.gserviceaccount.com --role=roles/run.developer --condition=None
   gcloud iam service-accounts add-iam-policy-binding sections-app@production-cdss-web-apps.iam.gserviceaccount.com --project=production-cdss-web-apps --member=serviceAccount:sections-gh-actions-deployer@production-cdss-web-apps.iam.gserviceaccount.com --role=roles/iam.serviceAccountUser
   gcloud compute networks subnets add-iam-policy-binding cloud-run-us-west1 --region=us-west1 --project=production-cdss-web-apps --member=serviceAccount:sections-gh-actions-deployer@production-cdss-web-apps.iam.gserviceaccount.com --role=roles/compute.networkUser
   ```
4. **`sections-app` can reach the database and read its secrets.** Without a secret, the deploy fails with "Permission denied on secret". Grant each new secret the workflow adds to `secrets` the same way.

   ```
   for role in roles/cloudsql.client roles/cloudsql.instanceUser; do
     gcloud projects add-iam-policy-binding production-cdss-web-apps --member=serviceAccount:sections-app@production-cdss-web-apps.iam.gserviceaccount.com --role=$role --condition=None
   done
   for secret in sections-canvas-client-id sections-canvas-client-secret sections-secret-key sections-c1c-api-username sections-c1c-api-password; do
     gcloud secrets add-iam-policy-binding $secret --project=production-cdss-web-apps --member=serviceAccount:sections-app@production-cdss-web-apps.iam.gserviceaccount.com --role=roles/secretmanager.secretAccessor
   done
   ```
5. **Anyone can open the service.** The first deploy creates the `sections` service private, so every visitor gets 403 until this is run, after that deploy:

   ```
   gcloud run services add-iam-policy-binding sections --region=us-west1 --project=production-cdss-web-apps --member=allUsers --role=roles/run.invoker
   ```

### Production Scaling

The workflow's `flags` set production's scaling. Change them there, not in the Cloud Run console, because each deploy applies them again. Removing a flag doesn't reset it, because Cloud Run keeps settings a deploy doesn't mention. To undo one, set its new value (say `--min-instances=0`).

- **Min instances 1:** one instance stays warm, so nobody waits for a cold start.
- **Concurrency 8:** each instance runs one gunicorn worker with 8 threads (see the Dockerfile), so it handles 8 requests at a time. With Cloud Run's default of 80, extra requests would queue inside a busy instance instead of starting another one.
- **Max instances 10:** each instance holds up to 8 database connections, so sections uses at most 80: one per thread, since a request uses one at a time. `server/config.py` caps the pool at that (`pool_size` is `GUNICORN_THREADS`, no overflow), so more threads or `WEB_CONCURRENCY` workers raise it. `production-cdss-web-apps-1` allows 200 (`max_connections`), shared with oh (up to 90) and seating. While a deploy shifts traffic, the old revision's instances keep their connections, so a deploy during a rush can briefly need twice as many. Avoid releasing while enrollment is open.

Python runs one thread at a time per worker, so an instance's throughput is set by CPU, not threads. A course page load (`refresh_state`) takes about 100 ms for CS 61A's 1,700 students and 120 sections, so an instance serves about 10 a second. Ten instances serve about 100 a second.

`scripts/load-test.py` checks this against a deployment. It acts as a course's students through the API, using a course admin's API key: it loads pages, and with `--enroll` it joins and leaves sections, as students do when self-enrollment opens. With `--enroll`, a student only joins a type of section they aren't in, and leaves it again if they got in, so enrollments end as they started (it lists anyone it couldn't take back out). They change while it runs, though, so don't use `--enroll` on a course students are using. See the script's help (`--help`) for its options.

### Load Balancer

Production is reached at `sections.berkeley.edu` through the `cdss-web-apps` external Application Load Balancer in `production-cdss-web-apps`, shared with oh (`oh.berkeley.edu`) and seating (`seating.berkeley.edu`). Its URL map sends each host to the service's serverless network endpoint group (`sections-neg`). The workflow's `--ingress=internal-and-cloud-load-balancing` lets only the load balancer reach the service, so the `run.app` URL returns 404 from the internet.

The load balancer adds `<client address>, <load balancer address>` to `X-Forwarded-For`, so the workflow sets `TRUSTED_PROXY_HOPS=1`: the failed API key limit (see [API](api.md)) counts attempts against the entry before the load balancer's. The two settings go together:

- With ingress open, someone calling the `run.app` URL with a made-up `X-Forwarded-For` would be counted under that made-up address, and could send a new one with each guess.
- With `TRUSTED_PROXY_HOPS=0` behind the load balancer, every request would be counted under the load balancer's address, so 10 bad attempts from anyone would lock out every API key user for 15 minutes.

To check the setting, send a request with a bad key and a made-up address from a machine whose public address you know:

```
curl -X POST -H "Authorization: Bearer sections_bad" -H "X-Forwarded-For: 1.2.3.4" https://sections.berkeley.edu/offerings/<canvas course id>/api/sudo/refresh_state
```

The `sections.api_keys` log line `refused POST ... from <address>` should show your address, not `1.2.3.4` or a Google one. If it doesn't, log `X-Forwarded-For` for a moment and set `TRUSTED_PROXY_HOPS` to the number of entries after your address. Staging and PR previews are reached directly, so they keep the default, 0.

### Outbound Network

Roster photos come from the Cal 1 Card API (C1C), which only answers allowlisted addresses. Cloud Run's outbound requests normally leave from addresses Google picks, so production sends all of them through a Cloud NAT with one fixed address, which C1C allowlists. The workflow's `--network`, `--subnet` and `--vpc-egress=all-traffic` flags do that (Direct VPC egress). Every outbound request goes that way, including Canvas and Cloud SQL, which work the same through it.

These were made by hand in `production-cdss-web-apps`, region `us-west1`, and shared with any other service that needs a fixed address:

- VPC network `cdss-web-apps-vpc`, with subnet `cloud-run-us-west1` (`10.8.0.0/24`, Private Google Access on). Each instance takes an address or two from it, including the old revision's while a deploy shifts traffic.
- Static address `cdss-web-apps-egress-ip`, the one C1C allowlists. It's not the load balancer's address, which only receives requests.
- Cloud Router `cdss-web-apps-router` and Cloud NAT `cdss-web-apps-nat`, which logs only errors.

Staging and PR previews have no fixed address, so C1C would refuse them: they have no C1C settings and show placeholder photos. Local development uses made-up photos (`MOCK_C1C`).

The C1C settings are `C1C_API_DOMAIN` in the workflow's `env_vars` and two secrets in `production-cdss-web-apps`, `sections-c1c-api-username` and `sections-c1c-api-password`, which `sections-app` needs Secret Manager Secret Accessor on, like the others. A deploy fails if a secret it names doesn't exist.
