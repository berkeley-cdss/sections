"""Responses are compressed for browsers that accept it, and browsers keep the
React build's files, whose names change with each build, without asking again."""

import gzip
import os
import shutil
import tempfile
import time
from compression import zstd

import brotli

from server.application import BUILD_FILE_MAX_AGE
from server.models import Section, db
from tests.unit.support import AppTestCase, CourseTestCase, lab

SCRIPT = b"console.log('Sections');\n" * 200
KEEP = f"private, max-age={BUILD_FILE_MAX_AGE}, immutable"
# What Chrome and Firefox send. Static files are streamed, which flask-compress
# compresses with zstd, Brotli or deflate, not gzip.
BROWSER = {"Accept-Encoding": "gzip, deflate, br, zstd"}
DECOMPRESS = {"zstd": zstd.decompress, "br": brotli.decompress, "gzip": gzip.decompress}


def decompressed(response):
    """The response's body, as the browser that asked for it reads it."""
    return DECOMPRESS[response.headers["Content-Encoding"]](response.data)


class StaticFileTests(AppTestCase):
    def setUp(self):
        super().setUp()
        # A build of our own, so the tests don't need `yarn build`.
        self.build = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.build, "static"))
        with open(os.path.join(self.build, "static", "index-abc123.js"), "wb") as script:
            script.write(SCRIPT)
        self.app.static_folder = self.build

    def get(self, path, **kwargs):
        # Closed, as the server closes it once it's sent, which closes the file.
        response = super().get(path, **kwargs)
        self.addCleanup(response.close)
        return response

    def tearDown(self):
        shutil.rmtree(self.build)
        super().tearDown()

    def test_build_files_are_compressed(self):
        for encoding in ("zstd", "br"):
            with self.subTest(encoding):
                response = self.get("/static/index-abc123.js", headers={"Accept-Encoding": encoding})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers["Content-Encoding"], encoding)
                self.assertIn("Accept-Encoding", response.headers["Vary"])
                self.assertLess(len(response.data), len(SCRIPT) / 10)
                # Its bytes aren't the file's, so it doesn't offer ranges of them.
                self.assertNotIn("Accept-Ranges", response.headers)
                self.assertEqual(decompressed(response), SCRIPT)

    def test_build_files_are_sent_as_is_to_browsers_that_dont_accept_compression(self):
        response = self.get("/static/index-abc123.js")
        self.assertNotIn("Content-Encoding", response.headers)
        self.assertEqual(response.headers["Accept-Ranges"], "bytes")
        self.assertEqual(response.data, SCRIPT)

    def test_browsers_keep_build_files(self):
        response = self.get("/static/index-abc123.js", headers=BROWSER)
        self.assertEqual(response.headers["Cache-Control"], KEEP)
        # Asking again whether it changed (e.g. on a reload) doesn't take that away.
        again = self.get("/static/index-abc123.js",
                         headers={**BROWSER, "If-None-Match": response.headers["ETag"]})
        self.assertEqual(again.status_code, 304)
        self.assertEqual(again.headers["Cache-Control"], KEEP)

    def test_signed_in_users_build_files_arent_kept_by_shared_caches(self):
        # Flask sends the session cookie with each response to a signed-in user.
        with self.client.session_transaction() as browser:
            browser["_user_id"] = "user-1"
            browser["signed_in_at"] = time.time()
            browser.permanent = True
        response = self.get("/static/index-abc123.js")
        self.assertIn("Set-Cookie", response.headers)
        self.assertTrue(response.headers["Cache-Control"].startswith("private,"))

    def test_part_of_a_build_file_is_sent_as_is(self):
        # e.g. a download manager resuming: Content-Range counts the file's own bytes
        response = self.get("/static/index-abc123.js", headers={**BROWSER, "Range": "bytes=1000-"})
        self.assertEqual(response.status_code, 206)
        self.assertNotIn("Content-Encoding", response.headers)
        self.assertEqual(response.headers["Content-Range"], f"bytes 1000-{len(SCRIPT) - 1}/{len(SCRIPT)}")
        self.assertEqual(response.data, SCRIPT[1000:])
        self.assertIn("Accept-Encoding", response.headers["Vary"])
        self.assertNotIn("immutable", response.headers.get("Cache-Control", ""))

    def test_head_gives_the_files_size(self):
        response = self.client.head("/static/index-abc123.js", headers=BROWSER)
        self.addCleanup(response.close)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("Content-Encoding", response.headers)
        self.assertEqual(response.headers["Content-Length"], str(len(SCRIPT)))
        self.assertIn("Accept-Encoding", response.headers["Vary"])

    def test_missing_build_files_arent_kept(self):
        # e.g. an old build's script, asked for by a page loaded before a deploy
        response = self.get("/static/index-old.js")
        self.assertEqual(response.status_code, 404)
        self.assertNotIn("immutable", response.headers.get("Cache-Control", ""))

    def test_other_pages_arent_kept(self):
        response = self.get("/health")
        self.assertNotIn("immutable", response.headers.get("Cache-Control", ""))


class CompressedApiTests(CourseTestCase):
    def test_course_api_responses_are_compressed(self):
        # Enough sections that the answer is worth compressing (over 500 bytes).
        db.session.add_all(lab("cs61a", location=f"Room {i}") for i in range(10))
        db.session.commit()
        response = self.post("/offerings/101/api/refresh_state", json={}, headers=BROWSER)
        # Not streamed, so any of the encodings the browser accepts.
        self.assertIn(response.headers["Content-Encoding"], DECOMPRESS)
        self.assertNotIn("Cache-Control", response.headers)
        body = decompressed(response)
        self.assertIn(b'"success":true', body.replace(b" ", b""))
        self.assertIn(b"\"location\":\"Room 9\"", body)
