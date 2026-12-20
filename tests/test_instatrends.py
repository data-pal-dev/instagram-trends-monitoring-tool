#!/usr/bin/env python3
"""Offline test suite for scripts/instatrends.py (stdlib unittest only).

Uses a local fake Datapal HTTP server, so no network is needed.
Run: python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import ast
import copy
import io
import json
import os
import re
import sys
import tempfile
import threading
import unittest
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import instatrends  # noqa: E402

SECRET_KEY = "test-secret-key-123"
NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
MANAGED_ENV = (
    "DATAPAL_API_KEY",
    "DATAPAL_API_URL",
    "INSTATRENDS_POLL_INTERVAL",
    "INSTATRENDS_POLL_TIMEOUT",
)


def iso_at(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def make_reel(
    hashtag: str,
    index: int,
    engagement: int,
    shortcode: str | None = None,
    posted_at: str | None = None,
) -> dict:
    likes = int(engagement * 0.8)
    comments = int(engagement * 0.15)
    shares = max(0, engagement - likes - comments)
    code = shortcode or f"{hashtag}{index:02d}"
    reel = {
        "shortcode": code,
        "url": f"https://www.instagram.com/reel/{code}/",
        "caption": f"{hashtag} reel {index}",
        "author": {"username": f"creator_{hashtag}"},
        "stats": {"likeCount": likes, "commentCount": comments, "shareCount": shares},
        "listing": {"position": index},
    }
    if posted_at is not None:
        reel["postedAt"] = posted_at
    return reel


def make_reels(
    hashtag: str,
    engagements: list[int],
    fresh_indexes: set[int] | None = None,
    fresh_at: str | None = None,
) -> list[dict]:
    fresh_indexes = fresh_indexes or set()
    return [
        make_reel(
            hashtag,
            index,
            value,
            posted_at=fresh_at if index in fresh_indexes else None,
        )
        for index, value in enumerate(engagements)
    ]


def ok_result(reels: list[dict]) -> dict:
    return {"status": "ok", "reels": reels}


def error_result(code: str = "not_found", message: str = "Page Not Found") -> dict:
    return {"status": "error", "code": code, "message": message}


@contextmanager
def chdir(path: Path):
    old = os.getcwd()
    try:
        os.chdir(path)
        yield
    finally:
        os.chdir(old)


class FakeState:
    def __init__(self) -> None:
        self.reels: dict[str, list[dict]] = {}
        self.item_errors: dict[str, tuple[str, str]] = {}
        self.post_http_error: tuple[int, str, str] | None = None
        self.expected_key = SECRET_KEY
        self.poll_once = False
        self.never_finish = False
        self.calls: list[dict] = []
        self.pending: dict[str, dict | None] = {}
        self.lock = threading.Lock()

    def calls_to(self, method: str, path: str) -> list[dict]:
        return [c for c in self.calls if c["method"] == method and c["path"] == path]


class FakeHandler(BaseHTTPRequestHandler):
    state: FakeState

    def log_message(self, fmt: str, *args: object) -> None:  # keep test output quiet
        return

    def _send(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self) -> bool:
        token = (self.headers.get("Authorization") or "").strip()
        if token == f"Bearer {self.state.expected_key}":
            return True
        self._send(
            401,
            {
                "error": {
                    "code": "unauthorized",
                    "message": f"Invalid API key: {token}",
                }
            },
        )
        return False

    def do_GET(self) -> None:  # noqa: N802
        with self.state.lock:
            self.state.calls.append({"method": "GET", "path": self.path, "body": None})
            batch_id = self.path.rsplit("/", 1)[-1]
            batch = self.state.pending.get(batch_id)
            if batch is None:
                response = None
            elif batch["response"] is None:
                response = {"batch_id": batch_id, "status": "running"}
            else:
                self.state.pending.pop(batch_id, None)
                response = batch["response"]
        if response is None:
            self._send(404, {"error": {"code": "not_found", "message": "Batch not found"}})
            return
        self._send(200, response)

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        payload = json.loads(raw.decode("utf-8")) if raw else None
        with self.state.lock:
            self.state.calls.append(
                {
                    "method": "POST",
                    "path": self.path,
                    "body": payload,
                    "auth_ok": (self.headers.get("Authorization") or "")
                    == f"Bearer {self.state.expected_key}",
                }
            )
        if self.path != instatrends.REELS_ENDPOINT:
            self._send(404, {"error": {"code": "not_found", "message": "Page Not Found"}})
            return
        if not self._authorized():
            return
        if self.state.post_http_error is not None:
            status, code, message = self.state.post_http_error
            self._send(status, {"error": {"code": code, "message": message}})
            return
        response = self._reels_response(payload or [])
        batch_id = str(uuid.uuid4())
        response["batch_id"] = batch_id
        response["endpoint"] = self.path
        with self.state.lock:
            if self.state.never_finish:
                self.state.pending[batch_id] = {"response": None}
                self._send(200, {"batch_id": batch_id, "status": "running"})
                return
            if self.state.poll_once:
                completed = copy.deepcopy(response)
                completed["status"] = "completed"
                self.state.pending[batch_id] = {"response": completed}
                response["status"] = "running"
                response.pop("items", None)
                self._send(200, response)
                return
        self._send(200, response)

    def _reels_response(self, rows: list[dict]) -> dict:
        items = []
        ok = 0
        for index, row in enumerate(rows):
            hashtag = row.get("hashtag")
            if hashtag in self.state.reels and hashtag not in self.state.item_errors:
                ok += 1
                items.append(
                    {
                        "index": index,
                        "input": row,
                        "status": "ok",
                        "data": {"reels": copy.deepcopy(self.state.reels[hashtag])},
                    }
                )
            else:
                code, message = self.state.item_errors.get(
                    hashtag, ("not_found", "Page Not Found")
                )
                items.append(
                    {
                        "index": index,
                        "input": row,
                        "status": "error",
                        "data": None,
                        "error": {"code": code, "message": message},
                    }
                )
        return {
            "status": "completed",
            "items": items,
            "summary": {"requested": len(rows), "ok": ok, "failed": len(rows) - ok},
        }


class FakeServer:
    def __init__(self, state: FakeState) -> None:
        handler = type("BoundFakeHandler", (FakeHandler,), {"state": state})
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        host, port = self.server.server_address[:2]
        self.url = f"http://{host}:{port}"

    def __enter__(self) -> "FakeServer":
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


def invoke(
    argv: list[str],
    *,
    env: dict[str, str] | None = None,
    stdin: io.StringIO | None = None,
) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.dict(os.environ, {}, clear=False):
        for name in MANAGED_ENV:
            os.environ.pop(name, None)
        if env:
            os.environ.update(env)
        code = instatrends.main(
            argv, stdout=out, stderr=err, stdin=stdin if stdin is not None else io.StringIO("")
        )
    return code, out.getvalue(), err.getvalue()


# ---------------------------------------------------------------------------
# Pure unit tests
# ---------------------------------------------------------------------------


class InputTests(unittest.TestCase):
    def test_normalize_hashtag_variants(self) -> None:
        cases = {
            "#Memecoin": "memecoin",
            "memecoin": "memecoin",
            "  #SOLANA ": "solana",
            "https://www.instagram.com/explore/tags/PumpFun/": "pumpfun",
            "https://www.instagram.com/explore/tags/dogecoin/?hl=en": "dogecoin",
            "instagram.com/explore/tags/altcoins": "altcoins",
            '"#Pepe"': "pepe",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(instatrends.normalize_hashtag(raw), expected)

    def test_normalize_hashtag_rejects_bad_input(self) -> None:
        bad = [
            "",
            "#",
            "bad tag",
            "bad-tag",
            "bad!",
            "a" * 51,
            "https://www.instagram.com/explore/tags/",
            "https://example.com/explore/tags/foo/",
        ]
        for raw in bad:
            with self.subTest(raw=raw):
                with self.assertRaises(instatrends.InputError):
                    instatrends.normalize_hashtag(raw)

    def test_parse_targets_accepts_dedupes_and_separators(self) -> None:
        targets = instatrends.parse_targets(
            [
                "#Alpha, beta; https://www.instagram.com/explore/tags/GAMMA/",
                '"#delta"',
                "beta",
            ]
        )
        self.assertEqual(targets, ["alpha", "beta", "gamma", "delta"])

    def test_parse_targets_reads_list_file_and_stdin(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            list_path = Path(tmp) / "hashtags.txt"
            list_path.write_text(
                "\n".join(
                    [
                        "# comment line",
                        "#memecoin",
                        "1. #pumpfun  # inline comment",
                        "- https://www.instagram.com/explore/tags/Solana/",
                        "* #MEMECOIN",
                        "",
                        "2) alpha_beta",
                    ]
                ),
                encoding="utf-8",
            )
            targets = instatrends.parse_targets([str(list_path), "#natgeo"])
            self.assertEqual(
                targets, ["memecoin", "pumpfun", "solana", "alpha_beta", "natgeo"]
            )
        stdin_targets = instatrends.parse_targets(["-"], io.StringIO("#a\nb\n#A\n# skip\n"))
        self.assertEqual(stdin_targets, ["a", "b"])

    def test_parse_targets_reports_invalid_inputs_and_missing_files(self) -> None:
        with self.assertRaises(instatrends.InputError) as ctx:
            instatrends.parse_targets(["#good", "bad@tag", "bad-tag"])
        message = str(ctx.exception)
        self.assertIn("bad@tag", message)
        self.assertIn("bad-tag", message)

        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(instatrends.InputError) as ctx:
                instatrends.parse_targets([str(Path(tmp) / "nope.txt")])
            self.assertIn("hashtag list file not found", str(ctx.exception))
            with self.assertRaises(instatrends.InputError) as ctx:
                instatrends.parse_targets([tmp])
            self.assertIn("directory", str(ctx.exception))
        with self.assertRaises(instatrends.InputError) as ctx:
            instatrends.parse_targets([])
        self.assertIn("No Instagram hashtags provided", str(ctx.exception))

    def test_api_url_resolution(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(instatrends.resolve_api_url(None), instatrends.DEFAULT_API_URL)
            with self.assertRaises(instatrends.ConfigError):
                instatrends.resolve_api_url("")
            with self.assertRaises(instatrends.ConfigError):
                instatrends.resolve_api_url("   ")
            with self.assertRaises(instatrends.ConfigError):
                instatrends.resolve_api_url("ftp://example.test")
        code, _, err = invoke(["track", "#a", "--dry-run", "--api-url", ""])
        self.assertEqual(code, 2)
        self.assertIn("API URL must not be empty", err)
        code, _, err = invoke(["track", "#a", "--dry-run"], env={"DATAPAL_API_URL": "  "})
        self.assertEqual(code, 2)
        self.assertIn("API URL must not be empty", err)
        code, out, err = invoke(
            ["track", "#a", "--dry-run"], env={"DATAPAL_API_URL": "https://example.test/api/"}
        )
        self.assertEqual(code, 0, err)
        self.assertIn("**API URL:** https://example.test/api\n", out)

    def test_dry_run_lists_hashtags_and_call_without_key_or_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with chdir(Path(tmp)):
                tags = [f"tag{i}" for i in range(15)]
                code, out, err = invoke(["track", *tags, "--dry-run"])
                self.assertEqual(code, 0, err)
                self.assertEqual(err, "")
                self.assertIn("**Hashtags:** 15", out)
                self.assertIn(
                    "`POST https://api.datapal.dev/v1/instagram/hashtags/reels`", out
                )
                self.assertIn("1 batch(es) of up to 25 hashtags (`pages=1`)", out)
                self.assertIn("- `#tag14`", out)
                self.assertEqual(list(Path(tmp).iterdir()), [])


class ParsingAndFormattingTests(unittest.TestCase):
    def test_to_int_accepts_numbers_and_compact_strings(self) -> None:
        self.assertEqual(instatrends.to_int(12), 12)
        self.assertEqual(instatrends.to_int("12"), 12)
        self.assertEqual(instatrends.to_int("2.1M"), 2_100_000)
        self.assertEqual(instatrends.to_int("15.5K"), 15_500)
        self.assertEqual(instatrends.to_int(None), 0)
        self.assertEqual(instatrends.to_int("n/a"), 0)
        self.assertEqual(instatrends.to_int(True), 0)

    def test_parse_iso_handles_z_offsets_and_garbage(self) -> None:
        self.assertEqual(instatrends.parse_iso("2026-12-20T15:00:00Z"), datetime(2026, 12, 20, 15, tzinfo=timezone.utc))
        self.assertEqual(
            instatrends.parse_iso("2026-12-20T16:00:00+01:00"),
            datetime(2026, 12, 20, 15, tzinfo=timezone.utc),
        )
        self.assertIsNone(instatrends.parse_iso("not a date"))
        self.assertIsNone(instatrends.parse_iso(None))

    def test_normalize_reel_handles_stats_author_dates_and_missing_urls(self) -> None:
        raw = {
            "url": "https://www.instagram.com/reel/ABC123/",
            "caption": "  hello\n  world  ",
            "author": {"user": {"username": "@nested_creator"}},
            "postedAt": "2026-12-19T09:30:00Z",
            "stats": {"likeCount": "9.0K", "commentCount": 400, "shareCount": "600"},
        }
        reel = instatrends.normalize_reel(raw, 2)
        self.assertIsNotNone(reel)
        self.assertEqual(reel["shortcode"], "ABC123")
        self.assertEqual(reel["url"], "https://www.instagram.com/reel/ABC123/")
        self.assertEqual(reel["author"], "nested_creator")
        self.assertEqual(reel["caption"], "hello world")
        self.assertEqual(reel["posted_at"], "2026-12-19T09:30:00Z")
        self.assertEqual((reel["likes"], reel["comments"], reel["shares"]), (9000, 400, 600))
        self.assertEqual(reel["engagement"], 10_000)
        self.assertEqual(reel["listing_position"], 2)

        fallback = instatrends.normalize_reel({"shortcode": "XYZ", "author": "@plain"})
        self.assertEqual(fallback["url"], "https://www.instagram.com/reel/XYZ/")
        self.assertEqual(fallback["author"], "plain")
        self.assertEqual(fallback["engagement"], 0)
        self.assertIsNone(fallback["posted_at"])

        bad_date = instatrends.normalize_reel({"shortcode": "Q", "postedAt": "yesterday"})
        self.assertIsNone(bad_date["posted_at"])

        for bad in (None, {}, {"caption": "no id"}, "not a dict"):
            with self.subTest(raw=bad):
                self.assertIsNone(instatrends.normalize_reel(bad))

    def test_compute_metrics_ranks_top_12_and_counts_fresh_reels(self) -> None:
        engagements = [1000 - index * 50 for index in range(16)]
        fresh = {0, 3, 11, 14}  # 14 is outside the top 12
        reels = make_reels("alpha", engagements, fresh_indexes=fresh, fresh_at=iso_at(NOW - timedelta(hours=2)))
        metrics = instatrends.compute_metrics("alpha", reels, NOW)
        self.assertEqual((metrics["reels_returned"], metrics["reels_analyzed"]), (16, 12))
        self.assertEqual(metrics["top_reel"]["shortcode"], "alpha00")
        self.assertEqual(metrics["top_reel"]["engagement"], 1000)
        self.assertEqual(metrics["top_reel"]["rank"], 1)
        self.assertEqual(metrics["total_engagement"], 8700)
        self.assertEqual(metrics["fresh_count"], 3)
        self.assertAlmostEqual(metrics["fresh_share"], 0.25)
        self.assertEqual(len(metrics["top_reels"]), 12)

        old = make_reels("beta", [400, 100], fresh_indexes={0}, fresh_at=iso_at(NOW - timedelta(hours=49)))
        self.assertEqual(instatrends.compute_metrics("beta", old, NOW)["fresh_count"], 0)

        recent = make_reels("beta", [400, 100], fresh_indexes={0}, fresh_at=iso_at(NOW - timedelta(hours=47)))
        recent_metrics = instatrends.compute_metrics("beta", recent, NOW)
        self.assertEqual(recent_metrics["fresh_count"], 1)
        self.assertAlmostEqual(recent_metrics["fresh_share"], 0.5)

        empty = instatrends.compute_metrics("gamma", [], NOW)
        self.assertEqual(
            (empty["reels_analyzed"], empty["total_engagement"], empty["fresh_count"]),
            (0, 0, 0),
        )
        self.assertIsNone(empty["top_reel"])
        self.assertEqual(empty["fresh_share"], 0.0)

    def test_compute_metrics_tie_breaks_on_listing_position_then_shortcode(self) -> None:
        first = make_reel("t", 0, 100, "zzz")
        first["listing"] = {"position": 1}
        second = make_reel("t", 1, 100, "aaa")
        second["listing"] = {"position": 0}
        metrics = instatrends.compute_metrics("t", [first, second], NOW)
        self.assertEqual(metrics["top_reel"]["shortcode"], "aaa")

        third = make_reel("t", 2, 100, "yyy")
        third["listing"] = {"position": 5}
        fourth = make_reel("t", 3, 100, "xxx")
        fourth["listing"] = {"position": 5}
        tied = instatrends.compute_metrics("t", [third, fourth], NOW)
        self.assertEqual(tied["top_reel"]["shortcode"], "xxx")

        skipped = instatrends.compute_metrics("t", [None, {"caption": "no id"}, first], NOW)
        self.assertEqual(skipped["reels_returned"], 3)
        self.assertEqual(skipped["reels_analyzed"], 1)

    def test_number_formatting(self) -> None:
        self.assertEqual(instatrends.fmt_int(None), "\u2014")
        self.assertEqual(instatrends.fmt_int(162899983), "162,899,983")


class AnalyzeTests(unittest.TestCase):
    def test_strong_ratio_is_clear_signal(self) -> None:
        results = {
            "alpha": ok_result(make_reels("alpha", [10000])),
            "beta": ok_result(make_reels("beta", [3000])),
            "gamma": ok_result(make_reels("gamma", [4000])),
        }
        brief = instatrends.analyze(["alpha", "beta", "gamma"], results, NOW)
        self.assertEqual(brief["status"], instatrends.CLEAR_SIGNAL)
        self.assertEqual(
            brief["summary"], "1 hashtag stands out today: #alpha."
        )
        self.assertEqual([e["hashtag"] for e in brief["clear_signals"]], ["alpha"])
        self.assertEqual(brief["maybe_signals"], [])
        alpha = brief["clear_signals"][0]
        self.assertEqual(alpha["points"], 2)
        self.assertEqual(alpha["peer_median"], 3500)
        self.assertAlmostEqual(alpha["ratio"], 10000 / 3500)
        self.assertEqual([e["hashtag"] for e in brief["hashtags"]], ["alpha", "gamma", "beta"])
        self.assertEqual(
            [e["signal"] for e in brief["hashtags"]],
            ["Clear signal", "No signals", "No signals"],
        )

    def test_notable_ratio_is_maybe_signals(self) -> None:
        results = {
            "alpha": ok_result(make_reels("alpha", [6000])),
            "beta": ok_result(make_reels("beta", [3000])),
            "gamma": ok_result(make_reels("gamma", [3000])),
        }
        brief = instatrends.analyze(["alpha", "beta", "gamma"], results, NOW)
        self.assertEqual(brief["status"], instatrends.MAYBE_SIGNALS)
        self.assertEqual(
            brief["summary"], "Nothing stands out clearly; worth a look: #alpha."
        )
        self.assertEqual([e["hashtag"] for e in brief["maybe_signals"]], ["alpha"])
        self.assertEqual(brief["maybe_signals"][0]["points"], 1)
        self.assertEqual(brief["clear_signals"], [])

    def test_fresh_reels_adds_point_and_half_rule(self) -> None:
        fresh = iso_at(NOW - timedelta(hours=1))
        results = {
            "alpha": ok_result(make_reels("alpha", [500, 500], {0}, fresh)),
            "beta": ok_result(make_reels("beta", [500, 500])),
            "gamma": ok_result(make_reels("gamma", [500, 500])),
        }
        brief = instatrends.analyze(["alpha", "beta", "gamma"], results, NOW)
        self.assertEqual(brief["status"], instatrends.MAYBE_SIGNALS)
        self.assertEqual([e["hashtag"] for e in brief["maybe_signals"]], ["alpha"])
        self.assertEqual(brief["maybe_signals"][0]["points"], 1)
        self.assertEqual(brief["maybe_signals"][0]["fresh_count"], 1)

        # 1 fresh out of 3 is below half, so it does not count.
        results["alpha"] = ok_result(make_reels("alpha", [334, 333, 333], {0}, fresh))
        brief = instatrends.analyze(["alpha", "beta", "gamma"], results, NOW)
        self.assertEqual(brief["status"], instatrends.NO_SIGNALS)
        self.assertEqual(brief["maybe_signals"], [])

        # 2 fresh out of 3 is at least half, so it counts.
        results["alpha"] = ok_result(make_reels("alpha", [334, 333, 333], {0, 1}, fresh))
        brief = instatrends.analyze(["alpha", "beta", "gamma"], results, NOW)
        self.assertEqual(brief["status"], instatrends.MAYBE_SIGNALS)
        self.assertEqual(brief["maybe_signals"][0]["points"], 1)

    def test_notable_ratio_plus_fresh_reels_is_clear_signal(self) -> None:
        fresh = iso_at(NOW - timedelta(hours=1))
        results = {
            "alpha": ok_result(make_reels("alpha", [3000, 3000], {0}, fresh)),
            "beta": ok_result(make_reels("beta", [3000])),
            "gamma": ok_result(make_reels("gamma", [3000])),
        }
        brief = instatrends.analyze(["alpha", "beta", "gamma"], results, NOW)
        self.assertEqual(brief["status"], instatrends.CLEAR_SIGNAL)
        alpha = brief["clear_signals"][0]
        self.assertEqual(alpha["hashtag"], "alpha")
        self.assertEqual(alpha["points"], 2)
        self.assertLess(alpha["ratio"], instatrends.STRONG_RATIO)

    def test_no_signals_when_all_are_similar(self) -> None:
        results = {
            "alpha": ok_result(make_reels("alpha", [1000])),
            "beta": ok_result(make_reels("beta", [1000])),
            "gamma": ok_result(make_reels("gamma", [1000])),
        }
        brief = instatrends.analyze(["alpha", "beta", "gamma"], results, NOW)
        self.assertEqual(brief["status"], instatrends.NO_SIGNALS)
        self.assertEqual(
            brief["summary"], "Nothing stands out across the 3 hashtags today."
        )
        self.assertEqual(brief["clear_signals"], [])
        self.assertEqual(brief["maybe_signals"], [])
        self.assertEqual([e["hashtag"] for e in brief["hashtags"]], ["alpha", "beta", "gamma"])
        self.assertTrue(all(e["signal"] == "No signals" for e in brief["hashtags"]))

    def test_errors_and_empty_reels_stay_in_report_but_not_peer_math(self) -> None:
        results = {
            "alpha": ok_result(make_reels("alpha", [1000])),
            "empty": ok_result([]),
            "missing": error_result(),
        }
        brief = instatrends.analyze(["alpha", "empty", "missing"], results, NOW)
        self.assertEqual(brief["status"], instatrends.NO_SIGNALS)
        self.assertEqual(
            brief["summary"], "Nothing stands out across the 3 hashtags today."
        )
        self.assertEqual([e["hashtag"] for e in brief["hashtags"]], ["alpha", "empty", "missing"])
        self.assertEqual([e["hashtag"] for e in brief["failures"]], ["missing"])
        alpha = brief["hashtags"][0]
        self.assertIsNone(alpha["peer_median"])
        self.assertIsNone(alpha["ratio"])
        self.assertEqual(alpha["signal"], "No signals")
        empty = brief["hashtags"][1]
        self.assertEqual((empty["status"], empty["reels_analyzed"]), ("ok", 0))
        self.assertEqual(empty["signal"], "No signals")

        report = instatrends.render_markdown(brief)
        self.assertIn("# Instagram Daily Brief \u2014 2026-12-20", report)
        self.assertIn("**Status: No signals**", report)
        self.assertIn(
            "| [#empty](https://www.instagram.com/explore/tags/empty/) "
            "| No signals | 0 | 0 | no reels | \u2014 |",
            report,
        )
        self.assertIn(
            "| [#missing](https://www.instagram.com/explore/tags/missing/) "
            "| error (not_found) | \u2014 | \u2014 | \u2014 | \u2014 |",
            report,
        )
        self.assertIn("## Failures", report)
        self.assertIn("`#missing` \u2014 hashtag lookup failed (not_found: Page Not Found)", report)

    def test_all_empty_reels_summary(self) -> None:
        results = {"one": ok_result([]), "two": ok_result([])}
        brief = instatrends.analyze(["one", "two"], results, NOW)
        self.assertEqual(brief["status"], instatrends.NO_SIGNALS)
        self.assertEqual(
            brief["summary"], "No hashtag reels were available to analyze today."
        )
        report = instatrends.render_markdown(brief)
        self.assertIn(
            "| [#one](https://www.instagram.com/explore/tags/one/) "
            "| No signals | 0 | 0 | no reels | \u2014 |",
            report,
        )

    def test_missing_result_becomes_error_entry(self) -> None:
        brief = instatrends.analyze(["alpha", "ghost"], {"alpha": ok_result(make_reels("alpha", [1000]))}, NOW)
        self.assertEqual(brief["status"], instatrends.NO_SIGNALS)
        self.assertEqual([e["hashtag"] for e in brief["failures"]], ["ghost"])
        self.assertEqual(brief["failures"][0]["error_code"], "missing_item")

    def test_render_markdown_for_clear_and_maybe(self) -> None:
        fresh = iso_at(NOW - timedelta(hours=1))
        results = {
            "alpha": ok_result(make_reels("alpha", [20000], {0}, fresh)),
            "beta": ok_result(make_reels("beta", [12000], {0}, fresh)),
            "gamma": ok_result(make_reels("gamma", [1000])),
            "delta": ok_result(make_reels("delta", [1000])),
        }
        brief = instatrends.analyze(["alpha", "beta", "gamma", "delta"], results, NOW)
        self.assertEqual(brief["status"], instatrends.CLEAR_SIGNAL)
        self.assertEqual(
            brief["summary"], "2 hashtags stand out today: #alpha, #beta."
        )
        self.assertEqual([e["hashtag"] for e in brief["clear_signals"]], ["alpha", "beta"])
        report = instatrends.render_markdown(brief)
        self.assertIn(
            "- **#alpha** \u2014 total engagement 20,000 "
            "(20.0\u00d7 the typical other hashtag, 1,000); "
            "1 of 1 top reels posted in the last 48 hours.",
            report,
        )
        self.assertIn(
            "  - Top reel: [@creator_alpha \u00b7 alpha reel 0]"
            "(https://www.instagram.com/reel/alpha00/) \u2014 20,000 engagement",
            report,
        )
        self.assertIn("## Clear signal", report)
        self.assertIn("## Maybe signals", report)
        self.assertIn("None today.", report)
        self.assertIn("| Hashtag | Signal | Reels | Total engagement | Top reel | Top reel engagement |", report)
        self.assertIn("2+ points = Clear signal; 1 point = Maybe signals; 0 = No signals.", report)
        self.assertIn(
            "| [#alpha](https://www.instagram.com/explore/tags/alpha/) "
            "| Clear signal | 1 | 20,000 |",
            report,
        )
        self.assertIn(
            "| [#gamma](https://www.instagram.com/explore/tags/gamma/) "
            "| No signals | 1 | 1,000 |",
            report,
        )

    def test_render_markdown_for_maybe_signals(self) -> None:
        results = {
            "alpha": ok_result(make_reels("alpha", [6000])),
            "beta": ok_result(make_reels("beta", [3000])),
            "gamma": ok_result(make_reels("gamma", [3000])),
        }
        brief = instatrends.analyze(["alpha", "beta", "gamma"], results, NOW)
        report = instatrends.render_markdown(brief)
        self.assertIn("**Status: Maybe signals**", report)
        self.assertIn("- **#alpha** \u2014 total engagement 6,000 (2.0\u00d7", report)
        self.assertIn("None today.", report)
        self.assertIn(
            "| [#alpha](https://www.instagram.com/explore/tags/alpha/) "
            "| Maybe signals | 1 | 6,000 |",
            report,
        )


# ---------------------------------------------------------------------------
# End-to-end tests against the fake Datapal server
# ---------------------------------------------------------------------------


class TrackerEndToEndTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cwd = Path(self.tmp.name)

    def make_state(self) -> FakeState:
        state = FakeState()
        state.reels["alpha"] = make_reels("alpha", [10000])
        state.reels["beta"] = make_reels("beta", [3000])
        state.reels["gamma"] = make_reels("gamma", [4000])
        return state

    def env(self, server: FakeServer, **extra: str) -> dict[str, str]:
        values = {"DATAPAL_API_KEY": SECRET_KEY, "DATAPAL_API_URL": server.url}
        values.update(extra)
        return values

    def test_brief_run_makes_one_batch_call_and_prints_report(self) -> None:
        state = self.make_state()
        with FakeServer(state) as server, chdir(self.cwd):
            code, out, err = invoke(
                [
                    "track",
                    "#Alpha",
                    "https://www.instagram.com/explore/tags/BETA/",
                    "gamma",
                ],
                env=self.env(server),
            )
            self.assertEqual(code, 0, err)
            self.assertEqual(err, "")

            posts = [c for c in state.calls if c["method"] == "POST"]
            self.assertEqual(len(posts), 1)
            self.assertEqual(posts[0]["path"], "/v1/instagram/hashtags/reels")
            self.assertTrue(posts[0]["auth_ok"])
            self.assertEqual(
                posts[0]["body"],
                [
                    {"hashtag": "alpha", "pages": 1},
                    {"hashtag": "beta", "pages": 1},
                    {"hashtag": "gamma", "pages": 1},
                ],
            )

            self.assertIn("# Instagram Daily Brief \u2014 ", out)
            self.assertIn(
                "**Status: Clear signal** \u2014 1 hashtag stands out today: #alpha.", out
            )
            self.assertIn(
                "| [#alpha](https://www.instagram.com/explore/tags/alpha/) "
                "| Clear signal | 1 | 10,000 "
                "| [@creator_alpha \u00b7 alpha reel 0](https://www.instagram.com/reel/alpha00/) "
                "| 10,000 |",
                out,
            )
            self.assertIn(
                "| [#beta](https://www.instagram.com/explore/tags/beta/) "
                "| No signals | 1 | 3,000 "
                "| [@creator_beta \u00b7 beta reel 0](https://www.instagram.com/reel/beta00/) "
                "| 3,000 |",
                out,
            )
            self.assertIn(
                "| [#gamma](https://www.instagram.com/explore/tags/gamma/) "
                "| No signals | 1 | 4,000 "
                "| [@creator_gamma \u00b7 gamma reel 0](https://www.instagram.com/reel/gamma00/) "
                "| 4,000 |",
                out,
            )
            self.assertIn("Engagement = likes + comments + shares.", out)
            self.assertIn("## Clear signal", out)
            self.assertIn("## Maybe signals", out)
            self.assertIn("## All hashtags", out)
            self.assertIn("2.9\u00d7 the typical other hashtag, 3,500", out)

            # The brief is stateless: nothing is written to disk and no key leaks.
            self.assertEqual(list(self.cwd.iterdir()), [])
            self.assertNotIn(SECRET_KEY, out + err)

    def test_runs_are_stateless_with_no_delta_or_history(self) -> None:
        state = FakeState()
        state.reels["alpha"] = make_reels("alpha", [5000])
        state.reels["beta"] = make_reels("beta", [3000])
        with FakeServer(state) as server, chdir(self.cwd):
            env = self.env(server)
            code, first, err = invoke(["track", "alpha", "beta"], env=env)
            self.assertEqual(code, 0, err)
            self.assertIn("**Status: No signals**", first)

            state.reels["alpha"] = make_reels("alpha", [10000])
            code, second, err = invoke(["track", "alpha", "beta"], env=env)
            self.assertEqual(code, 0, err)
            self.assertIn("**Status: Clear signal**", second)
            self.assertIn("1 hashtag stands out today: #alpha.", second)

            for output in (first, second):
                for stale in (
                    "Compared with",
                    "Baseline snapshot",
                    "Gained/Lost",
                    "Gained",
                    "delta",
                    "previous snapshot",
                    "sqlite",
                ):
                    self.assertNotIn(stale.lower(), output.lower())
            self.assertEqual(list(self.cwd.iterdir()), [])

    def test_fresh_reels_can_make_maybe_signal(self) -> None:
        state = FakeState()
        fresh_at = iso_at(datetime.now(timezone.utc) - timedelta(hours=1))
        state.reels["alpha"] = make_reels("alpha", [500, 500], {0}, fresh_at)
        state.reels["beta"] = make_reels("beta", [1000])
        state.reels["gamma"] = make_reels("gamma", [1000])
        with FakeServer(state) as server, chdir(self.cwd):
            code, out, err = invoke(
                ["track", "alpha", "beta", "gamma"], env=self.env(server)
            )
            self.assertEqual(code, 0, err)
            self.assertIn(
                "**Status: Maybe signals** \u2014 Nothing stands out clearly; worth a look: #alpha.",
                out,
            )
            self.assertIn(
                "| [#alpha](https://www.instagram.com/explore/tags/alpha/) "
                "| Maybe signals | 2 | 1,000 ",
                out,
            )
            self.assertIn("1 of 2 top reels posted in the last 48 hours", out)

    def test_not_found_hashtag_is_reported_and_others_still_tracked(self) -> None:
        state = self.make_state()
        with FakeServer(state) as server, chdir(self.cwd):
            env = self.env(server)
            code, out, err = invoke(["track", "alpha", "missing_tag"], env=env)
            self.assertEqual(code, 0, err)
            self.assertIn(
                "| [#missing_tag](https://www.instagram.com/explore/tags/missing_tag/) "
                "| error (not_found) | \u2014 | \u2014 | \u2014 | \u2014 |",
                out,
            )
            self.assertIn("## Failures", out)
            self.assertIn(
                "`#missing_tag` \u2014 hashtag lookup failed (not_found: Page Not Found)",
                out,
            )

            # All lookups failed -> brief still printed, exit 1, no state saved.
            code, out, err = invoke(["track", "missing_only"], env=env)
            self.assertEqual(code, 1)
            self.assertIn("error (not_found)", out)
            self.assertIn("no hashtags were tracked", err)
            self.assertEqual(list(self.cwd.iterdir()), [])

    def test_empty_reels_hashtag_shows_no_reels(self) -> None:
        state = self.make_state()
        state.reels["empty"] = []
        with FakeServer(state) as server, chdir(self.cwd):
            env = self.env(server)
            code, out, err = invoke(["track", "alpha", "empty"], env=env)
            self.assertEqual(code, 0, err)
            self.assertIn(
                "| [#empty](https://www.instagram.com/explore/tags/empty/) "
                "| No signals | 0 | 0 | no reels | \u2014 |",
                out,
            )

            # Zero usable reels across every hashtag -> exit 1, brief still printed.
            code, out, err = invoke(["track", "empty"], env=env)
            self.assertEqual(code, 1)
            self.assertIn("no reels were returned for any hashtag", err)
            self.assertIn(
                "| [#empty](https://www.instagram.com/explore/tags/empty/) "
                "| No signals | 0 | 0 | no reels | \u2014 |",
                out,
            )
            self.assertIn(
                "No hashtag reels were available to analyze today.", out
            )

    def test_item_error_message_is_scrubbed(self) -> None:
        state = self.make_state()
        state.item_errors = {"beta": ("not_found", f"missing {SECRET_KEY}")}
        with FakeServer(state) as server, chdir(self.cwd):
            code, out, err = invoke(
                ["track", "alpha", "beta"], env=self.env(server)
            )
            self.assertEqual(code, 0, err)
            self.assertNotIn(SECRET_KEY, out + err)
            self.assertIn("redacted", out)
            self.assertIn("error (not_found)", out)

    def test_batches_of_25_hashtags(self) -> None:
        state = FakeState()
        tags = [f"tag{i}" for i in range(27)]
        state.reels = {tag: make_reels(tag, [1000]) for tag in tags}
        with FakeServer(state) as server, chdir(self.cwd):
            code, out, err = invoke(["track", *tags], env=self.env(server))
            self.assertEqual(code, 0, err)
            posts = [c for c in state.calls if c["method"] == "POST"]
            self.assertEqual([len(call["body"]) for call in posts], [25, 2])
            for call in posts:
                self.assertEqual(call["path"], "/v1/instagram/hashtags/reels")
                for row in call["body"]:
                    self.assertEqual(row, {"hashtag": row["hashtag"], "pages": 1})
            self.assertIn("**Status: No signals**", out)
            self.assertIn("27 hashtags", out)
            self.assertIn(
                "[#tag26](https://www.instagram.com/explore/tags/tag26/)", out
            )

    def test_polling_uses_get_without_reposting(self) -> None:
        state = self.make_state()
        state.poll_once = True
        with FakeServer(state) as server, chdir(self.cwd):
            code, out, err = invoke(
                ["track", "alpha"],
                env=self.env(server, INSTATRENDS_POLL_INTERVAL="0"),
            )
            self.assertEqual(code, 0, err)
            self.assertEqual(len(state.calls_to("POST", "/v1/instagram/hashtags/reels")), 1)
            gets = [c for c in state.calls if c["method"] == "GET"]
            self.assertEqual(len(gets), 1)
            self.assertTrue(gets[0]["path"].startswith("/v1/batches/"))
            self.assertIn("[#alpha](https://www.instagram.com/explore/tags/alpha/)", out)

    def test_poll_timeout_never_reposts_or_prints_report(self) -> None:
        state = self.make_state()
        state.never_finish = True
        with FakeServer(state) as server, chdir(self.cwd):
            code, out, err = invoke(
                ["track", "alpha"],
                env=self.env(
                    server, INSTATRENDS_POLL_INTERVAL="0.005", INSTATRENDS_POLL_TIMEOUT="0.05"
                ),
            )
            self.assertEqual((code, out), (1, ""))
            for needle in ("poll_timeout", "do NOT re-POST", "GET /v1/batches/"):
                self.assertIn(needle, err)
            self.assertEqual(len(state.calls_to("POST", "/v1/instagram/hashtags/reels")), 1)
            gets = [c for c in state.calls if c["method"] == "GET"]
            self.assertGreaterEqual(len(gets), 2)
            self.assertEqual(list(self.cwd.iterdir()), [])

    def test_unauthorized_scrubs_key_and_prints_no_report(self) -> None:
        state = self.make_state()
        state.expected_key = "server-side-different-key"
        leaking_key = "my-very-secret-key-xyz"
        with FakeServer(state) as server, chdir(self.cwd):
            code, out, err = invoke(
                ["track", "alpha"],
                env={"DATAPAL_API_KEY": leaking_key, "DATAPAL_API_URL": server.url},
            )
            self.assertEqual(code, 1)
            self.assertEqual(out, "")
            self.assertIn("unauthorized", err)
            self.assertNotIn(leaking_key, err)
            self.assertNotIn(leaking_key, out)
            posts = state.calls_to("POST", "/v1/instagram/hashtags/reels")
            self.assertEqual(len(posts), 1)
            self.assertFalse(posts[0]["auth_ok"])
            self.assertEqual(list(self.cwd.iterdir()), [])

    def test_http_error_aborts_once(self) -> None:
        state = self.make_state()
        state.post_http_error = (500, "request_failed", "boom")
        with FakeServer(state) as server, chdir(self.cwd):
            code, out, err = invoke(["track", "alpha"], env=self.env(server))
            self.assertEqual((code, out), (1, ""))
            self.assertIn("request_failed", err)
            self.assertEqual(len(state.calls_to("POST", "/v1/instagram/hashtags/reels")), 1)

    def test_missing_key_and_invalid_input_make_no_api_calls(self) -> None:
        state = self.make_state()
        with FakeServer(state) as server, chdir(self.cwd):
            code, out, err = invoke(
                ["track", "alpha"], env={"DATAPAL_API_URL": server.url}
            )
            self.assertEqual(code, 2)
            self.assertIn("DATAPAL_API_KEY is not set", err)
            self.assertEqual(out, "")
            self.assertEqual(list(self.cwd.iterdir()), [])

            code, _, err = invoke(
                ["track", "alpha", "--dry-run"], env={"DATAPAL_API_URL": server.url}
            )
            self.assertEqual(code, 0, err)
            self.assertEqual(list(self.cwd.iterdir()), [])

            code, _, err = invoke(
                ["track", "alpha", "bad@tag"], env=self.env(server)
            )
            self.assertEqual(code, 2)
            self.assertIn("Invalid hashtag input", err)
            self.assertEqual(state.calls, [])
            self.assertEqual(list(self.cwd.iterdir()), [])


# ---------------------------------------------------------------------------
# Docs and repository hygiene
# ---------------------------------------------------------------------------


class DocsAndHygieneTests(unittest.TestCase):
    def test_docs_contract_and_relative_links(self) -> None:
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertTrue(skill.startswith("---\nname: instagram-trends-monitoring-tool\n"))
        for needle in (
            "scripts/instatrends.py track",
            "--dry-run",
            "--api-url",
            "DATAPAL_API_KEY",
            "DATAPAL_API_URL",
            "/v1/instagram/hashtags/reels",
            "/v1/batches/",
            "likes + comments + shares",
            "top 12",
            "last 48 hours",
            "2.5",
            "1.75",
            "No signals",
            "Maybe signals",
            "Clear signal",
            "examples/hashtags.txt",
            "examples/sample-reports/daily-brief.md",
            "unittest discover -s tests",
        ):
            self.assertIn(needle, readme, needle)
        for needle in (
            "scripts/instatrends.py",
            "DATAPAL_API_KEY",
            "DATAPAL_API_URL",
            "/v1/instagram/hashtags/reels",
            "/v1/batches/{batch_id}",
            "do NOT re-POST",
            "not_found",
            "--dry-run",
            "top 12",
            "likes + comments + shares",
            "No signals",
            "Maybe signals",
            "Clear signal",
            "48 hours",
        ):
            self.assertIn(needle, skill, needle)
        for doc_name, text in (("README.md", readme), ("SKILL.md", skill)):
            for target in re.findall(r"\[[^\]]+\]\(([^)]+)\)", text):
                target = target.strip()
                if target.startswith(("http://", "https://", "#", "mailto:")):
                    continue
                path = target.split("#", 1)[0]
                if path:
                    self.assertTrue((ROOT / path).exists(), f"{doc_name} link missing: {target}")

        sample = (ROOT / "examples" / "sample-reports" / "daily-brief.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("# Instagram Daily Brief \u2014 ", sample)
        self.assertIn("**Status: ", sample)
        self.assertIn("## Clear signal", sample)
        self.assertIn("## Maybe signals", sample)
        self.assertIn("## All hashtags", sample)
        self.assertIn("Engagement = likes + comments + shares.", sample)
        for stale in ("Gained/Lost", "Compared with", "Baseline snapshot"):
            self.assertNotIn(stale, sample)
        self.assertFalse((ROOT / "config.json").exists())
        self.assertFalse((ROOT / "examples" / "sample-reports" / "day-1-baseline.md").exists())
        self.assertFalse((ROOT / "examples" / "sample-reports" / "day-2.md").exists())

    def test_no_old_concepts_in_docs_or_script(self) -> None:
        banned_phrases = (
            "all_in_order",
            "something_interesting",
            "whyIsAnomaly",
            "why is anomaly",
            "webhook",
            "telegram",
            "config.json",
            "--no-save",
            "--no-notify",
            "--json",
            "gained/lost",
            "baseline snapshot",
            "compared with",
            "previous snapshot",
            "trends.sqlite3",
            "sqlite",
            ".instagram-trends",
            "INSTATRENDS_DATA_DIR",
            "--data-dir",
            "in_order",
            "something interesting",
            "credits charged",
        )
        for name in ("README.md", "SKILL.md", "scripts/instatrends.py"):
            text = (ROOT / name).read_text(encoding="utf-8").lower()
            for phrase in banned_phrases:
                self.assertNotIn(phrase.lower(), text, f"{phrase!r} in {name}")
        sample = (ROOT / "examples" / "sample-reports" / "daily-brief.md").read_text(
            encoding="utf-8"
        ).lower()
        for phrase in (
            "gained/lost",
            "compared with",
            "baseline snapshot",
            "delta",
            "previous snapshot",
            "sqlite",
        ):
            self.assertNotIn(phrase, sample, phrase)

    def test_stdlib_only_and_executable(self) -> None:
        script = ROOT / "scripts" / "instatrends.py"
        self.assertTrue(os.access(script, os.X_OK))
        modules: set[str] = set()
        for node in ast.walk(ast.parse(script.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                modules.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                modules.add(node.module.split(".")[0])
        self.assertTrue(modules <= set(sys.stdlib_module_names) | {"__future__"}, sorted(modules))
        for third_party in ("requests", "httpx", "pandas", "numpy", "bs4"):
            self.assertNotIn(third_party, modules)

    def test_no_banned_word_env_files_or_runtime_artifacts(self) -> None:
        banned = "ap" + "ify"
        for path in ROOT.rglob("*"):
            if not path.is_file() or "__pycache__" in path.parts or ".git" in path.parts:
                continue
            self.assertFalse(
                path.name == ".env" or path.name.startswith(".env."),
                f"secret file present: {path}",
            )
            self.assertNotIn(
                banned,
                path.read_text(encoding="utf-8", errors="ignore").lower(),
                f"banned word in {path}",
            )
        for name in (".instagram-trends", "reports", "state"):
            self.assertFalse((ROOT / name).exists())
        self.assertEqual(list(ROOT.rglob("*.sqlite3")), [])


if __name__ == "__main__":
    unittest.main()
