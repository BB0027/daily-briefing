from __future__ import annotations

import sqlite3
import sys
import threading
import types
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest

from daily_briefing.config import (
    AIConfig,
    AppConfig,
    MacroGroupConfig,
    MacroItemConfig,
    MarketGroupConfig,
    MarketItemConfig,
    PersonnelSourceConfig,
    SiteConfig,
)
from daily_briefing.fetchers import macro as macro_mod
from daily_briefing.fetchers import market as market_mod
from daily_briefing.fetchers import web as web_mod
from daily_briefing.fetchers.base import MarketFetchResult, MacroFetchResult, RawArticle, WebPageResult
from daily_briefing.fetchers.browser import PlaywrightBrowserManager
from daily_briefing.pipeline import run_pipeline
from daily_briefing.storage import BriefingStorage, PersonnelRecord


def test_metric_series_cache_parity(tmp_path: Path) -> None:
    db_file = tmp_path / "parity.db"
    with BriefingStorage(db_file) as store:
        store.upsert_metric_meta(
            metric_id="m1",
            name="M1",
            group_id="g",
            group_name="G",
        )
        store.upsert_metric_values_bulk(
            metric_id="m1",
            history=[
                ("2025-12-01", 10.0),
                ("2025-12-20", 12.0),
                ("2026-01-05", 15.0),
                ("2026-01-10", 18.0),
                ("2026-02-01", 21.0),
            ],
        )
        cache = store.load_series_cache()

        for end_date in ("2025-11-30", "2025-12-01", "2026-01-10", "2026-02-01", "2026-03-01"):
            assert cache.get_latest_metric_on_or_before("m1", end_date) == store.get_latest_metric_on_or_before("m1", end_date)
            assert cache.get_latest_metric_on_or_before("missing", end_date) is None
            for limit in (1, 2, 10):
                assert cache.get_metric_series("m1", end_date=end_date, limit_days=limit) == store.get_metric_series("m1", end_date=end_date, limit_days=limit)
            for cal_days in (10, 30, 45, 90):
                for req_full in (False, True):
                    for anchor_days in (5, 12, 30):
                        got_cache = cache.get_metric_series_by_window(
                            "m1",
                            end_date=end_date,
                            calendar_days=cal_days,
                            require_full_span=req_full,
                            anchor_lookback_days=anchor_days,
                        )
                        got_store = store.get_metric_series_by_window(
                            "m1",
                            end_date=end_date,
                            calendar_days=cal_days,
                            require_full_span=req_full,
                            anchor_lookback_days=anchor_days,
                        )
                        assert got_cache == got_store


def test_personnel_url_cache_and_history_backfilled_migration(tmp_path: Path) -> None:
    db_file = tmp_path / "legacy.db"
    # Simulate an older schema without history_backfilled and personnel_url_cache
    conn = sqlite3.connect(str(db_file))
    conn.execute(
        """
        CREATE TABLE metrics_meta (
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
        )
        """
    )
    conn.execute(
        """
        INSERT INTO metrics_meta VALUES
        ('ant', 'Anthropic', 'stocks', '核心个股', 'ANT', '美股', '', 'USD', 'yfinance', 1, '2026-12-24T00:00:00Z')
        """
    )
    conn.commit()
    conn.close()

    with BriefingStorage(db_file) as store:
        # Auto-migration succeeded
        cov = store.get_metric_coverage_stats()
        assert cov["ant"]["history_backfilled"] is False
        assert cov["ant"]["count"] == 0

        # Mark backfilled=True, then verify subsequent False never regresses it
        store.upsert_metric_meta(
            metric_id="ant",
            name="Anthropic",
            group_id="stocks",
            group_name="核心个股",
            fetcher="yfinance",
            history_backfilled=True,
        )
        store.upsert_metric_values_bulk(
            metric_id="ant",
            history=[("2026-11-19", 100.0), ("2026-12-24", 150.0)],
        )
        store.upsert_metric_meta(
            metric_id="ant",
            name="Anthropic",
            group_id="stocks",
            group_name="核心个股",
            fetcher="yfinance",
            history_backfilled=False,
        )
        cov2 = store.get_metric_coverage_stats()["ant"]
        assert cov2["history_backfilled"] is True
        assert cov2["count"] == 2
        assert cov2["earliest"] == "2026-11-19"
        assert cov2["latest"] == "2026-12-24"

        # Empty AI result cached in personnel_url_cache
        noise_url = "https://example.com/noise-1"
        assert noise_url not in store.get_ai_extracted_urls("national_vice_ministerial")
        store.mark_personnel_url_checked(
            "national_vice_ministerial",
            noise_url,
            extracted_by="ai",
            events_count=0,
        )
        assert noise_url in store.get_ai_extracted_urls("national_vice_ministerial")


class _FakeResp:
    def __init__(self, *, text: str = "", json_data: Any = None, status_code: int = 200) -> None:
        self.text = text
        self.content = text.encode("utf-8")
        self._json = json_data
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("err", request=httpx.Request("GET", "https://x"), response=httpx.Response(self.status_code))

    def json(self) -> Any:
        return self._json


def test_macro_pboc_mof_bpi_cfets_optimizations(monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. PBOC freshness probe returns pboc-cache without touching older year pages
    pboc_calls: list[str] = []

    class _PbocClient:
        def __init__(self, **_: Any) -> None:
            pass

        def __enter__(self) -> _PbocClient:
            return self

        def __exit__(self, *_: object) -> None:
            pass

        def get(self, url: str, **_: Any) -> _FakeResp:
            pboc_calls.append(url)
            if url == macro_mod.PBOC_INDEX_URL:
                return _FakeResp(
                    text=(
                        '<a href="2025.html">2025年统计数据</a>'
                        '<a href="2026.html">2026年统计数据</a>'
                    )
                )
            if url.endswith("/2026.html"):
                return _FakeResp(text='<a href="afre2026.html">社会融资规模</a><a href="xd2026.html">金融机构信贷收支统计</a>')
            if url.endswith("/afre2026.html"):
                return _FakeResp(text='<a href="stock.htm">存量</a><a href="flow.htm">增量</a>')
            if url.endswith("/stock.htm"):
                return _FakeResp(
                    text=(
                        "<table><tr><td>社会融资规模存量统计表</td></tr>"
                        "<tr><td>项目</td><td>2026.10</td><td>2026.11</td></tr>"
                        "<tr><td>社会融资规模存量</td><td>448</td><td>7.1</td><td>450</td><td>7.0</td></tr>"
                        "<tr><td>政府债券</td><td>94</td><td>14.5</td><td>95</td><td>14.3</td></tr></table>"
                    )
                )
            if url.endswith("/flow.htm"):
                return _FakeResp(
                    text="<table><tr><td>社会融资规模增量统计表</td></tr><tr><td>2026.11</td><td>25000</td></tr></table>"
                )
            raise AssertionError(f"Unexpected PBOC fetch: {url}")

    monkeypatch.setattr(macro_mod, "_new_http_client", lambda **kw: _PbocClient(**kw))
    cached_months = {f"2025-{m:02d}-28" for m in range(1, 13)} | {f"2026-{m:02d}-28" for m in range(1, 11)} | {"2026-11-30"}
    pboc_res = macro_mod.fetch_pboc_credit_series(
        as_of=date(2026, 12, 25),
        years_back=1,
        existing_dates_by_metric={mid: set(cached_months) for mid in macro_mod.PBOC_METRIC_IDS},
    )
    assert all(r.ok and r.fetcher_used == "pboc-cache" and r.history == [] for r in pboc_res.values())
    assert not any("2025.html" in u for u in pboc_calls)
    assert not any("xd2026.html" in u for u in pboc_calls)
    assert not any("flow.htm" in u for u in pboc_calls)

    # 2. MOF returns mof-cache and skips index_1.htm and article downloads when all cached
    mof_calls: list[str] = []

    class _MofClient:
        def __init__(self, **_: Any) -> None:
            pass

        def __enter__(self) -> _MofClient:
            return self

        def __exit__(self, *_: object) -> None:
            pass

        def get(self, url: str, **_: Any) -> _FakeResp:
            mof_calls.append(url)
            if url.endswith("index.htm"):
                return _FakeResp(
                    text='<a href="a1.htm" title="2026年1-11月财政收支情况">x</a>'
                )
            raise AssertionError(f"Unexpected MOF fetch: {url}")

    monkeypatch.setattr(macro_mod, "_new_http_client", lambda **kw: _MofClient(**kw))
    mof_known = {f"2025-{m:02d}-28" for m in range(1, 13)} | {"2026-11-30"}
    mof_res = macro_mod.fetch_mof_broad_fiscal_yoy(existing_dates=mof_known, max_pages=2)
    assert mof_res["macro_broad_fiscal_yoy"].fetcher_used == "mof-cache"
    assert mof_res["macro_broad_fiscal_yoy"].ok is True
    assert len(mof_calls) == 1

    # 2b. MOF transient 503 retries page0 once and falls back to mof-cache when >=10 months cached
    mof_503_calls: list[str] = []

    class _Mof503Client:
        def __init__(self, **_: Any) -> None:
            pass

        def __enter__(self) -> _Mof503Client:
            return self

        def __exit__(self, *_: object) -> None:
            pass

        def get(self, url: str, **_: Any) -> _FakeResp:
            mof_503_calls.append(url)
            return _FakeResp(text="", status_code=503)

    monkeypatch.setattr(macro_mod, "_new_http_client", lambda **kw: _Mof503Client(**kw))
    mof_503_res = macro_mod.fetch_mof_broad_fiscal_yoy(existing_dates=mof_known, max_pages=2)
    assert mof_503_res["macro_broad_fiscal_yoy"].ok is True
    assert mof_503_res["macro_broad_fiscal_yoy"].fetcher_used == "mof-cache"
    assert mof_503_res["macro_broad_fiscal_yoy"].history == []
    assert sum(u.endswith("index.htm") for u in mof_503_calls) == 2

    # 3. BPI incremental lookback_days=45 makes only 1 request when CHANGERATE_1Y is populated
    bpi_calls: list[dict[str, Any]] = []

    class _BpiClient:
        def __init__(self, **_: Any) -> None:
            pass

        def __enter__(self) -> _BpiClient:
            return self

        def __exit__(self, *_: object) -> None:
            pass

        def get(self, url: str, params: dict[str, Any] | None = None, **_: Any) -> _FakeResp:
            bpi_calls.append(params or {})
            return _FakeResp(
                json_data={
                    "result": {
                        "data": [
                            {"REPORT_DATE": "2026-12-24", "INDICATOR_VALUE": 1020.0, "CHANGERATE_1Y": 11.57},
                            {"REPORT_DATE": "2026-12-23", "INDICATOR_VALUE": 1018.0, "CHANGERATE_1Y": 11.20},
                        ]
                    }
                }
            )

    monkeypatch.setattr(macro_mod, "_new_http_client", lambda **kw: _BpiClient(**kw))
    bpi_res = macro_mod.fetch_eastmoney_bpi_yoy(lookback_days=45, as_of=date(2026, 12, 25))
    assert len(bpi_calls) == 1
    assert bpi_calls[0]["pageSize"] == 80
    assert bpi_res["macro_bpi_yoy"].latest_value == 11.57

    # 4. CFETS DR007 fails fast on ConnectError after 1 attempt
    cfets_calls = 0

    class _CfetsClient:
        def __init__(self, **_: Any) -> None:
            pass

        def __enter__(self) -> _CfetsClient:
            return self

        def __exit__(self, *_: object) -> None:
            pass

        def post(self, *_: Any, **__: Any) -> _FakeResp:
            nonlocal cfets_calls
            cfets_calls += 1
            raise httpx.ConnectError("Network is unreachable")

    monkeypatch.setattr(macro_mod, "_new_http_client", lambda **kw: _CfetsClient(**kw))
    cfets_res = macro_mod.fetch_cfets_dr007(lookback_days=420, as_of=date(2026, 12, 25))
    assert cfets_res["macro_dr007"].ok is False
    assert cfets_calls == 1


def test_playwright_browser_manager_thread_safety_and_http_418_fast_fail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_threads: set[int] = set()
    wait_calls: list[str] = []

    class _FakeLocator:
        def count(self) -> int:
            return 1

    class _FakeResponse:
        def __init__(self, status: int) -> None:
            self.status = status

    class _FakePage:
        def __init__(self) -> None:
            self.url = ""
            self._status = 200

        def set_default_timeout(self, _: int) -> None:
            seen_threads.add(threading.get_ident())

        def route(self, *_: Any) -> None:
            seen_threads.add(threading.get_ident())

        def goto(self, url: str, **_: Any) -> _FakeResponse:
            seen_threads.add(threading.get_ident())
            self.url = url
            self._status = 418 if "418" in url else 200
            return _FakeResponse(self._status)

        def wait_for_selector(self, selector: str, **_: Any) -> None:
            wait_calls.append((self.url, f"selector:{selector}"))  # type: ignore[arg-type]

        def wait_for_load_state(self, state: str, **_: Any) -> None:
            wait_calls.append((self.url, f"load_state:{state}"))  # type: ignore[arg-type]

        def content(self) -> str:
            if self._status == 418:
                return "<html><body><script>var blocked=1;</script>blocked</body></html>"
            return "<html><body>" + ("content " * 50) + "</body></html>"

        def locator(self, _: str) -> _FakeLocator:
            return _FakeLocator()

        def inner_text(self, _: str) -> str:
            return "hello"

        def close(self) -> None:
            seen_threads.add(threading.get_ident())

    class _FakeContext:
        def new_page(self) -> _FakePage:
            seen_threads.add(threading.get_ident())
            return _FakePage()

        def close(self) -> None:
            seen_threads.add(threading.get_ident())

    class _FakeBrowser:
        def new_context(self, **_: Any) -> _FakeContext:
            seen_threads.add(threading.get_ident())
            return _FakeContext()

        def close(self) -> None:
            seen_threads.add(threading.get_ident())

    class _FakeChromium:
        def launch(self, **_: Any) -> _FakeBrowser:
            seen_threads.add(threading.get_ident())
            return _FakeBrowser()

    class _FakePW:
        chromium = _FakeChromium()

        def stop(self) -> None:
            seen_threads.add(threading.get_ident())

    class _FakeSyncCtx:
        def start(self) -> _FakePW:
            seen_threads.add(threading.get_ident())
            return _FakePW()

    fake_sync_api = types.ModuleType("playwright.sync_api")
    fake_sync_api.sync_playwright = lambda: _FakeSyncCtx()  # type: ignore[attr-defined]
    fake_pw_pkg = types.ModuleType("playwright")
    fake_pw_pkg.sync_api = fake_sync_api  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "playwright", fake_pw_pkg)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", fake_sync_api)

    with PlaywrightBrowserManager(enabled=True) as mgr:
        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = [
                pool.submit(mgr.fetch, f"https://example.com/ok-{i}", wait_selector="a")
                for i in range(4)
            ]
            futs.append(pool.submit(mgr.fetch, "https://example.com/418", wait_selector="a"))
            results = [f.result() for f in futs]

    assert len(seen_threads) == 1
    assert all(r.ok for r in results[:4])
    assert results[4].ok is False
    assert results[4].status_code == 418
    # Neither selector wait nor networkidle ran on the 418 non-challenge error page
    assert [u for u, _ in wait_calls if "418" in u] == []


def test_web_hard_network_error_skips_playwright_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    pw_calls = 0

    class _StubBrowser:
        def fetch(self, url: str, **_: Any) -> WebPageResult:
            nonlocal pw_calls
            pw_calls += 1
            return WebPageResult(ok=False, url=url, status_code=418, fetcher_used="playwright", error="HTTP 418")

    class _HardErrSession:
        def get(self, url: str, timeout: float | None = None) -> _FakeResp:
            if "dead" in url:
                raise httpx.ConnectError("Network is unreachable")
            if "read-timeout" in url:
                raise httpx.ReadTimeout("timed out")
            if "connect-timeout" in url:
                raise httpx.ConnectTimeout("connect timed out")
            if "rate420" in url:
                return _FakeResp(text="rate limited", status_code=420)
            if "rate429" in url:
                return _FakeResp(text="too many requests", status_code=429)
            return _FakeResp(text="blocked", status_code=418)

    res_dead = web_mod.fetch_page(
        "https://dead.example.com/",
        fallback_playwright=True,
        browser=_StubBrowser(),  # type: ignore[arg-type]
        http_session=_HardErrSession(),  # type: ignore[arg-type]
    )
    assert res_dead.ok is False
    assert pw_calls == 0

    res_read_to = web_mod.fetch_page(
        "https://read-timeout.example.com/",
        fallback_playwright=True,
        browser=_StubBrowser(),  # type: ignore[arg-type]
        http_session=_HardErrSession(),  # type: ignore[arg-type]
    )
    assert res_read_to.ok is False
    assert pw_calls == 0

    res_conn_to = web_mod.fetch_page(
        "https://connect-timeout.example.com/",
        fallback_playwright=True,
        browser=_StubBrowser(),  # type: ignore[arg-type]
        http_session=_HardErrSession(),  # type: ignore[arg-type]
    )
    assert res_conn_to.ok is False
    assert pw_calls == 0

    res_420 = web_mod.fetch_page(
        "https://rate420.example.com/",
        fallback_playwright=True,
        browser=_StubBrowser(),  # type: ignore[arg-type]
        http_session=_HardErrSession(),  # type: ignore[arg-type]
    )
    assert res_420.ok is False
    assert pw_calls == 0

    res_429 = web_mod.fetch_page(
        "https://rate429.example.com/",
        fallback_playwright=True,
        browser=_StubBrowser(),  # type: ignore[arg-type]
        http_session=_HardErrSession(),  # type: ignore[arg-type]
    )
    assert res_429.ok is False
    assert pw_calls == 0

    res_418 = web_mod.fetch_page(
        "https://waf.example.com/",
        fallback_playwright=True,
        browser=_StubBrowser(),  # type: ignore[arg-type]
        http_session=_HardErrSession(),  # type: ignore[arg-type]
    )
    assert res_418.ok is False
    assert pw_calls == 1


def test_market_prefer_tencent_and_skip_supplement_when_fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    yf_called = False
    tc_calls: list[dict[str, Any]] = []

    def _fake_yf(symbol: str, period: str = "6y", *, ticker: Any = None) -> tuple[list[tuple[str, float]], Any]:
        nonlocal yf_called
        yf_called = True
        return [
            ("2026-12-18", 9.6),
            ("2026-12-21", 9.7),
            ("2026-12-22", 9.8),
            ("2026-12-23", 9.9),
            ("2026-12-24", 10.0),
            ("2026-12-25", 10.5),
        ], None

    def _fake_tc(sym: str, **kw: Any) -> list[tuple[str, float]]:
        tc_calls.append({"sym": sym, **kw})
        return [("2026-12-24", 10.0), ("2026-12-25", 10.5)]

    monkeypatch.setattr(market_mod, "_fetch_yfinance_symbol", _fake_yf)
    monkeypatch.setattr(market_mod, "_fetch_tencent_kline", _fake_tc)

    item = MarketItemConfig(
        id="csi300",
        name="沪深 300",
        symbol="000300.SS",
        tencent_symbol="sh000300",
        currency="CNY",
        is_index=True,
    )
    res_fast = market_mod.fetch_market_item(
        item,
        period="15d",
        need_long_history=False,
        prefer_tencent=True,
        target_date="2026-12-25",
    )
    assert res_fast.ok is True
    assert res_fast.fetcher_used == "tencent-kline"
    assert yf_called is False
    assert tc_calls[0]["days"] == 45
    assert tc_calls[0]["max_bars"] == 35

    tc_calls.clear()
    res_fresh = market_mod.fetch_market_item(
        item,
        period="15d",
        need_long_history=False,
        prefer_tencent=False,
        target_date="2026-12-25",
    )
    assert res_fresh.ok is True
    assert res_fresh.fetcher_used == "yfinance"
    assert yf_called is True
    assert tc_calls == []


def test_concurrent_run_pipeline_dedup_empty_ai_and_backfill(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    cfg = AppConfig(
        project_root=repo_root,
        config_path=repo_root / "config" / "sources.yaml",
        db_path=tmp_path / "briefing.db",
        dist_dir=tmp_path / "dist",
        templates_dir=repo_root / "templates",
        site=SiteConfig(personnel_lookback_days=14, archive_limit=10),
        ai=AIConfig(base_url="https://api.example.com/v1", api_key="test-key", model="test-model"),
        market_groups=[
            MarketGroupConfig(
                id="indices",
                name="指数",
                items=[
                    MarketItemConfig(id="sp500", name="标普 500", symbol="^GSPC", is_index=True),
                    MarketItemConfig(id="nasdaq", name="纳斯达克", symbol="^IXIC", is_index=True),
                ],
            )
        ],
        macro_groups=[
            MacroGroupConfig(
                id="macro_rates",
                name="宏观 · 货币利率",
                items=[MacroItemConfig(id="macro_cn10y", name="10Y 国债", provider="em_treasury")],
            )
        ],
        custom_metrics=[],
        personnel_scopes={"national_vice_ministerial": {"title": "全国", "description": ""}},
        personnel_sources=[
            PersonnelSourceConfig(
                id="src_a",
                name="源A",
                scope="national_vice_ministerial",
                scope_label="全国",
                url="https://a.example.com",
            ),
            PersonnelSourceConfig(
                id="src_b",
                name="源B",
                scope="national_vice_ministerial",
                scope_label="全国",
                url="https://b.example.com",
            ),
        ],
    )

    monkeypatch.setattr("daily_briefing.pipeline.fetch_fx_rates_to_usd", lambda: {"USD": 1.0})

    def _fake_market(item: MarketItemConfig, **_: Any) -> MarketFetchResult:
        return MarketFetchResult(
            metric_id=item.id,
            ok=True,
            symbol_used=item.symbol,
            history=[("2026-12-24", 100.0), ("2026-12-25", 102.0)],
            latest_date="2026-12-25",
            latest_value=102.0,
            prev_value=100.0,
            fetcher_used="yfinance",
            duration_ms=5,
        )

    def _fake_macro(provider: str, **_: Any) -> dict[str, MacroFetchResult]:
        return {
            "macro_cn10y": MacroFetchResult(
                metric_id="macro_cn10y",
                ok=True,
                history=[("2026-12-25", 1.55)],
                latest_date="2026-12-25",
                latest_value=1.55,
                fetcher_used="eastmoney",
                duration_ms=5,
            )
        }

    shared_art = RawArticle(
        source_id="src_a",
        source_name="源A",
        scope="national_vice_ministerial",
        scope_label="全国",
        title="张三任某省副省长",
        url="https://example.com/shared-article",
        published_date="2026-12-25",
    )
    noise_art = RawArticle(
        source_id="src_b",
        source_name="源B",
        scope="national_vice_ministerial",
        scope_label="全国",
        title="典型问题通报",
        url="https://example.com/noise-article",
        published_date="2026-12-25",
    )

    def _fake_personnel(source: PersonnelSourceConfig, **_: Any) -> tuple[list[RawArticle], WebPageResult]:
        arts = [shared_art] if source.id == "src_a" else [shared_art, noise_art]
        return arts, WebPageResult(ok=True, url=source.url, html="<html></html>", fetcher_used="httpx", duration_ms=5)

    ai_calls: list[str] = []
    ai_lock = threading.Lock()

    def _fake_ai(art: RawArticle, source: PersonnelSourceConfig, client: Any) -> list[PersonnelRecord]:
        with ai_lock:
            ai_calls.append(art.url)
        if "noise" in art.url:
            return []
        return [
            PersonnelRecord(
                scope=source.scope,
                scope_label=source.scope_label,
                sub_region="外省",
                published_date="2026-12-25",
                person_name="张三",
                organization="某省",
                title_change="任副省长",
                rank_level="副部级",
                meets_threshold=True,
                headline=art.title,
                summary="摘要",
                source_id=source.id,
                source_name=source.name,
                url=art.url,
                extracted_by="ai",
            )
        ]

    monkeypatch.setattr("daily_briefing.pipeline.fetch_market_item", _fake_market)
    monkeypatch.setattr("daily_briefing.pipeline.fetch_macro_provider", _fake_macro)
    monkeypatch.setattr("daily_briefing.pipeline.fetch_personnel_articles", _fake_personnel)
    monkeypatch.setattr("daily_briefing.pipeline.extract_personnel_with_ai", _fake_ai)

    summary = run_pipeline(cfg, briefing_date="2026-12-25", skip_playwright=True)
    assert summary.metrics_ok == 3
    assert summary.metrics_failed == 0
    assert summary.new_personnel_events == 1
    assert summary.ok_sources == 5
    assert summary.total_sources == 5
    # Duplicate (scope, url) across src_a and src_b triggered ONLY 1 AI call
    assert ai_calls.count("https://example.com/shared-article") == 1
    assert ai_calls.count("https://example.com/noise-article") == 1

    with BriefingStorage(cfg.db_path) as store:
        cov = store.get_metric_coverage_stats()
        assert cov["sp500"]["history_backfilled"] is True
        assert cov["nasdaq"]["history_backfilled"] is True
        cached_urls = store.get_ai_extracted_urls("national_vice_ministerial")
        assert "https://example.com/shared-article" in cached_urls
        assert "https://example.com/noise-article" in cached_urls


def test_market_lazy_fx_callable(monkeypatch: pytest.MonkeyPatch) -> None:
    fx_calls = 0

    def _lazy_fx() -> dict[str, float]:
        nonlocal fx_calls
        fx_calls += 1
        return {"USD": 1.0, "HKD": 8.0, "CNY": 7.0}

    class _FakeTicker:
        def __init__(self, market_cap: float, currency: str) -> None:
            self.info = {"quoteType": "EQUITY", "marketCap": market_cap, "currency": currency}

    def _fake_yf(symbol: str, period: str = "6y", *, ticker: Any = None) -> tuple[list[tuple[str, float]], Any]:
        ccy = "HKD" if symbol.endswith(".HK") else "USD"
        mcap = 800.0 if ccy == "HKD" else 500.0
        pts = [
            ("2026-12-18", 10.0),
            ("2026-12-21", 10.1),
            ("2026-12-22", 10.2),
            ("2026-12-23", 10.3),
            ("2026-12-24", 10.4),
            ("2026-12-25", 10.5),
        ]
        return pts, _FakeTicker(mcap, ccy)

    monkeypatch.setattr(market_mod, "_fetch_yfinance_symbol", _fake_yf)

    usd_item = MarketItemConfig(
        id="nvda",
        name="英伟达",
        symbol="NVDA",
        currency="USD",
        is_index=False,
    )
    res_usd = market_mod.fetch_market_item(
        usd_item,
        period="15d",
        need_long_history=False,
        fx_rates=_lazy_fx,
        target_date="2026-12-25",
    )
    assert res_usd.ok is True
    assert res_usd.market_cap_usd == 500.0
    assert fx_calls == 0

    hk_item = MarketItemConfig(
        id="tencent",
        name="腾讯",
        symbol="0700.HK",
        currency="HKD",
        is_index=False,
    )
    res_hk = market_mod.fetch_market_item(
        hk_item,
        period="15d",
        need_long_history=False,
        fx_rates=_lazy_fx,
        target_date="2026-12-25",
    )
    assert res_hk.ok is True
    assert res_hk.market_cap_usd == 100.0
    assert fx_calls == 1


def test_streaming_personnel_ai_overlaps_slow_fetcher_and_dedups_out_of_order(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    cfg = AppConfig(
        project_root=repo_root,
        config_path=repo_root / "config" / "sources.yaml",
        db_path=tmp_path / "briefing_stream.db",
        dist_dir=tmp_path / "dist_stream",
        templates_dir=repo_root / "templates",
        site=SiteConfig(personnel_lookback_days=14, archive_limit=10),
        ai=AIConfig(base_url="https://api.example.com/v1", api_key="test-key", model="test-model"),
        market_groups=[],
        macro_groups=[],
        custom_metrics=[],
        personnel_scopes={"national_vice_ministerial": {"title": "全国", "description": ""}},
        personnel_sources=[
            PersonnelSourceConfig(
                id="src_a",
                name="源A(慢)",
                scope="national_vice_ministerial",
                scope_label="全国",
                url="https://a.example.com",
            ),
            PersonnelSourceConfig(
                id="src_b",
                name="源B(快)",
                scope="national_vice_ministerial",
                scope_label="全国",
                url="https://b.example.com",
            ),
        ],
    )

    shared_art = RawArticle(
        source_id="src_b",
        source_name="源B(快)",
        scope="national_vice_ministerial",
        scope_label="全国",
        title="李四任某省副省长",
        url="https://example.com/stream-shared",
        published_date="2026-12-25",
    )
    noise_art = RawArticle(
        source_id="src_b",
        source_name="源B(快)",
        scope="national_vice_ministerial",
        scope_label="全国",
        title="日常通报",
        url="https://example.com/stream-noise",
        published_date="2026-12-25",
    )

    ai_started = threading.Event()
    ai_calls: list[str] = []
    ai_lock = threading.Lock()
    src_a_saw_ai_started = False

    def _fake_personnel(source: PersonnelSourceConfig, **_: Any) -> tuple[list[RawArticle], WebPageResult]:
        nonlocal src_a_saw_ai_started
        if source.id == "src_a":
            src_a_saw_ai_started = ai_started.wait(timeout=2.0)
            arts = [shared_art]
        else:
            arts = [shared_art, noise_art]
        return arts, WebPageResult(ok=True, url=source.url, html="<html></html>", fetcher_used="httpx", duration_ms=5)

    def _fake_ai(art: RawArticle, source: PersonnelSourceConfig, client: Any) -> list[PersonnelRecord]:
        ai_started.set()
        with ai_lock:
            ai_calls.append(art.url)
        if "noise" in art.url:
            return []
        return [
            PersonnelRecord(
                scope=source.scope,
                scope_label=source.scope_label,
                sub_region="外省",
                published_date="2026-12-25",
                person_name="李四",
                organization="某省",
                title_change="任副省长",
                rank_level="副部级",
                meets_threshold=True,
                headline=art.title,
                summary="摘要",
                source_id=source.id,
                source_name=source.name,
                url=art.url,
                extracted_by="ai",
            )
        ]

    monkeypatch.setattr("daily_briefing.pipeline.fetch_personnel_articles", _fake_personnel)
    monkeypatch.setattr("daily_briefing.pipeline.extract_personnel_with_ai", _fake_ai)

    summary = run_pipeline(cfg, briefing_date="2026-12-25", skip_playwright=True, only_personnel=True)
    assert src_a_saw_ai_started is True
    assert ai_started.is_set()
    assert ai_calls.count("https://example.com/stream-shared") == 1
    assert ai_calls.count("https://example.com/stream-noise") == 1
    assert summary.new_personnel_events == 1

    with BriefingStorage(cfg.db_path) as store:
        cached = store.get_ai_extracted_urls("national_vice_ministerial")
        assert "https://example.com/stream-shared" in cached
        assert "https://example.com/stream-noise" in cached


def test_personnel_weekly_fetch_interval_skips_until_due(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from daily_briefing.config import load_config

    repo_root = Path(__file__).resolve().parents[1]
    real_cfg = load_config(config_path="config/sources.yaml", project_root=repo_root)
    liuyang_cfg = next(s for s in real_cfg.personnel_sources if s.id == "liuyang_gov_rs")
    assert liuyang_cfg.fetch_interval_days == 7

    cfg = AppConfig(
        project_root=repo_root,
        config_path=repo_root / "config" / "sources.yaml",
        db_path=tmp_path / "weekly.db",
        dist_dir=tmp_path / "dist_weekly",
        templates_dir=repo_root / "templates",
        site=SiteConfig(personnel_lookback_days=14, archive_limit=10),
        ai=AIConfig(base_url="https://api.example.com/v1", api_key="", model="test-model"),
        market_groups=[],
        macro_groups=[],
        custom_metrics=[],
        personnel_scopes={"hunan_local": {"title": "湖南", "description": ""}},
        personnel_sources=[
            PersonnelSourceConfig(
                id="liuyang_gov_rs",
                name="浏阳市政府门户网站 · 人事信息",
                scope="hunan_local",
                scope_label="浏阳市",
                url="http://www.liuyang.gov.cn/zwgk/zfxxgk/fdzdgknr/rsxx/",
                fetcher="playwright",
                fetch_interval_days=7,
            )
        ],
    )

    calls = 0

    def _fake_fetch(source: PersonnelSourceConfig, **_: Any) -> tuple[list[RawArticle], WebPageResult]:
        nonlocal calls
        calls += 1
        return [], WebPageResult(ok=False, url=source.url, status_code=418, fetcher_used="playwright", error="HTTP 418")

    monkeypatch.setattr("daily_briefing.pipeline.fetch_personnel_articles", _fake_fetch)

    # Day 0: live fetch runs
    s1 = run_pipeline(cfg, briefing_date="2026-12-25", skip_playwright=True, only_personnel=True)
    assert calls == 1
    assert s1.ok_sources == 0

    # Day 3: skipped as healthy schedule-cache
    s2 = run_pipeline(cfg, briefing_date="2026-12-28", skip_playwright=True, only_personnel=True)
    assert calls == 1
    assert s2.ok_sources == 1
    with BriefingStorage(cfg.db_path) as store:
        logs = store.get_latest_run_logs("2026-12-28")
        assert len(logs) == 1
        assert logs[0]["status"] == "ok"
        assert logs[0]["fetcher_used"] == "schedule-cache"
        assert "2026-12-25" in logs[0]["message"]

    # Day 7: due again, live fetch runs
    run_pipeline(cfg, briefing_date="2027-01-01", skip_playwright=True, only_personnel=True)
    assert calls == 2

    # Day 9: skipped again referencing 2027-01-01 (not the earlier skip date)
    s4 = run_pipeline(cfg, briefing_date="2027-01-03", skip_playwright=True, only_personnel=True)
    assert calls == 2
    assert s4.ok_sources == 1
    with BriefingStorage(cfg.db_path) as store:
        logs = store.get_latest_run_logs("2027-01-03")
        assert len(logs) == 1
        assert logs[0]["status"] == "ok"
        assert logs[0]["fetcher_used"] == "schedule-cache"
        assert "2027-01-01" in logs[0]["message"]

