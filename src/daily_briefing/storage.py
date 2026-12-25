from __future__ import annotations

import hashlib
import json
import sqlite3
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS metrics_meta (
    metric_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    group_id TEXT NOT NULL,
    group_name TEXT NOT NULL,
    symbol TEXT,
    market_tag TEXT,
    unit TEXT,
    currency TEXT,
    fetcher TEXT,
    sort_order INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS metric_values (
    metric_id TEXT NOT NULL,
    date TEXT NOT NULL,
    value REAL NOT NULL,
    prev_value REAL,
    change_abs REAL,
    change_pct REAL,
    trade_date TEXT,
    source_mode TEXT NOT NULL DEFAULT 'direct',
    meta_json TEXT,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (metric_id, date),
    FOREIGN KEY (metric_id) REFERENCES metrics_meta(metric_id)
);

CREATE INDEX IF NOT EXISTS idx_metric_values_date
    ON metric_values(date DESC);

CREATE TABLE IF NOT EXISTS personnel_events (
    event_hash TEXT PRIMARY KEY,
    scope TEXT NOT NULL,
    scope_label TEXT NOT NULL,
    sub_region TEXT NOT NULL DEFAULT '',
    published_date TEXT,
    first_seen_date TEXT NOT NULL,
    last_seen_date TEXT NOT NULL,
    person_name TEXT NOT NULL DEFAULT '',
    organization TEXT NOT NULL DEFAULT '',
    title_change TEXT NOT NULL DEFAULT '',
    rank_level TEXT NOT NULL DEFAULT '待确认',
    meets_threshold INTEGER NOT NULL DEFAULT 1,
    headline TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    source_id TEXT NOT NULL,
    source_name TEXT NOT NULL,
    url TEXT NOT NULL,
    extracted_by TEXT NOT NULL DEFAULT 'rule',
    raw_snippet TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_personnel_scope_seen
    ON personnel_events(scope, first_seen_date DESC);

CREATE INDEX IF NOT EXISTS idx_personnel_pub_date
    ON personnel_events(published_date DESC);

CREATE TABLE IF NOT EXISTS personnel_url_cache (
    scope TEXT NOT NULL,
    url TEXT NOT NULL,
    extracted_by TEXT NOT NULL DEFAULT 'ai',
    events_count INTEGER NOT NULL DEFAULT 0,
    checked_at TEXT NOT NULL,
    PRIMARY KEY (scope, url)
);

CREATE TABLE IF NOT EXISTS run_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    run_date TEXT NOT NULL,
    source_id TEXT NOT NULL,
    source_name TEXT NOT NULL,
    category TEXT NOT NULL,
    status TEXT NOT NULL,
    fetcher_used TEXT NOT NULL DEFAULT '',
    items_count INTEGER NOT NULL DEFAULT 0,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    message TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_run_logs_date
    ON run_logs(run_date DESC, id DESC);

CREATE TABLE IF NOT EXISTS briefing_days (
    date TEXT PRIMARY KEY,
    generated_at TEXT NOT NULL,
    metrics_count INTEGER NOT NULL DEFAULT 0,
    new_personnel_count INTEGER NOT NULL DEFAULT 0,
    ok_sources INTEGER NOT NULL DEFAULT 0,
    total_sources INTEGER NOT NULL DEFAULT 0,
    ai_enabled INTEGER NOT NULL DEFAULT 0
);
"""


@dataclass(slots=True)
class MetricSeriesPoint:
    date: str
    value: float
    prev_value: float | None = None
    change_abs: float | None = None
    change_pct: float | None = None
    trade_date: str | None = None


@dataclass(slots=True)
class PersonnelRecord:
    scope: str
    scope_label: str
    sub_region: str
    published_date: str | None
    person_name: str
    organization: str
    title_change: str
    rank_level: str
    meets_threshold: bool
    headline: str
    summary: str
    source_id: str
    source_name: str
    url: str
    extracted_by: str = "rule"
    raw_snippet: str = ""

    def compute_hash(self) -> str:
        norm_headline = "".join(self.headline.split()).replace("同志", "")
        key = "|".join(
            [
                self.scope.strip(),
                (self.published_date or "").strip(),
                norm_headline,
                self.person_name.strip() if self.person_name not in ("", "详见公告") else "",
            ]
        )
        return hashlib.sha256(key.encode("utf-8")).hexdigest()[:32]


class BriefingStorage:
    """Single-file SQLite storage with Git-friendly DELETE journal mode and idempotent upserts."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row
        # DELETE journal keeps all committed state cleanly inside the single .db file for git commits.
        self.conn.execute("PRAGMA journal_mode=DELETE;")
        self.conn.execute("PRAGMA synchronous=NORMAL;")
        self.conn.execute("PRAGMA foreign_keys=ON;")
        self._init_schema()

    def _init_schema(self) -> None:
        with self.conn:
            self.conn.executescript(SCHEMA_SQL)
            cols = {r[1] for r in self.conn.execute("PRAGMA table_info(metrics_meta)").fetchall()}
            if "market_cap_usd" not in cols:
                self.conn.execute("ALTER TABLE metrics_meta ADD COLUMN market_cap_usd REAL;")
            if "history_backfilled" not in cols:
                self.conn.execute(
                    "ALTER TABLE metrics_meta ADD COLUMN history_backfilled INTEGER NOT NULL DEFAULT 0;"
                )

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> BriefingStorage:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def upsert_metric_meta(
        self,
        *,
        metric_id: str,
        name: str,
        group_id: str,
        group_name: str,
        symbol: str = "",
        market_tag: str = "",
        unit: str = "",
        currency: str = "",
        fetcher: str = "",
        sort_order: int = 0,
        market_cap_usd: float | None = None,
        history_backfilled: bool | None = None,
        updated_at: str | None = None,
    ) -> None:
        ts = updated_at or _utc_now_iso()
        backfilled_int = 1 if history_backfilled else 0
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO metrics_meta (
                    metric_id, name, group_id, group_name, symbol, market_tag,
                    unit, currency, fetcher, sort_order, market_cap_usd, history_backfilled, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(metric_id) DO UPDATE SET
                    name=excluded.name,
                    group_id=excluded.group_id,
                    group_name=excluded.group_name,
                    symbol=excluded.symbol,
                    market_tag=excluded.market_tag,
                    unit=excluded.unit,
                    currency=excluded.currency,
                    fetcher=excluded.fetcher,
                    sort_order=excluded.sort_order,
                    market_cap_usd=COALESCE(excluded.market_cap_usd, metrics_meta.market_cap_usd),
                    history_backfilled=MAX(metrics_meta.history_backfilled, excluded.history_backfilled),
                    updated_at=excluded.updated_at
                """,
                (
                    metric_id,
                    name,
                    group_id,
                    group_name,
                    symbol,
                    market_tag,
                    unit,
                    currency,
                    fetcher,
                    sort_order,
                    market_cap_usd,
                    backfilled_int,
                    ts,
                ),
            )

    def get_metric_coverage_stats(self) -> dict[str, dict[str, Any]]:
        """Return per-metric row count, date span, last fetcher, and backfill flag in 2 queries."""
        stats: dict[str, dict[str, Any]] = {}
        meta_rows = self.conn.execute(
            "SELECT metric_id, fetcher, history_backfilled FROM metrics_meta"
        ).fetchall()
        for r in meta_rows:
            mid = str(r["metric_id"])
            stats[mid] = {
                "count": 0,
                "earliest": None,
                "latest": None,
                "fetcher": str(r["fetcher"] or ""),
                "history_backfilled": bool(r["history_backfilled"]),
            }
        val_rows = self.conn.execute(
            """
            SELECT metric_id, COUNT(*) AS cnt, MIN(date) AS earliest, MAX(date) AS latest
            FROM metric_values
            GROUP BY metric_id
            """
        ).fetchall()
        for r in val_rows:
            mid = str(r["metric_id"])
            entry = stats.setdefault(
                mid,
                {
                    "count": 0,
                    "earliest": None,
                    "latest": None,
                    "fetcher": "",
                    "history_backfilled": False,
                },
            )
            entry["count"] = int(r["cnt"])
            entry["earliest"] = str(r["earliest"]) if r["earliest"] else None
            entry["latest"] = str(r["latest"]) if r["latest"] else None
        return stats

    def get_all_market_caps(self) -> dict[str, float]:
        rows = self.conn.execute(
            "SELECT metric_id, market_cap_usd FROM metrics_meta WHERE market_cap_usd IS NOT NULL AND market_cap_usd > 0"
        ).fetchall()
        return {str(r["metric_id"]): float(r["market_cap_usd"]) for r in rows}

    def upsert_metric_value(
        self,
        *,
        metric_id: str,
        date: str,
        value: float,
        prev_value: float | None = None,
        change_abs: float | None = None,
        change_pct: float | None = None,
        trade_date: str | None = None,
        source_mode: str = "direct",
        meta: dict[str, Any] | None = None,
        fetched_at: str | None = None,
    ) -> None:
        ts = fetched_at or _utc_now_iso()

        # Auto-compute day-over-day delta against latest prior stored date if not provided
        if prev_value is None:
            row = self.conn.execute(
                """
                SELECT value FROM metric_values
                WHERE metric_id = ? AND date < ?
                ORDER BY date DESC
                LIMIT 1
                """,
                (metric_id, date),
            ).fetchone()
            if row is not None:
                prev_value = float(row["value"])

        if prev_value is not None and change_abs is None:
            change_abs = round(value - prev_value, 6)
        if prev_value is not None and prev_value != 0 and change_pct is None:
            change_pct = round(((value - prev_value) / prev_value) * 100.0, 4)

        meta_json = json.dumps(meta, ensure_ascii=False) if meta else None
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO metric_values (
                    metric_id, date, value, prev_value, change_abs, change_pct,
                    trade_date, source_mode, meta_json, fetched_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(metric_id, date) DO UPDATE SET
                    value=excluded.value,
                    prev_value=excluded.prev_value,
                    change_abs=excluded.change_abs,
                    change_pct=excluded.change_pct,
                    trade_date=excluded.trade_date,
                    source_mode=excluded.source_mode,
                    meta_json=excluded.meta_json,
                    fetched_at=excluded.fetched_at
                """,
                (
                    metric_id,
                    date,
                    float(value),
                    prev_value,
                    change_abs,
                    change_pct,
                    trade_date or date,
                    source_mode,
                    meta_json,
                    ts,
                ),
            )

    def count_metric_values(self, metric_id: str) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) FROM metric_values WHERE metric_id = ?",
            (metric_id,),
        ).fetchone()
        return int(row[0]) if row else 0

    def get_earliest_metric_date(self, metric_id: str) -> str | None:
        row = self.conn.execute(
            "SELECT MIN(date) FROM metric_values WHERE metric_id = ?",
            (metric_id,),
        ).fetchone()
        return str(row[0]) if row and row[0] else None

    def get_metric_dates(self, metric_id: str) -> set[str]:
        rows = self.conn.execute(
            "SELECT date FROM metric_values WHERE metric_id = ?",
            (metric_id,),
        ).fetchall()
        return {str(r[0]) for r in rows}

    def upsert_metric_values_bulk(
        self,
        *,
        metric_id: str,
        history: list[tuple[str, float]],
        source_mode: str = "direct",
        meta: dict[str, Any] | None = None,
        fallback_prev_for_single: float | None = None,
        fetched_at: str | None = None,
    ) -> int:
        """Bulk upsert sorted (date, value) history in a single SQLite transaction."""
        if not history:
            return 0
        ts = fetched_at or _utc_now_iso()
        meta_json = json.dumps(meta, ensure_ascii=False) if meta else None

        # Seed prior value right before the earliest incoming date if available in DB
        first_date = history[0][0]
        prior_row = self.conn.execute(
            """
            SELECT value FROM metric_values
            WHERE metric_id = ? AND date < ?
            ORDER BY date DESC
            LIMIT 1
            """,
            (metric_id, first_date),
        ).fetchone()
        prev_v: float | None = float(prior_row["value"]) if prior_row else None

        rows_to_insert: list[tuple[Any, ...]] = []
        for idx, (d_str, val) in enumerate(history):
            fval = float(val)
            use_prev = prev_v
            if use_prev is None and len(history) == 1 and idx == 0 and fallback_prev_for_single is not None:
                use_prev = float(fallback_prev_for_single)
            c_abs = round(fval - use_prev, 6) if use_prev is not None else None
            c_pct = (
                round(((fval - use_prev) / use_prev) * 100.0, 4)
                if use_prev not in (None, 0)
                else None
            )
            rows_to_insert.append(
                (
                    metric_id,
                    d_str,
                    fval,
                    use_prev,
                    c_abs,
                    c_pct,
                    d_str,
                    source_mode,
                    meta_json,
                    ts,
                )
            )
            prev_v = fval

        with self.conn:
            self.conn.executemany(
                """
                INSERT INTO metric_values (
                    metric_id, date, value, prev_value, change_abs, change_pct,
                    trade_date, source_mode, meta_json, fetched_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(metric_id, date) DO UPDATE SET
                    value=excluded.value,
                    prev_value=excluded.prev_value,
                    change_abs=excluded.change_abs,
                    change_pct=excluded.change_pct,
                    trade_date=excluded.trade_date,
                    source_mode=excluded.source_mode,
                    meta_json=excluded.meta_json,
                    fetched_at=excluded.fetched_at
                """,
                rows_to_insert,
            )
        return len(rows_to_insert)

    def get_metric_series(
        self,
        metric_id: str,
        *,
        end_date: str,
        limit_days: int = 30,
    ) -> list[MetricSeriesPoint]:
        rows = self.conn.execute(
            """
            SELECT date, value, prev_value, change_abs, change_pct, trade_date
            FROM metric_values
            WHERE metric_id = ? AND date <= ?
            ORDER BY date DESC
            LIMIT ?
            """,
            (metric_id, end_date, limit_days),
        ).fetchall()
        points = [
            MetricSeriesPoint(
                date=r["date"],
                value=float(r["value"]),
                prev_value=float(r["prev_value"]) if r["prev_value"] is not None else None,
                change_abs=float(r["change_abs"]) if r["change_abs"] is not None else None,
                change_pct=float(r["change_pct"]) if r["change_pct"] is not None else None,
                trade_date=r["trade_date"],
            )
            for r in reversed(rows)
        ]
        return points

    def get_metric_series_by_window(
        self,
        metric_id: str,
        *,
        end_date: str,
        calendar_days: int,
        require_full_span: bool = False,
        slack_days: int = 18,
        anchor_lookback_days: int = 12,
    ) -> tuple[list[MetricSeriesPoint], bool]:
        """Return series covering [end_date - calendar_days, end_date] and whether full span exists.

        When require_full_span is True and earliest stored data starts after
        (target_start + slack_days), returns ([], False) so short-history assets remain blank.
        """
        end_dt = date.fromisoformat(end_date)
        start_dt = end_dt - timedelta(days=calendar_days)
        start_str = start_dt.isoformat()
        coverage_cutoff = (start_dt + timedelta(days=slack_days)).isoformat()

        earliest = self.get_earliest_metric_date(metric_id)
        has_full_span = bool(earliest is not None and earliest <= coverage_cutoff)
        if require_full_span and not has_full_span:
            return [], False

        rows = self.conn.execute(
            """
            SELECT date, value, prev_value, change_abs, change_pct, trade_date
            FROM metric_values
            WHERE metric_id = ? AND date >= ? AND date <= ?
            ORDER BY date ASC
            """,
            (metric_id, start_str, end_date),
        ).fetchall()

        # Include closest prior trading day / release right before start_str so curves anchor cleanly
        if not rows or rows[0]["date"] > start_str:
            anchor_min = (start_dt - timedelta(days=anchor_lookback_days)).isoformat()
            anchor = self.conn.execute(
                """
                SELECT date, value, prev_value, change_abs, change_pct, trade_date
                FROM metric_values
                WHERE metric_id = ? AND date < ? AND date >= ?
                ORDER BY date DESC
                LIMIT 1
                """,
                (metric_id, start_str, anchor_min),
            ).fetchone()
            if anchor is not None:
                rows = [anchor, *rows]

        points = [
            MetricSeriesPoint(
                date=r["date"],
                value=float(r["value"]),
                prev_value=float(r["prev_value"]) if r["prev_value"] is not None else None,
                change_abs=float(r["change_abs"]) if r["change_abs"] is not None else None,
                change_pct=float(r["change_pct"]) if r["change_pct"] is not None else None,
                trade_date=r["trade_date"],
            )
            for r in rows
        ]
        return points, has_full_span

    def get_latest_metric_on_or_before(
        self,
        metric_id: str,
        as_of_date: str,
    ) -> MetricSeriesPoint | None:
        row = self.conn.execute(
            """
            SELECT date, value, prev_value, change_abs, change_pct, trade_date
            FROM metric_values
            WHERE metric_id = ? AND date <= ?
            ORDER BY date DESC
            LIMIT 1
            """,
            (metric_id, as_of_date),
        ).fetchone()
        if not row:
            return None
        return MetricSeriesPoint(
            date=row["date"],
            value=float(row["value"]),
            prev_value=float(row["prev_value"]) if row["prev_value"] is not None else None,
            change_abs=float(row["change_abs"]) if row["change_abs"] is not None else None,
            change_pct=float(row["change_pct"]) if row["change_pct"] is not None else None,
            trade_date=row["trade_date"],
        )

    def load_series_cache(self) -> MetricSeriesCache:
        """Load all metric_values once in sorted order for fast in-memory window queries."""
        rows = self.conn.execute(
            """
            SELECT metric_id, date, value, prev_value, change_abs, change_pct, trade_date
            FROM metric_values
            ORDER BY metric_id ASC, date ASC
            """
        ).fetchall()
        data: dict[str, tuple[list[str], list[MetricSeriesPoint]]] = {}
        cur_mid = ""
        cur_dates: list[str] = []
        cur_points: list[MetricSeriesPoint] = []
        for r in rows:
            mid = str(r["metric_id"])
            if mid != cur_mid:
                if cur_mid:
                    data[cur_mid] = (cur_dates, cur_points)
                cur_mid = mid
                cur_dates = []
                cur_points = []
            d_str = str(r["date"])
            cur_dates.append(d_str)
            cur_points.append(
                MetricSeriesPoint(
                    date=d_str,
                    value=float(r["value"]),
                    prev_value=float(r["prev_value"]) if r["prev_value"] is not None else None,
                    change_abs=float(r["change_abs"]) if r["change_abs"] is not None else None,
                    change_pct=float(r["change_pct"]) if r["change_pct"] is not None else None,
                    trade_date=r["trade_date"],
                )
            )
        if cur_mid:
            data[cur_mid] = (cur_dates, cur_points)
        return MetricSeriesCache(data)

    def upsert_personnel_event(
        self,
        record: PersonnelRecord,
        *,
        seen_date: str,
    ) -> bool:
        """Insert or update personnel event. Returns True if newly inserted on seen_date."""
        event_hash = record.compute_hash()
        existing = self.conn.execute(
            "SELECT first_seen_date, extracted_by FROM personnel_events WHERE event_hash = ?",
            (event_hash,),
        ).fetchone()
        is_new = existing is None

        with self.conn:
            if is_new:
                self.conn.execute(
                    """
                    INSERT INTO personnel_events (
                        event_hash, scope, scope_label, sub_region, published_date,
                        first_seen_date, last_seen_date, person_name, organization,
                        title_change, rank_level, meets_threshold, headline, summary,
                        source_id, source_name, url, extracted_by, raw_snippet
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        event_hash,
                        record.scope,
                        record.scope_label,
                        record.sub_region,
                        record.published_date,
                        seen_date,
                        seen_date,
                        record.person_name,
                        record.organization,
                        record.title_change,
                        record.rank_level,
                        1 if record.meets_threshold else 0,
                        record.headline,
                        record.summary,
                        record.source_id,
                        record.source_name,
                        record.url,
                        record.extracted_by,
                        record.raw_snippet[:500],
                    ),
                )
            else:
                # Upgrade rule extraction to AI extraction if AI becomes available later
                should_upgrade = (
                    existing["extracted_by"] != "ai" and record.extracted_by == "ai"
                )
                if should_upgrade:
                    self.conn.execute(
                        """
                        UPDATE personnel_events SET
                            last_seen_date = ?,
                            published_date = COALESCE(?, published_date),
                            person_name = ?,
                            organization = ?,
                            title_change = ?,
                            rank_level = ?,
                            meets_threshold = ?,
                            summary = ?,
                            extracted_by = ?
                        WHERE event_hash = ?
                        """,
                        (
                            seen_date,
                            record.published_date,
                            record.person_name,
                            record.organization,
                            record.title_change,
                            record.rank_level,
                            1 if record.meets_threshold else 0,
                            record.summary,
                            record.extracted_by,
                            event_hash,
                        ),
                    )
                else:
                    self.conn.execute(
                        "UPDATE personnel_events SET last_seen_date = ? WHERE event_hash = ?",
                        (seen_date, event_hash),
                    )
        return is_new

    def mark_personnel_url_checked(
        self,
        scope: str,
        url: str,
        *,
        extracted_by: str = "ai",
        events_count: int = 0,
    ) -> None:
        """Cache URL extraction outcome (including 0-event noise pages) to avoid re-fetching and re-calling LLM."""
        ts = _utc_now_iso()
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO personnel_url_cache (scope, url, extracted_by, events_count, checked_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(scope, url) DO UPDATE SET
                    extracted_by=excluded.extracted_by,
                    events_count=excluded.events_count,
                    checked_at=excluded.checked_at
                """,
                (scope, url, extracted_by, int(events_count), ts),
            )

    def get_ai_extracted_urls(self, scope: str) -> set[str]:
        rows = self.conn.execute(
            """
            SELECT DISTINCT url FROM personnel_events
            WHERE scope = ? AND extracted_by = 'ai'
            UNION
            SELECT url FROM personnel_url_cache
            WHERE scope = ? AND extracted_by = 'ai'
            """,
            (scope, scope),
        ).fetchall()
        return {str(r["url"]) for r in rows if r["url"]}

    def touch_personnel_url(self, scope: str, url: str, *, seen_date: str) -> int:
        """Update last_seen_date for already-extracted URL and return threshold-meeting row count."""
        with self.conn:
            self.conn.execute(
                "UPDATE personnel_events SET last_seen_date = ? WHERE scope = ? AND url = ?",
                (seen_date, scope, url),
            )
        row = self.conn.execute(
            "SELECT COUNT(*) FROM personnel_events WHERE scope = ? AND url = ? AND meets_threshold = 1",
            (scope, url),
        ).fetchone()
        return int(row[0]) if row else 0

    def get_personnel_events(
        self,
        *,
        scope: str,
        as_of_date: str,
        lookback_days: int = 14,
        only_threshold: bool = True,
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        dt = date.fromisoformat(as_of_date)
        since_date = (dt - timedelta(days=lookback_days)).isoformat()
        threshold_clause = "AND meets_threshold = 1" if only_threshold else ""
        rows = self.conn.execute(
            f"""
            SELECT * FROM personnel_events
            WHERE scope = ?
              AND COALESCE(published_date, first_seen_date) >= ?
              AND COALESCE(published_date, first_seen_date) <= ?
              {threshold_clause}
            ORDER BY
              COALESCE(published_date, first_seen_date) DESC,
              CASE WHEN extracted_by = 'ai' THEN 0 ELSE 1 END,
              first_seen_date DESC
            LIMIT ?
            """,
            (scope, since_date, as_of_date, limit),
        ).fetchall()
        results: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            item["is_new"] = item["first_seen_date"] == as_of_date
            results.append(item)
        return results

    def log_run(
        self,
        *,
        run_id: str,
        run_date: str,
        source_id: str,
        source_name: str,
        category: str,
        status: str,
        fetcher_used: str = "",
        items_count: int = 0,
        duration_ms: int = 0,
        message: str = "",
    ) -> None:
        ts = _utc_now_iso()
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO run_logs (
                    run_id, run_date, source_id, source_name, category,
                    status, fetcher_used, items_count, duration_ms, message, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    run_date,
                    source_id,
                    source_name,
                    category,
                    status,
                    fetcher_used,
                    items_count,
                    duration_ms,
                    message[:400],
                    ts,
                ),
            )

    def get_latest_run_logs(self, run_date: str) -> list[dict[str, Any]]:
        latest = self.conn.execute(
            """
            SELECT run_id FROM run_logs
            WHERE run_date = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (run_date,),
        ).fetchone()
        if not latest:
            return []
        rows = self.conn.execute(
            """
            SELECT * FROM run_logs
            WHERE run_id = ?
            ORDER BY id ASC
            """,
            (latest["run_id"],),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_last_fetched_dates(
        self,
        source_ids: list[str],
        *,
        as_of_date: str | None = None,
    ) -> dict[str, str]:
        """Return the latest non-skipped run_date per source_id (ignoring schedule-cache skips)."""
        if not source_ids:
            return {}
        placeholders = ",".join("?" for _ in source_ids)
        params: list[Any] = list(source_ids)
        date_clause = ""
        if as_of_date:
            date_clause = "AND run_date <= ?"
            params.append(as_of_date)
        rows = self.conn.execute(
            f"""
            SELECT source_id, MAX(run_date) AS last_date
            FROM run_logs
            WHERE source_id IN ({placeholders})
              AND fetcher_used != 'schedule-cache'
              {date_clause}
            GROUP BY source_id
            """,
            params,
        ).fetchall()
        return {str(r["source_id"]): str(r["last_date"]) for r in rows if r["last_date"]}

    def record_briefing_day(
        self,
        *,
        date: str,
        metrics_count: int,
        new_personnel_count: int,
        ok_sources: int,
        total_sources: int,
        ai_enabled: bool,
        generated_at: str | None = None,
    ) -> None:
        ts = generated_at or _utc_now_iso()
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO briefing_days (
                    date, generated_at, metrics_count, new_personnel_count,
                    ok_sources, total_sources, ai_enabled
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(date) DO UPDATE SET
                    generated_at=excluded.generated_at,
                    metrics_count=excluded.metrics_count,
                    new_personnel_count=excluded.new_personnel_count,
                    ok_sources=excluded.ok_sources,
                    total_sources=excluded.total_sources,
                    ai_enabled=excluded.ai_enabled
                """,
                (
                    date,
                    ts,
                    metrics_count,
                    new_personnel_count,
                    ok_sources,
                    total_sources,
                    1 if ai_enabled else 0,
                ),
            )

    def list_briefing_days(self, limit: int = 90) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT * FROM briefing_days
            ORDER BY date DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_db_stats(self) -> dict[str, Any]:
        metrics_meta_cnt = self.conn.execute("SELECT COUNT(*) FROM metrics_meta").fetchone()[0]
        metric_vals_cnt = self.conn.execute("SELECT COUNT(*) FROM metric_values").fetchone()[0]
        personnel_cnt = self.conn.execute("SELECT COUNT(*) FROM personnel_events").fetchone()[0]
        days_cnt = self.conn.execute("SELECT COUNT(*) FROM briefing_days").fetchone()[0]
        latest_day = self.conn.execute("SELECT MAX(date) FROM briefing_days").fetchone()[0]
        return {
            "db_path": str(self.db_path),
            "metrics_tracked": metrics_meta_cnt,
            "metric_data_points": metric_vals_cnt,
            "personnel_events": personnel_cnt,
            "briefing_days": days_cnt,
            "latest_day": latest_day,
        }


class MetricSeriesCache:
    """Sorted in-memory cache of metric_values providing exact parity with BriefingStorage queries."""

    def __init__(self, data: dict[str, tuple[list[str], list[MetricSeriesPoint]]]) -> None:
        self._data = data

    def get_metric_series(
        self,
        metric_id: str,
        *,
        end_date: str,
        limit_days: int = 30,
    ) -> list[MetricSeriesPoint]:
        entry = self._data.get(metric_id)
        if not entry or limit_days <= 0:
            return []
        dates, points = entry
        hi = bisect_right(dates, end_date)
        lo = max(0, hi - limit_days)
        return list(points[lo:hi])

    def get_metric_series_by_window(
        self,
        metric_id: str,
        *,
        end_date: str,
        calendar_days: int,
        require_full_span: bool = False,
        slack_days: int = 18,
        anchor_lookback_days: int = 12,
    ) -> tuple[list[MetricSeriesPoint], bool]:
        entry = self._data.get(metric_id)
        if not entry or not entry[0]:
            return [], False
        dates, points = entry
        end_dt = date.fromisoformat(end_date)
        start_dt = end_dt - timedelta(days=calendar_days)
        start_str = start_dt.isoformat()
        coverage_cutoff = (start_dt + timedelta(days=slack_days)).isoformat()

        earliest = dates[0]
        has_full_span = earliest <= coverage_cutoff
        if require_full_span and not has_full_span:
            return [], False

        lo = bisect_left(dates, start_str)
        hi = bisect_right(dates, end_date)
        out = list(points[lo:hi])

        if not out or out[0].date > start_str:
            anchor_min = (start_dt - timedelta(days=anchor_lookback_days)).isoformat()
            if lo > 0 and dates[lo - 1] >= anchor_min:
                out = [points[lo - 1], *out]

        return out, has_full_span

    def get_latest_metric_on_or_before(
        self,
        metric_id: str,
        as_of_date: str,
    ) -> MetricSeriesPoint | None:
        entry = self._data.get(metric_id)
        if not entry:
            return None
        dates, points = entry
        hi = bisect_right(dates, as_of_date)
        if hi == 0:
            return None
        return points[hi - 1]

