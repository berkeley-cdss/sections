import functools
import os

from flask import Flask, Response, request
from flask_compress import Compress
from flask_migrate import Migrate
from jinja2 import ChoiceLoader, FileSystemLoader
from werkzeug.middleware.proxy_fix import ProxyFix

from server.cache import cache_store
from server.config import load_config
from server.cross_origin import refuse_cross_origin_requests
from server.dev_login import create_dev_login_page
from server.errors import register_error_handlers
from server.offerings import create_offering_pages
from server.login import create_login_client
from server.models import db
from server.schema_check import check_schema_before_requests
from server.security_headers import add_security_headers
from server.sentry import init_sentry
from server.state import create_state_client

SERVER_DIR = os.path.dirname(os.path.abspath(__file__))
TEMPLATES_DIR = os.path.join(SERVER_DIR, "templates")
# Schema changes are Alembic migrations here; `flask db upgrade` applies them.
MIGRATIONS_DIR = os.path.join(SERVER_DIR, "migrations")
# How long browsers keep the React build's files (see cache_build_files): a year.
BUILD_FILE_MAX_AGE = 365 * 24 * 60 * 60


def create_app(test_config: dict | None = None) -> Flask:
    """The Sections app, configured from the environment (see config.py), or
    from ``test_config`` alone in tests."""
    app = Flask(
        __name__, static_url_path="", static_folder="static", template_folder="static"
    )
    app.url_map.strict_slashes = False
    # Offering pages are the React build in static/; server-rendered pages live in templates/.
    # static/ is searched first, so templates/ must not reuse the build's names (hence landing.html,
    # not index.html). Name templates *.html so that Flask autoescapes them.
    app.jinja_loader = ChoiceLoader([app.jinja_loader, FileSystemLoader(TEMPLATES_DIR)])
    # Cloud Run terminates TLS, so trust its X-Forwarded-Proto for external URLs.
    # Not X-Forwarded-Host: Cloud Run passes the requested Host through, and it
    # doesn't overwrite X-Forwarded-Host, so that header is whatever the client sent.
    app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1)

    if test_config is None:
        load_config(app)
    else:
        app.config.update(test_config)
    init_sentry(app)
    db.init_app(app)
    # Compresses responses for browsers that accept it: the React build's script, about 1.3 MB,
    # goes out at about 240 KB, and the course pages' JSON shrinks as much. Through compress_response
    # rather than Compress's own after_request, which compresses responses it shouldn't.
    app.config["COMPRESS_REGISTER"] = False
    compress = Compress(app)

    # First, so it runs after the other after_request functions (Flask runs them in the reverse of
    # the order they were added), on the response as they leave it.
    app.after_request(functools.partial(compress_response, compress))

    cache_store.init_app(app)
    # Before the other before_request hooks, so a forged post reaches no view. (The /offerings/<id>/
    # blueprint still looks up the offering first, and the schema check runs before that: URL
    # preprocessors run before these hooks.)
    refuse_cross_origin_requests(app)
    Migrate(app, db, directory=MIGRATIONS_DIR)
    create_state_client(app)
    create_login_client(app)
    create_dev_login_page(app)
    create_offering_pages(app)
    add_security_headers(app)
    register_error_handlers(app)
    # Test apps build their tables with create_all rather than migrations, so
    # their databases have no migration to check. test_schema_check tests it.
    if test_config is None:
        check_schema_before_requests(app, MIGRATIONS_DIR)

    # Registered after compress_response, so it runs before it.
    @app.after_request
    def close_streamed_files(response):
        # Compressing replaces a streamed response's body (the file, for a static file) with its
        # compressed chunks, so closing the response would no longer close the file.
        if response.is_streamed and hasattr(response.response, "close"):
            response.call_on_close(response.response.close)
        return response

    @app.after_request
    def cache_build_files(response):
        # The React build's files under /static/ have a hash of their contents in their names, and
        # a new build's have new names, so browsers may keep them without asking again. "private":
        # a signed-in user's responses carry their session cookie (Flask refreshes it on each
        # response), which no shared cache should store.
        if request.path.startswith("/static/") and response.status_code in (200, 304):
            response.headers["Cache-Control"] = f"private, max-age={BUILD_FILE_MAX_AGE}, immutable"
        return response

    @app.route("/health")
    def health():
        return "ok"

    return app


def compress_response(compress: Compress, response: Response) -> Response:
    """``response``, compressed if the browser accepts it and it should be."""
    # Not part of a file (a 206, for a Range request): its Content-Range counts the file's bytes,
    # so compressing it would send bytes that don't match. Nor an answer to HEAD, whose
    # Content-Length should give the file's size, not a compressed empty body's. So HEAD doesn't
    # show the Content-Encoding and ETag a GET would; HTTP allows that, and nothing here sends HEAD
    # for these files.
    if response.status_code == 206 or request.method == "HEAD":
        # The same URL's other responses are compressed or not by Accept-Encoding.
        response.vary.add("Accept-Encoding")
        return response
    response = compress.after_request(response)
    if "Content-Encoding" in response.headers:
        # A range of the compressed body isn't a range of the file, which is what a Range request
        # gets (above).
        response.headers.pop("Accept-Ranges", None)
    return response
