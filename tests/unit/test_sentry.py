"""Which deployments report to Sentry (server/sentry.py), and how their errors are labelled."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import flask
import pytest
import requests
import sentry_sdk
import sqlalchemy
from flask import request
from sentry_sdk.transport import Transport

from server import config, sentry
from server.application import create_app
from server.sentry import init_sentry
from tests.unit.support import TEST_CONFIG

DSN = "https://key@example.ingest.sentry.io/1"


@pytest.fixture()
def sentry_inits(monkeypatch):
    """The arguments of each sentry_sdk.init call, which isn't made."""
    calls = []
    monkeypatch.setattr(sentry_sdk, "init", lambda **kwargs: calls.append(kwargs))
    for name in ("SENTRY_RELEASE", "K_REVISION", "PREVIEW_PR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SENTRY_DSN", DSN)
    return calls


def create(env):
    create_app({**TEST_CONFIG, "APP_ENV": env})


@pytest.mark.parametrize("env", ["staging", "production"])
def test_staging_and_production_report(sentry_inits, env):
    create(env)
    [call] = sentry_inits
    assert call["dsn"] == DSN
    assert call["environment"] == env


@pytest.mark.parametrize("env", ["development", None])
def test_development_and_tests_never_report(sentry_inits, env):
    create(env)
    assert sentry_inits == []


@pytest.mark.parametrize("dsn", [None, ""])
def test_nothing_reports_without_a_dsn(monkeypatch, sentry_inits, dsn):
    if dsn is None:
        monkeypatch.delenv("SENTRY_DSN")
    else:
        # What the workflows pass if the repository has no SENTRY_DSN variable.
        monkeypatch.setenv("SENTRY_DSN", dsn)
    create("production")
    assert sentry_inits == []


def test_previews_report_as_their_own_environment(monkeypatch, sentry_inits):
    monkeypatch.setenv("PREVIEW_PR", "42")
    create("staging")
    assert sentry_inits[0]["environment"] == "preview"


def test_the_release_is_the_deployed_one(monkeypatch, sentry_inits):
    monkeypatch.setenv("K_REVISION", "sections-00042-abc")
    monkeypatch.setenv("SENTRY_RELEASE", "v1.2.0")
    create("production")
    assert sentry_inits[0]["release"] == "v1.2.0"


def test_the_release_falls_back_to_the_cloud_run_revision(monkeypatch, sentry_inits):
    monkeypatch.setenv("K_REVISION", "sections-staging-00042-abc")
    create("staging")
    assert sentry_inits[0]["release"] == "sections-staging-00042-abc"


# What reports leave out. These go through the real SDK, with the reports kept
# here instead of sent.

# In two parts, as reports quote the source lines around an error.
SID = "303" + "1234567"


class Reports(Transport):
    def __init__(self, options=None):
        super().__init__(options)
        self.sent = []

    def capture_envelope(self, envelope):
        self.sent += [(item.type, item.payload.json) for item in envelope.items
                      if item.type in ("event", "transaction")]

    def of(self, kind):
        return [report for type_, report in self.sent if type_ == kind]


@pytest.fixture()
def reports(monkeypatch):
    transport = Reports()
    real_init = sentry_sdk.init
    monkeypatch.setattr(sentry_sdk, "init", lambda **options: real_init(**options, transport=transport))
    monkeypatch.setenv("SENTRY_DSN", "https://key@o1.ingest.sentry.io/1")
    monkeypatch.setattr(sentry, "TRACE_RATE", 1.0)
    yield transport
    sentry_sdk.get_client().close()
    sentry_sdk.get_global_scope().set_client(None)


@pytest.fixture()
def app(reports):
    app = flask.Flask(__name__)
    app.config["APP_ENV"] = "production"
    init_sentry(app)

    @app.route("/ok", methods=["GET", "POST"])
    def ok():
        return "ok"

    @app.route("/crash", methods=["GET", "POST"])
    def crash():
        access_token = "TOKEN" + "123"
        app.logger.warning("%s signed in", "oski" + "@berkeley.edu")
        raise ValueError(f"no such student: {request.values['email']}", len(access_token))

    return app


def test_a_crash_is_reported_without_what_was_submitted(app, reports):
    response = app.test_client().post("/crash?code=CODE123", data={"email": "oski@berkeley.edu", "sid": "3031234567"})
    assert response.status_code == 500
    [error] = reports.of("event")
    [exception] = error["exception"]["values"]
    assert exception["value"] == "('no such student: [email]', 8)"
    assert exception["stacktrace"]["frames"][-1]["function"] == "crash"
    assert len(reports.of("transaction")) == 1
    for secret in ("TOKEN123", "CODE123", "oski@berkeley.edu", "3031234567"):
        assert secret not in json.dumps(reports.sent)


def test_a_traced_request_leaves_out_what_was_submitted(app, reports):
    app.test_client().post("/ok?code=CODE123", json={"email": "oski@berkeley.edu"})
    assert reports.of("event") == []
    [trace] = reports.of("transaction")
    assert "CODE123" not in json.dumps(trace)
    assert "oski@berkeley.edu" not in json.dumps(trace)


def test_a_logged_error_is_reported_without_emails(app, reports):
    with app.test_request_context():
        app.logger.error("Couldn't email %s", "oski@berkeley.edu")
    [error] = reports.of("event")
    assert error["logentry"]["formatted"] == "Couldn't email [email]"
    assert "oski@berkeley.edu" not in json.dumps(error)


def test_database_errors_leave_out_the_statements_values(app, reports):
    engine = sqlalchemy.create_engine("sqlite://", **config._database_config(True)["SQLALCHEMY_ENGINE_OPTIONS"])
    try:
        with app.test_request_context(), engine.connect() as connection:
            connection.execute(sqlalchemy.text("INSERT INTO tokens VALUES (:token)"), {"token": "TOKEN" + "123"})
    except sqlalchemy.exc.OperationalError:
        app.logger.exception("Couldn't save")
    engine.dispose()
    [error] = reports.of("event")
    assert "no such table: tokens" in json.dumps(error)
    assert "TOKEN123" not in json.dumps(error)


@pytest.mark.parametrize("message", [
    "null value in column\nDETAIL:  Failing row contains (1, Oski\nBear, TOKEN123).\n\n[SQL: INSERT INTO users]",
    "{'S': 'ERROR', 'D': 'Failing row contains (1, Oski\\nBear, TOKEN123).', 'n': 'users'} [SQL: INSERT INTO users]",
    "{'S': 'ERROR', 'D': \"Failing row contains (1, Oski O'Bear, TOKEN123).\", 'n': 'users'} [SQL: INSERT INTO users]",
])
def test_postgres_errors_leave_out_the_row(message):
    redacted = sentry.redact(message)
    assert "[Filtered]" in redacted and "[SQL: INSERT INTO users]" in redacted
    assert "Oski" not in redacted and "TOKEN123" not in redacted


def test_requests_to_other_services_are_not_recorded(app, reports):
    received = []

    class Service(BaseHTTPRequestHandler):
        def do_GET(self):
            received.append(dict(self.headers))
            self.send_response(204)
            self.end_headers()

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Service) as service:
        thread = threading.Thread(target=service.handle_request)
        thread.start()

        @app.route("/photo")
        def photo():
            requests.get(f"http://127.0.0.1:{service.server_port}/photo/" + SID, timeout=5)
            raise ValueError("bad photo")

        app.test_client().get("/photo")
        thread.join()
    assert len(reports.of("event")) == len(reports.of("transaction")) == 1
    assert SID not in json.dumps(reports.sent)
    [headers] = received
    assert not {"sentry-trace", "baggage"} & {name.lower() for name in headers}


def test_requests_cannot_ask_to_be_traced(app, reports, monkeypatch):
    monkeypatch.setattr(sentry, "TRACE_RATE", 0)
    app.test_client().get("/ok", headers={"sentry-trace": "a" * 32 + "-" + "b" * 16 + "-1"})
    assert reports.sent == []


def test_health_checks_are_not_traced(app, reports):
    app.test_client().get("/health")
    assert reports.sent == []


def test_only_errors_wait_for_their_report_to_be_sent(app, monkeypatch):
    flushes = []
    monkeypatch.setattr(sentry_sdk, "flush", lambda **options: flushes.append(options))
    client = app.test_client()
    client.get("/ok")
    assert flushes == []
    client.get("/crash?email=oski@berkeley.edu")
    assert flushes == [{"timeout": 2}]
