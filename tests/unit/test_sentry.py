"""Which deployments report to Sentry (server/sentry.py), and how their errors are labelled."""

import pytest
import sentry_sdk

from server.application import create_app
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
    assert call["traces_sample_rate"] == 0.2
    assert call["include_local_variables"] is False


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
