from __future__ import annotations

import logging
import threading
import time
import uuid
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from .ai.client import OpenAICompatClient
from .ai.processors import (
    extract_metric_with_ai,
    extract_personnel_by_rules,
    extract_personnel_with_ai,
)
from .config import AppConfig, MarketGroupConfig, MarketItemConfig, PersonnelSourceConfig
from .fetchers.base import RawArticle, WebPageResult
from .fetchers.browser import PlaywrightBrowserManager
from .fetchers.macro import fetch_macro_provider
from .fetchers.market import fetch_fx_rates_to_usd, fetch_market_item
from .fetchers.web import HttpFetchSession, fetch_custom_metric, fetch_personnel_articles
from .renderer.html import render_static_site
from .storage import BriefingStorage, PersonnelRecord

logger = logging.getLogger("daily_briefing")


@dataclass(slots=True)
class PipelineSummary:
    run_id: str
    briefing_date: str
    generated_at: str
    metrics_ok: int
    metrics_failed: int
    new_personnel_events: int
    ok_sources: int
    total_sources: int
    written_files: list[Path]


def _now_in_tz(tz_name: str) -> datetime:
    try:
        return datetime.now(ZoneInfo(tz_name))
    except Exception:
        return datetime.now()


def run_pipeline(
    config: AppConfig,
    *,
    briefing_date: str | None = None,
    disable_ai: bool = False,
    skip_playwright: bool = False,
    only_markets: bool = False,
    only_personnel: bool = False,
) -> PipelineSummary:
    """Execute the full deterministic daily briefing pipeline with concurrent I/O tracks."""
    t_total = time.monotonic()
    now_local = _now_in_tz(config.site.timezone)
    run_date = briefing_date or now_local.strftime("%Y-%m-%d")
    generated_at = now_local.strftime("%Y-%m-%d %H:%M:%S")
    run_id = f"{run_date}-{uuid.uuid4().hex[:8]}"

    if disable_ai:
        config.ai.api_key = ""

    metrics_ok = 0
    metrics_failed = 0
    new_personnel_total = 0
    ok_sources = 0
    total_sources = 0

    enabled_macro_items = [
        (mgroup, mitem)
        for mgroup in config.macro_groups
        for mitem in mgroup.items
        if mitem.enabled
    ]
    enabled_custom_metrics = [cm for cm in config.custom_metrics if cm.enabled]
    enabled_personnel_sources = [s for s in config.personnel_sources if s.enabled]

    market_items_flat: list[tuple[int, MarketGroupConfig, MarketItemConfig]] = []
    sort_counter = 0
    if not only_personnel:
        for group in config.market_groups:
            for item in group.items:
                sort_counter += 1
                market_items_flat.append((sort_counter, group, item))

    with (
        BriefingStorage(config.db_path) as storage,
        PlaywrightBrowserManager(enabled=not skip_playwright) as browser,
        OpenAICompatClient(config.ai) as ai_client,
        HttpFetchSession(max_per_host=3) as http_session,
    ):
        # Snapshot ALL SQLite state on the main thread before launching worker threads
        coverage = storage.get_metric_coverage_stats() if not only_personnel else {}
        existing_dates_map = (
            {mitem.id: storage.get_metric_dates(mitem.id) for _, mitem in enabled_macro_items}
            if not only_personnel
            else {}
        )
        ai_cached_urls_by_scope: dict[str, set[str]] = {}
        skipped_personnel_dates: dict[str, str] = {}
        due_personnel_sources = enabled_personnel_sources
        if not only_markets:
            for scope in {s.scope for s in enabled_personnel_sources}:
                ai_cached_urls_by_scope[scope] = storage.get_ai_extracted_urls(scope)
            interval_source_ids = [
                s.id for s in enabled_personnel_sources if s.fetch_interval_days > 1
            ]
            last_fetched_dates = (
                storage.get_last_fetched_dates(interval_source_ids, as_of_date=run_date)
                if interval_source_ids
                else {}
            )
            run_dt = date.fromisoformat(run_date)
            for src in enabled_personnel_sources:
                if src.fetch_interval_days > 1:
                    last_d = last_fetched_dates.get(src.id)
                    if last_d:
                        try:
                            days_since = (run_dt - date.fromisoformat(last_d)).days
                        except ValueError:
                            days_since = src.fetch_interval_days
                        if 0 <= days_since < src.fetch_interval_days:
                            skipped_personnel_dates[src.id] = last_d
            due_personnel_sources = [
                s for s in enabled_personnel_sources if s.id not in skipped_personnel_dates
            ]

        # --- Concurrent I/O Track Definitions (zero SQLite access inside worker threads) ---
        market_results: dict[str, tuple[Any, bool, bool]] = {}
        custom_results: dict[str, tuple[float | None, str, str, WebPageResult]] = {}
        macro_provider_results: dict[str, Any] = {}
        personnel_fetch_results: dict[str, tuple[list[RawArticle], WebPageResult | None, int, str]] = {}
        personnel_ai_plans: dict[str, list[tuple[RawArticle, str, Any]]] = {}
        ai_futures_by_key: dict[tuple[str, str], Future[list[PersonnelRecord]]] = {}
        timings: dict[str, float] = {
            "markets": 0.0,
            "macro": 0.0,
            "personnel_fetch": 0.0,
            "personnel_ai": 0.0,
            "render": 0.0,
        }

        def _run_markets_track() -> None:
            t0 = time.monotonic()
            with httpx.Client(
                timeout=httpx.Timeout(8.0, connect=3.5),
                follow_redirects=True,
                limits=httpx.Limits(max_connections=24, max_keepalive_connections=16),
            ) as tc_client:
                def _fetch_one_market(
                    item: MarketItemConfig,
                    fetch_period: str,
                    need_long: bool,
                    prefer_tencent: bool,
                    fx_provider: Any,
                ) -> Any:
                    return fetch_market_item(
                        item,
                        period=fetch_period,
                        need_long_history=need_long,
                        fx_rates=fx_provider,
                        target_date=run_date,
                        prefer_tencent=prefer_tencent,
                        http_client=tc_client,
                    )

                if market_items_flat:
                    with ThreadPoolExecutor(max_workers=16) as pool:
                        fx_fut = pool.submit(fetch_fx_rates_to_usd)
                        fx_lock = threading.Lock()
                        fx_holder: list[dict[str, float]] = []

                        def _get_fx_rates() -> dict[str, float]:
                            if not fx_holder:
                                with fx_lock:
                                    if not fx_holder:
                                        fx_holder.append(fx_fut.result())
                            return fx_holder[0]

                        prepared: list[tuple[int, MarketItemConfig, str, bool, bool, bool]] = []
                        for _, _, item in market_items_flat:
                            cov = coverage.get(item.id, {})
                            existing_cnt = int(cov.get("count", 0))
                            already_backfilled = bool(cov.get("history_backfilled")) or existing_cnt >= 250
                            need_long = (existing_cnt == 0) or (not already_backfilled)
                            fetch_period = "2y" if need_long else "15d"
                            prefer_tencent = (cov.get("fetcher") == "tencent-kline") and bool(
                                item.tencent_symbol
                            )
                            priority = 0 if prefer_tencent else (1 if item.tencent_symbol else 2)
                            prepared.append(
                                (priority, item, fetch_period, need_long, already_backfilled, prefer_tencent)
                            )
                        prepared.sort(key=lambda t: t[0])

                        futs: dict[str, tuple[Future[Any], bool, bool]] = {}
                        for _, item, fetch_period, need_long, already_backfilled, prefer_tencent in prepared:
                            futs[item.id] = (
                                pool.submit(
                                    _fetch_one_market,
                                    item,
                                    fetch_period,
                                    need_long,
                                    prefer_tencent,
                                    _get_fx_rates,
                                ),
                                need_long,
                                already_backfilled,
                            )
                        for item_id, (fut, need_long, already_backfilled) in futs.items():
                            market_results[item_id] = (fut.result(), need_long, already_backfilled)

            if enabled_custom_metrics:
                ai_fn = (
                    (lambda **kw: extract_metric_with_ai(ai_client, **kw))
                    if ai_client.enabled
                    else None
                )
                with ThreadPoolExecutor(max_workers=min(4, len(enabled_custom_metrics))) as pool:
                    cm_futs = {
                        cm.id: pool.submit(
                            fetch_custom_metric,
                            cm,
                            browser=browser,
                            ai_extractor=ai_fn if cm.mode == "ai_extract" else None,
                            http_session=http_session,
                        )
                        for cm in enabled_custom_metrics
                    }
                    for cm_id, fut in cm_futs.items():
                        custom_results[cm_id] = fut.result()

            timings["markets"] = time.monotonic() - t0

        def _run_macro_track() -> None:
            if not enabled_macro_items:
                return
            t0 = time.monotonic()
            as_of_dt = date.fromisoformat(run_date)
            unique_providers = list(dict.fromkeys(mitem.provider for _, mitem in enabled_macro_items))
            with ThreadPoolExecutor(max_workers=min(7, len(unique_providers))) as pool:
                p_futs = {
                    provider: pool.submit(
                        fetch_macro_provider,
                        provider,
                        existing_dates_by_metric=existing_dates_map,
                        as_of=as_of_dt,
                    )
                    for provider in unique_providers
                }
                for provider, fut in p_futs.items():
                    try:
                        macro_provider_results.update(fut.result())
                    except Exception as exc:
                        logger.warning("[MACRO PROVIDER ERR] %s: %s", provider, exc)
            timings["macro"] = time.monotonic() - t0

        def _run_personnel_track() -> None:
            if not due_personnel_sources:
                return
            t_fetch = time.monotonic()
            min_pub_date = (
                date.fromisoformat(run_date)
                - timedelta(days=config.site.personnel_lookback_days + 3)
            ).isoformat()

            # Submit playwright-first sources ahead so headless Chromium boots at t=0
            ordered_sources = sorted(
                due_personnel_sources,
                key=lambda s: 0 if s.fetcher == "playwright" else 1,
            )

            def _fetch_one_source(
                source: PersonnelSourceConfig,
            ) -> tuple[list[RawArticle], WebPageResult | None, int, str]:
                s_t0 = time.monotonic()
                try:
                    articles, page_res = fetch_personnel_articles(
                        source,
                        browser=browser,
                        min_published_date=min_pub_date,
                        skip_detail_urls=(
                            ai_cached_urls_by_scope[source.scope] if ai_client.enabled else None
                        ),
                        http_session=http_session,
                    )
                    return articles, page_res, int((time.monotonic() - s_t0) * 1000), ""
                except Exception as exc:
                    return (
                        [],
                        None,
                        int((time.monotonic() - s_t0) * 1000),
                        f"Unexpected error: {exc}",
                    )

            with (
                ThreadPoolExecutor(max_workers=min(16, len(ordered_sources))) as pool,
                ThreadPoolExecutor(max_workers=8) as ai_pool,
            ):
                fut_to_source = {
                    pool.submit(_fetch_one_source, src): src for src in ordered_sources
                }
                for fut in as_completed(fut_to_source):
                    source = fut_to_source[fut]
                    res = fut.result()
                    personnel_fetch_results[source.id] = res
                    articles, page_res, _, err_msg = res
                    if err_msg or page_res is None or not page_res.ok:
                        continue
                    cached_urls = ai_cached_urls_by_scope[source.scope]
                    ai_calls_used = 0
                    plan: list[tuple[RawArticle, str, Any]] = []
                    for art in articles:
                        if ai_client.enabled and art.url in cached_urls:
                            plan.append((art, "cached", None))
                            continue
                        key = (source.scope, art.url)
                        if ai_client.enabled and key in ai_futures_by_key:
                            plan.append((art, "ai_shared", key))
                            continue
                        use_ai = ai_client.enabled and ai_calls_used < config.ai.max_articles_per_source
                        if use_ai:
                            ai_calls_used += 1
                            af = ai_pool.submit(extract_personnel_with_ai, art, source, ai_client)
                            ai_futures_by_key[key] = af
                            plan.append((art, "ai_owner", key))
                        else:
                            plan.append((art, "rule", extract_personnel_by_rules(art, source)))
                    personnel_ai_plans[source.id] = plan
                timings["personnel_fetch"] = time.monotonic() - t_fetch

                t_ai_tail = time.monotonic()
                for af in ai_futures_by_key.values():
                    af.result()
                timings["personnel_ai"] = time.monotonic() - t_ai_tail

        # Execute independent tracks concurrently
        track_callables = []
        if not only_personnel:
            track_callables.append(_run_markets_track)
            if enabled_macro_items:
                track_callables.append(_run_macro_track)
        if not only_markets and due_personnel_sources:
            track_callables.append(_run_personnel_track)

        if len(track_callables) == 1:
            track_callables[0]()
        elif track_callables:
            with ThreadPoolExecutor(max_workers=len(track_callables)) as track_pool:
                track_futs = [track_pool.submit(fn) for fn in track_callables]
                for tf in track_futs:
                    tf.result()

        # --- Deterministic Single-Threaded SQLite Write Phase ---
        sort_idx = 0
        if not only_personnel:
            # 1. Financial markets
            for item_sort_idx, group, item in market_items_flat:
                sort_idx = item_sort_idx
                total_sources += 1
                res, need_long, already_backfilled = market_results[item.id]
                is_backfilled = already_backfilled or (need_long and res.ok and bool(res.history))
                storage.upsert_metric_meta(
                    metric_id=item.id,
                    name=item.name,
                    group_id=group.id,
                    group_name=group.name,
                    symbol=item.symbol,
                    market_tag=item.market_tag,
                    unit=item.unit,
                    currency=item.currency,
                    fetcher=res.fetcher_used if res.ok else "yfinance",
                    sort_order=sort_idx,
                    market_cap_usd=res.market_cap_usd,
                    history_backfilled=is_backfilled,
                )
                if res.ok and res.history:
                    metrics_ok += 1
                    ok_sources += 1
                    storage.upsert_metric_values_bulk(
                        metric_id=item.id,
                        history=res.history,
                        source_mode="direct",
                        meta={
                            "symbol_used": res.symbol_used,
                            "fetcher": res.fetcher_used,
                            **({"market_cap_usd": res.market_cap_usd} if res.market_cap_usd else {}),
                        },
                        fallback_prev_for_single=res.prev_value,
                    )
                    storage.log_run(
                        run_id=run_id,
                        run_date=run_date,
                        source_id=item.id,
                        source_name=f"{item.name} ({res.symbol_used})",
                        category=group.name,
                        status="ok",
                        fetcher_used=res.fetcher_used,
                        items_count=len(res.history),
                        duration_ms=res.duration_ms,
                        message=f"最新 {res.latest_value} ({res.latest_date})",
                    )
                    logger.info(
                        "[MARKET OK] %s (%s via %s) = %s (%s, +%d rows)",
                        item.name,
                        res.symbol_used,
                        res.fetcher_used,
                        res.latest_value,
                        res.latest_date,
                        len(res.history),
                    )
                else:
                    metrics_failed += 1
                    storage.log_run(
                        run_id=run_id,
                        run_date=run_date,
                        source_id=item.id,
                        source_name=f"{item.name} ({item.symbol})",
                        category=group.name,
                        status="error",
                        fetcher_used=res.fetcher_used,
                        items_count=0,
                        duration_ms=res.duration_ms,
                        message=res.error or "抓取失败",
                    )
                    logger.warning("[MARKET ERR] %s: %s", item.name, res.error)

            # 1b. Macro "三板斧" indicators
            for mgroup, mitem in enabled_macro_items:
                sort_idx += 1
                total_sources += 1
                mres = macro_provider_results.get(mitem.id)
                storage.upsert_metric_meta(
                    metric_id=mitem.id,
                    name=mitem.name,
                    group_id=mgroup.id,
                    group_name=mgroup.name,
                    symbol=mitem.provider,
                    market_tag=mitem.category_tag or mitem.frequency,
                    unit=mitem.unit,
                    currency="",
                    fetcher=(mres.fetcher_used if mres and mres.fetcher_used else mitem.provider),
                    sort_order=sort_idx,
                )
                if mres and mres.ok and mres.history:
                    metrics_ok += 1
                    ok_sources += 1
                    storage.upsert_metric_values_bulk(
                        metric_id=mitem.id,
                        history=mres.history,
                        source_mode="direct",
                        meta={
                            "provider": mitem.provider,
                            "fetcher": mres.fetcher_used,
                            "note": mres.note,
                        },
                        fallback_prev_for_single=mres.prev_value,
                    )
                    storage.log_run(
                        run_id=run_id,
                        run_date=run_date,
                        source_id=mitem.id,
                        source_name=mitem.name,
                        category=mgroup.name,
                        status="ok",
                        fetcher_used=mres.fetcher_used,
                        items_count=len(mres.history),
                        duration_ms=mres.duration_ms,
                        message=f"最新 {mres.latest_value}% ({mres.latest_date})",
                    )
                    logger.info(
                        "[MACRO OK] %s (%s) = %s%% (%s, +%d rows)",
                        mitem.name,
                        mres.fetcher_used,
                        mres.latest_value,
                        mres.latest_date,
                        len(mres.history),
                    )
                elif mres and mres.ok and not mres.history:
                    cached_pt = storage.get_latest_metric_on_or_before(mitem.id, run_date)
                    if cached_pt is not None:
                        metrics_ok += 1
                        ok_sources += 1
                        storage.log_run(
                            run_id=run_id,
                            run_date=run_date,
                            source_id=mitem.id,
                            source_name=mitem.name,
                            category=mgroup.name,
                            status="ok",
                            fetcher_used=mres.fetcher_used,
                            items_count=0,
                            duration_ms=mres.duration_ms,
                            message=f"缓存最新 {cached_pt.value}% ({cached_pt.date})",
                        )
                        logger.info(
                            "[MACRO CACHE] %s = %s%% (%s)",
                            mitem.name,
                            cached_pt.value,
                            cached_pt.date,
                        )
                    else:
                        metrics_failed += 1
                        storage.log_run(
                            run_id=run_id,
                            run_date=run_date,
                            source_id=mitem.id,
                            source_name=mitem.name,
                            category=mgroup.name,
                            status="error",
                            fetcher_used=mres.fetcher_used,
                            items_count=0,
                            duration_ms=mres.duration_ms,
                            message="未获取到历史或缓存数据",
                        )
                else:
                    metrics_failed += 1
                    err_msg = (mres.error if mres else "未知宏观数据源") or "抓取失败"
                    storage.log_run(
                        run_id=run_id,
                        run_date=run_date,
                        source_id=mitem.id,
                        source_name=mitem.name,
                        category=mgroup.name,
                        status="error",
                        fetcher_used=(mres.fetcher_used if mres else mitem.provider),
                        items_count=0,
                        duration_ms=(mres.duration_ms if mres else 0),
                        message=err_msg,
                    )
                    logger.warning("[MACRO ERR] %s: %s", mitem.name, err_msg)

            # 2. Optional custom web/Playwright numeric metrics
            for cm in enabled_custom_metrics:
                total_sources += 1
                sort_idx += 1
                storage.upsert_metric_meta(
                    metric_id=cm.id,
                    name=cm.name,
                    group_id=cm.group_id,
                    group_name=cm.group_name,
                    symbol=cm.mode,
                    market_tag=cm.group_name,
                    unit=cm.unit,
                    currency=cm.currency,
                    fetcher=cm.fetcher,
                    sort_order=sort_idx,
                )
                val, mode_used, note, page_res = custom_results[cm.id]
                if val is not None:
                    metrics_ok += 1
                    ok_sources += 1
                    storage.upsert_metric_value(
                        metric_id=cm.id,
                        date=run_date,
                        value=val,
                        trade_date=run_date,
                        source_mode=mode_used,
                        meta={"quote": note, "url": cm.url},
                    )
                    storage.log_run(
                        run_id=run_id,
                        run_date=run_date,
                        source_id=cm.id,
                        source_name=cm.name,
                        category=cm.group_name,
                        status="ok",
                        fetcher_used=page_res.fetcher_used,
                        items_count=1,
                        duration_ms=page_res.duration_ms,
                        message=f"值={val} | {note[:80]}",
                    )
                else:
                    metrics_failed += 1
                    storage.log_run(
                        run_id=run_id,
                        run_date=run_date,
                        source_id=cm.id,
                        source_name=cm.name,
                        category=cm.group_name,
                        status="error",
                        fetcher_used=page_res.fetcher_used,
                        items_count=0,
                        duration_ms=page_res.duration_ms,
                        message=note or page_res.error,
                    )

        # 3. Government personnel sources
        if not only_markets:
            ai_wall_ms = int(timings["personnel_ai"] * 1000)
            written_ai_keys: set[tuple[str, str]] = set()
            for source in enabled_personnel_sources:
                total_sources += 1
                if source.id in skipped_personnel_dates:
                    last_d = skipped_personnel_dates[source.id]
                    ok_sources += 1
                    msg = f"按频次跳过（上次 {last_d}，每 {source.fetch_interval_days} 天一次）"
                    storage.log_run(
                        run_id=run_id,
                        run_date=run_date,
                        source_id=source.id,
                        source_name=source.name,
                        category=source.scope_label,
                        status="ok",
                        fetcher_used="schedule-cache",
                        items_count=0,
                        duration_ms=0,
                        message=msg,
                    )
                    logger.info("[PERSONNEL CACHE] %s: %s", source.name, msg)
                    continue
                articles, page_res, fetch_ms, err_msg = personnel_fetch_results[source.id]
                if err_msg:
                    storage.log_run(
                        run_id=run_id,
                        run_date=run_date,
                        source_id=source.id,
                        source_name=source.name,
                        category=source.scope_label,
                        status="error",
                        fetcher_used=source.fetcher,
                        items_count=0,
                        duration_ms=fetch_ms,
                        message=err_msg,
                    )
                    logger.warning("[PERSONNEL ERR] %s: %s", source.name, err_msg)
                    continue

                if page_res is None or not page_res.ok:
                    storage.log_run(
                        run_id=run_id,
                        run_date=run_date,
                        source_id=source.id,
                        source_name=source.name,
                        category=source.scope_label,
                        status="error",
                        fetcher_used=page_res.fetcher_used if page_res else source.fetcher,
                        items_count=0,
                        duration_ms=fetch_ms,
                        message=page_res.error if page_res else "抓取失败",
                    )
                    logger.warning(
                        "[PERSONNEL ERR] %s: %s",
                        source.name,
                        page_res.error if page_res else "抓取失败",
                    )
                    continue

                cached_urls = ai_cached_urls_by_scope[source.scope]
                matched_records = 0
                new_in_source = 0
                used_ai_in_source = False
                for art, mode, payload in personnel_ai_plans.get(source.id, []):
                    if mode == "cached":
                        matched_records += storage.touch_personnel_url(
                            source.scope, art.url, seen_date=run_date
                        )
                        continue
                    if mode in ("ai_owner", "ai_shared"):
                        key = payload
                        if key in written_ai_keys or art.url in cached_urls:
                            matched_records += storage.touch_personnel_url(
                                source.scope, art.url, seen_date=run_date
                            )
                            continue
                        used_ai_in_source = True
                        recs = ai_futures_by_key[key].result()
                        if (not recs) or all(r.extracted_by == "ai" for r in recs):
                            storage.mark_personnel_url_checked(
                                source.scope,
                                art.url,
                                extracted_by="ai",
                                events_count=len(recs),
                            )
                            cached_urls.add(art.url)
                        written_ai_keys.add(key)
                    else:
                        recs = payload

                    for rec in recs:
                        is_new = storage.upsert_personnel_event(rec, seen_date=run_date)
                        if rec.meets_threshold:
                            matched_records += 1
                            if is_new:
                                new_in_source += 1
                                new_personnel_total += 1

                ok_sources += 1
                status = "ok" if articles else "degraded"
                msg = (
                    f"命中 {len(articles)} 篇，达标 {matched_records} 条，新增 {new_in_source} 条"
                    if articles
                    else "页面可访问，但当前列表无匹配任免关键词的条目"
                )
                storage.log_run(
                    run_id=run_id,
                    run_date=run_date,
                    source_id=source.id,
                    source_name=source.name,
                    category=source.scope_label,
                    status=status,
                    fetcher_used=page_res.fetcher_used,
                    items_count=matched_records,
                    duration_ms=fetch_ms + (ai_wall_ms if used_ai_in_source else 0),
                    message=msg,
                )
                logger.info("[PERSONNEL %s] %s: %s", status.upper(), source.name, msg)

        # 4. Record briefing day & render static HTML site
        storage.record_briefing_day(
            date=run_date,
            metrics_count=metrics_ok,
            new_personnel_count=new_personnel_total,
            ok_sources=ok_sources,
            total_sources=total_sources,
            ai_enabled=ai_client.enabled,
            generated_at=generated_at,
        )

        t_render = time.monotonic()
        written_files = render_static_site(
            config,
            storage,
            briefing_date=run_date,
            generated_at=generated_at,
        )
        timings["render"] = time.monotonic() - t_render

    total_sec = time.monotonic() - t_total
    logger.info(
        "[PERF] markets=%.2fs macro=%.2fs personnel_fetch=%.2fs personnel_ai=%.2fs render=%.2fs total=%.2fs",
        timings["markets"],
        timings["macro"],
        timings["personnel_fetch"],
        timings["personnel_ai"],
        timings["render"],
        total_sec,
    )

    return PipelineSummary(
        run_id=run_id,
        briefing_date=run_date,
        generated_at=generated_at,
        metrics_ok=metrics_ok,
        metrics_failed=metrics_failed,
        new_personnel_events=new_personnel_total,
        ok_sources=ok_sources,
        total_sources=total_sources,
        written_files=written_files,
    )


def _disabled_ai_client(config: AppConfig) -> OpenAICompatClient:
    from .config import AIConfig

    return OpenAICompatClient(
        AIConfig(
            base_url=config.ai.base_url,
            api_key="",
            model=config.ai.model,
        )
    )
