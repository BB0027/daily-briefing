from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from ..charts.svg import (
    format_number,
    pick_trend_color,
    render_sparkline_svg,
    render_trend_chart_svg,
)
from ..config import AppConfig
from ..storage import BriefingStorage

WEEKDAYS_ZH = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]


def _format_signed(val: float | None, *, is_pct: bool = False) -> str:
    if val is None:
        return "—"
    sign = "+" if val > 0 else ""
    if is_pct:
        return f"{sign}{val:.2f}%"
    return f"{sign}{val:,.2f}"


def _delta_css_class(change_pct: float | None, *, up_color: str = "red") -> str:
    if change_pct is None or abs(change_pct) < 1e-6:
        return "delta-flat"
    is_up = change_pct > 0
    if up_color == "green":
        return "delta-green" if is_up else "delta-red"
    return "delta-red" if is_up else "delta-green"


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

    up_color = config.site.up_color
    theme_name = config.site.theme
    trend_days = config.site.trend_days
    long_years = config.site.long_trend_years
    long_calendar_days = long_years * 365 + 1

    market_sections: list[dict[str, Any]] = []
    trend_groups: list[dict[str, Any]] = []
    total_metrics_ok = 0

    for group in config.market_groups:
        cards: list[dict[str, Any]] = []
        group_trends: list[dict[str, Any]] = []
        for item in group.items:
            series_30d, _ = storage.get_metric_series_by_window(
                item.id,
                end_date=briefing_date,
                calendar_days=trend_days,
                require_full_span=False,
            )
            series_5y, has_5y = storage.get_metric_series_by_window(
                item.id,
                end_date=briefing_date,
                calendar_days=long_calendar_days,
                require_full_span=True,
            )
            latest = series_30d[-1] if series_30d else storage.get_latest_metric_on_or_before(item.id, briefing_date)
            if latest is not None:
                total_metrics_ok += 1
                pct_30d: float | None = None
                if len(series_30d) >= 2 and series_30d[0].value != 0:
                    pct_30d = ((series_30d[-1].value - series_30d[0].value) / series_30d[0].value) * 100.0

                pct_5y: float | None = None
                if has_5y and len(series_5y) >= 2 and series_5y[0].value != 0:
                    pct_5y = ((series_5y[-1].value - series_5y[0].value) / series_5y[0].value) * 100.0
                else:
                    has_5y = False
                    series_5y = []

                sparkline = render_sparkline_svg(
                    series_30d if series_30d else [latest],
                    color=pick_trend_color(
                        pct_30d if pct_30d is not None else latest.change_pct,
                        up_color=up_color,
                        theme_name=theme_name,
                    ),
                    label=f"{item.name} ({item.symbol})",
                    theme_name=theme_name,
                )

                card = {
                    "id": item.id,
                    "name": item.name,
                    "symbol": item.symbol,
                    "market_tag": item.market_tag,
                    "currency": item.currency,
                    "unit": item.unit,
                    "has_data": True,
                    "value_fmt": format_number(latest.value),
                    "change_abs_fmt": _format_signed(latest.change_abs),
                    "change_pct_fmt": _format_signed(latest.change_pct, is_pct=True),
                    "pct_30d_fmt": _format_signed(pct_30d, is_pct=True) if pct_30d is not None else "",
                    "pct_30d_class": _delta_css_class(pct_30d, up_color=up_color),
                    "has_5y": has_5y,
                    "pct_5y_fmt": _format_signed(pct_5y, is_pct=True) if (has_5y and pct_5y is not None) else "",
                    "pct_5y_class": _delta_css_class(pct_5y, up_color=up_color),
                    "delta_class": _delta_css_class(latest.change_pct, up_color=up_color),
                    "trade_date": latest.trade_date or latest.date,
                    "is_stale": (latest.date < briefing_date),
                    "sparkline_svg": sparkline,
                }
                cards.append(card)

                if len(series_30d) >= 2 or has_5y:
                    svg_30d = (
                        render_trend_chart_svg(
                            series_30d,
                            title=f"{item.name} ({item.symbol}) 近 {trend_days} 日",
                            color=pick_trend_color(pct_30d, up_color=up_color, theme_name=theme_name),
                            unit=item.currency or item.unit,
                            multi_year=False,
                            theme_name=theme_name,
                        )
                        if len(series_30d) >= 2
                        else ""
                    )
                    svg_5y = (
                        render_trend_chart_svg(
                            series_5y,
                            title=f"{item.name} ({item.symbol}) 近 {long_years} 年",
                            color=pick_trend_color(pct_5y, up_color=up_color, theme_name=theme_name),
                            unit=item.currency or item.unit,
                            multi_year=True,
                            theme_name=theme_name,
                        )
                        if (has_5y and len(series_5y) >= 2)
                        else ""
                    )
                    group_trends.append(
                        {
                            "id": item.id,
                            "name": item.name,
                            "symbol": item.symbol,
                            "market_tag": item.market_tag,
                            "value_fmt": format_number(latest.value),
                            "currency": item.currency,
                            "change_pct_fmt": _format_signed(latest.change_pct, is_pct=True),
                            "delta_class": _delta_css_class(latest.change_pct, up_color=up_color),
                            "pct_30d_fmt": _format_signed(pct_30d, is_pct=True) if pct_30d is not None else "",
                            "pct_30d_class": _delta_css_class(pct_30d, up_color=up_color),
                            "svg_30d": svg_30d,
                            "has_5y": has_5y,
                            "pct_5y_fmt": _format_signed(pct_5y, is_pct=True) if (has_5y and pct_5y is not None) else "",
                            "pct_5y_class": _delta_css_class(pct_5y, up_color=up_color),
                            "svg_5y": svg_5y,
                        }
                    )
            else:
                cards.append(
                    {
                        "id": item.id,
                        "name": item.name,
                        "symbol": item.symbol,
                        "market_tag": item.market_tag,
                        "currency": item.currency,
                        "unit": item.unit,
                        "has_data": False,
                        "value_fmt": "暂无数据",
                        "change_abs_fmt": "—",
                        "change_pct_fmt": "—",
                        "pct_30d_fmt": "",
                        "pct_30d_class": "delta-flat",
                        "has_5y": False,
                        "pct_5y_fmt": "",
                        "pct_5y_class": "delta-flat",
                        "delta_class": "delta-flat",
                        "trade_date": "—",
                        "is_stale": True,
                        "sparkline_svg": render_sparkline_svg([], label=item.name, theme_name=theme_name),
                    }
                )

        market_sections.append(
            {
                "id": group.id,
                "name": group.name,
                "description": group.description,
                "note": group.note,
                "cards": cards,
            }
        )
        if group_trends:
            trend_groups.append(
                {
                    "id": group.id,
                    "name": group.name,
                    "charts": group_trends,
                }
            )

    # Custom metrics section (if any configured & enabled)
    enabled_custom = [cm for cm in config.custom_metrics if cm.enabled]
    if enabled_custom:
        custom_cards: list[dict[str, Any]] = []
        for cm in enabled_custom:
            series = storage.get_metric_series(cm.id, end_date=briefing_date, limit_days=trend_days)
            latest = series[-1] if series else None
            if latest is not None:
                total_metrics_ok += 1
                color = pick_trend_color(latest.change_pct, up_color=up_color, theme_name=theme_name)
                custom_cards.append(
                    {
                        "id": cm.id,
                        "name": cm.name,
                        "symbol": cm.mode,
                        "market_tag": cm.group_name,
                        "currency": cm.currency,
                        "unit": cm.unit,
                        "has_data": True,
                        "value_fmt": format_number(latest.value),
                        "change_abs_fmt": _format_signed(latest.change_abs),
                        "change_pct_fmt": _format_signed(latest.change_pct, is_pct=True),
                        "pct_30d_fmt": "",
                        "pct_30d_class": "delta-flat",
                        "has_5y": False,
                        "pct_5y_fmt": "",
                        "pct_5y_class": "delta-flat",
                        "delta_class": _delta_css_class(latest.change_pct, up_color=up_color),
                        "trade_date": latest.date,
                        "is_stale": (latest.date < briefing_date),
                        "sparkline_svg": render_sparkline_svg(
                            series, color=color, label=cm.name, theme_name=theme_name
                        ),
                    }
                )
        if custom_cards:
            market_sections.append(
                {
                    "id": "custom_metrics",
                    "name": "自定义追踪指标",
                    "description": "网页/Playwright 抓取与 AI 结构化抽取的自定义监控数值",
                    "note": "",
                    "cards": custom_cards,
                }
            )

    # Personnel sections: split strictly into today vs earlier (collapsed)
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
        "trend_groups": trend_groups,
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
