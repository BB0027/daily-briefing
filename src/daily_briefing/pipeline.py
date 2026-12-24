from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .ai.client import OpenAICompatClient
from .ai.processors import extract_metric_with_ai, extract_personnel_with_ai
from .config import AppConfig
from .fetchers.browser import PlaywrightBrowserManager
from .fetchers.macro import fetch_macro_provider
from .fetchers.market import fetch_fx_rates_to_usd, fetch_market_item
from .fetchers.web import fetch_custom_metric, fetch_personnel_articles
from .renderer.html import render_static_site
from .storage import BriefingStorage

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
    """Execute the full deterministic daily briefing pipeline."""
    now_local = _now_in_tz(config.site.timezone)
    run_date = briefing_date or now_local.strftime("%Y-%m-%d")
    generated_at = now_local.strftime("%Y-%m-%d %H:%M:%S")
    run_id = f"{run_date}-{uuid.uuid4().hex[:8]}"

    if disable_ai:
        config.ai.api_key = ""

    ai_client = OpenAICompatClient(config.ai)
    metrics_ok = 0
    metrics_failed = 0
    new_personnel_total = 0
    ok_sources = 0
    total_sources = 0

    with BriefingStorage(config.db_path) as storage, PlaywrightBrowserManager(
        enabled=not skip_playwright
    ) as browser:
        # 1. Financial markets (direct mode, zero AI)
        if not only_personnel:
            fx_rates = fetch_fx_rates_to_usd()
            sort_idx = 0
            for group in config.market_groups:
                for item in group.items:
                    sort_idx += 1
                    total_sources += 1
                    existing_cnt = storage.count_metric_values(item.id)
                    need_long = existing_cnt < 250
                    fetch_period = "2y" if need_long else "15d"
                    res = fetch_market_item(
                        item,
                        period=fetch_period,
                        need_long_history=need_long,
                        fx_rates=fx_rates,
                    )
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

            # 1b. Macro "三板斧" indicators (batched per provider, zero AI)
            if config.macro_groups:
                as_of_dt = datetime.strptime(run_date, "%Y-%m-%d").date()
                enabled_macro_items = [
                    (mgroup, mitem)
                    for mgroup in config.macro_groups
                    for mitem in mgroup.items
                    if mitem.enabled
                ]
                existing_dates_map = {
                    mitem.id: storage.get_metric_dates(mitem.id)
                    for _, mitem in enabled_macro_items
                }
                provider_results: dict[str, Any] = {}
                seen_providers: set[str] = set()
                for _, mitem in enabled_macro_items:
                    if mitem.provider in seen_providers:
                        continue
                    seen_providers.add(mitem.provider)
                    try:
                        batch = fetch_macro_provider(
                            mitem.provider,
                            existing_dates_by_metric=existing_dates_map,
                            as_of=as_of_dt,
                        )
                        provider_results.update(batch)
                    except Exception as exc:
                        logger.warning("[MACRO PROVIDER ERR] %s: %s", mitem.provider, exc)

                for mgroup, mitem in enabled_macro_items:
                    sort_idx += 1
                    total_sources += 1
                    mres = provider_results.get(mitem.id)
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
                        # Cached quarterly/monthly series with no new filing yet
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
            for cm in config.custom_metrics:
                if not cm.enabled:
                    continue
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
                ai_fn = (
                    (lambda **kw: extract_metric_with_ai(ai_client, **kw))
                    if cm.mode == "ai_extract"
                    else None
                )
                val, mode_used, note, page_res = fetch_custom_metric(
                    cm,
                    browser=browser,
                    ai_extractor=ai_fn,
                )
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

        # 3. Government personnel sources (Web/Playwright + LLM or rule extraction)
        if not only_markets:
            from datetime import timedelta

            min_pub_date = (
                datetime.strptime(run_date, "%Y-%m-%d")
                - timedelta(days=config.site.personnel_lookback_days + 3)
            ).strftime("%Y-%m-%d")
            ai_cached_urls_by_scope: dict[str, set[str]] = {}
            for source in config.personnel_sources:
                if not source.enabled:
                    continue
                total_sources += 1
                t0 = time.monotonic()
                if source.scope not in ai_cached_urls_by_scope:
                    ai_cached_urls_by_scope[source.scope] = storage.get_ai_extracted_urls(source.scope)
                cached_urls = ai_cached_urls_by_scope[source.scope]
                try:
                    articles, page_res = fetch_personnel_articles(
                        source,
                        browser=browser,
                        min_published_date=min_pub_date,
                        skip_detail_urls=cached_urls if ai_client.enabled else None,
                    )
                except Exception as exc:
                    storage.log_run(
                        run_id=run_id,
                        run_date=run_date,
                        source_id=source.id,
                        source_name=source.name,
                        category=source.scope_label,
                        status="error",
                        fetcher_used=source.fetcher,
                        items_count=0,
                        duration_ms=int((time.monotonic() - t0) * 1000),
                        message=f"Unexpected error: {exc}",
                    )
                    logger.warning("[PERSONNEL ERR] %s: %s", source.name, exc)
                    continue

                if not page_res.ok:
                    storage.log_run(
                        run_id=run_id,
                        run_date=run_date,
                        source_id=source.id,
                        source_name=source.name,
                        category=source.scope_label,
                        status="error",
                        fetcher_used=page_res.fetcher_used,
                        items_count=0,
                        duration_ms=int((time.monotonic() - t0) * 1000),
                        message=page_res.error,
                    )
                    logger.warning("[PERSONNEL ERR] %s: %s", source.name, page_res.error)
                    continue

                matched_records = 0
                new_in_source = 0
                ai_calls_used = 0
                for art in articles:
                    if ai_client.enabled and art.url in cached_urls:
                        matched_records += storage.touch_personnel_url(
                            source.scope, art.url, seen_date=run_date
                        )
                        continue
                    use_ai = ai_client.enabled and ai_calls_used < config.ai.max_articles_per_source
                    if use_ai:
                        ai_calls_used += 1
                        recs = extract_personnel_with_ai(art, source, ai_client)
                        if recs and all(r.extracted_by == "ai" for r in recs):
                            cached_urls.add(art.url)
                    else:
                        recs = extract_personnel_with_ai(
                            art,
                            source,
                            _disabled_ai_client(config),
                        )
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
                    duration_ms=int((time.monotonic() - t0) * 1000),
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

        written_files = render_static_site(
            config,
            storage,
            briefing_date=run_date,
            generated_at=generated_at,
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
