"""Daily EA official Madden 27 news-page Title Update check (Q1, JR 2026-12-18).

Fetches the configured official news/updates page directly with the Python standard library
(no paid search/API service), parses the newest **Title Update** entry (title, date, URL and a
content fingerprint), and compares it with the stored web baseline. A newly posted Title Update
is the **only** trigger for launching the updater; a fetch/parse problem fails closed (no probe,
no launch, no rebuild) and local filesystem hints stay secondary.

Tests never touch the network: ``fetch_news_updates`` accepts an injectable ``fetcher(url)``.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import html as html_lib
import json
import re
import urllib.request
from html.parser import HTMLParser

from tools.mod_update_watch import utc_now

DEFAULT_NEWS_URL = "https://www.ea.com/games/madden-nfl/madden-nfl-27/news"
USER_AGENT = "ProjectMu-mod-update-watch/1.0 (+https://github.com/jrereyi2000; local watcher)"

TITLE_UPDATE_RE = re.compile(r"title[\s_\-]*update", re.IGNORECASE)
ISO_DATE_RE = re.compile(r"\b(20\d{2})-(\d{1,2})-(\d{1,2})\b")
US_DATE_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(20\d{2})\b")
MONTH_NAMES = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9, "oct": 10, "october": 10,
    "nov": 11, "november": 11, "dec": 12, "december": 12,
}
MONTH_DATE_RE = re.compile(
    r"\b(" + "|".join(sorted(MONTH_NAMES, key=len, reverse=True)) +
    r")\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(20\d{2})\b",
    re.IGNORECASE,
)

WEB_STATUS_FAILED = "WEB_CHECK_FAILED"
WEB_STATUS_NO_ENTRY = "NO_TITLE_UPDATE_FOUND"
WEB_STATUS_BASELINE_INIT = "WEB_BASELINE_INITIALIZED"
WEB_STATUS_NO_NEW = "NO_NEW_UPDATE_POST"
WEB_STATUS_UPDATE_POSTED = "UPDATE_POSTED"

TERMINAL_PENDING_STATUSES = frozenset({
    "CONFIRMED_HANDLED", "RESOLVED", "BASELINE_ACCEPTED",
})


def _clean_text(value, limit=None):
    text = " ".join(str(value or "").split())
    if limit is not None and len(text) > limit:
        return text[:limit].rstrip() + "…"
    return text


def parse_date(text):
    """Best-effort date -> ISO ``YYYY-MM-DD`` (or None). Accepts ISO, US and Month D, YYYY."""
    if not text:
        return None
    raw = str(text)
    m = ISO_DATE_RE.search(raw)
    if m:
        try:
            return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            pass
    m = US_DATE_RE.search(raw)
    if m:
        try:
            return dt.date(int(m.group(3)), int(m.group(1)), int(m.group(2))).isoformat()
        except ValueError:
            pass
    m = MONTH_DATE_RE.search(raw)
    if m:
        month = MONTH_NAMES.get(m.group(1).lower())
        if month:
            try:
                return dt.date(int(m.group(3)), month, int(m.group(2))).isoformat()
            except ValueError:
                pass
    return None


def _extract_date_value(value):
    """A JSON date value might be an ISO timestamp, epoch seconds/millis, or a display string."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        secs = float(value)
        if secs > 1e12:
            secs /= 1000.0
        try:
            return dt.datetime.fromtimestamp(secs, dt.timezone.utc).date().isoformat()
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    if text.isdigit() and len(text) >= 10:
        try:
            return _extract_date_value(int(text))
        except ValueError:
            return None
    return parse_date(text)


def resolve_url(href, base_url):
    text = str(href or "").strip()
    if not text:
        return base_url
    try:
        from urllib.parse import urljoin
        return urljoin(base_url, text)
    except Exception:  # noqa: BLE001
        return text


def entry_fingerprint(title, date, url, content):
    material = "\n".join([
        _clean_text(title),
        _clean_text(date),
        _clean_text(url),
        _clean_text(content),
    ])
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def make_entry(*, title, date_raw, url, content="", source="html", order=0):
    title = _clean_text(title, 500)
    content = _clean_text(content, 2000)
    date = _extract_date_value(date_raw) if date_raw is not None else None
    if date is None:
        date = parse_date(title) or parse_date(content)
    url = _clean_text(url, 2000)
    fingerprint = entry_fingerprint(title, date, url, content)
    return {
        "title": title,
        "date": date,
        "date_raw": _clean_text(date_raw, 200) or (date or None),
        "url": url,
        "content": content,
        "content_sha256": hashlib.sha256(content.encode("utf-8")).hexdigest() if content else None,
        "fingerprint": fingerprint,
        "source": source,
        "order": order,
    }


def _looks_like_title_update(*values):
    for value in values:
        if value and TITLE_UPDATE_RE.search(str(value)):
            return True
    return False


class _NewsHTMLParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.anchors = []
        self.scripts = []
        self._anchor = None
        self._script = None
        self._script_type = None
        self._order = 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        attrd = {str(k).lower(): (v or "") for k, v in attrs}
        if tag == "a":
            self._anchor = {"href": attrd.get("href", ""), "title": attrd.get("title", ""),
                            "aria": attrd.get("aria-label", ""), "text": [], "order": self._order}
            self._order += 1
        elif tag == "script":
            self._script = []
            self._script_type = (attrd.get("type") or "").lower()
            self._script_id = attrd.get("id", "")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "a" and self._anchor is not None:
            text = _clean_text(" ".join(self._anchor.pop("text")))
            anchor = dict(self._anchor)
            anchor["text"] = text
            self.anchors.append(anchor)
            self._anchor = None
        elif tag == "script" and self._script is not None:
            text = "".join(self._script)
            self._script = None
            self.scripts.append({"type": self._script_type or "", "id": getattr(self, "_script_id", ""),
                                 "text": text})

    def handle_data(self, data):
        if self._anchor is not None:
            self._anchor["text"].append(data)
        if self._script is not None:
            self._script.append(data)


def _walk_json_news(obj, base_url, out, counter, depth=0):
    """Recursively find Title Update entry-like dicts in embedded JSON (Next.js/JSON-LD)."""
    if depth > 30:
        return
    if isinstance(obj, dict):
        titles = [obj.get(k) for k in ("title", "name", "headline", "label") if isinstance(obj.get(k), str)]
        urls = [obj.get(k) for k in ("url", "href", "link", "path", "slug", "uri") if isinstance(obj.get(k), str)]
        url_like = [u for u in urls if TITLE_UPDATE_RE.search(str(u))]
        if url_like:
            urls = url_like + [u for u in urls if u not in url_like]
        if _looks_like_title_update(*titles, *urls):
            title = next((t for t in titles if TITLE_UPDATE_RE.search(str(t))),
                         titles[0] if titles else "")
            href = next((u for u in urls if TITLE_UPDATE_RE.search(str(u))),
                        urls[0] if urls else "")
            date_val = None
            for k in ("date", "publishedDate", "published_at", "publishDate", "pubDate",
                      "updatedDate", "createdDate", "displayDate"):
                if obj.get(k) is not None:
                    date_val = obj.get(k)
                    break
            content = ""
            for k in ("description", "summary", "excerpt", "body", "text", "subtitle"):
                val = obj.get(k)
                if isinstance(val, str) and val.strip():
                    content = val
                    break
            if title and (href or date_val or content):
                counter[0] += 1
                out.append(make_entry(
                    title=title, date_raw=date_val if date_val is not None else parse_date(title),
                    url=resolve_url(href, base_url), content=content, source="json",
                    order=counter[0],
                ))
        for key, value in obj.items():
            if isinstance(value, (dict, list)):
                _walk_json_news(value, base_url, out, counter, depth + 1)
    elif isinstance(obj, list):
        for item in obj:
            _walk_json_news(item, base_url, out, counter, depth + 1)


def _entries_from_json(scripts, base_url):
    out = []
    counter = [0]
    for script in scripts:
        text = (script.get("text") or "").strip()
        if not text or "{" not in text and "[" not in text:
            continue
        try:
            parsed = json.loads(text)
        except (ValueError, TypeError):
            continue
        _walk_json_news(parsed, base_url, out, counter)
    return out


def _entries_from_anchors(anchors, base_url):
    out = []
    for anchor in anchors:
        href = anchor.get("href") or ""
        text = anchor.get("text") or ""
        title = anchor.get("title") or anchor.get("aria") or ""
        haystack = (title, text, href)
        if not _looks_like_title_update(*haystack):
            continue
        # Skip the bare news/updates hub link unless it actually carries Title Update text.
        if not _looks_like_title_update(title, text) and not TITLE_UPDATE_RE.search(href):
            continue
        display = title if _looks_like_title_update(title) else (text or href)
        # Prefer a compact first sentence/line as the title; keep the full text as content.
        compact = _clean_text(display, 500)
        out.append(make_entry(
            title=compact, date_raw=parse_date(compact) or parse_date(text),
            url=resolve_url(href, base_url), content=text, source="html", order=anchor.get("order", 0),
        ))
    return out


def _entries_from_visible_text(raw_html, base_url):
    text = re.sub(r"(?is)<script\b.*?</script>", " ", raw_html)
    text = re.sub(r"(?is)<style\b.*?</style>", " ", text)
    text = re.sub(r"(?s)<[^>]+>", "\n", text)
    text = html_lib.unescape(text)
    lines = [_clean_text(line) for line in text.splitlines()]
    lines = [line for line in lines if line]
    out = []
    for idx, line in enumerate(lines):
        if not TITLE_UPDATE_RE.search(line):
            continue
        # Title Update titles are usually short; avoid huge paragraph blocks as titles.
        title = line if len(line) <= 300 else line[:300].rstrip()
        around = " ".join(lines[idx:idx + 3])
        out.append(make_entry(
            title=title, date_raw=parse_date(around), url=base_url,
            content=around, source="text", order=idx,
        ))
    return out


def _dedupe_entries(entries, base_url=None):
    chosen = {}
    base = str(base_url or "").rstrip("/").lower()
    source_rank = {"json": 3, "html": 2, "text": 1}
    for entry in entries:
        key_url = (entry.get("url") or "").split("#", 1)[0].rstrip("/").lower()
        key_title = _clean_text(entry.get("title")).lower()
        if key_url and key_url != base:
            key = (key_url,)
        else:
            key = ("", key_title, entry.get("date"))
        prev = chosen.get(key)
        if prev is None:
            chosen[key] = entry
            continue
        rank_new = source_rank.get(entry.get("source"), 0)
        rank_prev = source_rank.get(prev.get("source"), 0)
        if rank_new > rank_prev or (
                rank_new == rank_prev
                and len(entry.get("content") or "") > len(prev.get("content") or "")):
            chosen[key] = entry
    return list(chosen.values())


def _entry_sort_key(entry):
    date = entry.get("date")
    if date:
        try:
            ordinal = dt.date.fromisoformat(date).toordinal()
        except ValueError:
            ordinal = None
    else:
        ordinal = None
    order = entry.get("order")
    order = order if isinstance(order, int) else 999999
    if ordinal is not None:
        return (0, -ordinal, order)
    return (1, 0, order)


def parse_news_html(html_text, base_url=DEFAULT_NEWS_URL):
    """Parse Title Update entries from EA's news page HTML; returns entries newest-first."""
    if not isinstance(html_text, str) or not html_text.strip():
        return []
    parser = _NewsHTMLParser()
    try:
        parser.feed(html_text)
        parser.close()
    except Exception:  # noqa: BLE001 - malformed HTML still gets a regex/text fallback
        pass
    entries = []
    entries += _entries_from_json(parser.scripts, base_url)
    entries += _entries_from_anchors(parser.anchors, base_url)
    if not entries:
        entries = _entries_from_visible_text(html_text, base_url)
    # Fill a missing description from an anchor's text when JSON gave us a title/url only.
    if entries:
        by_url = {}
        for anchor in _entries_from_anchors(parser.anchors, base_url):
            by_url.setdefault(anchor.get("url"), anchor)
        for entry in entries:
            if not entry.get("content"):
                other = by_url.get(entry.get("url"))
                if other and other.get("content"):
                    entry["content"] = other["content"]
                    entry["content_sha256"] = other["content_sha256"]
                    entry["fingerprint"] = entry_fingerprint(
                        entry["title"], entry["date"], entry["url"], entry["content"])
    entries = _dedupe_entries(entries, base_url=base_url)
    entries.sort(key=_entry_sort_key)
    for idx, entry in enumerate(entries):
        entry["rank"] = idx
    return entries


def _http_get(url, *, timeout=30):
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - configured https URL
        raw = resp.read(4_000_000)
        charset = resp.headers.get_content_charset() or "utf-8"
        return raw.decode(charset, errors="replace")


def fetch_news_updates(url=DEFAULT_NEWS_URL, *, fetcher=None, timeout=30, now=None):
    """Fetch + parse the EA news page. Never raises; fetch/parse failures are ``ok: False``."""
    checked_at = now or utc_now()
    base = {
        "ok": False,
        "available": False,
        "url": url,
        "checked_at": checked_at,
        "entries": [],
        "entry_count": 0,
        "newest": None,
        "error": None,
    }
    try:
        if fetcher is not None:
            raw = fetcher(url)
        else:
            raw = _http_get(url, timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - a fetch problem must fail closed, never crash daily run
        base["error"] = f"news fetch failed: {exc}"
        return base
    if not isinstance(raw, str) or not raw.strip():
        base["error"] = "news fetch returned empty/non-text content"
        return base
    try:
        entries = parse_news_html(raw, base_url=url)
    except Exception as exc:  # noqa: BLE001
        base["error"] = f"news parse failed: {exc}"
        return base
    base.update(ok=True, available=True, entries=entries, entry_count=len(entries),
                newest=entries[0] if entries else None)
    if not entries:
        base["error"] = None
    return base


def stored_web_baseline(state_doc):
    web = (state_doc or {}).get("web_updates")
    if not isinstance(web, dict):
        return None
    baseline = web.get("baseline") or web.get("newest")
    return baseline if isinstance(baseline, dict) and baseline.get("fingerprint") else None


def pending_unresolved(state_doc):
    pending = (state_doc or {}).get("pending_update")
    if not isinstance(pending, dict):
        return None
    status = str(pending.get("status") or "")
    if status in TERMINAL_PENDING_STATUSES or pending.get("handled_for_build"):
        return None
    if not isinstance(pending.get("web_update"), dict):
        return None
    return pending


def evaluate_web_update(state_doc, check, *, now=None):
    """Compare a parsed news check to stored state -> web status and whether PC work is needed.

    - fetch/parse failure -> ``WEB_CHECK_FAILED`` (fail closed; never a candidate)
    - first successful check with no stored web baseline -> seed baseline, no candidate
    - newest Title Update fingerprint differs from baseline -> ``UPDATE_POSTED`` candidate
    - an unresolved pending_update (same posted update, retrying confirmation) -> candidate retry
    - otherwise -> ``NO_NEW_UPDATE_POST`` (do not probe/launch anything)
    """
    state_doc = state_doc or {}
    pending = pending_unresolved(state_doc)
    if not check or not check.get("ok"):
        return {
            "web_status": WEB_STATUS_FAILED,
            "candidate": False,
            "new_post": False,
            "new_entry": None,
            "pending": pending,
            "error": (check or {}).get("error") or "news check unavailable",
            "checked_at": (check or {}).get("checked_at") or now or utc_now(),
        }
    newest = check.get("newest")
    if not newest:
        return {
            "web_status": WEB_STATUS_NO_ENTRY,
            "candidate": bool(pending),
            "new_post": False,
            "new_entry": None,
            "pending": pending,
            "error": None,
            "checked_at": check.get("checked_at") or now or utc_now(),
        }
    baseline = stored_web_baseline(state_doc)
    if not baseline:
        return {
            "web_status": WEB_STATUS_BASELINE_INIT,
            "candidate": bool(pending),
            "new_post": False,
            "new_entry": newest,
            "pending": pending,
            "error": None,
            "checked_at": check.get("checked_at") or now or utc_now(),
        }
    base_fp = baseline.get("fingerprint")
    new_fp = newest.get("fingerprint")
    if base_fp != new_fp:
        return {
            "web_status": WEB_STATUS_UPDATE_POSTED,
            "candidate": True,
            "new_post": True,
            "new_entry": newest,
            "previous_baseline": baseline,
            "pending": pending,
            "error": None,
            "checked_at": check.get("checked_at") or now or utc_now(),
        }
    return {
        "web_status": WEB_STATUS_NO_NEW,
        "candidate": bool(pending),
        "new_post": False,
        "new_entry": newest,
        "pending": pending,
        "error": None,
        "checked_at": check.get("checked_at") or now or utc_now(),
    }
