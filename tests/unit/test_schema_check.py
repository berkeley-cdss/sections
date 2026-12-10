"""Requests are refused, with a reason, while the database's migrations don't
match the code's: most often a PR preview whose PR adds a migration (#7)."""

import os
import tempfile
import unittest
from unittest.mock import patch

import sqlalchemy as sa
from alembic.script import ScriptDirectory
from flask import Blueprint, Flask
from flask_migrate import Migrate, upgrade

from server.application import MIGRATIONS_DIR as MIGRATIONS, TEMPLATES_DIR
from server.errors import register_error_handlers
from server.models import db
from server.offering import OFFERING_URL_PREFIX, load_offering
from server.offerings import create_offering_pages
from server.schema_check import check_schema_before_requests

HEAD = ScriptDirectory(MIGRATIONS).get_current_head()


class SchemaCheckTests(unittest.TestCase):
    def setUp(self):
        handle, self.path = tempfile.mkstemp(suffix=".db")
        os.close(handle)
        # The error page is in the server's templates, not beside this file.
        self.app = Flask(__name__, template_folder=TEMPLATES_DIR)
        self.app.config.update(SECRET_KEY="test", TESTING=True,
                               SQLALCHEMY_DATABASE_URI=f"sqlite:///{self.path}")
        db.init_app(self.app)
        Migrate(self.app, db, directory=MIGRATIONS)
        # The error page links the pages' stylesheets and the index.
        create_offering_pages(self.app)
        register_error_handlers(self.app)
        check_schema_before_requests(self.app, MIGRATIONS)
        self.app.add_url_rule("/health", "health", lambda: "ok")
        self.app.add_url_rule("/page", "page", lambda: "page")
        self.app.add_url_rule("/offerings/1/api/refresh_state", "api", lambda: {"success": True},
                              methods=["POST"])
        # Like create_state_client's blueprint, which loads the offering before any view or
        # before_request hook runs.
        offering = Blueprint("offering", __name__, url_prefix=OFFERING_URL_PREFIX)
        offering.url_value_preprocessor(lambda endpoint, values: load_offering(values.pop("canvas_course_id")))
        offering.add_url_rule("/", "index", lambda: "offering")
        offering.add_url_rule("/api/state", "state", lambda: {"success": True}, methods=["POST"])
        self.app.register_blueprint(offering)
        self.context = self.app.app_context()
        self.context.push()
        self.client = self.app.test_client()

    def tearDown(self):
        db.session.remove()
        db.engine.dispose()
        self.context.pop()
        os.remove(self.path)

    def set_revision(self, revision):
        with db.engine.begin() as connection:
            connection.execute(sa.text("UPDATE alembic_version SET version_num = :rev"), {"rev": revision})

    def test_matching_schema_serves_requests(self):
        upgrade()
        self.assertEqual(self.client.get("/health").get_data(as_text=True), "ok")
        self.assertEqual(self.client.get("/page").status_code, 200)

    def test_preview_of_a_pr_with_a_migration_says_to_merge(self):
        upgrade(revision="0003_schema_cleanup")
        with patch.dict(os.environ, {"PREVIEW_PR": "42"}):
            response = self.client.post("/offerings/1/api/refresh_state", json={})
        self.assertEqual(response.status_code, 503)
        message = response.get_json()["message"]
        self.assertIn(f"This is a preview of PR #42, which adds a database migration ({HEAD}).", message)
        self.assertIn("Merge the PR to see its changes on staging.", message)

    def test_pages_and_health_are_refused_too(self):
        upgrade(revision="0003_schema_cleanup")
        with patch.dict(os.environ, {"PREVIEW_PR": "42"}):
            page = self.client.get("/page")
            health = self.client.get("/health")
        self.assertEqual(page.status_code, 503)
        self.assertIn("This is a preview of PR #42", page.get_data(as_text=True))
        self.assertIn("Database migration needed", page.get_data(as_text=True))
        self.assertEqual(health.status_code, 503)
        # The error page's own stylesheet still loads.
        # Closing the response closes the stylesheet's file.
        with self.client.get("/assets/css/style.css") as stylesheet:
            self.assertEqual(stylesheet.status_code, 200)

    def test_preview_older_than_the_database_says_to_merge_main(self):
        upgrade()
        self.set_revision("0099_from_main")
        with patch.dict(os.environ, {"PREVIEW_PR": "42"}):
            message = self.client.post("/offerings/1/api/refresh_state", json={}).get_json()["message"]
        self.assertIn("whose branch is older than the staging database (at migration 0099_from_main)", message)
        self.assertIn("Merge main into the PR's branch", message)

    def test_outside_previews_says_to_upgrade(self):
        upgrade(revision="0003_schema_cleanup")
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PREVIEW_PR", None)
            message = self.client.post("/offerings/1/api/refresh_state", json={}).get_json()["message"]
        self.assertIn(f"The database is at migration 0003_schema_cleanup, but this version of Sections "
                      f"expects {HEAD}. Run `flask --app server.main db upgrade`", message)

    def test_checked_before_the_offering_is_loaded(self):
        # A PR that changes the offerings table: without the check first, loading
        # the offering would fail with a 500 instead of saying why.
        upgrade()
        previous = ScriptDirectory(MIGRATIONS).get_revision(HEAD).down_revision
        with db.engine.begin() as connection:
            connection.execute(sa.text("ALTER TABLE offerings RENAME TO offerings_before"))
        self.set_revision(previous)
        with patch.dict(os.environ, {"PREVIEW_PR": "42"}):
            page = self.client.get("/offerings/1/")
            api = self.client.post("/offerings/1/api/state", json={})
        self.assertEqual(page.status_code, 503)
        self.assertIn("Database migration needed", page.get_data(as_text=True))
        self.assertEqual(api.status_code, 503)
        self.assertIn("This is a preview of PR #42, which adds a database migration", api.get_json()["message"])

    def test_database_ahead_outside_previews_keeps_serving(self):
        # The old version during a deploy, after the new version has migrated.
        upgrade()
        self.set_revision("0099_from_a_newer_version")
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PREVIEW_PR", None)
            with self.assertLogs(self.app.logger, "WARNING") as logs:
                page = self.client.get("/page")
                health = self.client.get("/health")
        self.assertEqual(page.status_code, 200)
        self.assertEqual(health.get_data(as_text=True), "ok")
        self.assertIn("0099_from_a_newer_version, which this version doesn't have; serving anyway",
                      logs.output[0])

    def test_failed_check_is_not_retried_on_every_request(self):
        upgrade()
        with patch("server.schema_check.schema_problem", side_effect=RuntimeError("unreachable")) as check, \
                self.assertLogs(self.app.logger, "ERROR"):
            self.assertEqual(self.client.get("/page").status_code, 200)
            self.assertEqual(self.client.get("/page").status_code, 200)
            self.assertEqual(check.call_count, 1)
            # Tried again once the short wait is over.
            with patch("server.schema_check.time.monotonic", return_value=10**9):
                self.client.get("/page")
            self.assertEqual(check.call_count, 2)

    def test_result_is_cached_briefly(self):
        upgrade(revision="0003_schema_cleanup")
        self.assertEqual(self.client.get("/page").status_code, 503)
        upgrade()
        # Still the cached result...
        self.assertEqual(self.client.get("/page").status_code, 503)
        # ...until it expires.
        with patch("server.schema_check.time.monotonic", return_value=10**9):
            self.assertEqual(self.client.get("/page").status_code, 200)


if __name__ == "__main__":
    unittest.main()
