from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime


DATE_PATTERNS = [
    re.compile(r"(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})"),
    re.compile(r"/t?(20\d{2})(\d{2})(\d{2})[/_.]"),
    re.compile(r"/(20\d{2})(\d{2})/t?\d*[_]?(\d{2})"),
]


@dataclass(slots=True)
class MarketFetchResult:
    metric_id: str
    ok: bool
    symbol_used: str = ""
    history: list[tuple[str, float]] = field(default_factory=list)
    latest_date: str | None = None
    latest_value: float | None = None
    prev_value: float | None = None
    change_abs: float | None = None
    change_pct: float | None = None
    market_cap_usd: float | None = None
    fetcher_used: str = "yfinance"
    duration_ms: int = 0
    error: str = ""


@dataclass(slots=True)
class MacroFetchResult:
    metric_id: str
    ok: bool
    history: list[tuple[str, float]] = field(default_factory=list)
    latest_date: str | None = None
    latest_value: float | None = None
    prev_value: float | None = None
    fetcher_used: str = ""
    duration_ms: int = 0
    note: str = ""
    error: str = ""


@dataclass(slots=True)
class WebPageResult:
    ok: bool
    url: str
    html: str = ""
    text: str = ""
    status_code: int = 0
    fetcher_used: str = "httpx"
    duration_ms: int = 0
    error: str = ""


@dataclass(slots=True)
class RawArticle:
    source_id: str
    source_name: str
    scope: str
    scope_label: str
    title: str
    url: str
    published_date: str | None = None
    body_text: str = ""
    snippet: str = ""
    fetcher_used: str = "httpx"


def extract_date_hint(*texts: str) -> str | None:
    """Extract normalized YYYY-MM-DD date from article text, sibling node, or URL."""
    for text in texts:
        if not text:
            continue
        for pat in DATE_PATTERNS[:2]:
            m = pat.search(text)
            if m:
                y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
                if 2000 <= y <= 2099 and 1 <= mo <= 12 and 1 <= d <= 31:
                    try:
                        return datetime(y, mo, d).strftime("%Y-%m-%d")
                    except ValueError:
                        continue
        # Handle MM-DD when paired with current year? Avoid guessing year unless explicit YYYY
        m_compact = re.search(r"\[(\d{4})/(\d{1,2})/(\d{1,2})\]", text)
        if m_compact:
            y, mo, d = int(m_compact.group(1)), int(m_compact.group(2)), int(m_compact.group(3))
            try:
                return datetime(y, mo, d).strftime("%Y-%m-%d")
            except ValueError:
                pass
    return None
