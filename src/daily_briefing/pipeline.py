from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .ai.client import OpenAICompatClient
from .ai.processors import extract_metric_with_ai, extract_personnel_with_ai
from .config import AppConfig
from .fetchers.browser import PlaywrightBrowserManager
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
                    fetch_period = "6y" if need_long else "15d"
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
            for source in config.personnel_sources:
                if not source.enabled:
                    continue
                total_sources += 1
                t0 = time.monotonic()
                try:
                    articles, page_res = fetch_personnel_articles(source, browser=browser)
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
                for idx, art in enumerate(articles):
                    use_ai = ai_client.enabled and idx < config.ai.max_articles_per_source
                    if use_ai:
                        recs = extract_personnel_with_ai(art, source, ai_client)
                    else:
                        recs = extract_personnel_with_ai(
                            art,
                            source,
                            OpenAICompatClient(config.ai) if use_ai else _disabled_ai_client(config),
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
