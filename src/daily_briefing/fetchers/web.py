from __future__ import annotations

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from ..config import CustomMetricConfig, PersonnelSourceConfig
from .base import RawArticle, WebPageResult, extract_date_hint
from .browser import DEFAULT_USER_AGENT, PlaywrightBrowserManager

WAF_MARKERS = (
    "__jsl_clearance",
    "acw_sc__v2",
    "verify your browser",
    "enable javascript",
    "人机验证",
    "安全检查",
)

HARD_NETWORK_ERROR_TOKENS = (
    "network is unreachable",
    "name or service not known",
    "nodename nor servname",
    "no route to host",
    "connection refused",
    "temporary failure in name resolution",
)

NO_PLAYWRIGHT_FALLBACK_STATUSES = frozenset({404, 410, 420, 429})

DEFAULT_HTTP_HEADERS = {
    "User-Agent": DEFAULT_USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}


class HttpFetchSession:
    """Thread-safe pooled httpx client with per-host concurrency throttling."""

    def __init__(self, *, max_per_host: int = 3) -> None:
        self.max_per_host = max(1, max_per_host)
        self._lock = threading.Lock()
        self._host_locks: dict[str, threading.Semaphore] = {}
        self.client = httpx.Client(
            timeout=httpx.Timeout(6.5, connect=3.5),
            follow_redirects=True,
            verify=False,
            headers=DEFAULT_HTTP_HEADERS,
            limits=httpx.Limits(max_connections=48, max_keepalive_connections=24),
        )

    def _get_host_semaphore(self, host: str) -> threading.Semaphore:
        with self._lock:
            sem = self._host_locks.get(host)
            if sem is None:
                sem = threading.Semaphore(self.max_per_host)
                self._host_locks[host] = sem
            return sem

    def get(self, url: str, *, timeout: float | None = None) -> httpx.Response:
        host = urlparse(url).hostname or ""
        sem = self._get_host_semaphore(host)
        req_timeout = (
            httpx.Timeout(timeout, connect=min(3.5, timeout))
            if timeout is not None
            else httpx.USE_CLIENT_DEFAULT
        )
        with sem:
            return self.client.get(url, timeout=req_timeout)

    def close(self) -> None:
        self.client.close()

    def __enter__(self) -> HttpFetchSession:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def _is_hard_network_error(exc: Exception) -> bool:
    if isinstance(exc, (httpx.ConnectError, httpx.TimeoutException)):
        return True
    msg = str(exc).lower()
    return any(tok in msg for tok in HARD_NETWORK_ERROR_TOKENS)


def decode_html_bytes(raw: bytes, header_charset: str | None = None, forced: str | None = None) -> str:
    """Robustly decode Chinese/UTF-8 web pages without mojibake."""
    candidates: list[str] = []
    if forced:
        candidates.append(forced)
    if header_charset:
        candidates.append(header_charset)

    meta_m = re.search(rb'charset=["\']?\s*([a-zA-Z0-9_-]+)', raw[:3000], re.I)
    if meta_m:
        candidates.append(meta_m.group(1).decode("ascii", "ignore"))

    candidates.extend(["utf-8", "gb18030", "gbk"])
    seen: set[str] = set()
    for enc in candidates:
        norm = enc.lower().strip()
        if not norm or norm in seen:
            continue
        seen.add(norm)
        if norm in {"gb2312", "gbk"}:
            norm = "gb18030"
        try:
            return raw.decode(norm)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("utf-8", errors="replace")


def _looks_like_waf_or_empty(html: str) -> bool:
    if not html or len(html.strip()) < 300:
        return True
    lower = html[:3000].lower()
    if any(marker in lower for marker in WAF_MARKERS) and len(html) < 8000:
        return True
    return False


def fetch_page(
    url: str,
    *,
    fetcher: str = "web",
    fallback_playwright: bool = True,
    browser: PlaywrightBrowserManager | None = None,
    wait_selector: str | None = None,
    encoding: str | None = None,
    timeout_seconds: float = 6.5,
    http_session: HttpFetchSession | None = None,
) -> WebPageResult:
    """Fetch a webpage using httpx (lightweight) and/or Playwright (headless Chromium)."""
    if fetcher == "playwright":
        if browser is None:
            return WebPageResult(
                ok=False,
                url=url,
                fetcher_used="playwright",
                error="Playwright manager not initialized",
            )
        return browser.fetch(url, wait_selector=wait_selector)

    start = time.monotonic()
    last_error = ""
    status_code = 0
    skip_pw_fallback = False
    try:
        if http_session is not None:
            resp = http_session.get(url, timeout=timeout_seconds)
        else:
            with httpx.Client(
                timeout=httpx.Timeout(timeout_seconds, connect=min(3.5, timeout_seconds)),
                follow_redirects=True,
                verify=False,
                headers=DEFAULT_HTTP_HEADERS,
            ) as client:
                resp = client.get(url)
        status_code = resp.status_code
        if status_code < 400:
            html = decode_html_bytes(
                resp.content,
                header_charset=resp.charset_encoding,
                forced=encoding,
            )
            if not _looks_like_waf_or_empty(html):
                return WebPageResult(
                    ok=True,
                    url=str(resp.url),
                    html=html,
                    status_code=status_code,
                    fetcher_used="httpx",
                    duration_ms=int((time.monotonic() - start) * 1000),
                )
            last_error = "Empty or JS-challenge HTML from httpx"
        else:
            last_error = f"HTTP {status_code}"
            skip_pw_fallback = status_code in NO_PLAYWRIGHT_FALLBACK_STATUSES
    except Exception as exc:
        last_error = f"httpx error: {exc}"
        skip_pw_fallback = _is_hard_network_error(exc)

    if fallback_playwright and browser is not None and not skip_pw_fallback:
        pw_res = browser.fetch(url, wait_selector=wait_selector)
        if pw_res.ok:
            pw_res.fetcher_used = "playwright (fallback)"
            return pw_res
        last_error = f"{last_error}; {pw_res.error}"

    return WebPageResult(
        ok=False,
        url=url,
        status_code=status_code,
        fetcher_used="httpx",
        duration_ms=int((time.monotonic() - start) * 1000),
        error=last_error,
    )


def extract_clean_body(html: str, url: str = "") -> str:
    """Extract clean article text via trafilatura with BeautifulSoup fallback."""
    if not html:
        return ""
    try:
        import trafilatura

        extracted = trafilatura.extract(
            html,
            url=url or None,
            include_comments=False,
            include_tables=True,
            favor_precision=False,
        )
        if extracted and len(extracted.strip()) >= 40:
            return extracted.strip()
    except Exception:
        pass

    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "noscript", "header", "footer", "nav"]):
        tag.decompose()
    paragraphs = [
        re.sub(r"\s+", " ", p.get_text(" ", strip=True))
        for p in soup.find_all(["p", "div", "li"])
    ]
    cleaned = "\n".join(p for p in paragraphs if len(p) >= 12)
    return cleaned[:4000]


def _normalize_title(raw: str) -> str:
    text = re.sub(r"\s+", " ", raw or "").strip()
    # Strip trailing bracketed dates like [2026/12/23] or 2026-12-23 for clean display
    text = re.sub(r"\s*[\[\(]?20\d{2}[-/.]\d{1,2}[-/.]\d{1,2}[\]\)]?\s*$", "", text).strip()
    text = re.sub(r"\s*\d{2}-\d{2}\s*$", "", text).strip()
    return text


def _is_valid_article_url(full_url: str, base_url: str) -> bool:
    if not full_url or full_url.startswith(("javascript:", "mailto:", "#")):
        return False
    parsed = urlparse(full_url)
    if parsed.scheme not in {"http", "https"}:
        return False
    if full_url.rstrip("/") == base_url.rstrip("/"):
        return False
    if parsed.path in {"", "/"} and not parsed.query:
        return False
    return True


def fetch_personnel_articles(
    source: PersonnelSourceConfig,
    *,
    browser: PlaywrightBrowserManager | None = None,
    min_published_date: str | None = None,
    skip_detail_urls: set[str] | None = None,
    http_session: HttpFetchSession | None = None,
    detail_workers: int = 4,
) -> tuple[list[RawArticle], WebPageResult]:
    """Fetch candidate personnel-change articles from a configured portal."""
    list_res = fetch_page(
        source.url,
        fetcher=source.fetcher,
        fallback_playwright=source.fallback_playwright,
        browser=browser,
        wait_selector=source.wait_selector,
        encoding=source.encoding,
        http_session=http_session,
    )
    if not list_res.ok:
        return [], list_res

    selector = source.link_selector or "a"
    soup = BeautifulSoup(list_res.html, "lxml")
    matched_anchors = soup.select(selector)
    # Guard against transient rate-limit / WAF stub pages (e.g., ccdi.gov.cn ~1.8KB stub)
    if not matched_anchors and selector != "a" and source.fetcher == "web":
        time.sleep(0.5)
        retry_res = fetch_page(
            source.url,
            fetcher="web",
            fallback_playwright=source.fallback_playwright,
            browser=browser,
            wait_selector=source.wait_selector,
            encoding=source.encoding,
            http_session=http_session,
        )
        if retry_res.ok:
            list_res = retry_res
            soup = BeautifulSoup(list_res.html, "lxml")
            matched_anchors = soup.select(selector)
        if not matched_anchors and source.fallback_playwright and browser is not None:
            pw_res = browser.fetch(source.url, wait_selector=source.wait_selector or selector)
            if pw_res.ok:
                pw_res.fetcher_used = "playwright (fallback)"
                list_res = pw_res
                soup = BeautifulSoup(list_res.html, "lxml")
                matched_anchors = soup.select(selector)

    candidates: list[RawArticle] = []
    seen_urls: set[str] = set()

    for anchor in matched_anchors:
        href = (anchor.get("href") or "").strip()
        raw_title = (anchor.get("title") or anchor.get_text(" ", strip=True) or "").strip()
        title = _normalize_title(raw_title)
        if len(title) < 5 or len(title) > 140:
            continue

        full_url = urljoin(list_res.url or source.url, href)
        if not _is_valid_article_url(full_url, source.url):
            continue
        if full_url in seen_urls:
            continue

        parent_text = ""
        if anchor.parent is not None:
            parent_text = re.sub(r"\s+", " ", anchor.parent.get_text(" ", strip=True))[:220]

        if source.exclude_keywords and any(kw in title for kw in source.exclude_keywords):
            continue
        if source.region_keywords and not any(
            kw in title or kw in parent_text for kw in source.region_keywords
        ):
            continue
        if source.include_keywords and not any(kw in title for kw in source.include_keywords):
            continue

        seen_urls.add(full_url)
        pub_date = extract_date_hint(parent_text, raw_title, full_url)
        if min_published_date and pub_date and pub_date < min_published_date:
            continue
        candidates.append(
            RawArticle(
                source_id=source.id,
                source_name=source.name,
                scope=source.scope,
                scope_label=source.scope_label,
                title=title,
                url=full_url,
                published_date=pub_date,
                snippet=parent_text,
                fetcher_used=list_res.fetcher_used,
            )
        )
        if len(candidates) >= source.max_items:
            break

    if source.fetch_detail and candidates:
        skip_set = skip_detail_urls or set()
        to_fetch = [art for art in candidates if art.url not in skip_set]

        def _fetch_one_detail(art: RawArticle) -> None:
            detail_res = fetch_page(
                art.url,
                fetcher="web" if source.fetcher == "web" else "playwright",
                fallback_playwright=False,  # Keep daily runs fast; headline still available if detail blocks
                browser=browser,
                encoding=source.encoding,
                timeout_seconds=5.0,
                http_session=http_session,
            )
            if detail_res.ok:
                art.body_text = extract_clean_body(detail_res.html, art.url)
                if not art.published_date:
                    art.published_date = extract_date_hint(art.body_text[:400], detail_res.html[:2500])

        if len(to_fetch) > 1 and source.fetcher == "web" and detail_workers > 1:
            with ThreadPoolExecutor(max_workers=min(detail_workers, len(to_fetch))) as pool:
                list(pool.map(_fetch_one_detail, to_fetch))
        else:
            for art in to_fetch:
                _fetch_one_detail(art)

    return candidates, list_res


def fetch_custom_metric(
    metric: CustomMetricConfig,
    *,
    browser: PlaywrightBrowserManager | None = None,
    ai_extractor: Any = None,
    http_session: HttpFetchSession | None = None,
) -> tuple[float | None, str, str, WebPageResult]:
    """Fetch a custom numeric metric via CSS+regex (direct) or LLM JSON Schema (ai_extract).

    Returns (value, source_mode, quote_or_note, page_result).
    """
    page = fetch_page(
        metric.url,
        fetcher=metric.fetcher,
        fallback_playwright=metric.fallback_playwright,
        browser=browser,
        wait_selector=metric.wait_selector,
        http_session=http_session,
    )
    if not page.ok:
        return None, metric.mode, page.error, page

    target_text = ""
    if metric.selector:
        soup = BeautifulSoup(page.html, "lxml")
        node = soup.select_one(metric.selector)
        if node is not None:
            target_text = node.get_text(" ", strip=True)
    if not target_text:
        target_text = extract_clean_body(page.html, page.url) or page.text

    if metric.mode == "ai_extract" and ai_extractor is not None:
        val, quote, err = ai_extractor(
            metric_name=metric.name,
            instruction=metric.ai_instruction,
            text=target_text[:4000],
            min_value=metric.min_value,
            max_value=metric.max_value,
        )
        if val is not None:
            return val, "ai_extract", quote, page
        return None, "ai_extract", err, page

    m = re.search(metric.regex, target_text)
    if not m:
        return None, "direct", f"Regex {metric.regex!r} did not match extracted text", page
    raw_num = m.group(1).replace(",", "").strip()
    try:
        val = float(raw_num)
    except ValueError:
        return None, "direct", f"Could not parse float from {raw_num!r}", page

    if metric.min_value is not None and val < metric.min_value:
        return None, "direct", f"Value {val} below min_value {metric.min_value}", page
    if metric.max_value is not None and val > metric.max_value:
        return None, "direct", f"Value {val} above max_value {metric.max_value}", page
    return val, "direct", target_text[:120], page
