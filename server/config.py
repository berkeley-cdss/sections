import os
import re

import flask
from dotenv import load_dotenv

from server.api_keys import DEFAULT_ROLE_MAX_AGE, DEFAULT_TRUSTED_PROXY_HOPS

DEV_SQLITE_PATH = os.path.join(os.path.abspath(os.path.dirname(__file__)), "app.db")


def _cloud_sql_creator(instance: str, user: str, db: str):
    """Connect to Cloud SQL with IAM database authentication, so no password is stored.

    Cloud Run's built-in /cloudsql socket can't do IAM login, hence the connector.
    """
    from google.cloud.sql.connector import Connector

    # Lazy refresh suits Cloud Run, where CPU is throttled between requests.
    connector = Connector(refresh_strategy="lazy")
    return lambda: connector.connect(instance, "pg8000", user=user, db=db, enable_iam_auth=True)


def _database_config(is_dev: bool) -> dict:
    """SQLAlchemy URI and engine options.

    In order of precedence: Cloud SQL with IAM auth (CLOUD_SQL_INSTANCE, DB_USER,
    DB_NAME), then DATABASE_URL, then a local SQLite file in development.
    """
    # A hard cap on each gunicorn worker's connections, which docs/deploying.md's
    # "Production Scaling" budget counts on (SQLAlchemy's default allows 15): one
    # per thread (Dockerfile). A request uses one at a time: schema_check's closes
    # before the request's own session opens one. Replaced for SQLite below.
    # hide_parameters leaves a failed statement's values, which can be Canvas access tokens or
    # students' details, out of the error SQLAlchemy logs. Postgres's own message can still quote
    # a row or key.
    engine_options = {"pool_pre_ping": True, "hide_parameters": True,
                      "pool_size": int(os.getenv("GUNICORN_THREADS") or 8), "max_overflow": 0}
    instance = os.getenv("CLOUD_SQL_INSTANCE")
    if instance:
        engine_options["creator"] = _cloud_sql_creator(instance, _require("DB_USER"), _require("DB_NAME"))
        return dict(SQLALCHEMY_DATABASE_URI="postgresql+pg8000://", SQLALCHEMY_ENGINE_OPTIONS=engine_options)
    url = os.getenv("DATABASE_URL")
    if url:
        # Cloud SQL / Heroku style URLs don't name a driver.
        url = re.sub(r"^postgres(ql)?://", "postgresql+psycopg2://", url)
    elif is_dev:
        url = "sqlite:///" + DEV_SQLITE_PATH
    else:
        raise RuntimeError("Set CLOUD_SQL_INSTANCE or DATABASE_URL outside development")
    if url.startswith("sqlite"):
        # SQLite picks its own pool, which may not take a size.
        engine_options = {"pool_pre_ping": True, "hide_parameters": True}
    return dict(SQLALCHEMY_DATABASE_URI=url, SQLALCHEMY_ENGINE_OPTIONS=engine_options)


def _require(key: str) -> str:
    value = os.getenv(key)
    if not value:
        raise RuntimeError(f"Environment variable {key} must be set")
    return value


def _trusted_proxy_hops() -> int:
    hops = int(os.getenv("TRUSTED_PROXY_HOPS") or DEFAULT_TRUSTED_PROXY_HOPS)
    if hops < 0:
        raise RuntimeError(f"TRUSTED_PROXY_HOPS must be 0 or more, not {hops}")
    return hops


def load_config(app: flask.Flask):
    """Load app config from the environment (and a local .env file, if present).

    FLASK_ENV is one of development, staging, production, matching seating. It
    is required so a misconfigured deployment can't fall back to development
    settings (SQLite, a fixed SECRET_KEY).
    """
    load_dotenv()
    env = _require("FLASK_ENV").lower()
    if env not in ("development", "staging", "production"):
        raise RuntimeError(f"FLASK_ENV must be development, staging or production, not {env!r}")
    is_dev = env == "development"
    # As in seating, development uses the fake Canvas (fake_canvas.py) unless
    # MOCK_CANVAS=false, so a fresh checkout can sign in through /dev_login/
    # without Canvas credentials. Staging and production always use real Canvas.
    mock_canvas = is_dev and os.getenv("MOCK_CANVAS", "true").lower() == "true"
    canvas_setting = os.getenv if mock_canvas else _require

    canvas_server_url = canvas_setting("CANVAS_SERVER_URL") or ""
    admin_override = os.getenv("ADMIN_OVERRIDE_CANVAS_COURSE_ID")

    app.config.update(
        APP_ENV=env,
        SECRET_KEY=os.getenv("SECRET_KEY") or ("development" if is_dev else _require("SECRET_KEY")),
        **_database_config(is_dev),
        CANVAS_SERVER_URL=canvas_server_url.rstrip("/") + "/",
        CANVAS_CLIENT_ID=canvas_setting("CANVAS_CLIENT_ID"),
        CANVAS_CLIENT_SECRET=canvas_setting("CANVAS_CLIENT_SECRET"),
        MOCK_CANVAS=mock_canvas,
        # Members of this bCourses course are staff and admin in every course.
        ADMIN_OVERRIDE_CANVAS_COURSE_ID=int(admin_override) if admin_override else None,
        # Shown to staff as the account to share import spreadsheets with.
        GOOGLE_SERVICE_ACCOUNT_EMAIL=os.getenv("GOOGLE_SERVICE_ACCOUNT_EMAIL"),
        # How long an API key keeps working after its owner's last sign-in (api_keys.py).
        API_KEY_ROLE_MAX_AGE=int(os.getenv("API_KEY_ROLE_MAX_AGE") or DEFAULT_ROLE_MAX_AGE),
        # Proxies in front of Cloud Run, so failed API key attempts are counted per client (api_keys.py).
        TRUSTED_PROXY_HOPS=_trusted_proxy_hops(),
        # Cal 1 Card photo API (c1c_service.py), with the same setting names as
        # seating's. Development uses made-up photos unless MOCK_C1C=false.
        MOCK_C1C=is_dev and os.getenv("MOCK_C1C", "true").lower() == "true",
        C1C_API_DOMAIN=os.getenv("C1C_API_DOMAIN"),
        C1C_API_USERNAME=os.getenv("C1C_API_USERNAME"),
        C1C_API_PASSWORD=os.getenv("C1C_API_PASSWORD"),
        # How long, in seconds, the server keeps a C1C photo: 10 days by default,
        # since staff open each section about weekly (seating keeps them 90 days).
        # Restarting the server clears them sooner.
        C1C_PHOTO_CACHE_LIFE=int(os.getenv("C1C_PHOTO_CACHE_LIFE") or 3600 * 24 * 10),
        # Photos are saved as files in .cache, as in seating. Past 1,000 of them
        # (shared by all courses), the oldest are removed. On Cloud Run those files
        # are held in the instance's memory: at about 70 KB a photo, 1,000 take
        # about 70 MB. Browsers keep each photo for a week, so the cache is mostly
        # for photos several staff share, and for showing photos while C1C is down.
        CACHE_TYPE="FileSystemCache", CACHE_THRESHOLD=1000,
        CACHE_DIR=".cache",
        PERMANENT_SESSION_LIFETIME=7200,
        # The __Host- prefix makes browsers accept the cookie only from this site, over https, for
        # every path (#107). Development runs over http, where browsers refuse such a cookie.
        SESSION_COOKIE_NAME="session" if is_dev else "__Host-session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SECURE=not is_dev,
        SESSION_COOKIE_SAMESITE="Lax",
        # Sign-ins expire after login.DEFAULT_SIGN_IN_MAX_AGE, and Flask-Login's
        # remember cookie is no longer set. Any left in browsers are refused
        # (see login.sign_in_expired), and logging out deletes them; until
        # then they get the same protection as the session cookie.
        REMEMBER_COOKIE_SECURE=not is_dev,
        REMEMBER_COOKIE_SAMESITE="Lax",
    )
