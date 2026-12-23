#!/usr/bin/env python3
"""Load test a Sections deployment as one course's students, through the API.

Each virtual student loads the course page (refresh_state, which every page
load fetches) every few seconds. With --enroll, they also join one of a few
busy sections and leave it again, as happens when self-enrollment opens. A
student only joins a type of section (Discussion, Lab, ...) they aren't in,
and leaves only if they got in, so every student ends where they started. Each
student is used by one thread only. Still, --enroll changes enrollments while
it runs, so use it only where that's acceptable, such as test data.

Needs an API key for the course (Admin page, API Keys), in SECTIONS_API_KEY.
The key runs each request as a student of the course, by email (docs/api.md).
Every request is also recorded as a use of the key, a small extra write.

Example, from the repository root (add --enroll only for a course nobody is
using, such as a test copy):

    SECTIONS_API_KEY=... python3 scripts/load-test.py \\
        --url https://<deployment> --course <canvas course id> --users 100 --duration 120

Ctrl-C stops it early: each student finishes what it's doing (so a join is
undone) and the report is printed. Press it again to quit at once.
"""
import argparse
import csv
import io
import os
import random
import statistics
import sys
import threading
import time
from collections import defaultdict

import requests


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", required=True, help="the deployment, e.g. https://sections.berkeley.edu (production's run.app URL is closed to the internet)")
    parser.add_argument("--course", required=True, help="the course's Canvas ID")
    parser.add_argument("--users", type=int, default=50, help="virtual students at once (default 50)")
    parser.add_argument("--duration", type=int, default=60, help="seconds, after ramping up (default 60)")
    parser.add_argument("--ramp", type=int, default=20, help="seconds to start every user over (default 20)")
    parser.add_argument("--think", type=float, default=2.0,
                        help="average seconds a student waits between requests (default 2)")
    parser.add_argument("--timeout", type=float, default=60,
                        help="seconds to wait for a page load or join before counting an error "
                             "(default 60); undoing a join always waits up to 60")
    parser.add_argument("--enroll", action="store_true",
                        help="also join and leave sections (changes enrollments: trial data only)")
    parser.add_argument("--hot-sections", type=int, default=3,
                        help="with --enroll, how many sections everyone tries to join (default 3)")
    args = parser.parse_args()
    if args.users < 1 or args.duration < 0 or args.ramp < 0 or args.think < 0 or args.hot_sections < 1:
        parser.error("--users and --hot-sections must be at least 1, and times can't be negative.")
    return args


class Results:
    """Latency and outcome of every request, by API function."""

    def __init__(self):
        self.lock = threading.Lock()
        self.latency = defaultdict(list)
        self.outcomes = defaultdict(lambda: defaultdict(int))
        self.errors = defaultdict(int)
        self.refusals = defaultdict(int)
        self.finished_at = []
        # Students who joined a section but whose leave failed: still in it.
        self.stranded = []

    def add(self, function, seconds, outcome, error=None):
        with self.lock:
            self.finished_at.append(time.time())
            self.latency[function].append(seconds)
            self.outcomes[function][outcome] += 1
            if error and outcome == "error":
                self.errors[f"{function}: {error}"[:200]] += 1
            elif error:
                self.refusals[f"{function}: {error}"[:200]] += 1


def call(session, base, key, function, email=None, args=None, results=None, timeout=60):
    """Calls an API function as `email` (or the key's owner).

    Returns (outcome, data): outcome is "ok" (data is the function's), "refused"
    (the function said no), or "error" (no answer, or a failed request: the
    function may or may not have run)."""
    body = {"args": args or {}}
    if email:
        body["email"] = email
    started = time.perf_counter()
    try:
        response = session.post(base + function, json=body, timeout=timeout,
                                headers={"Authorization": f"Bearer {key}"})
        seconds = time.perf_counter() - started
        if response.status_code != 200:
            outcome, error, data = "error", f"HTTP {response.status_code}", None
        else:
            reply = response.json()
            if not isinstance(reply, dict) or "success" not in reply:
                outcome, error, data = "error", "unexpected reply", None
            elif reply["success"]:
                outcome, error, data = "ok", None, reply.get("data")
            else:
                # The function refused (say, a full section): a normal answer, not a failure.
                outcome, error, data = "refused", reply.get("message"), None
    except (requests.RequestException, ValueError) as exc:
        seconds = time.perf_counter() - started
        outcome, error, data = "error", type(exc).__name__, None
    if results:
        results.add(function, seconds, outcome, error)
    elif outcome != "ok":
        sys.exit(f"{function} failed during setup ({outcome}: {error}). Check --url, --course and the key.")
    return outcome, data


def enrolled_in(session, base, key, email, section_id):
    """Whether the student is in the section: True, False, or None if unknown."""
    outcome, state = call(session, base, key, "refresh_state", email)
    if outcome != "ok":
        return None
    return any(section["id"] == section_id for section in state.get("enrolledSections") or [])


def undo_join(session, base, key, email, section_id, results):
    """Takes the student back out of the section, or lists them as stranded."""
    target = {"target_section_id": section_id}
    for _ in range(3):
        outcome, _ = call(session, base, key, "leave_section", email, target, results)
        if outcome == "ok":
            return
        # A failed leave may still have happened: check before trying again.
        if enrolled_in(session, base, key, email, section_id) is False:
            return
    results.stranded.append((email, section_id))


def student(base, key, emails, hot, args, deadline, stop, results):
    """One thread, acting as its own students (no other thread uses them)."""
    session = requests.Session()
    while time.time() < deadline and not stop.is_set():
        email = random.choice(emails)
        outcome, state = call(session, base, key, "refresh_state", email, results=results,
                              timeout=args.timeout)
        if args.enroll and hot and outcome == "ok":
            # Only a type they aren't in: joining would otherwise move them out
            # of their own section, and leaving wouldn't put them back.
            types_in = {section["name"] for section in state.get("enrolledSections") or []}
            choices = [section for section in hot if section["name"] not in types_in]
            if choices:
                section_id = random.choice(choices)["id"]
                outcome, _ = call(session, base, key, "join_section", email,
                                  {"target_section_id": section_id}, results, timeout=args.timeout)
                # An error (a timeout, a reset connection) may come after the
                # join committed, so check rather than assume it didn't.
                if outcome == "ok" or (outcome == "error" and
                                       enrolled_in(session, base, key, email, section_id) is not False):
                    undo_join(session, base, key, email, section_id, results)
        # Think time varies, so students don't all arrive in lockstep.
        stop.wait(random.uniform(0, 2 * args.think))


def percentile(values, fraction):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(fraction * len(ordered)))]


def report(results, elapsed, steady_from):
    total = sum(len(v) for v in results.latency.values())
    steady = sum(1 for t in results.finished_at if t >= steady_from)
    steady_seconds = max(time.time() - steady_from, 1e-9)
    print(f"\n{total} requests in {elapsed:.0f}s; {steady / steady_seconds:.1f} per second "
          f"once every student had started\n")
    print(f"{'function':16} {'count':>6} {'ok':>6} {'refused':>7} {'errors':>6}"
          f" {'p50 ms':>7} {'p95 ms':>7} {'p99 ms':>7} {'max ms':>7}")
    for function, values in sorted(results.latency.items()):
        o = results.outcomes[function]
        ms = [v * 1000 for v in values]
        print(f"{function:16} {len(values):6} {o['ok']:6} {o['refused']:7} {o['error']:6}"
              f" {statistics.median(ms):7.0f} {percentile(ms, .95):7.0f}"
              f" {percentile(ms, .99):7.0f} {max(ms):7.0f}")
    if results.stranded:
        print(f"\n{len(results.stranded)} students joined a section but couldn't leave it, so are still in it:")
        for email, section in results.stranded:
            print(f"  {email} in section {section}")
    if results.refusals:
        print("\nRefusals (the function said no, as it would to a student):")
        for refusal, count in sorted(results.refusals.items(), key=lambda item: -item[1])[:10]:
            print(f"  {count:5}  {refusal}")
    if results.errors:
        print("\nErrors:")
        for error, count in sorted(results.errors.items(), key=lambda item: -item[1]):
            print(f"  {count:5}  {error}")


def main():
    args = parse_args()
    key = os.environ.get("SECTIONS_API_KEY") or sys.exit("Set SECTIONS_API_KEY to an API key for the course.")
    base = f"{args.url.rstrip('/')}/offerings/{args.course}/api/sudo/"
    session = requests.Session()

    # Setup, as the key's owner: the course's students and its sections.
    _, exported = call(session, base, key, "export_students")
    rows = csv.DictReader(io.StringIO(exported["custom"]["students"]))
    # The export guards against spreadsheet formulas by putting "'" before a
    # cell starting with =, +, - or @; take it off again.
    emails = [row["Email"][1:] if row["Email"][:2] in ("'=", "'+", "'-", "'@") else row["Email"]
              for row in rows]
    if not emails:
        sys.exit("The course has no students to act as.")
    _, state = call(session, base, key, "refresh_state")
    # Only sections students may join and leave again (the course's "join" and
    # "change" settings for Lab, Discussion and Tutoring), so each join can be
    # undone, and that have a free seat.
    config = state.get("config") or {}

    def allowed(section):
        if section["name"] not in ("Lab", "Discussion", "Tutoring"):
            return True
        return (config.get(f"canStudentsJoin{section['name']}", True)
                and config.get(f"canStudentsChange{section['name']}", True))

    joinable = [s for s in state.get("sections") or []
                if s.get("canSelfEnroll") and not s.get("needsEnrollmentCode") and allowed(s)
                and (s.get("capacity") or 0) > (s.get("enrollmentCount") or 0)]
    hot = random.sample(joinable, min(args.hot_sections, len(joinable)))
    print(f"{len(emails)} students, {len(joinable)} sections they can join and leave"
          + (f"; joining {[(s['id'], s['name']) for s in hot]}" if args.enroll else ""))
    if args.enroll and not hot:
        print("No section allows self-enrollment, so --enroll only loads pages.")

    if args.users > len(emails):
        sys.exit(f"--users can be at most {len(emails)}, the course's students: each thread acts as its own.")
    random.shuffle(emails)
    results = Results()
    stop = threading.Event()
    started = time.time()
    deadline = started + args.ramp + args.duration
    threads = []
    try:
        for i in range(args.users):
            thread = threading.Thread(target=student, daemon=True,
                                      args=(base, key, emails[i::args.users], hot, args, deadline, stop, results))
            thread.start()
            threads.append(thread)
            if stop.wait(args.ramp / args.users):
                break
        print(f"{len(threads)} students started; running until "
              f"{time.strftime('%H:%M:%S', time.localtime(deadline))}. Ctrl-C stops early.")
        for thread in threads:
            while thread.is_alive():
                thread.join(0.5)
    except KeyboardInterrupt:
        # Let each student finish its join and leave, so none is left enrolled.
        print("\nStopping: students are finishing what they're doing...")
        stop.set()
        for thread in threads:
            thread.join()
    report(results, time.time() - started, started + args.ramp)


if __name__ == "__main__":
    main()
