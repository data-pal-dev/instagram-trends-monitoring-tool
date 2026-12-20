#!/usr/bin/env python3
"""Daily Instagram hashtag brief powered by the Datapal API.

Give the agent Instagram hashtags to follow. Each run makes one batched call:

1. ``POST /v1/instagram/hashtags/reels`` -> reels per hashtag

Each hashtag's top 12 reels are ranked by engagement (likes + comments +
shares). A hashtag earns points for standing out and for fresh reels:

- total engagement at least 2.5x the typical other hashtag: 2 points
  (1 point at 1.75x)
- at least half of its top reels posted in the last 48 hours: 1 point

The daily brief reports one plain status: "No signals", "Maybe signals"
(1 point) or "Clear signal" (2+ points).

Python 3.9+ standard library only -- no pip install required.

Usage:
    export DATAPAL_API_KEY=...
    python3 scripts/instatrends.py track #memecoin #pumpfun #solana
    python3 scripts/instatrends.py track examples/hashtags.txt

The API key is read from ``DATAPAL_API_KEY`` only and is never printed to
output or error messages.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, TextIO, Tuple
from urllib import error as urlerror
from urllib import parse as urlparse
from urllib import request as urlrequest

__version__ = "3.0.0"

DEFAULT_API_URL = "https://api.datapal.dev"
BATCH_LIMIT = 25
TOP_REELS = 12
FRESH_HOURS = 48.0
NOTABLE_RATIO = 1.75
STRONG_RATIO = 2.5
FRESH_SHARE = 0.5
POLL_INTERVAL_SECONDS = 2.0
POLL_TIMEOUT_SECONDS = 180.0
REQUEST_TIMEOUT_SECONDS = 90.0
REELS_ENDPOINT = "/v1/instagram/hashtags/reels"
EMPTY = "\u2014"

NO_SIGNALS = "No signals"
MAYBE_SIGNALS = "Maybe signals"
CLEAR_SIGNAL = "Clear signal"


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class TrackerError(Exception):
    """Base class for expected, user-facing errors."""


class InputError(TrackerError):
    """Invalid hashtag input or list file."""


class ConfigError(TrackerError):
    """Invalid CLI/environment configuration."""


class ApiError(TrackerError):
    """Datapal API or transport failure."""

    def __init__(
        self,
        code: str,
        message: str,
        http_status: Optional[int] = None,
        batch_id: Optional[str] = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.batch_id = batch_id


# ---------------------------------------------------------------------------
# Small utilities
# ---------------------------------------------------------------------------


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso_z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def parse_iso(value: Any) -> Optional[datetime]:
    if not value or not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    try:
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (ValueError, TypeError):
        return None


_COUNT_RE = re.compile(r"^\s*([+-]?\d+(?:\.\d+)?)\s*([kKmMbB]?)\s*$")


def to_int(value: Any) -> int:
    """Best-effort non-negative integer, accepting 12, '12', '2.1M', etc."""
    if value is None or isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return max(0, value)
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return 0
        return max(0, int(round(value)))
    if isinstance(value, str):
        match = _COUNT_RE.match(value)
        if not match:
            return 0
        multiplier = {"": 1.0, "k": 1e3, "m": 1e6, "b": 1e9}[match.group(2).lower()]
        try:
            return max(0, int(round(float(match.group(1)) * multiplier)))
        except (ValueError, OverflowError):
            return 0
    try:
        return max(0, int(value))
    except (TypeError, ValueError, OverflowError):
        return 0


def emit(stream: TextIO, text: str) -> None:
    stream.write(text if text.endswith("\n") else text + "\n")


def env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return max(0.0, float(raw))
    except ValueError:
        return default


def chunked(sequence: Sequence[Any], size: int) -> Iterable[Sequence[Any]]:
    for start in range(0, len(sequence), size):
        yield sequence[start : start + size]


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


def resolve_api_url(arg: Optional[str]) -> str:
    # An explicitly supplied empty value is an error, not a silent fallback.
    if arg is not None:
        source = arg
    else:
        env_value = os.environ.get("DATAPAL_API_URL")
        source = DEFAULT_API_URL if env_value is None else env_value
    raw = source.strip()
    if not raw:
        raise ConfigError("API URL must not be empty.")
    parsed = urlparse.urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ConfigError(
            f"Invalid API URL {raw!r}: expected an http(s) URL such as {DEFAULT_API_URL}."
        )
    return raw.rstrip("/")


def get_api_key() -> str:
    key = os.environ.get("DATAPAL_API_KEY", "").strip()
    if not key:
        raise ConfigError(
            "DATAPAL_API_KEY is not set. Export your Datapal API key in the shell "
            "(create one at https://datapal.dev/dashboard/keys). Do not paste keys into chat."
        )
    return key


# ---------------------------------------------------------------------------
# Target normalization
# ---------------------------------------------------------------------------


HASHTAG_RE = re.compile(r"^[a-z0-9_]{1,50}$")
COMMENT_LINE_RE = re.compile(r"^#(?:\s|$)")
SKIP_TOKEN_RE = re.compile(r"^(?:[-*\u2022]+|\d+[.)])$")


def normalize_hashtag(token: str) -> str:
    """Normalize a hashtag, #hashtag, or Instagram hashtag URL to a hashtag."""
    raw = (token or "").strip().strip("\"'")
    if not raw:
        raise InputError("empty hashtag")
    if "instagram.com/explore/tags/" in raw.lower():
        url = raw if re.match(r"^https?://", raw, re.I) else "https://" + raw.lstrip("/")
        parts = [p for p in urlparse.urlparse(url).path.split("/") if p]
        try:
            raw = urlparse.unquote(parts[parts.index("tags") + 1])
        except (ValueError, IndexError):
            raise InputError("URL has no /explore/tags/<hashtag> path") from None
    candidate = raw.lstrip("#").strip().lower()
    if not HASHTAG_RE.match(candidate):
        raise InputError("not a valid Instagram hashtag (use letters, numbers and underscores)")
    return candidate


def tokenize_text(text: str, *, strip_inline_comments: bool = False) -> List[str]:
    tokens: List[str] = []
    for raw_line in text.splitlines():
        line = raw_line.replace("\ufeff", "").strip()
        if not line:
            continue
        if strip_inline_comments:
            line = re.sub(r"\s+#(?=\s|$).*$", "", line).strip()
            if not line or COMMENT_LINE_RE.match(line):
                continue
            line = re.sub(r"^(?:[-*\u2022]+|\d+[.)])\s+", "", line)
        for piece in re.split(r"[,;\s]+", line):
            token = piece.strip().strip("\"'")
            if not token or SKIP_TOKEN_RE.match(token):
                continue
            tokens.append(token)
    return tokens


def expand_targets(raw_args: Sequence[str], stdin: Optional[TextIO]) -> List[str]:
    tokens: List[str] = []
    for arg in raw_args:
        if arg == "-":
            if stdin is None:
                raise InputError("cannot read hashtags from stdin")
            tokens.extend(tokenize_text(stdin.read(), strip_inline_comments=True))
            continue
        path = Path(arg).expanduser()
        url_like = "://" in arg or "instagram.com" in arg.lower()
        looks_like_path = not url_like and (
            os.sep in arg
            or arg.startswith("~")
            or arg.lower().endswith((".txt", ".csv", ".list", ".md"))
        )
        if path.is_dir():
            raise InputError(f"hashtag list path is a directory, not a file: {arg}")
        if path.is_file():
            try:
                text = path.read_text(encoding="utf-8-sig")
            except OSError as exc:
                raise InputError(f"could not read hashtag list {arg}: {exc}") from None
            tokens.extend(tokenize_text(text, strip_inline_comments=True))
        elif looks_like_path and not path.exists():
            raise InputError(f"hashtag list file not found: {arg}")
        else:
            tokens.extend(tokenize_text(arg, strip_inline_comments=False))
    return tokens


def parse_targets(raw_args: Sequence[str], stdin: Optional[TextIO] = None) -> List[str]:
    """Expand files/arguments, normalize hashtags, dedupe preserving order."""
    if not raw_args:
        raise InputError(
            "No Instagram hashtags provided. Pass hashtags (#memecoin), Instagram hashtag URLs, "
            "or a list file (one hashtag per line)."
        )
    tokens = expand_targets(raw_args, stdin)
    unique: List[str] = []
    seen = set()
    problems: List[str] = []
    for token in tokens:
        try:
            hashtag = normalize_hashtag(token)
        except InputError as exc:
            problems.append(f"{token!r}: {exc}")
            continue
        if hashtag not in seen:
            seen.add(hashtag)
            unique.append(hashtag)
    if problems:
        raise InputError("Invalid hashtag input(s):\n  - " + "\n  - ".join(problems))
    if not unique:
        raise InputError(
            "No Instagram hashtags found in the input. Pass hashtags (#memecoin) or a list file."
        )
    return unique


# ---------------------------------------------------------------------------
# Datapal API client
# ---------------------------------------------------------------------------


STATUS_CODE_DEFAULTS = {
    400: "invalid_input",
    401: "unauthorized",
    402: "insufficient_credits",
    404: "not_found",
    429: "rate_limited",
    500: "request_failed",
    503: "service_unavailable",
}


def _error_from_body(body: bytes, status: int) -> Tuple[str, str]:
    code = STATUS_CODE_DEFAULTS.get(status, f"http_{status}")
    message = f"HTTP {status}"
    text = body.decode("utf-8", "replace").strip() if body else ""
    if text:
        try:
            parsed = json.loads(text)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            err = parsed.get("error")
            if isinstance(err, dict):
                code = str(err.get("code") or code)
                message = str(err.get("message") or message)
            elif isinstance(err, str):
                code = err or code
                message = str(parsed.get("message") or message)
            elif isinstance(parsed.get("message"), str):
                message = parsed["message"]
        elif parsed is None:
            message = text[:300]
    return code, message


class DatapalClient:
    """Minimal Datapal REST client with bounded batch polling (no POST retries)."""

    def __init__(
        self,
        api_url: str,
        api_key: str,
        *,
        timeout: float = REQUEST_TIMEOUT_SECONDS,
        poll_interval: Optional[float] = None,
        poll_timeout: Optional[float] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        if not api_key:
            raise ConfigError("DATAPAL_API_KEY is required for API calls.")
        self.api_url = api_url.rstrip("/")
        self._api_key = api_key
        self.timeout = timeout
        self.poll_interval = (
            env_float("INSTATRENDS_POLL_INTERVAL", POLL_INTERVAL_SECONDS)
            if poll_interval is None
            else max(0.0, poll_interval)
        )
        self.poll_timeout = (
            env_float("INSTATRENDS_POLL_TIMEOUT", POLL_TIMEOUT_SECONDS)
            if poll_timeout is None
            else max(0.0, poll_timeout)
        )
        self.sleep_fn = sleep_fn

    def __repr__(self) -> str:  # never expose the key
        return f"DatapalClient(api_url={self.api_url!r})"

    def scrub(self, text: Any) -> str:
        cleaned = str(text)
        if self._api_key:
            cleaned = cleaned.replace(self._api_key, "[redacted]")
        cleaned = re.sub(r"(?i)Bearer\s+\S+", "Bearer [redacted]", cleaned)
        return cleaned

    def _request_json(self, method: str, path: str, payload: Any = None) -> Any:
        data = None
        if payload is not None:
            data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Accept": "application/json",
            "User-Agent": f"instagram-trends-monitoring-tool/{__version__}",
        }
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = urlrequest.Request(
            self.api_url + path, data=data, headers=headers, method=method
        )
        try:
            with urlrequest.urlopen(req, timeout=self.timeout) as response:
                body = response.read()
                status = getattr(response, "status", 200)
        except urlerror.HTTPError as exc:
            try:
                body = exc.read()
            except Exception:
                body = b""
            finally:
                try:
                    exc.close()
                except Exception:
                    pass
            code, message = _error_from_body(body, exc.code)
            raise ApiError(code, self.scrub(message), http_status=exc.code) from None
        except (urlerror.URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise ApiError("network_error", self.scrub(f"request failed: {reason}")) from None
        try:
            return json.loads(body.decode("utf-8", "replace"))
        except ValueError:
            raise ApiError(
                "invalid_response", f"API returned non-JSON (HTTP {status})."
            ) from None

    def post_batch(self, rows: List[Dict[str, Any]]) -> Dict[str, Any]:
        """POST a JSON array once, then poll if the batch is still running."""
        if not rows:
            raise ValueError("post_batch requires at least one row")
        response = self._request_json("POST", REELS_ENDPOINT, rows)
        return self._wait_for_batch(response)

    def _wait_for_batch(self, response: Any) -> Dict[str, Any]:
        if not isinstance(response, dict):
            raise ApiError("invalid_response", "Batch response was not a JSON object.")
        status = str(response.get("status") or "").lower()
        if status in ("queued", "running"):
            batch_id = response.get("batch_id")
            if not batch_id:
                raise ApiError("invalid_response", "Running batch response had no batch_id.")
            deadline = time.monotonic() + self.poll_timeout
            last_error: Optional[ApiError] = None
            while status in ("queued", "running"):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    extra = (
                        f" Last polling error: {last_error.code}: {last_error.message}."
                        if last_error
                        else ""
                    )
                    raise ApiError(
                        "poll_timeout",
                        (
                            f"Batch {batch_id} did not finish within {self.poll_timeout:g}s "
                            f"(last status: {status}). It may still be running; do NOT re-POST it. "
                            f"Poll GET /v1/batches/{batch_id} later.{extra}"
                        ),
                        batch_id=str(batch_id),
                    )
                self.sleep_fn(min(self.poll_interval, remaining))
                try:
                    response = self._request_json("GET", f"/v1/batches/{batch_id}")
                    last_error = None
                except ApiError as exc:
                    if exc.code == "network_error" or (exc.http_status and exc.http_status >= 500):
                        last_error = exc
                        continue
                    raise
                if not isinstance(response, dict):
                    raise ApiError("invalid_response", "Batch poll response was not a JSON object.")
                status = str(response.get("status") or "").lower()
        if status not in ("completed", "failed"):
            raise ApiError("invalid_response", f"Unexpected batch status: {status!r}.")
        if not isinstance(response.get("items"), list):
            raise ApiError("invalid_response", "Batch response is missing the items list.")
        return response


# ---------------------------------------------------------------------------
# Response parsing
# ---------------------------------------------------------------------------


def items_by_index(response: Dict[str, Any]) -> Dict[int, Dict[str, Any]]:
    mapped: Dict[int, Dict[str, Any]] = {}
    items = response.get("items") if isinstance(response, dict) else None
    if not isinstance(items, list):
        return mapped
    for position, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        raw_index = item.get("index")
        index = to_int(raw_index) if raw_index is not None else position
        mapped[index] = item
    return mapped


def parse_item_result(item: Optional[Dict[str, Any]], response: Dict[str, Any]) -> Dict[str, Any]:
    if isinstance(item, dict) and item.get("status") == "ok" and isinstance(item.get("data"), dict):
        reels = item["data"].get("reels")
        if not isinstance(reels, list):
            return {
                "status": "error",
                "code": "invalid_response",
                "message": "Item data was missing the reels list.",
            }
        return {"status": "ok", "reels": reels}
    if isinstance(item, dict):
        err = item.get("error")
        if isinstance(err, dict):
            return {
                "status": "error",
                "code": str(err.get("code") or "item_failed"),
                "message": str(err.get("message") or "Item failed."),
            }
        if isinstance(err, str) and err.strip():
            return {"status": "error", "code": "item_failed", "message": err}
        if item.get("status") == "ok":
            return {
                "status": "error",
                "code": "invalid_response",
                "message": "Item data was missing.",
            }
        return {
            "status": "error",
            "code": "item_failed",
            "message": f"Item finished with status {item.get('status')!r}.",
        }
    if str(response.get("status") or "").lower() == "failed":
        return {
            "status": "error",
            "code": "batch_failed",
            "message": "Batch failed without a result for this hashtag.",
        }
    return {
        "status": "error",
        "code": "missing_item",
        "message": "API returned no result for this hashtag.",
    }


def fetch_reels(client: DatapalClient, hashtags: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    results: Dict[str, Dict[str, Any]] = {}
    for batch in chunked(hashtags, BATCH_LIMIT):
        rows = [{"hashtag": hashtag, "pages": 1} for hashtag in batch]
        response = client.post_batch(rows)
        mapped = items_by_index(response)
        for index, hashtag in enumerate(batch):
            result = parse_item_result(mapped.get(index), response)
            if result["status"] == "error":
                result["message"] = client.scrub(result["message"])
            results[hashtag] = result
    return results


def author_username(author: Any) -> str:
    if isinstance(author, str):
        return author.strip().lstrip("@")
    while isinstance(author, dict):
        for key in ("username", "userName", "user_name", "handle"):
            value = author.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip().lstrip("@")
        author = author.get("user")
    return ""


def normalize_reel(raw: Any, position: int = 0) -> Optional[Dict[str, Any]]:
    """Convert one Datapal reel to a compact record. Engagement = likes + comments + shares."""
    if not isinstance(raw, dict):
        return None
    shortcode = raw.get("shortcode")
    shortcode = shortcode.strip() if isinstance(shortcode, str) else ""
    raw_url = raw.get("url")
    if not shortcode and isinstance(raw_url, str):
        parts = [p for p in urlparse.urlparse(raw_url).path.split("/") if p]
        shortcode = parts[-1] if parts else ""
    if not shortcode:
        return None
    url = (
        raw_url
        if isinstance(raw_url, str) and re.match(r"^https?://", raw_url, re.I)
        else f"https://www.instagram.com/reel/{shortcode}/"
    )
    stats = raw.get("stats") if isinstance(raw.get("stats"), dict) else {}
    listing = raw.get("listing") if isinstance(raw.get("listing"), dict) else {}
    listing_position = listing.get("position")
    if isinstance(listing_position, bool) or not isinstance(listing_position, int):
        listing_position = position
    likes, comments, shares = (
        to_int(stats.get(key)) for key in ("likeCount", "commentCount", "shareCount")
    )
    posted = parse_iso(raw.get("postedAt"))
    return {
        "shortcode": shortcode,
        "url": url,
        "author": author_username(raw.get("author")),
        "caption": " ".join(str(raw.get("caption") or "").split())[:500],
        "posted_at": iso_z(posted) if posted else None,
        "likes": likes,
        "comments": comments,
        "shares": shares,
        "engagement": likes + comments + shares,
        "listing_position": listing_position,
    }


def compute_metrics(hashtag: str, raw_reels: Sequence[Any], now: datetime) -> Dict[str, Any]:
    reels = [
        reel
        for position, raw in enumerate(raw_reels)
        if (reel := normalize_reel(raw, position)) is not None
    ]
    ranked = sorted(
        reels, key=lambda r: (-r["engagement"], r["listing_position"], r["shortcode"])
    )
    top = [{**reel, "rank": rank} for rank, reel in enumerate(ranked[:TOP_REELS], 1)]
    fresh = 0
    for reel in top:
        posted = parse_iso(reel["posted_at"])
        if posted is not None:
            age_hours = max(0.0, (now - posted).total_seconds() / 3600.0)
            if age_hours <= FRESH_HOURS:
                fresh += 1
    count = len(top)
    return {
        "hashtag": hashtag,
        "reels_returned": len(raw_reels),
        "reels_analyzed": count,
        "total_engagement": sum(reel["engagement"] for reel in top),
        "top_reel": top[0] if top else None,
        "fresh_count": fresh,
        "fresh_share": round(fresh / count, 4) if count else 0.0,
        "top_reels": top,
    }


# ---------------------------------------------------------------------------
# Daily brief
# ---------------------------------------------------------------------------


def rank_key(entry: Dict[str, Any]) -> Tuple[float, int, str]:
    return (-entry["points"], -entry["total_engagement"], entry["hashtag"])


def analyze(
    hashtags: Sequence[str], results: Dict[str, Dict[str, Any]], now: datetime
) -> Dict[str, Any]:
    entries: List[Dict[str, Any]] = []
    for hashtag in hashtags:
        result = results.get(hashtag) or {
            "status": "error",
            "code": "missing_item",
            "message": "API returned no result for this hashtag.",
        }
        if result.get("status") != "ok":
            entries.append(
                {
                    "hashtag": hashtag,
                    "status": "error",
                    "error_code": str(result.get("code") or "error"),
                    "error_message": str(result.get("message") or ""),
                    "reels_analyzed": None,
                    "total_engagement": None,
                    "top_reel": None,
                    "fresh_count": 0,
                    "fresh_share": 0.0,
                    "peer_median": None,
                    "ratio": None,
                    "points": 0,
                    "signal": None,
                }
            )
            continue
        metrics = compute_metrics(hashtag, result.get("reels") or [], now)
        entries.append(
            {
                "hashtag": hashtag,
                "status": "ok",
                "error_code": None,
                "error_message": None,
                **metrics,
                "peer_median": None,
                "ratio": None,
                "points": 0,
                "signal": NO_SIGNALS,
            }
        )

    usable = [e for e in entries if e["status"] == "ok" and e["reels_analyzed"] > 0]
    totals = [e["total_engagement"] for e in usable]
    for index, entry in enumerate(usable):
        others = [total for i, total in enumerate(totals) if i != index]
        peer_median = float(median(others)) if others else None
        ratio = entry["total_engagement"] / peer_median if peer_median else None
        points = 0
        if ratio is not None and ratio >= NOTABLE_RATIO:
            points += 2 if ratio >= STRONG_RATIO else 1
        if entry["fresh_count"] > 0 and entry["fresh_share"] >= FRESH_SHARE:
            points += 1
        entry["peer_median"] = peer_median
        entry["ratio"] = ratio
        entry["points"] = points
        entry["signal"] = (
            CLEAR_SIGNAL if points >= 2 else MAYBE_SIGNALS if points >= 1 else NO_SIGNALS
        )

    clear = sorted((e for e in usable if e["signal"] == CLEAR_SIGNAL), key=rank_key)
    maybe = sorted((e for e in usable if e["signal"] == MAYBE_SIGNALS), key=rank_key)
    failed = [e for e in entries if e["status"] != "ok"]
    ordered = sorted(
        (e for e in entries if e["status"] == "ok"), key=rank_key
    ) + sorted(failed, key=lambda e: e["hashtag"])

    if clear:
        status = CLEAR_SIGNAL
        names = ", ".join("#" + e["hashtag"] for e in clear)
        verb = "stands" if len(clear) == 1 else "stand"
        noun = "hashtag" if len(clear) == 1 else "hashtags"
        summary = f"{len(clear)} {noun} {verb} out today: {names}."
    elif maybe:
        status = MAYBE_SIGNALS
        names = ", ".join("#" + e["hashtag"] for e in maybe)
        summary = f"Nothing stands out clearly; worth a look: {names}."
    else:
        status = NO_SIGNALS
        if usable:
            summary = f"Nothing stands out across the {len(hashtags)} hashtags today."
        else:
            summary = "No hashtag reels were available to analyze today."

    return {
        "captured_at": iso_z(now),
        "status": status,
        "summary": summary,
        "hashtags": ordered,
        "clear_signals": clear,
        "maybe_signals": maybe,
        "failures": failed,
    }


def fmt_int(value: Optional[int]) -> str:
    if value is None:
        return EMPTY
    return f"{int(value):,}"


def clean_inline(text: Any, limit: Optional[int] = None) -> str:
    cleaned = re.sub(r"\s+", " ", str(text or "")).strip()
    if limit and len(cleaned) > limit:
        cleaned = cleaned[: limit - 1].rstrip() + "\u2026"
    return (
        cleaned.replace("\\", "\\\\")
        .replace("[", "\\[")
        .replace("]", "\\]")
        .replace("|", "\\|")
    )


def reel_label(top: Dict[str, Any]) -> str:
    author = top.get("author") or ""
    caption = top.get("caption") or ""
    text = " \u00b7 ".join(
        part for part in (f"@{author}" if author else "", caption) if part
    )
    return clean_inline(text, 44) or "Reel"


def render_signal_entry(entry: Dict[str, Any]) -> List[str]:
    parts: List[str] = []
    if entry["ratio"] is not None and entry["peer_median"] is not None:
        parts.append(
            f"total engagement {fmt_int(entry['total_engagement'])} "
            f"({entry['ratio']:.1f}\u00d7 the typical other hashtag, "
            f"{fmt_int(entry['peer_median'])})"
        )
    else:
        parts.append(f"total engagement {fmt_int(entry['total_engagement'])}")
    parts.append(
        f"{entry['fresh_count']} of {entry['reels_analyzed']} top reels posted in the last "
        f"{int(FRESH_HOURS)} hours"
    )
    lines = [f"- **#{entry['hashtag']}** \u2014 " + "; ".join(parts) + "."]
    top = entry["top_reel"]
    if top is not None:
        lines.append(
            f"  - Top reel: [{reel_label(top)}]({top['url']}) \u2014 "
            f"{fmt_int(top['engagement'])} engagement"
        )
    return lines


def render_markdown(brief: Dict[str, Any]) -> str:
    date = str(brief["captured_at"])[:10]
    lines = [
        f"# Instagram Daily Brief \u2014 {date}",
        "",
        f"**Status: {brief['status']}** \u2014 {brief['summary']}",
        "",
        "## Clear signal",
        "",
    ]
    if brief["clear_signals"]:
        for entry in brief["clear_signals"]:
            lines.extend(render_signal_entry(entry))
    else:
        lines.append("None today.")
    lines.extend(["", "## Maybe signals", ""])
    if brief["maybe_signals"]:
        for entry in brief["maybe_signals"]:
            lines.extend(render_signal_entry(entry))
    else:
        lines.append("None today.")
    lines.extend(
        [
            "",
            "## All hashtags",
            "",
            "| Hashtag | Signal | Reels | Total engagement | Top reel | Top reel engagement |",
            "|---|---|---:|---:|---|---:|",
        ]
    )
    for entry in brief["hashtags"]:
        link = (
            f"[#{entry['hashtag']}](https://www.instagram.com/explore/tags/{entry['hashtag']}/)"
        )
        if entry["status"] != "ok":
            code = clean_inline(entry.get("error_code") or "error", 40)
            lines.append(
                f"| {link} | error ({code}) | {EMPTY} | {EMPTY} | {EMPTY} | {EMPTY} |"
            )
            continue
        top = entry["top_reel"]
        if top is not None:
            top_cell = f"[{reel_label(top)}]({top['url']})"
            top_engagement = fmt_int(top["engagement"])
        else:
            top_cell = "no reels"
            top_engagement = EMPTY
        lines.append(
            f"| {link} | {entry['signal']} | {fmt_int(entry['reels_analyzed'])} "
            f"| {fmt_int(entry['total_engagement'])} | {top_cell} | {top_engagement} |"
        )
    lines.extend(
        [
            "",
            "Engagement = likes + comments + shares. Each hashtag's top 12 reels are ranked by "
            "engagement. A hashtag gets 2 points when its total engagement is at least 2.5\u00d7 "
            "the typical other hashtag (1 point at 1.75\u00d7) and 1 point when at least half of "
            "its top reels were posted in the last 48 hours. 2+ points = Clear signal; "
            "1 point = Maybe signals; 0 = No signals.",
        ]
    )
    if brief["failures"]:
        lines.extend(["", "## Failures", ""])
        for entry in brief["failures"]:
            code = clean_inline(entry.get("error_code") or "error", 40)
            message = clean_inline(entry.get("error_message") or "", 120)
            detail = f"{code}: {message}" if message else code
            lines.append(f"- `#{entry['hashtag']}` \u2014 hashtag lookup failed ({detail})")
    return "\n".join(lines) + "\n"


def render_dry_run(hashtags: Sequence[str], api_url: str) -> str:
    batches = math.ceil(len(hashtags) / BATCH_LIMIT)
    lines = [
        "# Dry run \u2014 no API calls made",
        "",
        f"**API URL:** {api_url}",
        f"**Hashtags:** {len(hashtags)}",
        "",
        "## Calls behind it",
        "",
        f"1. `POST {api_url}{REELS_ENDPOINT}` \u2014 {batches} batch(es) of up to {BATCH_LIMIT} hashtags (`pages=1`)",
        "",
        "## Hashtags",
        "",
    ]
    lines.extend(f"- `#{hashtag}`" for hashtag in hashtags)
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="instatrends.py",
        description=(
            "Fetch Instagram hashtag reels with the Datapal API and print a daily brief "
            "with one status: No signals, Maybe signals or Clear signal."
        ),
        epilog=(
            "Environment:\n"
            "  DATAPAL_API_KEY            Datapal API key (never printed or logged)\n"
            "  DATAPAL_API_URL            Override API base URL (default https://api.datapal.dev)\n"
            "  INSTATRENDS_POLL_INTERVAL / INSTATRENDS_POLL_TIMEOUT  Batch polling controls\n\n"
            "Exit codes: 0 brief generated, 1 API/network failure, 2 usage/configuration/input error."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    track_cmd = sub.add_parser(
        "track",
        help="Fetch hashtag reels and print today's brief",
        description=(
            "Track hashtags, #hashtags, Instagram hashtag URLs, or list files (one per line). "
            "Makes one batched call for each hashtag's reels."
        ),
    )
    track_cmd.add_argument(
        "targets",
        nargs="*",
        metavar="TARGET",
        help="Hashtag, #hashtag, Instagram hashtag URL, path to a list file, or '-' for stdin.",
    )
    track_cmd.add_argument(
        "--api-url",
        default=None,
        help="Datapal API base URL (default: $DATAPAL_API_URL or https://api.datapal.dev).",
    )
    track_cmd.add_argument(
        "--dry-run",
        action="store_true",
        help="Show parsed hashtags and the batch call without calling the API.",
    )
    return parser


def main(
    argv: Optional[Sequence[str]] = None,
    *,
    stdout: Optional[TextIO] = None,
    stderr: Optional[TextIO] = None,
    stdin: Optional[TextIO] = None,
) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr
    inp = stdin if stdin is not None else sys.stdin

    try:
        api_url = resolve_api_url(args.api_url)
        hashtags = parse_targets(args.targets, inp)
    except (InputError, ConfigError) as exc:
        print(f"Error: {exc}", file=err)
        return 2

    if args.dry_run:
        emit(out, render_dry_run(hashtags, api_url))
        return 0

    try:
        api_key = get_api_key()
    except ConfigError as exc:
        print(f"Error: {exc}", file=err)
        return 2

    try:
        client = DatapalClient(api_url, api_key)
        results = fetch_reels(client, hashtags)
    except ApiError as exc:
        print(f"Error: {exc.code}: {exc.message}", file=err)
        return 1

    brief = analyze(hashtags, results, now_utc())
    emit(out, render_markdown(brief))
    ok_count = sum(1 for entry in brief["hashtags"] if entry["status"] == "ok")
    analyzed = sum(
        1
        for entry in brief["hashtags"]
        if entry["status"] == "ok" and entry["reels_analyzed"] > 0
    )
    if ok_count == 0:
        print(
            f"Error: no hashtags were tracked (all {len(hashtags)} lookup(s) failed).",
            file=err,
        )
        return 1
    if analyzed == 0:
        print("Error: no reels were returned for any hashtag.", file=err)
        return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except BrokenPipeError:
        try:
            sys.stdout.close()
        except Exception:
            pass
        sys.exit(0)
