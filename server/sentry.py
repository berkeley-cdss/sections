"""Error reports and performance traces, sent to Sentry, as in seating.

Only staging, PR previews and production report, and only with SENTRY_DSN set:
development and the tests never do.

errors.py answers unexpected errors itself, so Sentry's Flask integration never
sees them. They're reported because report_unexpected logs them: Sentry reports
whatever is logged as an error, with its traceback.
"""

import os

import flask

REPORTING_ENVIRONMENTS = ("staging", "production")


def init_sentry(app: flask.Flask):
    environment = app.config.get("APP_ENV")
    dsn = os.getenv("SENTRY_DSN")
    if environment not in REPORTING_ENVIRONMENTS or not dsn:
        return

    import sentry_sdk

    sentry_sdk.init(
        # Names the Sentry project to report to.
        dsn=dsn,
        # Staging and PR previews both run as staging, so previews report as
        # "preview" to keep them apart from staging itself in Sentry.
        environment="preview" if os.getenv("PREVIEW_PR") else environment,
        # Production sets SENTRY_RELEASE to the release tag and previews to the
        # PR's commit, so an error can be traced to the deploy that brought it.
        # Otherwise Cloud Run's revision name (K_REVISION) still tells deploys apart.
        release=os.getenv("SENTRY_RELEASE") or os.getenv("K_REVISION"),
        # Leave variables' values out of tracebacks: they can hold Canvas access
        # tokens, which Sentry's own filter misses under most names, and
        # students' details.
        include_local_variables=False,
        # Every error is reported; only performance data is sampled. Tracing and
        # profiling cost some latency and memory, so trace 1 request in 5 and
        # profile each traced one.
        traces_sample_rate=0.2,
        profiles_sample_rate=1.0,
    )
