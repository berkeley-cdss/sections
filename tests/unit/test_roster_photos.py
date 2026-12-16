"""Student photos from the Cal 1 Card API: who can see them, and when there are none."""

from unittest.mock import patch

import requests

from server import c1c_service
from server.cache import cache_key_photo, cache_store
from server.models import User, db
from tests.unit.support import CS61A, DATA8, CourseTestCase

PHOTO_URL = f"/offerings/{CS61A}/api/students/{{}}/photo"
# How a JPEG and a PNG start, as C1C would send them.
JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF"
PNG = b"\x89PNG\r\n\x1a\n\x00\x00"


class RosterPhotoTests(CourseTestCase):
    config = {"MOCK_C1C": True}

    def setUp(self):
        super().setUp()
        c1c_service.c1c_paused_until = 0.0
        c1c_service.c1c_failures = 0
        db.session.get(User, self.known_id).sid = "3030000000"
        db.session.commit()

    def assertPlaceholder(self, response):
        """No photo: sent to the placeholder, which an <img> loads, so it stops there."""
        self.assertEqual((response.status_code, response.headers["Location"]), (303, "/photo-placeholder.png"))
        self.assertEqual(response.headers["Cache-Control"], "private, max-age=3600")

    def assertTryLater(self, response, retry_after):
        """C1C couldn't say: an <img> fails to load it, so StudentPhoto.tsx tries again."""
        self.assertEqual((response.status_code, response.headers["Retry-After"]), (503, str(retry_after)))
        self.assertEqual(response.headers["Cache-Control"], "no-store")

    def test_staff_get_the_photo_and_shared_caches_may_not_keep_it(self):
        response = self.get(PHOTO_URL.format(self.known_id))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "image/svg+xml")
        self.assertEqual(response.headers["Cache-Control"], "private, max-age=604800")
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")

    def test_students_see_their_own_photo(self):
        self.sign_in(self.known)
        response = self.get(PHOTO_URL.format(self.known_id))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "image/svg+xml")

    def test_students_cannot_see_other_students_photos(self):
        classmate = User(email="classmate@test", name="Classmate", sid="3031111111")
        classmate.set_role(str(CS61A), is_staff=False)
        db.session.add(classmate)
        db.session.commit()
        self.sign_in(self.known)
        self.assertEqual(self.get(PHOTO_URL.format(classmate.id)).status_code, 403)

    def test_signed_out_requests_get_401(self):
        self.client.delete_cookie("session")
        self.assertEqual(self.get(PHOTO_URL.format(self.known_id)).status_code, 401)

    def test_no_photo_without_an_sid(self):
        db.session.get(User, self.known_id).sid = None
        db.session.commit()
        self.assertPlaceholder(self.get(PHOTO_URL.format(self.known_id)))

    def test_no_photo_for_an_sid_that_is_not_only_digits(self):
        self.use_real_c1c()
        db.session.get(User, self.known_id).sid = "../3030000000"
        db.session.commit()
        with patch("server.c1c_service.requests.get") as request:
            self.assertPlaceholder(self.get(PHOTO_URL.format(self.known_id)))
        request.assert_not_called()

    def test_no_photo_of_someone_outside_the_course(self):
        outsider = User(email="outsider@test", name="Outsider", sid="3039999999")
        outsider.set_role(str(DATA8), is_staff=False)
        db.session.add(outsider)
        db.session.commit()
        self.assertPlaceholder(self.get(PHOTO_URL.format(outsider.id)))

    def test_no_photos_without_c1c_settings(self):
        self.app.config["MOCK_C1C"] = False
        with patch("server.c1c_service.requests.get") as request:
            self.assertPlaceholder(self.get(PHOTO_URL.format(self.known_id)))
        request.assert_not_called()

    def use_real_c1c(self):
        self.app.config.update(MOCK_C1C=False, C1C_API_DOMAIN="https://c1c.test/",
                               C1C_API_USERNAME="user", C1C_API_PASSWORD="password",
                               C1C_PHOTO_CACHE_LIFE=60)

    def test_real_api_is_asked_as_seating_does(self):
        self.use_real_c1c()
        with patch("server.c1c_service.requests.get") as request:
            request.return_value.status_code = 200
            request.return_value.content = JPEG
            request.return_value.headers = {"Content-Type": "image/jpeg"}
            response = self.get(PHOTO_URL.format(self.known_id))
        self.assertEqual((response.status_code, response.mimetype, response.data),
                         (200, "image/jpeg", JPEG))
        request.assert_called_once_with(
            "https://c1c.test/c1c-api/v1/photo/3030000000", auth=("user", "password"), timeout=(3, 15))

    def test_c1c_is_not_asked_without_a_username_or_password(self):
        for missing_setting in ("C1C_API_USERNAME", "C1C_API_PASSWORD"):
            with self.subTest(missing_setting):
                self.use_real_c1c()
                self.app.config[missing_setting] = None
                with patch("server.c1c_service.requests.get") as request:
                    self.assertPlaceholder(self.get(PHOTO_URL.format(self.known_id)))
                request.assert_not_called()

    def test_c1c_is_skipped_and_asked_for_later_when_every_slot_is_still_in_use(self):
        self.use_real_c1c()
        for _ in range(c1c_service.MAX_C1C_CALLS):
            c1c_service.c1c_slots.acquire()
        try:
            with patch("server.c1c_service.requests.get") as request, \
                    patch("server.c1c_service.SLOT_WAIT", 0.01):
                self.assertTryLater(self.get(PHOTO_URL.format(self.known_id)), c1c_service.RETRY_WHEN_BUSY)
            request.assert_not_called()
        finally:
            for _ in range(c1c_service.MAX_C1C_CALLS):
                c1c_service.c1c_slots.release()

    @patch("server.c1c_service.FAILURES_BEFORE_PAUSE", 1)
    def test_c1c_is_skipped_for_a_minute_after_it_fails(self):
        self.use_real_c1c()
        with patch("server.c1c_service.requests.get") as request, \
                patch("server.c1c_service.time.monotonic") as clock:
            clock.return_value = 1000
            request.return_value.status_code = 500
            self.assertTryLater(self.get(PHOTO_URL.format(self.known_id)), 60)
            request.return_value.status_code = 200
            request.return_value.content = JPEG
            request.return_value.headers = {"Content-Type": "image/jpeg"}
            clock.return_value = 1000 + 30.5
            self.assertTryLater(self.get(PHOTO_URL.format(self.known_id)), 30)  # what's left, rounded up
            clock.return_value = 1000 + 59
            self.assertTryLater(self.get(PHOTO_URL.format(self.known_id)), 1)
            self.assertEqual(request.call_count, 1)
            clock.return_value = 1000 + 60
            self.assertEqual(self.get(PHOTO_URL.format(self.known_id)).data, JPEG)
        self.assertEqual(request.call_count, 2)

    @patch("server.c1c_service.FAILURES_BEFORE_PAUSE", 1)
    def test_c1c_errors_and_timeouts_ask_for_the_photo_again_after_the_pause(self):
        self.use_real_c1c()
        with patch("server.c1c_service.requests.get") as request:
            request.return_value.status_code = 500
            self.assertTryLater(self.get(PHOTO_URL.format(self.known_id)), 60)
            c1c_service.c1c_paused_until = 0.0  # end the 500's pause, so the timeout reaches C1C
            request.side_effect = requests.Timeout()
            self.assertTryLater(self.get(PHOTO_URL.format(self.known_id)), 60)

    def test_c1c_is_paused_only_after_several_failures_in_a_row(self):
        self.use_real_c1c()
        with patch("server.c1c_service.requests.get") as request:
            request.side_effect = requests.ReadTimeout()
            for _ in range(c1c_service.FAILURES_BEFORE_PAUSE - 1):
                self.assertTryLater(self.get(PHOTO_URL.format(self.known_id)), c1c_service.RETRY_AFTER_FAILURE)
            self.assertEqual(c1c_service.c1c_paused_until, 0.0)
            self.assertTryLater(self.get(PHOTO_URL.format(self.known_id)), 60)
            self.assertGreater(c1c_service.c1c_paused_until, 0.0)
            self.assertTryLater(self.get(PHOTO_URL.format(self.known_id)), 60)  # paused: C1C isn't asked
        self.assertEqual(request.call_count, c1c_service.FAILURES_BEFORE_PAUSE)

    def test_a_good_answer_from_c1c_ends_a_run_of_failures(self):
        self.use_real_c1c()
        for good_status in (200, 404):
            with self.subTest(good_status):
                cache_store.clear()
                c1c_service.c1c_failures = 0
                with patch("server.c1c_service.requests.get") as request:
                    request.return_value.status_code = 500
                    for _ in range(c1c_service.FAILURES_BEFORE_PAUSE - 1):
                        self.get(PHOTO_URL.format(self.known_id))
                    request.return_value.status_code = good_status
                    request.return_value.content = JPEG
                    self.get(PHOTO_URL.format(self.known_id))
                    cache_store.clear()
                    request.return_value.status_code = 500
                    for _ in range(c1c_service.FAILURES_BEFORE_PAUSE - 1):
                        self.assertTryLater(self.get(PHOTO_URL.format(self.known_id)),
                                            c1c_service.RETRY_AFTER_FAILURE)
                self.assertEqual(c1c_service.c1c_paused_until, 0.0)

    def test_c1c_is_asked_once_for_a_photo_shown_twice(self):
        self.use_real_c1c()
        with patch("server.c1c_service.requests.get") as request:
            request.return_value.status_code = 200
            request.return_value.content = JPEG
            request.return_value.headers = {"Content-Type": "image/jpeg"}
            self.get(PHOTO_URL.format(self.known_id))
            response = self.get(PHOTO_URL.format(self.known_id))
        self.assertEqual((response.status_code, response.mimetype, response.data),
                         (200, "image/jpeg", JPEG))
        request.assert_called_once()

    def test_c1c_is_asked_again_once_the_photo_is_older_than_its_cache_life(self):
        self.use_real_c1c()
        # cachelib's SimpleCache reads the clock through cachelib.simple.time.
        with patch("server.c1c_service.requests.get") as request, \
                patch("cachelib.simple.time") as clock:
            request.return_value.status_code = 200
            request.return_value.content = JPEG
            request.return_value.headers = {"Content-Type": "image/jpeg"}
            clock.return_value = 1000
            self.get(PHOTO_URL.format(self.known_id))
            clock.return_value = 1000 + 59
            self.get(PHOTO_URL.format(self.known_id))
            self.assertEqual(request.call_count, 1)
            clock.return_value = 1000 + 60  # C1C_PHOTO_CACHE_LIFE in use_real_c1c
            self.get(PHOTO_URL.format(self.known_id))
            self.assertEqual(request.call_count, 2)

    def test_c1c_is_asked_again_after_it_had_no_photo(self):
        self.use_real_c1c()
        with patch("server.c1c_service.requests.get") as request:
            request.return_value.status_code = 404
            self.assertPlaceholder(self.get(PHOTO_URL.format(self.known_id)))
            request.return_value.status_code = 200
            request.return_value.content = JPEG
            request.return_value.headers = {"Content-Type": "image/jpeg"}
            self.assertEqual(self.get(PHOTO_URL.format(self.known_id)).data, JPEG)
        self.assertEqual(request.call_count, 2)

    def test_an_empty_photo_from_c1c_is_asked_for_later_without_pausing_c1c(self):
        self.use_real_c1c()
        with patch("server.c1c_service.requests.get") as request, \
                self.assertLogs("sections.c1c", "INFO") as logs:
            request.return_value.status_code = 200
            request.return_value.content = b""
            for _ in range(c1c_service.FAILURES_BEFORE_PAUSE):
                self.assertTryLater(self.get(PHOTO_URL.format(self.known_id)), c1c_service.RETRY_AFTER_FAILURE)
        # Not paused: it may be about this student alone, so C1C is asked again.
        self.assertEqual(request.call_count, c1c_service.FAILURES_BEFORE_PAUSE)
        self.assertEqual(c1c_service.c1c_paused_until, 0.0)
        self.assertIsNone(cache_store.get(cache_key_photo("3030000000")))
        self.assertIn("c1c_photo empty", logs.output[-1])

    @patch("server.c1c_service.FAILURES_BEFORE_PAUSE", 1)
    def test_a_reply_from_c1c_that_is_not_a_photo_is_a_failure_and_is_not_cached(self):
        # An SVG can hold a script, so it isn't sent on from this site either,
        # even when C1C calls it a JPEG.
        for content_type, logged_type, body in (
                ("text/html", "text/html", b"<html>Server error</html>"),
                (None, "none", b"<html>Server error</html>"),
                ("image/svg+xml", "image/svg+xml", b"<svg><script>alert(1)</script></svg>"),
                ("image/jpeg", "image/jpeg", b"<svg><script>alert(1)</script></svg>")):
            with self.subTest(content_type, body=body):
                self.use_real_c1c()
                c1c_service.c1c_paused_until = 0.0
                with patch("server.c1c_service.requests.get") as request, \
                        self.assertLogs("sections.c1c", "INFO") as logs:
                    request.return_value.status_code = 200
                    request.return_value.content = body
                    request.return_value.headers = {"Content-Type": content_type} if content_type else {}
                    self.assertTryLater(self.get(PHOTO_URL.format(self.known_id)), 60)
                    self.assertTryLater(self.get(PHOTO_URL.format(self.known_id)), 60)
                request.assert_called_once()
                self.assertIsNone(cache_store.get(cache_key_photo("3030000000")))
                self.assertEqual(logs.records[-2].levelname, "WARNING")
                self.assertIn(f"c1c_photo not_image type={logged_type} ms=", logs.output[-2])

    def test_a_photo_is_kept_whatever_content_type_c1c_gives_it(self):
        for sent_type in ("application/octet-stream", "image/jpg", None):
            with self.subTest(sent_type):
                self.use_real_c1c()
                cache_store.clear()
                with patch("server.c1c_service.requests.get") as request:
                    request.return_value.status_code = 200
                    request.return_value.content = JPEG
                    request.return_value.headers = {"Content-Type": sent_type} if sent_type else {}
                    response = self.get(PHOTO_URL.format(self.known_id))
                self.assertEqual((response.status_code, response.mimetype, response.data),
                                 (200, "image/jpeg", JPEG))
                self.assertEqual(c1c_service.c1c_paused_until, 0.0)

    def test_photo_types_are_told_by_their_first_bytes(self):
        for photo, content_type in ((JPEG, "image/jpeg"), (PNG, "image/png"),
                                    (b"GIF89a...", "image/gif"), (b"GIF87a...", "image/gif"),
                                    (b"RIFF\x00\x00\x00\x00WEBPVP8 ", "image/webp"),
                                    (b"RIFF\x00\x00\x00\x00WAVEfmt ", None),
                                    (b"<svg/>", None), (b"\xff\xd8", None)):
            with self.subTest(photo):
                self.assertEqual(c1c_service.photo_type(photo), content_type)

    def test_a_photo_waits_briefly_for_a_free_c1c_slot(self):
        self.use_real_c1c()
        with patch("server.c1c_service.c1c_slots") as slots, \
                patch("server.c1c_service.requests.get") as request:
            slots.acquire.return_value = True
            request.return_value.status_code = 200
            request.return_value.content = JPEG
            self.assertEqual(self.get(PHOTO_URL.format(self.known_id)).data, JPEG)
        slots.acquire.assert_called_once_with(timeout=c1c_service.SLOT_WAIT)
        slots.release.assert_called_once()

    def test_photos_are_saved_to_the_cache_one_at_a_time(self):
        self.use_real_c1c()
        held = []
        real_set = cache_store.set

        def set_and_check(*args, **kwargs):
            held.append(c1c_service.cache_lock.locked())
            return real_set(*args, **kwargs)

        with patch("server.c1c_service.requests.get") as request, \
                patch.object(cache_store, "set", side_effect=set_and_check):
            request.return_value.status_code = 200
            request.return_value.content = JPEG
            request.return_value.headers = {"Content-Type": "image/jpeg"}
            self.get(PHOTO_URL.format(self.known_id))
        self.assertEqual(held, [True])
        self.assertFalse(c1c_service.cache_lock.locked())

    def test_a_png_photo_is_sent_as_a_png(self):
        self.use_real_c1c()
        with patch("server.c1c_service.requests.get") as request:
            request.return_value.status_code = 200
            request.return_value.content = PNG
            request.return_value.headers = {"Content-Type": "image/png"}
            first_response = self.get(PHOTO_URL.format(self.known_id))
            cached_response = self.get(PHOTO_URL.format(self.known_id))
        request.assert_called_once()
        for response in (first_response, cached_response):
            self.assertEqual((response.status_code, response.mimetype, response.data),
                             (200, "image/png", PNG))

    def test_made_up_photos_are_not_cached(self):
        self.assertEqual(self.get(PHOTO_URL.format(self.known_id)).status_code, 200)
        self.assertIsNone(cache_store.get(cache_key_photo("3030000000")))

    def test_each_c1c_call_is_logged_with_its_status_and_time(self):
        self.use_real_c1c()
        with patch("server.c1c_service.requests.get") as request, \
                self.assertLogs("sections.c1c", "INFO") as logs:
            request.return_value.status_code = 404
            self.get(PHOTO_URL.format(self.known_id))
            request.return_value.status_code = 200
            request.return_value.content = JPEG
            request.return_value.headers = {"Content-Type": "image/jpeg"}
            self.get(PHOTO_URL.format(self.known_id))
        self.assertEqual([record.levelname for record in logs.records], ["INFO", "INFO"])
        self.assertRegex(logs.output[0], r"c1c_photo status=404 ms=\d+\.\d$")
        self.assertRegex(logs.output[1], r"c1c_photo status=200 ms=\d+\.\d$")

    def test_cached_photos_are_not_logged(self):
        self.use_real_c1c()
        with patch("server.c1c_service.requests.get") as request:
            request.return_value.status_code = 200
            request.return_value.content = JPEG
            request.return_value.headers = {"Content-Type": "image/jpeg"}
            self.get(PHOTO_URL.format(self.known_id))
            with self.assertNoLogs("sections.c1c"):
                self.get(PHOTO_URL.format(self.known_id))

    @patch("server.c1c_service.FAILURES_BEFORE_PAUSE", 1)
    def test_c1c_problems_are_logged_as_warnings_without_the_sid(self):
        self.use_real_c1c()
        with patch("server.c1c_service.requests.get") as request, \
                self.assertLogs("sections.c1c", "INFO") as logs:
            # What C1C answers from an address it hasn't allowlisted.
            request.return_value.status_code = 401
            self.get(PHOTO_URL.format(self.known_id))
            c1c_service.c1c_paused_until = 0.0  # end the 401's pause, so the timeout reaches C1C
            # requests' own error messages include the URL, and so the SID.
            request.side_effect = requests.ReadTimeout("/c1c-api/v1/photo/3030000000 timed out")
            self.get(PHOTO_URL.format(self.known_id))
        self.assertEqual([record.levelname for record in logs.records], ["WARNING"] * 4)
        self.assertIn("c1c_photo status=401 ms=", logs.output[0])
        self.assertIn("c1c_paused seconds=60", logs.output[1])
        self.assertIn("c1c_photo error=ReadTimeout ms=", logs.output[2])
        self.assertNotIn("3030000000", "\n".join(logs.output))
