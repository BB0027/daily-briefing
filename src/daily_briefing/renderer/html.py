from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from ..ai.processors import normalize_rank_label
from ..charts.svg import (
    DEFAULT_SERIES_PALETTE,
    OverlaySeries,
    format_number,
    pick_trend_color,
    render_compact_curve_svg,
    render_overlay_chart_svg,
)
from ..config import AppConfig
from ..storage import BriefingStorage

WEEKDAYS_ZH = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]


def _format_signed(val: float | None, *, is_pct: bool = False) -> str:
    if val is None:
        return "—"
    if abs(val) < 0.005:
        return "0.00%" if is_pct else "0.00"
    sign = "+" if val > 0 else ""
    if is_pct:
        return f"{sign}{val:.2f}%"
    return f"{sign}{val:,.2f}"


def _delta_css_class(change_pct: float | None, *, up_color: str = "red") -> str:
    if change_pct is None or abs(change_pct) < 0.005:
        return "delta-flat"
    is_up = change_pct > 0
    if up_color == "green":
        return "delta-green" if is_up else "delta-red"
    return "delta-red" if is_up else "delta-green"


def _rank_css_class(rank_label: str) -> str:
    if rank_label in ("正国级", "副国级"):
        return "rank-top"
    if rank_label == "正部级":
        return "rank-min"
    if rank_label == "副部级":
        return "rank-vice"
    if rank_label in ("正厅级", "副厅级", "厅局级"):
        return "rank-hall"
    return "rank-div"


def build_view_context(
    config: AppConfig,
    storage: BriefingStorage,
    *,
    briefing_date: str,
    generated_at: str,
    is_archive_page: bool = False,
    archive_days: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Assemble full template context from SQLite for a given briefing date."""
    dt = datetime.strptime(briefing_date, "%Y-%m-%d")
    weekday_zh = WEEKDAYS_ZH[dt.weekday()]

    from datetime import timedelta

    up_color = config.site.up_color
    theme_name = config.site.theme
    trend_days = config.site.trend_days
    long_years = config.site.long_trend_years
    long_calendar_days = long_years * 365 + 1

    win_30d_start = (dt - timedelta(days=trend_days)).strftime("%Y-%m-%d")
    win_5y_start = (dt - timedelta(days=long_calendar_days)).strftime("%Y-%m-%d")

    market_sections: list[dict[str, Any]] = []
    all_series_ids: list[str] = []
    total_metrics_ok = 0

    for group in config.market_groups:
        cards: list[dict[str, Any]] = []
        overlay_5y_inputs: list[OverlaySeries] = []
        default_assigned = False

        for idx, item in enumerate(group.items):
            series_color = item.color or DEFAULT_SERIES_PALETTE[idx % len(DEFAULT_SERIES_PALETTE)]
            series_30d, _ = storage.get_metric_series_by_window(
                item.id,
                end_date=briefing_date,
                calendar_days=trend_days,
                require_full_span=False,
            )
            series_5y, has_full_5y = storage.get_metric_series_by_window(
                item.id,
                end_date=briefing_date,
                calendar_days=long_calendar_days,
                require_full_span=False,
            )
            latest = series_30d[-1] if series_30d else storage.get_latest_metric_on_or_before(item.id, briefing_date)
            if latest is not None:
                total_metrics_ok += 1
                is_default = not default_assigned
                default_assigned = True
                if item.id not in all_series_ids:
                    all_series_ids.append(item.id)

                pts_30d = series_30d if series_30d else [latest]
                pts_5y = series_5y if series_5y else [latest]
                overlay_5y_inputs.append(
                    OverlaySeries(
                        series_id=item.id,
                        name=item.name,
                        color=series_color,
                        points=pts_5y,
                        is_index=item.is_index,
                    )
                )

                pct_30d: float | None = None
                if len(pts_30d) >= 2 and pts_30d[0].value > 0:
                    pct_30d = ((pts_30d[-1].value - pts_30d[0].value) / pts_30d[0].value) * 100.0

                curve_30d_svg = render_compact_curve_svg(
                    pts_30d,
                    color=series_color,
                    width=230,
                    height=74,
                    label=f"{item.name} 近{trend_days}日",
                    multi_year=False,
                    window_start=win_30d_start,
                    window_end=briefing_date,
                    theme_name=theme_name,
                )

                cards.append(
                    {
                        "id": item.id,
                        "name": item.name,
                        "symbol": item.symbol,
                        "market_tag": item.market_tag,
                        "currency": item.currency,
                        "unit": item.unit,
                        "color": series_color,
                        "is_index": item.is_index,
                        "is_default": is_default,
                        "has_data": True,
                        "value_fmt": format_number(latest.value),
                        "change_abs_fmt": _format_signed(latest.change_abs),
                        "change_pct_fmt": _format_signed(latest.change_pct, is_pct=True),
                        "delta_class": _delta_css_class(latest.change_pct, up_color=up_color),
                        "pct_30d_fmt": _format_signed(pct_30d, is_pct=True),
                        "delta_30d_class": _delta_css_class(pct_30d, up_color=up_color),
                        "curve_30d_svg": curve_30d_svg,
                        "trade_date": latest.trade_date or latest.date,
                        "is_stale": (latest.date < briefing_date),
                        "has_5y": bool(series_5y),
                        "has_full_5y": has_full_5y,
                    }
                )
            else:
                if item.id not in all_series_ids:
                    all_series_ids.append(item.id)
                cards.append(
                    {
                        "id": item.id,
                        "name": item.name,
                        "symbol": item.symbol,
                        "market_tag": item.market_tag,
                        "currency": item.currency,
                        "unit": item.unit,
                        "color": series_color,
                        "is_index": item.is_index,
                        "is_default": False,
                        "has_data": False,
                        "value_fmt": "暂无数据",
                        "change_abs_fmt": "—",
                        "change_pct_fmt": "—",
                        "delta_class": "delta-flat",
                        "pct_30d_fmt": "—",
                        "delta_30d_class": "delta-flat",
                        "curve_30d_svg": "",
                        "trade_date": "—",
                        "is_stale": True,
                        "has_5y": False,
                        "has_full_5y": False,
                    }
                )

        if cards and not default_assigned:
            cards[0]["is_default"] = True

        overlay_5y_svg, overlay_5y_log = render_overlay_chart_svg(
            overlay_5y_inputs,
            window_start=win_5y_start,
            window_end=briefing_date,
            multi_year=True,
            width=960,
            height=280,
            theme_name=theme_name,
        )

        index_cards = [c for c in cards if c["is_index"]]
        stock_cards = [c for c in cards if not c["is_index"]]

        market_sections.append(
            {
                "id": group.id,
                "name": group.name,
                "description": group.description,
                "note": group.note,
                "cards": cards,
                "index_cards": index_cards,
                "stock_cards": stock_cards,
                "has_both_kinds": bool(index_cards and stock_cards),
                "overlay_5y_svg": overlay_5y_svg,
                "overlay_5y_log": overlay_5y_log,
            }
        )

    # Custom metrics section (if any configured & enabled)
    enabled_custom = [cm for cm in config.custom_metrics if cm.enabled]
    if enabled_custom:
        custom_cards: list[dict[str, Any]] = []
        custom_overlay: list[OverlaySeries] = []
        for idx, cm in enumerate(enabled_custom):
            series = storage.get_metric_series(cm.id, end_date=briefing_date, limit_days=trend_days)
            latest = series[-1] if series else None
            if latest is not None:
                total_metrics_ok += 1
                col = DEFAULT_SERIES_PALETTE[idx % len(DEFAULT_SERIES_PALETTE)]
                if cm.id not in all_series_ids:
                    all_series_ids.append(cm.id)
                custom_overlay.append(OverlaySeries(series_id=cm.id, name=cm.name, color=col, points=series))
                pct_30d = (
                    ((series[-1].value - series[0].value) / series[0].value) * 100.0
                    if len(series) >= 2 and series[0].value > 0
                    else None
                )
                custom_cards.append(
                    {
                        "id": cm.id,
                        "name": cm.name,
                        "symbol": cm.mode,
                        "market_tag": cm.group_name,
                        "currency": cm.currency,
                        "unit": cm.unit,
                        "color": col,
                        "is_index": False,
                        "is_default": len(custom_cards) == 0,
                        "has_data": True,
                        "value_fmt": format_number(latest.value),
                        "change_abs_fmt": _format_signed(latest.change_abs),
                        "change_pct_fmt": _format_signed(latest.change_pct, is_pct=True),
                        "delta_class": _delta_css_class(latest.change_pct, up_color=up_color),
                        "pct_30d_fmt": _format_signed(pct_30d, is_pct=True),
                        "delta_30d_class": _delta_css_class(pct_30d, up_color=up_color),
                        "curve_30d_svg": render_compact_curve_svg(
                            series,
                            color=col,
                            width=230,
                            height=74,
                            label=cm.name,
                            window_start=win_30d_start,
                            window_end=briefing_date,
                            theme_name=theme_name,
                        ),
                        "trade_date": latest.date,
                        "is_stale": (latest.date < briefing_date),
                    }
                )
        if custom_cards:
            c_svg, c_log = render_overlay_chart_svg(
                custom_overlay,
                window_start=win_30d_start,
                window_end=briefing_date,
                multi_year=False,
                width=960,
                height=260,
                theme_name=theme_name,
            )
            market_sections.append(
                {
                    "id": "custom_metrics",
                    "name": "自定义指标",
                    "description": "",
                    "note": "",
                    "cards": custom_cards,
                    "index_cards": [],
                    "stock_cards": custom_cards,
                    "has_both_kinds": False,
                    "overlay_5y_svg": c_svg,
                    "overlay_5y_log": c_log,
                }
            )

    # Personnel sections: split strictly into today vs earlier (collapsed), tagged by administrative rank
    personnel_sections: list[dict[str, Any]] = []
    today_personnel_total = 0
    earlier_personnel_total = 0
    for scope_key, meta in config.personnel_scopes.items():
        events = storage.get_personnel_events(
            scope=scope_key,
            as_of_date=briefing_date,
            lookback_days=config.site.personnel_lookback_days,
            only_threshold=True,
            limit=40,
        )
        today_events: list[dict[str, Any]] = []
        earlier_events: list[dict[str, Any]] = []
        for ev in events:
            pub = ev.get("published_date")
            is_today = (pub == briefing_date) if pub else (ev.get("first_seen_date") == briefing_date)
            ev["is_today"] = is_today
            rank_label = normalize_rank_label(
                ev.get("rank_level") or "",
                headline=ev.get("headline") or "",
                title_change=ev.get("title_change") or "",
                scope=scope_key,
            )
            ev["rank_label"] = rank_label
            ev["rank_class"] = _rank_css_class(rank_label)
            if is_today:
                today_events.append(ev)
            else:
                earlier_events.append(ev)

        today_personnel_total += len(today_events)
        earlier_personnel_total += len(earlier_events)
        personnel_sections.append(
            {
                "scope": scope_key,
                "title": meta.get("title", scope_key),
                "description": meta.get("description", ""),
                "events": events,
                "today_events": today_events,
                "earlier_events": earlier_events,
                "today_count": len(today_events),
                "earlier_count": len(earlier_events),
            }
        )

    run_logs = storage.get_latest_run_logs(briefing_date)
    ok_sources = sum(1 for log in run_logs if log["status"] == "ok")
    degraded_sources = sum(1 for log in run_logs if log["status"] == "degraded")
    error_sources = sum(1 for log in run_logs if log["status"] == "error")

    days_list = archive_days if archive_days is not None else storage.list_briefing_days(config.site.archive_limit)
    day_dates = [d["date"] for d in days_list]
    prev_date: str | None = None
    next_date: str | None = None
    if briefing_date in day_dates:
        pos = day_dates.index(briefing_date)
        if pos + 1 < len(day_dates):
            prev_date = day_dates[pos + 1]
        if pos - 1 >= 0:
            next_date = day_dates[pos - 1]

    return {
        "site": config.site,
        "briefing_date": briefing_date,
        "weekday_zh": weekday_zh,
        "generated_at": generated_at,
        "is_archive_page": is_archive_page,
        "root_prefix": "../" if is_archive_page else "",
        "ai_enabled": config.ai.enabled,
        "ai_model": config.ai.model if config.ai.enabled else "规则模式（未配置 AI_API_KEY）",
        "market_sections": market_sections,
        "all_series_ids": all_series_ids,
        "personnel_sections": personnel_sections,
        "run_logs": run_logs,
        "summary_stats": {
            "metrics_ok": total_metrics_ok,
            "today_personnel": today_personnel_total,
            "earlier_personnel": earlier_personnel_total,
            "ok_sources": ok_sources,
            "degraded_sources": degraded_sources,
            "error_sources": error_sources,
            "total_sources": len(run_logs),
        },
        "prev_date": prev_date,
        "next_date": next_date,
        "recent_days": days_list[:10],
        "up_color_label": "红涨绿跌" if up_color == "red" else "绿涨红跌",
    }


def render_static_site(
    config: AppConfig,
    storage: BriefingStorage,
    *,
    briefing_date: str,
    generated_at: str,
) -> list[Path]:
    """Render dist/index.html, dist/archive/YYYY-MM-DD.html, and dist/archive/index.html."""
    env = Environment(
        loader=FileSystemLoader(str(config.templates_dir)),
        autoescape=select_autoescape(["html", "xml"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    briefing_tpl = env.get_template("briefing.html.j2")
    archive_tpl = env.get_template("archive.html.j2")

    dist_dir = config.dist_dir
    archive_dir = dist_dir / "archive"
    archive_dir.mkdir(parents=True, exist_ok=True)

    written: list[Path] = []
    all_days = storage.list_briefing_days(config.site.archive_limit)

    # Ensure current briefing_date is in rendered days
    all_day_dates = [d["date"] for d in all_days]
    if briefing_date not in all_day_dates:
        all_days.insert(
            0,
            {
                "date": briefing_date,
                "generated_at": generated_at,
                "metrics_count": 0,
                "new_personnel_count": 0,
                "ok_sources": 0,
                "total_sources": 0,
                "ai_enabled": 1 if config.ai.enabled else 0,
            },
        )

    # 1. Render latest index.html
    latest_ctx = build_view_context(
        config,
        storage,
        briefing_date=briefing_date,
        generated_at=generated_at,
        is_archive_page=False,
        archive_days=all_days,
    )
    index_path = dist_dir / "index.html"
    index_path.write_text(briefing_tpl.render(**latest_ctx), encoding="utf-8")
    written.append(index_path)

    # 2. Render each archived day (including today) so static GitHub Pages links never 404
    for day in all_days:
        d_str = day["date"]
        d_gen = day.get("generated_at") or generated_at
        day_ctx = build_view_context(
            config,
            storage,
            briefing_date=d_str,
            generated_at=d_gen,
            is_archive_page=True,
            archive_days=all_days,
        )
        out_file = archive_dir / f"{d_str}.html"
        out_file.write_text(briefing_tpl.render(**day_ctx), encoding="utf-8")
        written.append(out_file)

    # 3. Render archive index page
    archive_index_path = archive_dir / "index.html"
    archive_index_path.write_text(
        archive_tpl.render(
            site=config.site,
            days=all_days,
            generated_at=generated_at,
            latest_date=briefing_date,
        ),
        encoding="utf-8",
    )
    written.append(archive_index_path)

    # 4. Write .nojekyll for clean GitHub Pages serving
    nojekyll = dist_dir / ".nojekyll"
    nojekyll.write_text("", encoding="utf-8")

    return written
