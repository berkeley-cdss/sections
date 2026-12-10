# Database Migrations

The schema is managed with Flask-Migrate (Alembic); migrations live in `server/migrations/versions`. To change the schema, edit `server/models.py`, then from the repository root:

```
flask --app server.main db migrate -m "describe the change"   # generates a migration; review and edit it
flask --app server.main db upgrade                             # applies it to your local database
```

Commit the migration with the model change. Deployments with `RUN_MIGRATIONS=true` (staging and production) run `flask db upgrade` when they start; PR previews never run migrations, because they share the staging database and we don't want to make the database unusable for staging.

## Migrations and PR Previews

Sections checks that the database's migration matches the code's latest migration (`server/schema_check.py`). While the database is behind the code, every page, API call and `/health` returns 503, rather than failing on the first query that uses a missing column. The check is repeated at most once a minute. If the check itself fails (say the database is unreachable), it is tried again after 10 seconds.

Outside previews, a database that is *ahead* of the code is only logged as a warning, and the app keeps serving. That's the old version during a deploy, after the new version has migrated but before traffic moves to it, or after a new version fails to start. **Migrations should keep the previous version working:** add columns before code uses them, and remove them only once no deployed code does.

This means **a PR that adds a migration can't be tried on its preview.** The preview shares the staging database, which only gets the migration when the PR is merged and staging deploys, so the preview shows "This is a preview of PR #N, which adds a database migration… Merge the PR to see its changes on staging." Test such a PR locally (`flask --app server.main db upgrade` against your own database), then merge it and check staging.

The reverse also happens: after another PR with a migration is merged, staging's database is ahead of a preview whose branch doesn't have that migration. The preview then says to merge main into the PR's branch, which redeploys the preview with the migration.

Locally, the same check tells you to run `flask --app server.main db upgrade` when your database is behind, for example after pulling a new migration.

## Moving Data from the Monorepo

Offerings that ran on the cs61a monorepo keep their data in its MySQL database (`sections` on `cs61a-apps-us-west1-v11`, project `cs61a-140900`). `scripts/monorepo-transfer/transfer.sh` copies it into an empty Postgres database and migrates it:

1. Add `SOURCE_MYSQL_USER` and `SOURCE_MYSQL_PASSWORD` to `.env` (see `.env.example`).
2. Start a proxy to the MySQL replica, so the copy doesn't load the live database: `cloud-sql-proxy --quota-project cs61a-140900 --port 3307 cs61a-140900:us-west1:cs61a-apps-us-west1-v11-replica`.
3. Run `scripts/monorepo-transfer/transfer.sh <postgres URL>`. Rehearse against a local database first.

On Cloud SQL, load the data as the app's own IAM database user, so the app owns the tables and its migrations can alter them. On Postgres 16 and later, `postgres` can't give its tables to an IAM user afterwards. Connect through a proxy that impersonates the app's service account, which needs Service Account Token Creator on it (remove the role afterwards):

```
cloud-sql-proxy --auto-iam-authn --impersonate-service-account=sections-app@production-cdss-web-apps.iam.gserviceaccount.com \
  --port 5545 production-cdss-web-apps:us-west1:production-cdss-web-apps-1
scripts/monorepo-transfer/transfer.sh "postgresql://sections-app%40production-cdss-web-apps.iam@127.0.0.1:5545/sections?sslmode=disable"
```

The app's user also needs `CREATE` on the database's `public` schema, granted once by `postgres`.

pgloader's defaults don't match the models, so the script casts MySQL's `int` and `tinyint` to `integer` and `boolean`, drops the monorepo's `course DEFAULT 'cs61a'`, and skips the `flask_sessions` table. Before migrating, it creates `offerings` with the monorepo offerings' Canvas links (`link-offerings.sql`): `0001_baseline` skips an existing database only if `offerings` exists, and `0005_staff_url` gives the staff page link only to offerings that are already linked. Check the result with `flask --app server.main db check`.

The target must have no tables. To load it again, for example right before switching courses over, to pick up changes made on the monorepo since the last copy, pass `--reset` before the URL: it first drops every table and enum type in the `public` schema, with all of their data, including anything made while testing. It stops without changing anything if the connecting user doesn't own every table. **Never use `--reset` on a database that's live.**
