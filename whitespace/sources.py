"""Keyless HTTP helpers.

Everything whitespace talks to is public and keyless: the GitHub REST API
(unauthenticated), the Hacker News Algolia API, DuckDuckGo's HTML endpoint, and
raw GitHub content. Polite by default: short timeouts, a real User-Agent, a bounded read, and
explicit errors when a source rate-limits, disappears or answers with something
that is not JSON, so callers can degrade gracefully instead of crashing.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

USER_AGENT = "whitespace-ai/0.1.0 (+https://github.com/X0D4N/whitespace)"


class SourceUnavailable(Exception):
    """The source could not be reached or returned an unexpected status."""


class RateLimited(Exception):
    """The source asked us to slow down (HTTP 403/429 on keyless endpoints)."""


# A public JSON endpoint that answers with more than this is not the answer we
# asked for; reading it unbounded would let one hostile or broken response sit
# in memory for the whole process.
MAX_BYTES = 8 * 1024 * 1024


def _read_body(resp, url: str) -> str:
    """Read at most MAX_BYTES and refuse anything longer."""
    body = resp.read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES:
        raise SourceUnavailable(f"{url}: response larger than {MAX_BYTES} bytes")
    return body.decode("utf-8", "replace")


def fetch(url: str, timeout: int = 15) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return _read_body(resp, url)
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 429):
            raise RateLimited(f"{url} -> HTTP {exc.code}") from exc
        raise SourceUnavailable(f"{url} -> HTTP {exc.code}") from exc
    except Exception as exc:  # DNS, TLS, timeouts, refused connections
        raise SourceUnavailable(f"{url}: {exc}") from exc


def fetch_json(url: str, timeout: int = 15) -> dict | list:
    """Parse a JSON body, mapping a non-JSON answer (an HTML bot-wall page, a
    rate-limit notice) to SourceUnavailable so every caller's degrade path
    handles it like any other dead source."""
    raw = fetch(url, timeout)
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SourceUnavailable(f"{url}: not JSON ({exc.msg})") from exc
