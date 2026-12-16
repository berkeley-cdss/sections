"""Student photos from the Cal 1 Card office's API (C1C), for roster photos.

Works like seating's server/services/c1c/__init__.py, which has used this API
since 2024, and its settings have the same names. C1C only answers requests from
allowlisted addresses. In production they leave from the fixed address of the
project's Cloud NAT, which C1C allowlists, so anywhere else C1C turns them away.
"""

import logging
import math
import re
import sys
import threading
import time

import requests
from flask import current_app

from server.cache import cache_key_photo, cache_store

# Seconds to wait for C1C: up to 3 to connect, then up to 5 for each wait for
# data (seating waits 10 for each). A page asks for every photo at once, so a
# slow C1C mustn't hold the server's threads for long; the roster shows the
# placeholder instead.
TIMEOUT = (3, 5)

# At most this many C1C calls run at once, so a slow C1C can't take all of
# gunicorn's threads (GUNICORN_THREADS in the Dockerfile, 8): keep it below that.
# A photo that finds no free slot shows the placeholder instead of waiting.
MAX_C1C_CALLS = 4
c1c_slots = threading.BoundedSemaphore(MAX_C1C_CALLS)

# After C1C fails, photos skip it for this many seconds and show the placeholder.
PAUSE_AFTER_FAILURE = 60
# The time.monotonic() at which C1C may be asked again.
c1c_paused_until = 0.0

# Seconds a photo waits for a free C1C slot. A page asks for all its photos at
# once, and a C1C call takes about 0.3 seconds, so a short wait lets most of them
# through instead of sending them back to the browser, whose retries are few.
SLOT_WAIT = 1

# Seconds a photo that found every C1C slot in use should wait before asking again.
RETRY_WHEN_BUSY = 5

# How each kept image type's file starts. C1C sends JPEGs (as image/jpeg). The
# type is taken from the bytes, not C1C's Content-Type, so an odd header can't
# lose a photo, and anything else, like SVG (which can hold a script) or an error
# page, is never sent on from this site.
PHOTO_SIGNATURES = (
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)

# Saves one photo at a time. cachelib's FileSystemCache counts its files in a
# file it reads and then rewrites, with no lock, so photos saved at once by
# gunicorn's threads could lose count, and the cache could outgrow CACHE_THRESHOLD.
cache_lock = threading.Lock()


class TryLater(Exception):
    """C1C was busy, paused or failing, so it's unknown whether the student
    has a photo: ask again in ``retry_after`` seconds. Unlike None ("no photo"),
    the browser keeps retrying."""

    def __init__(self, retry_after: int):
        super().__init__(f"try again in {retry_after} seconds")
        self.retry_after = retry_after


# One line per call to C1C: its status (or error) and how long it took. Its own
# handler at INFO, like audit_log in api_keys.py, because the app's logger drops
# INFO lines outside debug mode. Never logs the SID.
c1c_log = logging.getLogger("sections.c1c")
if not c1c_log.handlers:
    _handler = logging.StreamHandler(sys.stderr)
    _handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    c1c_log.addHandler(_handler)
    c1c_log.setLevel(logging.INFO)
    c1c_log.propagate = False


# Input: sid, a student's ID number.
# Output: (image bytes, content type), or None if there's no photo.
# Description: Development uses a made-up picture (fake_photo) unless MOCK_C1C=false.
# Real photos are kept in cache_store with their content type, so reloads skip C1C.
# With no C1C settings there's no photo. Raises TryLater if C1C fails, is paused
# or is busy, since then the student may still have one.
def get_photo(sid: str) -> tuple[bytes, str] | None:
    # As in seating: the SID goes into C1C's URL, so anything but digits (like
    # "../") could send the request to a different C1C address.
    if not re.fullmatch(r"[0-9]+", sid):
        return None
    config = current_app.config
    if config.get("MOCK_C1C"):
        return fake_photo(sid)
    if not config.get("C1C_API_DOMAIN") or not config.get("C1C_API_USERNAME") or not config.get("C1C_API_PASSWORD"):
        return None
    cached_photo = cache_store.get(cache_key_photo(sid))
    if cached_photo is not None:
        return cached_photo
    # Skip C1C while it's paused after a failure, or when MAX_C1C_CALLS calls are
    # already running after waiting SLOT_WAIT for one, rather than hold this
    # thread for long.
    paused_for = c1c_paused_until - time.monotonic()
    if paused_for > 0:
        raise TryLater(math.ceil(paused_for))
    if not c1c_slots.acquire(timeout=SLOT_WAIT):
        raise TryLater(RETRY_WHEN_BUSY)
    try:
        photo = ask_c1c(sid)
    finally:
        c1c_slots.release()
    if photo is None:
        return None
    with cache_lock:
        cache_store.set(cache_key_photo(sid), photo, timeout=config["C1C_PHOTO_CACHE_LIFE"])
    return photo


# Input: sid, a student's ID number.
# Output: (photo bytes, its type, from photo_type), or None if C1C has no photo (404).
# Description: Asks C1C once, and logs its status (or error) and how long it
# took. After an error, a status other than 200 or 404, or a 200 that isn't a
# photo (like an error page from a gateway in front of C1C), pauses C1C and
# raises TryLater: the student may still have a photo. An empty 200 raises
# TryLater without pausing, since it may be about this student alone.
def ask_c1c(sid: str) -> tuple[bytes, str] | None:
    config = current_app.config
    started_at = time.perf_counter()
    try:
        response = requests.get(
            config["C1C_API_DOMAIN"].rstrip("/") + f"/c1c-api/v1/photo/{sid}",
            auth=(config["C1C_API_USERNAME"], config["C1C_API_PASSWORD"]),
            timeout=TIMEOUT,
        )
    except requests.RequestException as error:
        elapsed_ms = (time.perf_counter() - started_at) * 1000
        # Only the error's type (like ReadTimeout): its message has the URL, which has the SID.
        c1c_log.warning("c1c_photo error=%s ms=%.1f", type(error).__name__, elapsed_ms)
        pause_c1c()
        raise TryLater(PAUSE_AFTER_FAILURE)
    elapsed_ms = (time.perf_counter() - started_at) * 1000
    # 200 is a photo and 404 (we expect) a student without one; others need a look.
    level = logging.INFO if response.status_code in (200, 404) else logging.WARNING
    c1c_log.log(level, "c1c_photo status=%d ms=%.1f", response.status_code, elapsed_ms)
    if response.status_code not in (200, 404):
        pause_c1c()
        raise TryLater(PAUSE_AFTER_FAILURE)
    if response.status_code != 200:
        return None
    if not response.content:
        c1c_log.warning("c1c_photo empty status=200 ms=%.1f", elapsed_ms)
        raise TryLater(PAUSE_AFTER_FAILURE)
    # C1C, or a gateway in front of it, can answer 200 with an HTML or JSON error
    # page; don't keep that as the student's photo.
    content_type = photo_type(response.content)
    if content_type is None:
        sent_type = response.headers.get("Content-Type", "").split(";")[0].strip()
        c1c_log.warning("c1c_photo not_image type=%s ms=%.1f", sent_type or "none", elapsed_ms)
        pause_c1c()
        raise TryLater(PAUSE_AFTER_FAILURE)
    return response.content, content_type


# Input: photo, the bytes C1C sent.
# Output: its type (like "image/jpeg") if it's a JPEG, PNG, GIF or WebP, or None.
def photo_type(photo: bytes) -> str | None:
    for signature, content_type in PHOTO_SIGNATURES:
        if photo.startswith(signature):
            return content_type
    if photo[:4] == b"RIFF" and photo[8:12] == b"WEBP":
        return "image/webp"
    return None


# Input/Output: none; sets c1c_paused_until.
# Description: Called when C1C fails or answers with an error status. Photos
# skip C1C for the next PAUSE_AFTER_FAILURE seconds, then C1C is tried again.
def pause_c1c():
    global c1c_paused_until
    c1c_paused_until = time.monotonic() + PAUSE_AFTER_FAILURE
    c1c_log.warning("c1c_paused seconds=%d", PAUSE_AFTER_FAILURE)


# Input: sid, a student's ID number.
# Output: (SVG bytes, "image/svg+xml"), a plain head-and-shoulders drawing.
# Description: Stands in for a real photo in development and tests. The
# background color comes from the SID, so different students look different.
def fake_photo(sid: str) -> tuple[bytes, str]:
    hue = sum(map(ord, sid)) * 47 % 360
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 96 96">'
        f'<rect width="96" height="96" fill="hsl({hue} 45% 70%)"/>'
        '<circle cx="48" cy="38" r="18" fill="#fff"/>'
        '<ellipse cx="48" cy="92" rx="32" ry="28" fill="#fff"/>'
        "</svg>"
    )
    return svg.encode(), "image/svg+xml"
