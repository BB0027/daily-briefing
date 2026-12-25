from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from ..ai.processors import classify_personnel_event_kind, normalize_rank_label
from ..charts.logos import load_logo_data_uri
from ..charts.svg import (
    DEFAULT_SERIES_PALETTE,
    OverlaySeries,
    TimelineEvent,
    compact_price,
    format_number,
    pick_trend_color,
    render_compact_curve_svg,
    render_overlay_chart_svg,
)
from ..config import AppConfig
from ..storage import BriefingStorage, MetricSeriesCache, MetricSeriesPoint

WEEKDAYS_ZH = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]

BOARD_BENCHMARKS: dict[str, tuple[str, str]] = {
    "us_market": ("sp500", "标普"),
    "cn_market": ("sse", "上证"),
    "hk_asia_market": ("hsi", "恒指"),
    "gold": ("gold_comex", "国际金"),
}


def _format_signed(val: float | None, *, is_pct: bool = False) -> str:
    if val is None:
        return "—"
    if abs(val) < 0.005:
        return "0.00%" if is_pct else "0.00"
    sign = "+" if val > 0 else ""
    if is_pct:
        return f"{sign}{val:.2f}%"
    return f"{sign}{val:,.2f}"


def _format_macro_value(val: float, *, delta_unit: str = "pp") -> str:
    if delta_unit == "bp":
        return f"{val:.2f}%"
    if abs(val) < 0.005:
        return "0.00%"
    sign = "+" if val > 0 else ""
    return f"{sign}{val:.2f}%"


def _format_macro_delta(diff_val: float | None, *, delta_unit: str = "pp") -> str:
    if diff_val is None:
        return "—"
    if delta_unit == "bp":
        bp = diff_val * 100.0
        if abs(bp) < 0.05:
            return "0.0 bp"
        sign = "+" if bp > 0 else ""
        return f"{sign}{bp:.1f} bp"
    if abs(diff_val) < 0.005:
        return "0.0 pp"
    sign = "+" if diff_val > 0 else ""
    return f"{sign}{diff_val:.1f} pp"


def _format_macro_period(date_str: str, frequency: str) -> str:
    if frequency == "日度":
        return f"截至 {date_str}"
    if frequency == "季度":
        mo = int(date_str[5:7])
        q = (mo - 1) // 3 + 1
        return f"财报 {date_str[:4]}Q{q}"
    return f"数据期 {date_str[:7]}"


def _format_market_cap_usd(cap_usd: float | None) -> str:
    """Format raw USD market cap concisely in 亿美元 / 万亿美元."""
    if cap_usd is None or cap_usd <= 0:
        return ""
    yi = cap_usd / 1e8  # 亿美元
    if yi >= 10_000:
        return f"{yi / 10_000:.2f} 万亿"
    if yi >= 100:
        return f"{yi:,.0f} 亿"
    return f"{yi:.1f} 亿"


def _format_market_cap_usd_tight(cap_usd: float | None) -> str:
    """Compact no-space USD market cap string for range expressions (e.g. 2.86万亿–5.74万亿)."""
    if cap_usd is None or cap_usd <= 0:
        return ""
    yi = cap_usd / 1e8
    if yi >= 10_000:
        return f"{yi / 10_000:.2f}万亿"
    if yi >= 100:
        return f"{yi:,.0f}亿"
    return f"{yi:.1f}亿"


def _compute_relative_strength(
    stock_pts: list[MetricSeriesPoint],
    bench_pts: list[MetricSeriesPoint],
    bench_short: str,
    *,
    up_color: str = "red",
) -> tuple[str, str]:
    """Compute relative strength ratio (stock_mult / bench_mult) over exact overlapping dates."""
    if len(stock_pts) < 2 or len(bench_pts) < 2:
        return "", "rs-flat"
    s0_date = stock_pts[0].date
    s0_val = stock_pts[0].value
    s1_val = stock_pts[-1].value
    if s0_val <= 0 or s1_val <= 0:
        return "", "rs-flat"

    # Match benchmark start on or right after stock's start date (fair for recent IPOs)
    b_start_pt = next((p for p in bench_pts if p.date >= s0_date), None)
    if b_start_pt is None or b_start_pt.value <= 0:
        return "", "rs-flat"
    b_end_val = bench_pts[-1].value
    if b_end_val <= 0:
        return "", "rs-flat"

    stock_mult = s1_val / s0_val
    bench_mult = b_end_val / b_start_pt.value
    rs_ratio = stock_mult / bench_mult
    excess_pct = (stock_mult - bench_mult) * 100.0
    ratio_str = f"{rs_ratio:.1f}x" if rs_ratio >= 10 else f"{rs_ratio:.2f}x"
    ex_sign = "+" if excess_pct > 0 else ""

    if rs_ratio >= 1.03:
        cls = "rs-up" if up_color == "red" else "rs-down"
        return f"跑赢{bench_short} {ratio_str} ({ex_sign}{excess_pct:.0f}%)", cls
    if rs_ratio <= 0.97:
        cls = "rs-down" if up_color == "red" else "rs-up"
        return f"跑输{bench_short} {ratio_str} ({ex_sign}{excess_pct:.0f}%)", cls
    return f"持平{bench_short} {ratio_str}", "rs-flat"


def _short_region_tag(market_tag: str, currency: str) -> str:
    if currency == "USD":
        return "美股"
    if currency == "CNY":
        return "A股"
    if currency == "HKD":
        return "港股"
    if currency == "KRW":
        return "韩股"
    if currency == "JPY":
        return "日股"
    return market_tag or "—"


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


def _pick_home_benchmark(item_id: str, group_id: str, currency: str) -> tuple[str, str]:
    """Choose the fairest benchmark index for computing Relative Strength (RS).

    Core indices & gold always display their own cumulative return instead of comparing against S&P 500.
    """
    if group_id in ("indices", "gold"):
        return "", ""
    if item_id == "sp500":
        return "", ""
    if currency == "CNY" and item_id != "sse":
        return "sse", "上证"
    if currency == "HKD" and item_id != "hsi":
        return "hsi", "恒指"
    return "sp500", "标普"


TEXT_RAIL_GUTTER = 118.0


def _prepare_text_rail(raw_eps: list[dict[str, object]]) -> list[dict[str, Any]]:
    """Build strict-height right-edge text rail items sorted top-to-bottom by curve endpoint."""
    ordered = sorted(raw_eps, key=lambda e: float(e["last_y"]))
    n_total = len(ordered)
    out_rail: list[dict[str, Any]] = []
    for idx_ep, ep in enumerate(ordered):
        out_rail.append(
            {
                "id": str(ep["id"]),
                "name": str(ep["name"]),
                "color": str(ep["color"]),
                "is_zoom_member": bool(ep.get("is_zoom_member", False)),
                "y_pct": float(ep["y_pct"]),
                "z_base": n_total - idx_ep + 2,
                "tip": str(ep["tip"]),
            }
        )
    return out_rail


def _compute_equal_weight_sector_index(
    member_ids: list[str],
    loaded_by_id: dict[str, tuple[Any, str, str, list[MetricSeriesPoint], MetricSeriesPoint]],
    *,
    window_start: str,
    window_end: str,
) -> tuple[list[MetricSeriesPoint], list[str]]:
    """Compute a chained equal-weighted daily-return sector index (base=100) across multi-market constituents.

    - Forward-fills active constituents on cross-market holidays (zero double-counting).
    - Seamlessly chains newly IPO'd constituents from their second trading day onward (no artificial cliff).
    """
    price_by_member: dict[str, dict[str, float]] = {}
    anchor_price: dict[str, float] = {}
    active_names: list[str] = []
    union_dates_set: set[str] = set()

    for mid in member_ids:
        entry = loaded_by_id.get(mid)
        if entry is None:
            continue
        item_cfg, _, _, pts, _ = entry
        valid_pts = [p for p in pts if p.value > 0 and p.date <= window_end]
        if len(valid_pts) < 2:
            continue
        active_names.append(str(item_cfg.name))
        pmap: dict[str, float] = {}
        for p in valid_pts:
            if p.date < window_start:
                anchor_price[mid] = p.value
            else:
                pmap[p.date] = p.value
                union_dates_set.add(p.date)
        if pmap:
            price_by_member[mid] = pmap

    if not price_by_member or not union_dates_set:
        return [], active_names

    union_dates = sorted(union_dates_set)
    last_price: dict[str, float] = dict(anchor_price)
    level = 100.0
    out_pts: list[MetricSeriesPoint] = []

    for d in union_dates:
        if not out_pts:
            for mid, pmap in price_by_member.items():
                if d in pmap:
                    last_price[mid] = pmap[d]
            if last_price:
                out_pts.append(MetricSeriesPoint(date=d, value=100.0))
            continue

        rets: list[float] = []
        for mid, prev in last_price.items():
            if mid not in price_by_member or prev <= 0:
                continue
            pmap = price_by_member[mid]
            if d in pmap:
                rets.append((pmap[d] / prev) - 1.0)
            else:
                rets.append(0.0)

        if rets:
            level *= 1.0 + (sum(rets) / len(rets))

        for mid, pmap in price_by_member.items():
            if d in pmap:
                last_price[mid] = pmap[d]

        out_pts.append(MetricSeriesPoint(date=d, value=round(level, 4)))

    return out_pts, active_names


def build_view_context(
    config: AppConfig,
    storage: BriefingStorage,
    *,
    briefing_date: str,
    generated_at: str,
    is_archive_page: bool = False,
    archive_days: list[dict[str, Any]] | None = None,
    series_cache: MetricSeriesCache | None = None,
) -> dict[str, Any]:
    """Assemble full template context from SQLite (or preloaded series cache) for a given briefing date."""
    reader: BriefingStorage | MetricSeriesCache = series_cache if series_cache is not None else storage
    dt = date.fromisoformat(briefing_date)
    weekday_zh = WEEKDAYS_ZH[dt.weekday()]

    up_color = config.site.up_color
    theme_name = config.site.theme
    trend_days = config.site.trend_days
    long_years = config.site.long_trend_years
    long_calendar_days = long_years * 365 + 1

    win_30d_start = (dt - timedelta(days=trend_days)).isoformat()
    win_5y_start = (dt - timedelta(days=long_calendar_days)).isoformat()

    # Pre-load global benchmark 5-year series so stocks can compare against their home index across boards
    global_benchmarks: dict[str, list[MetricSeriesPoint]] = {}
    for bench_id in ("sp500", "sse", "hsi", "gold_comex"):
        b_series, _ = reader.get_metric_series_by_window(
            bench_id,
            end_date=briefing_date,
            calendar_days=long_calendar_days,
            require_full_span=False,
        )
        if b_series:
            global_benchmarks[bench_id] = b_series

    market_caps = storage.get_all_market_caps()
    market_sections: list[dict[str, Any]] = []
    section_overlays_by_id: dict[str, list[OverlaySeries]] = {}
    market_cap_rows: list[dict[str, Any]] = []
    all_series_ids: list[str] = []
    total_metrics_ok = 0

    for group in config.market_groups:
        cards: list[dict[str, Any]] = []
        overlay_5y_inputs: list[OverlaySeries] = []
        default_assigned = False
        is_mcap_board = group.id == "stocks" and any(market_caps.get(it.id) for it in group.items)
        zoom_member_ids = {mid for zw in group.zoom_windows for mid in zw.item_ids}
        loaded_by_id: dict[str, tuple[Any, str, str, list[MetricSeriesPoint], MetricSeriesPoint]] = {}

        loaded_series: list[tuple[Any, str, list[MetricSeriesPoint], list[MetricSeriesPoint], bool, MetricSeriesPoint | None]] = []
        for idx, item in enumerate(group.items):
            series_color = item.color or DEFAULT_SERIES_PALETTE[idx % len(DEFAULT_SERIES_PALETTE)]
            series_30d, _ = reader.get_metric_series_by_window(
                item.id,
                end_date=briefing_date,
                calendar_days=trend_days,
                require_full_span=False,
            )
            series_5y, has_full_5y = reader.get_metric_series_by_window(
                item.id,
                end_date=briefing_date,
                calendar_days=long_calendar_days,
                require_full_span=False,
            )
            latest = series_30d[-1] if series_30d else reader.get_latest_metric_on_or_before(item.id, briefing_date)
            loaded_series.append((item, series_color, series_30d, series_5y, has_full_5y, latest))

        has_mixed_kinds = any(it.is_index for it, *_ in loaded_series) and any(
            not it.is_index for it, *_ in loaded_series
        )

        for item, series_color, series_30d, series_5y, has_full_5y, latest in loaded_series:
            logo_uri = load_logo_data_uri(item.id, config.project_root) if not item.is_index else ""
            if latest is not None:
                total_metrics_ok += 1
                is_default = not default_assigned
                default_assigned = True
                if item.id not in all_series_ids:
                    all_series_ids.append(item.id)

                pts_30d = series_30d if series_30d else [latest]
                pts_5y = series_5y if series_5y else [latest]
                loaded_by_id[item.id] = (item, series_color, logo_uri, pts_5y, latest)

                cap_usd_latest = market_caps.get(item.id)
                cap_on_date: float | None = None
                cap_pts_5y: list[MetricSeriesPoint] = []
                if cap_usd_latest and cap_usd_latest > 0:
                    global_latest = reader.get_latest_metric_on_or_before(item.id, "9999-12-31")
                    ref_price = (
                        global_latest.value
                        if (global_latest is not None and global_latest.value > 0)
                        else latest.value
                    )
                    if ref_price > 0:
                        cap_on_date = cap_usd_latest * (latest.value / ref_price)
                        if is_mcap_board:
                            cap_pts_5y = [
                                MetricSeriesPoint(
                                    date=p.date,
                                    value=(cap_usd_latest * (p.value / ref_price)) / 1e12,
                                )
                                for p in pts_5y
                                if p.value > 0
                            ]

                if is_mcap_board:
                    if cap_pts_5y:
                        overlay_5y_inputs.append(
                            OverlaySeries(
                                series_id=item.id,
                                name=item.name,
                                color=series_color,
                                points=cap_pts_5y,
                                is_index=False,
                                logo_data_uri=logo_uri,
                                is_zoom_member=(item.id in zoom_member_ids),
                            )
                        )
                else:
                    overlay_5y_inputs.append(
                        OverlaySeries(
                            series_id=item.id,
                            name=item.name,
                            color=series_color,
                            points=pts_5y,
                            is_index=item.is_index,
                            logo_data_uri=logo_uri,
                            is_zoom_member=(item.id in zoom_member_ids),
                        )
                    )

                pct_30d: float | None = None
                if len(pts_30d) >= 2 and pts_30d[0].value > 0:
                    pct_30d = ((pts_30d[-1].value - pts_30d[0].value) / pts_30d[0].value) * 100.0

                curve_30d_svg = render_compact_curve_svg(
                    pts_30d,
                    color=series_color,
                    width=256,
                    height=86,
                    label=f"{item.name} 近{trend_days}日",
                    multi_year=False,
                    window_start=win_30d_start,
                    window_end=briefing_date,
                    show_price_axis=True,
                    theme_name=theme_name,
                )

                # Absolute 1-year (or since-IPO) high/low range
                range_prefix = f"{long_years}年" if has_full_5y else "上市来"
                if is_mcap_board and cap_pts_5y:
                    cap_vals_usd = [p.value * 1e12 for p in cap_pts_5y]
                    range_5y_fmt = (
                        f"{range_prefix} "
                        f"{_format_market_cap_usd_tight(min(cap_vals_usd))}–{_format_market_cap_usd_tight(max(cap_vals_usd))}"
                    )
                else:
                    vals_5y = [p.value for p in pts_5y]
                    range_5y_fmt = f"{range_prefix} {compact_price(min(vals_5y))}–{compact_price(max(vals_5y))}"

                # Relative strength vs home benchmark (or 1y total return for indices & gold)
                bench_id, bench_short = _pick_home_benchmark(item.id, group.id, item.currency)
                bench_series_5y = global_benchmarks.get(bench_id, []) if bench_id else []
                if bench_series_5y:
                    rs_label, rs_class = _compute_relative_strength(
                        pts_5y, bench_series_5y, bench_short, up_color=up_color
                    )
                elif len(pts_5y) >= 2 and pts_5y[0].value > 0:
                    ret_5y = ((pts_5y[-1].value - pts_5y[0].value) / pts_5y[0].value) * 100.0
                    rs_label = f"{range_prefix}累计 {_format_signed(ret_5y, is_pct=True)}"
                    rs_class = "rs-up" if (ret_5y > 0 if up_color == "red" else ret_5y < 0) else "rs-down"
                else:
                    rs_label, rs_class = "", "rs-flat"

                cap_fmt = _format_market_cap_usd(cap_on_date)
                if cap_on_date and not item.is_index:
                    market_cap_rows.append(
                        {
                            "id": item.id,
                            "name": item.name,
                            "color": series_color,
                            "region_tag": _short_region_tag(item.market_tag, item.currency),
                            "cap_usd": cap_on_date,
                            "cap_fmt": cap_fmt,
                            "change_pct_fmt": _format_signed(latest.change_pct, is_pct=True),
                            "delta_class": _delta_css_class(latest.change_pct, up_color=up_color),
                            "rs_label": rs_label,
                            "rs_class": rs_class,
                        }
                    )

                if is_mcap_board and cap_fmt:
                    headline_value = cap_fmt
                    headline_ccy = "美元"
                    sub_extra = f"股价 {format_number(latest.value)} {item.currency}".strip()
                else:
                    headline_value = format_number(latest.value)
                    headline_ccy = item.currency
                    sub_extra = f"市值 {cap_fmt}美元" if cap_fmt else ""

                cards.append(
                    {
                        "id": item.id,
                        "name": item.name,
                        "symbol": item.symbol,
                        "market_tag": item.market_tag,
                        "currency": headline_ccy,
                        "unit": item.unit,
                        "color": series_color,
                        "logo_uri": logo_uri,
                        "is_index": item.is_index,
                        "use_dash": bool(item.is_index and has_mixed_kinds),
                        "is_default": is_default,
                        "has_data": True,
                        "value_fmt": headline_value,
                        "change_abs_fmt": _format_signed(latest.change_abs),
                        "change_pct_fmt": _format_signed(latest.change_pct, is_pct=True),
                        "delta_class": _delta_css_class(latest.change_pct, up_color=up_color),
                        "pct_30d_fmt": _format_signed(pct_30d, is_pct=True),
                        "delta_30d_class": _delta_css_class(pct_30d, up_color=up_color),
                        "range_5y_fmt": range_5y_fmt,
                        "rs_label": rs_label,
                        "rs_class": rs_class,
                        "market_cap_fmt": sub_extra,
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
                        "logo_uri": logo_uri,
                        "is_index": item.is_index,
                        "use_dash": bool(item.is_index and has_mixed_kinds),
                        "is_default": False,
                        "has_data": False,
                        "value_fmt": "暂无数据",
                        "change_abs_fmt": "—",
                        "change_pct_fmt": "—",
                        "delta_class": "delta-flat",
                        "pct_30d_fmt": "—",
                        "delta_30d_class": "delta-flat",
                        "range_5y_fmt": "",
                        "rs_label": "",
                        "rs_class": "rs-flat",
                        "market_cap_fmt": "",
                        "curve_30d_svg": "",
                        "trade_date": "—",
                        "is_stale": True,
                        "has_5y": False,
                        "has_full_5y": False,
                    }
                )

        if cards and not default_assigned:
            cards[0]["is_default"] = True

        # Group legend chips cleanly by market_tag (preserving order) for subtle '|' hairline separators
        legend_groups: list[list[dict[str, Any]]] = []
        for c in cards:
            tag = c.get("market_tag") or ""
            if not legend_groups or legend_groups[-1][0].get("market_tag", "") != tag:
                legend_groups.append([c])
            else:
                legend_groups[-1].append(c)

        timeline_ev_objs = [
            TimelineEvent(
                date=ev.date,
                label=ev.label,
                description=ev.description,
                highlight=ev.highlight,
            )
            for ev in group.timeline_events
        ]
        chart_height = (
            352
            if (is_mcap_board and timeline_ev_objs)
            else (332 if is_mcap_board else (304 if timeline_ev_objs else 280))
        )

        def _prepare_logo_rail(raw_eps: list[dict[str, object]]) -> list[dict[str, Any]]:
            # Strict exact market-cap vertical height (allow natural overlap), subtle horizontal peek for equal-Y ties
            ordered = sorted(raw_eps, key=lambda e: float(e["last_y"]))
            out_rail: list[dict[str, Any]] = []
            stagger_slots = (18, 9, 1)
            cluster_idx = 0
            prev_y: float | None = None
            n_total = len(ordered)
            for idx_ep, ep in enumerate(ordered):
                y_val = float(ep["last_y"])
                if prev_y is not None and abs(y_val - prev_y) < 10.0:
                    cluster_idx += 1
                    right_px = stagger_slots[cluster_idx % len(stagger_slots)]
                else:
                    cluster_idx = 0
                    # Peek if the very next item is also tightly stacked, else sit centered in the rail
                    next_y = float(ordered[idx_ep + 1]["last_y"]) if idx_ep + 1 < n_total else None
                    right_px = stagger_slots[0] if (next_y is not None and abs(next_y - y_val) < 10.0) else 12
                prev_y = y_val
                out_rail.append(
                    {
                        "id": str(ep["id"]),
                        "name": str(ep["name"]),
                        "color": str(ep["color"]),
                        "logo_uri": str(ep["logo_uri"]),
                        "is_zoom_member": bool(ep["is_zoom_member"]),
                        "y_pct": float(ep["y_pct"]),
                        "right_px": right_px,
                        "z_base": n_total - idx_ep + 2,
                        "tip": str(ep["tip"]),
                    }
                )
            return out_rail

        linear_eps: list[dict[str, object]] = []
        overlay_5y_svg, overlay_5y_log = render_overlay_chart_svg(
            overlay_5y_inputs,
            window_start=win_5y_start,
            window_end=briefing_date,
            multi_year=True,
            width=960,
            height=chart_height,
            value_mode="market_cap" if is_mcap_board else "pct_change",
            allow_log=False,
            force_log=False,
            timeline_events=timeline_ev_objs,
            logo_rail_gutter=is_mcap_board,
            right_rail_gutter=0.0 if is_mcap_board else TEXT_RAIL_GUTTER,
            out_endpoints=linear_eps,
            theme_name=theme_name,
        )

        overlay_5y_log_svg = ""
        logo_rail_linear: list[dict[str, Any]] = []
        logo_rail_log: list[dict[str, Any]] = []
        text_rail: list[dict[str, Any]] = []
        text_rail_log: list[dict[str, Any]] = []
        supports_scale_toggle = is_mcap_board or (group.id == "indices")
        if is_mcap_board:
            logo_rail_linear = _prepare_logo_rail(linear_eps)
            log_eps: list[dict[str, object]] = []
            overlay_5y_log_svg, _ = render_overlay_chart_svg(
                overlay_5y_inputs,
                window_start=win_5y_start,
                window_end=briefing_date,
                multi_year=True,
                width=960,
                height=chart_height,
                value_mode="market_cap",
                allow_log=True,
                force_log=True,
                timeline_events=timeline_ev_objs,
                logo_rail_gutter=True,
                out_endpoints=log_eps,
                theme_name=theme_name,
            )
            logo_rail_log = _prepare_logo_rail(log_eps)
        else:
            text_rail = _prepare_text_rail(linear_eps)
            if group.id == "indices":
                idx_log_eps: list[dict[str, object]] = []
                overlay_5y_log_svg, _ = render_overlay_chart_svg(
                    overlay_5y_inputs,
                    window_start=win_5y_start,
                    window_end=briefing_date,
                    multi_year=True,
                    width=960,
                    height=chart_height,
                    value_mode="pct_change",
                    allow_log=True,
                    force_log=True,
                    timeline_events=timeline_ev_objs,
                    right_rail_gutter=TEXT_RAIL_GUTTER,
                    out_endpoints=idx_log_eps,
                    theme_name=theme_name,
                )
                text_rail_log = _prepare_text_rail(idx_log_eps)

        # Attach event zoom curves (e.g., OpenAI Voyager launch cumulative gain) directly onto member hover loupes
        card_by_id = {c["id"]: c for c in cards}
        for zw in group.zoom_windows:
            if briefing_date < zw.event_date:
                continue
            for mid in zw.item_ids:
                entry = loaded_by_id.get(mid)
                card = card_by_id.get(mid)
                if entry is None or card is None:
                    continue
                z_item, z_color, _, z_full_pts, _ = entry
                if not z_full_pts:
                    continue
                pre_pts = [p for p in z_full_pts if p.date < zw.event_date]
                base_pt = pre_pts[-1] if pre_pts else next((p for p in z_full_pts if p.date >= zw.event_date), None)
                if base_pt is None or base_pt.value <= 0:
                    continue
                z_pts = [p for p in z_full_pts if p.date >= base_pt.date and p.value > 0]
                if len(z_pts) < 2:
                    continue
                base_val = z_pts[0].value
                pct_pts = [
                    MetricSeriesPoint(date=p.date, value=((p.value / base_val) - 1.0) * 100.0)
                    for p in z_pts
                ]
                ret_pct = pct_pts[-1].value
                z_svg = render_compact_curve_svg(
                    pct_pts,
                    color=z_color,
                    width=256,
                    height=86,
                    label=f"{z_item.name} {zw.title}",
                    multi_year=False,
                    window_start=pct_pts[0].date,
                    window_end=briefing_date,
                    show_price_axis=True,
                    unit_suffix="%",
                    show_zero_line=True,
                    signed_pct=True,
                    event_date=zw.event_date,
                    theme_name=theme_name,
                )
                card["zoom_loupe"] = {
                    "id": zw.id,
                    "title": zw.title,
                    "event_date": zw.event_date,
                    "pct_fmt": _format_signed(ret_pct, is_pct=True),
                    "delta_class": _delta_css_class(ret_pct, up_color=up_color),
                    "svg": z_svg,
                }

        # Build unified equal-weight sector index board (one chart comparing all sub-group tracks)
        if group.sub_groups and group.sector_index_title:
            sector_cards: list[dict[str, Any]] = []
            sector_overlays: list[OverlaySeries] = []
            voyager_zw = next((zw for zw in group.zoom_windows if zw.id == "voyager"), None)
            sector_timeline = [
                ev for ev in timeline_ev_objs if ev.highlight
            ]
            for s_idx, sg in enumerate(group.sub_groups):
                sec_pts, active_names = _compute_equal_weight_sector_index(
                    sg.item_ids,
                    loaded_by_id,
                    window_start=win_5y_start,
                    window_end=briefing_date,
                )
                if len(sec_pts) < 2:
                    continue
                sec_sid = f"sector_{sg.id}"
                if sec_sid not in all_series_ids:
                    all_series_ids.append(sec_sid)
                sec_col = sg.color or DEFAULT_SERIES_PALETTE[s_idx % len(DEFAULT_SERIES_PALETTE)]
                is_voyager_idx = sg.id == "voyager"
                sector_overlays.append(
                    OverlaySeries(
                        series_id=sec_sid,
                        name=sg.name,
                        color=sec_col,
                        points=sec_pts,
                        is_index=False,
                        is_zoom_member=is_voyager_idx,
                    )
                )

                cur_val = sec_pts[-1].value
                prev_val = sec_pts[-2].value
                day_pct = ((cur_val - prev_val) / prev_val) * 100.0 if prev_val > 0 else 0.0
                ret_1y = ((cur_val - sec_pts[0].value) / sec_pts[0].value) * 100.0 if sec_pts[0].value > 0 else 0.0
                pts_30d_sec = [p for p in sec_pts if p.date >= win_30d_start]
                if len(pts_30d_sec) < 2:
                    pts_30d_sec = sec_pts[-min(len(sec_pts), 22):]
                pct_30d_sec = (
                    ((pts_30d_sec[-1].value - pts_30d_sec[0].value) / pts_30d_sec[0].value) * 100.0
                    if len(pts_30d_sec) >= 2 and pts_30d_sec[0].value > 0
                    else 0.0
                )
                sec_30d_svg = render_compact_curve_svg(
                    pts_30d_sec,
                    color=sec_col,
                    width=256,
                    height=86,
                    label=f"{sg.name}指数 近{trend_days}日",
                    multi_year=False,
                    window_start=win_30d_start,
                    window_end=briefing_date,
                    show_price_axis=True,
                    theme_name=theme_name,
                )
                preview_names = " / ".join(active_names[:4]) + ("…" if len(active_names) > 4 else "")
                sec_card: dict[str, Any] = {
                    "id": sec_sid,
                    "name": f"{sg.name}指数",
                    "symbol": f"EQW-{len(active_names)}",
                    "market_tag": sg.name,
                    "currency": "基期100",
                    "unit": "",
                    "color": sec_col,
                    "logo_uri": "",
                    "is_index": False,
                    "use_dash": False,
                    "is_default": len(sector_cards) == 0,
                    "has_data": True,
                    "value_fmt": f"{cur_val:.2f}",
                    "change_abs_fmt": _format_signed(cur_val - prev_val),
                    "change_pct_fmt": _format_signed(day_pct, is_pct=True),
                    "delta_class": _delta_css_class(day_pct, up_color=up_color),
                    "pct_30d_fmt": _format_signed(pct_30d_sec, is_pct=True),
                    "delta_30d_class": _delta_css_class(pct_30d_sec, up_color=up_color),
                    "range_5y_fmt": f"{long_years}年 {min(p.value for p in sec_pts):.1f}–{max(p.value for p in sec_pts):.1f}",
                    "rs_label": f"{long_years}年累计 {_format_signed(ret_1y, is_pct=True)}",
                    "rs_class": "rs-up" if (ret_1y > 0 if up_color == "red" else ret_1y < 0) else "rs-down",
                    "market_cap_fmt": f"{len(active_names)}只等权 · {preview_names}",
                    "curve_30d_svg": sec_30d_svg,
                    "trade_date": sec_pts[-1].date,
                    "is_stale": False,
                    "has_5y": True,
                    "has_full_5y": True,
                }
                if is_voyager_idx and voyager_zw and briefing_date >= voyager_zw.event_date:
                    pre_z = [p for p in sec_pts if p.date < voyager_zw.event_date]
                    base_z = pre_z[-1] if pre_z else next((p for p in sec_pts if p.date >= voyager_zw.event_date), None)
                    if base_z and base_z.value > 0:
                        z_pts = [p for p in sec_pts if p.date >= base_z.date and p.value > 0]
                        if len(z_pts) >= 2:
                            pct_z = [
                                MetricSeriesPoint(date=p.date, value=((p.value / z_pts[0].value) - 1.0) * 100.0)
                                for p in z_pts
                            ]
                            rz = pct_z[-1].value
                            sec_card["zoom_loupe"] = {
                                "id": voyager_zw.id,
                                "title": voyager_zw.title,
                                "event_date": voyager_zw.event_date,
                                "pct_fmt": _format_signed(rz, is_pct=True),
                                "delta_class": _delta_css_class(rz, up_color=up_color),
                                "svg": render_compact_curve_svg(
                                    pct_z,
                                    color=sec_col,
                                    width=256,
                                    height=86,
                                    label=f"{sg.name}指数 {voyager_zw.title}",
                                    multi_year=False,
                                    window_start=pct_z[0].date,
                                    window_end=briefing_date,
                                    show_price_axis=True,
                                    unit_suffix="%",
                                    show_zero_line=True,
                                    signed_pct=True,
                                    event_date=voyager_zw.event_date,
                                    theme_name=theme_name,
                                ),
                            }
                sector_cards.append(sec_card)

            if sector_cards:
                sector_height = 304 if sector_timeline else 280
                sector_eps: list[dict[str, object]] = []
                sector_svg, _ = render_overlay_chart_svg(
                    sector_overlays,
                    window_start=win_5y_start,
                    window_end=briefing_date,
                    multi_year=True,
                    width=960,
                    height=sector_height,
                    value_mode="pct_change",
                    allow_log=False,
                    force_log=False,
                    timeline_events=sector_timeline,
                    right_rail_gutter=TEXT_RAIL_GUTTER,
                    out_endpoints=sector_eps,
                    theme_name=theme_name,
                )
                sector_text_rail = _prepare_text_rail(sector_eps)
                sector_log_eps: list[dict[str, object]] = []
                sector_log_svg, _ = render_overlay_chart_svg(
                    sector_overlays,
                    window_start=win_5y_start,
                    window_end=briefing_date,
                    multi_year=True,
                    width=960,
                    height=sector_height,
                    value_mode="pct_change",
                    allow_log=True,
                    force_log=True,
                    timeline_events=sector_timeline,
                    right_rail_gutter=TEXT_RAIL_GUTTER,
                    out_endpoints=sector_log_eps,
                    theme_name=theme_name,
                )
                sector_text_rail_log = _prepare_text_rail(sector_log_eps)
                idx_sec = next((s for s in market_sections if s["id"] == "indices"), None)
                if idx_sec is not None:
                    broad_overlays = section_overlays_by_id.get("indices", [])
                    combined_overlays = broad_overlays + sector_overlays
                    combined_eps: list[dict[str, object]] = []
                    combined_svg, _ = render_overlay_chart_svg(
                        combined_overlays,
                        window_start=win_5y_start,
                        window_end=briefing_date,
                        multi_year=True,
                        width=960,
                        height=sector_height,
                        value_mode="pct_change",
                        allow_log=False,
                        force_log=False,
                        timeline_events=sector_timeline,
                        right_rail_gutter=TEXT_RAIL_GUTTER,
                        out_endpoints=combined_eps,
                        theme_name=theme_name,
                    )
                    combined_text_rail = _prepare_text_rail(combined_eps)
                    combined_log_eps: list[dict[str, object]] = []
                    combined_log_svg, _ = render_overlay_chart_svg(
                        combined_overlays,
                        window_start=win_5y_start,
                        window_end=briefing_date,
                        multi_year=True,
                        width=960,
                        height=sector_height,
                        value_mode="pct_change",
                        allow_log=True,
                        force_log=True,
                        timeline_events=sector_timeline,
                        right_rail_gutter=TEXT_RAIL_GUTTER,
                        out_endpoints=combined_log_eps,
                        theme_name=theme_name,
                    )
                    combined_text_rail_log = _prepare_text_rail(combined_log_eps)
                    broad_default = (
                        broad_overlays[0].series_id
                        if broad_overlays
                        else sector_overlays[0].series_id
                    )
                    for sc in sector_cards:
                        sc["is_default"] = False
                    idx_sec["cards"].extend(sector_cards)
                    idx_sec["has_scale_toggle"] = True
                    idx_sec["tabs"] = [
                        {
                            "id": "all",
                            "name": "全部",
                            "default_series_id": broad_default,
                            "linear_svg": combined_svg,
                            "log_svg": combined_log_svg,
                            "logo_rail_linear": [],
                            "logo_rail_log": [],
                            "text_rail": combined_text_rail,
                            "text_rail_log": combined_text_rail_log,
                        },
                        {
                            "id": "broad",
                            "name": "大盘",
                            "default_series_id": broad_default,
                            "linear_svg": idx_sec["overlay_5y_svg"],
                            "log_svg": idx_sec["overlay_5y_log_svg"],
                            "logo_rail_linear": [],
                            "logo_rail_log": [],
                            "text_rail": idx_sec["text_rail"],
                            "text_rail_log": idx_sec["text_rail_log"],
                        },
                        {
                            "id": "sector",
                            "name": "赛道",
                            "default_series_id": sector_overlays[0].series_id,
                            "linear_svg": sector_svg,
                            "log_svg": sector_log_svg,
                            "logo_rail_linear": [],
                            "logo_rail_log": [],
                            "text_rail": sector_text_rail,
                            "text_rail_log": sector_text_rail_log,
                        },
                    ]
                    idx_sec["overlay_5y_svg"] = combined_svg
                    idx_sec["overlay_5y_log_svg"] = combined_log_svg
                    idx_sec["text_rail"] = combined_text_rail
                    idx_sec["text_rail_log"] = combined_text_rail_log
                else:
                    market_sections.append(
                        {
                            "id": "sector_indices",
                            "name": group.sector_index_title,
                            "description": "五大核心赛道成分股等权合成指数，统一口径对比 1 年累计涨跌幅",
                            "note": "",
                            "cards": sector_cards,
                            "legend_groups": [sector_cards],
                            "hide_legend_bar": True,
                            "has_scale_toggle": True,
                            "tabs": [],
                            "logo_rail_linear": [],
                            "logo_rail_log": [],
                            "text_rail": sector_text_rail,
                            "text_rail_log": sector_text_rail_log,
                            "overlay_5y_svg": sector_svg,
                            "overlay_5y_log_svg": sector_log_svg,
                            "overlay_5y_log": False,
                            "scale_tag": "等权累计 %",
                            "loupe_label": f"近{trend_days}日",
                        }
                    )

        # Build per-group stock tabs (全部 + 存储 / 芯片 / 美国大模型 / 中国大模型 / Voyager)
        stock_tabs: list[dict[str, Any]] = []
        if is_mcap_board and group.sub_groups and overlay_5y_inputs:
            tab_specs: list[tuple[str, str, list[OverlaySeries], list[TimelineEvent]]] = [
                ("all", "全部", overlay_5y_inputs, timeline_ev_objs),
            ]
            for sg in group.sub_groups:
                sg_set = set(sg.item_ids)
                sg_series = [s for s in overlay_5y_inputs if s.series_id in sg_set]
                if not sg_series:
                    continue
                sg_events = [
                    TimelineEvent(
                        date=ev.date,
                        label=ev.label,
                        description=ev.description,
                        highlight=ev.highlight,
                    )
                    for ev in group.timeline_events
                    if sg.id in ev.groups
                ]
                tab_specs.append((sg.id, sg.name, sg_series, sg_events))

            if len(tab_specs) > 1:
                for tab_id, tab_name, tab_series, tab_events in tab_specs:
                    if tab_id == "all":
                        t_lin_svg = overlay_5y_svg
                        t_lin_rail = logo_rail_linear
                        t_log_svg = overlay_5y_log_svg
                        t_log_rail = logo_rail_log
                    else:
                        t_lin_eps: list[dict[str, object]] = []
                        t_lin_svg, _ = render_overlay_chart_svg(
                            tab_series,
                            window_start=win_5y_start,
                            window_end=briefing_date,
                            multi_year=True,
                            width=960,
                            height=chart_height,
                            value_mode="market_cap",
                            allow_log=False,
                            force_log=False,
                            timeline_events=tab_events,
                            logo_rail_gutter=True,
                            out_endpoints=t_lin_eps,
                            theme_name=theme_name,
                        )
                        t_lin_rail = _prepare_logo_rail(t_lin_eps)
                        t_log_eps: list[dict[str, object]] = []
                        t_log_svg, _ = render_overlay_chart_svg(
                            tab_series,
                            window_start=win_5y_start,
                            window_end=briefing_date,
                            multi_year=True,
                            width=960,
                            height=chart_height,
                            value_mode="market_cap",
                            allow_log=True,
                            force_log=True,
                            timeline_events=tab_events,
                            logo_rail_gutter=True,
                            out_endpoints=t_log_eps,
                            theme_name=theme_name,
                        )
                        t_log_rail = _prepare_logo_rail(t_log_eps)

                    default_sid = (
                        tab_series[0].series_id
                        if tab_id == "all"
                        else max(tab_series, key=lambda s: s.points[-1].value if s.points else 0.0).series_id
                    )
                    stock_tabs.append(
                        {
                            "id": tab_id,
                            "name": tab_name,
                            "default_series_id": default_sid,
                            "linear_svg": t_lin_svg,
                            "log_svg": t_log_svg,
                            "logo_rail_linear": t_lin_rail,
                            "logo_rail_log": t_log_rail,
                        }
                    )

        section_overlays_by_id[group.id] = overlay_5y_inputs
        market_sections.append(
            {
                "id": group.id,
                "name": group.name,
                "description": group.description,
                "note": group.note,
                "cards": cards,
                "legend_groups": legend_groups,
                "hide_legend_bar": True,
                "has_scale_toggle": supports_scale_toggle,
                "tabs": stock_tabs,
                "logo_rail_linear": logo_rail_linear,
                "logo_rail_log": logo_rail_log,
                "text_rail": text_rail,
                "text_rail_log": text_rail_log,
                "overlay_5y_svg": overlay_5y_svg,
                "overlay_5y_log_svg": overlay_5y_log_svg,
                "overlay_5y_log": overlay_5y_log,
                "scale_tag": "美元市值" if is_mcap_board else "1年累计 %",
                "loupe_label": f"近{trend_days}日",
            }
        )

    # Sort unified USD market cap ranking descending and compute proportional bar widths
    market_cap_rows.sort(key=lambda r: r["cap_usd"], reverse=True)
    if market_cap_rows:
        max_cap = market_cap_rows[0]["cap_usd"]
        for row in market_cap_rows:
            row["bar_pct"] = round(max(1.2, (row["cap_usd"] / max_cap) * 100.0), 2)

    # Macro "三板斧" overlay boards (true absolute % scale, zero normalization, 1y horizon)
    for mgroup in config.macro_groups:
        enabled_items = [it for it in mgroup.items if it.enabled]
        if not enabled_items:
            continue
        macro_cards: list[dict[str, Any]] = []
        macro_overlay_inputs: list[OverlaySeries] = []
        m_default_assigned = False
        is_30d_loupe = mgroup.loupe_mode == "30d"

        for idx, mitem in enumerate(enabled_items):
            series_color = mitem.color or DEFAULT_SERIES_PALETTE[idx % len(DEFAULT_SERIES_PALETTE)]
            anchor_days = 105 if mitem.frequency == "季度" else (45 if mitem.frequency == "月度" else 12)
            series_1y, _ = reader.get_metric_series_by_window(
                mitem.id,
                end_date=briefing_date,
                calendar_days=long_calendar_days,
                require_full_span=False,
                anchor_lookback_days=anchor_days,
            )
            series_30d, _ = reader.get_metric_series_by_window(
                mitem.id,
                end_date=briefing_date,
                calendar_days=trend_days,
                require_full_span=False,
                anchor_lookback_days=12,
            )
            latest = series_1y[-1] if series_1y else reader.get_latest_metric_on_or_before(mitem.id, briefing_date)

            if latest is not None:
                total_metrics_ok += 1
                is_default = not m_default_assigned
                m_default_assigned = True
                if mitem.id not in all_series_ids:
                    all_series_ids.append(mitem.id)

                pts_1y = series_1y if series_1y else [latest]
                pts_loupe = (series_30d if len(series_30d) >= 2 else pts_1y) if is_30d_loupe else pts_1y
                loupe_win_start = win_30d_start if is_30d_loupe else win_5y_start

                macro_overlay_inputs.append(
                    OverlaySeries(
                        series_id=mitem.id,
                        name=mitem.name,
                        color=series_color,
                        points=pts_1y,
                        is_index=False,
                    )
                )

                # Period-over-period delta in bp (rates) or pp (YoY %)
                diff_latest = (
                    (pts_1y[-1].value - pts_1y[-2].value)
                    if len(pts_1y) >= 2
                    else latest.change_abs
                )
                delta_str = _format_macro_delta(diff_latest, delta_unit=mitem.delta_unit)
                delta_cmp = (diff_latest * 100.0) if (diff_latest is not None and mitem.delta_unit == "bp") else diff_latest
                if delta_cmp is None or abs(delta_cmp) < (0.05 if mitem.delta_unit == "bp" else 0.005):
                    delta_cls = "delta-flat"
                else:
                    delta_cls = _delta_css_class(delta_cmp, up_color=up_color)

                # Loupe window net change (30d bp for rates, 1y pp for monthly/quarterly YoY)
                loupe_diff = (
                    (pts_loupe[-1].value - pts_loupe[0].value)
                    if len(pts_loupe) >= 2
                    else None
                )
                loupe_delta_str = _format_macro_delta(loupe_diff, delta_unit=mitem.delta_unit)
                loupe_cmp = (loupe_diff * 100.0) if (loupe_diff is not None and mitem.delta_unit == "bp") else loupe_diff
                if loupe_cmp is None or abs(loupe_cmp) < (0.05 if mitem.delta_unit == "bp" else 0.005):
                    loupe_cls = "delta-flat"
                else:
                    loupe_cls = _delta_css_class(loupe_cmp, up_color=up_color)

                loupe_svg = render_compact_curve_svg(
                    pts_loupe,
                    color=series_color,
                    width=256,
                    height=86,
                    label=f"{mitem.name}",
                    multi_year=False,
                    window_start=loupe_win_start,
                    window_end=briefing_date,
                    show_price_axis=True,
                    unit_suffix=mitem.unit,
                    show_zero_line=mgroup.show_zero_line,
                    theme_name=theme_name,
                )

                vals_1y = [p.value for p in pts_1y]
                if mitem.delta_unit == "bp":
                    range_fmt = f"{long_years}年 {min(vals_1y):.2f}%–{max(vals_1y):.2f}%"
                else:
                    range_fmt = f"{long_years}年 {min(vals_1y):.1f}%–{max(vals_1y):.1f}%"

                macro_cards.append(
                    {
                        "id": mitem.id,
                        "name": mitem.name,
                        "symbol": mitem.provider,
                        "market_tag": mitem.category_tag or mitem.frequency,
                        "currency": "",
                        "unit": mitem.unit,
                        "color": series_color,
                        "is_index": False,
                        "use_dash": False,
                        "is_default": is_default,
                        "has_data": True,
                        "value_fmt": _format_macro_value(latest.value, delta_unit=mitem.delta_unit),
                        "change_abs_fmt": delta_str,
                        "change_pct_fmt": delta_str,
                        "delta_class": delta_cls,
                        "pct_30d_fmt": loupe_delta_str,
                        "delta_30d_class": loupe_cls,
                        "range_5y_fmt": range_fmt,
                        "rs_label": _format_macro_period(latest.date, mitem.frequency),
                        "rs_class": "rs-flat",
                        "market_cap_fmt": mitem.source_note,
                        "curve_30d_svg": loupe_svg,
                        "trade_date": latest.date,
                        "is_stale": False,
                        "has_5y": bool(series_1y),
                        "has_full_5y": True,
                    }
                )
            else:
                if mitem.id not in all_series_ids:
                    all_series_ids.append(mitem.id)
                macro_cards.append(
                    {
                        "id": mitem.id,
                        "name": mitem.name,
                        "symbol": mitem.provider,
                        "market_tag": mitem.category_tag or mitem.frequency,
                        "currency": "",
                        "unit": mitem.unit,
                        "color": series_color,
                        "is_index": False,
                        "use_dash": False,
                        "is_default": False,
                        "has_data": False,
                        "value_fmt": "暂无数据",
                        "change_abs_fmt": "—",
                        "change_pct_fmt": "—",
                        "delta_class": "delta-flat",
                        "pct_30d_fmt": "—",
                        "delta_30d_class": "delta-flat",
                        "range_5y_fmt": "",
                        "rs_label": "",
                        "rs_class": "rs-flat",
                        "market_cap_fmt": mitem.source_note,
                        "curve_30d_svg": "",
                        "trade_date": "—",
                        "is_stale": True,
                        "has_5y": False,
                        "has_full_5y": False,
                    }
                )

        if macro_cards and not m_default_assigned:
            macro_cards[0]["is_default"] = True

        m_legend_groups: list[list[dict[str, Any]]] = []
        for c in macro_cards:
            tag = c.get("market_tag") or ""
            if not m_legend_groups or m_legend_groups[-1][0].get("market_tag", "") != tag:
                m_legend_groups.append([c])
            else:
                m_legend_groups[-1].append(c)

        macro_eps: list[dict[str, object]] = []
        macro_svg, _ = render_overlay_chart_svg(
            macro_overlay_inputs,
            window_start=win_5y_start,
            window_end=briefing_date,
            multi_year=True,
            width=960,
            height=268,
            value_mode="raw",
            unit_suffix="%",
            show_zero_line=mgroup.show_zero_line,
            show_tail_band=is_30d_loupe,
            right_rail_gutter=TEXT_RAIL_GUTTER,
            out_endpoints=macro_eps,
            theme_name=theme_name,
        )

        market_sections.append(
            {
                "id": mgroup.id,
                "name": mgroup.name,
                "description": mgroup.description,
                "note": "",
                "cards": macro_cards,
                "legend_groups": m_legend_groups,
                "hide_legend_bar": True,
                "has_scale_toggle": False,
                "tabs": [],
                "logo_rail_linear": [],
                "logo_rail_log": [],
                "text_rail": _prepare_text_rail(macro_eps),
                "overlay_5y_svg": macro_svg,
                "overlay_5y_log_svg": "",
                "overlay_5y_log": False,
                "scale_tag": "利率 %" if not mgroup.show_zero_line else "同比 %",
                "loupe_label": f"近{trend_days}日" if is_30d_loupe else f"独立刻度 · {long_years}年",
            }
        )

    # Custom metrics section (if any configured & enabled)
    enabled_custom = [cm for cm in config.custom_metrics if cm.enabled]
    if enabled_custom:
        custom_cards: list[dict[str, Any]] = []
        custom_overlay: list[OverlaySeries] = []
        for idx, cm in enumerate(enabled_custom):
            series = reader.get_metric_series(cm.id, end_date=briefing_date, limit_days=trend_days)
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
                        "use_dash": False,
                        "is_default": len(custom_cards) == 0,
                        "has_data": True,
                        "value_fmt": format_number(latest.value),
                        "change_abs_fmt": _format_signed(latest.change_abs),
                        "change_pct_fmt": _format_signed(latest.change_pct, is_pct=True),
                        "delta_class": _delta_css_class(latest.change_pct, up_color=up_color),
                        "pct_30d_fmt": _format_signed(pct_30d, is_pct=True),
                        "delta_30d_class": _delta_css_class(pct_30d, up_color=up_color),
                        "range_5y_fmt": "",
                        "rs_label": "",
                        "rs_class": "rs-flat",
                        "market_cap_fmt": "",
                        "curve_30d_svg": render_compact_curve_svg(
                            series,
                            color=col,
                            width=256,
                            height=86,
                            label=cm.name,
                            window_start=win_30d_start,
                            window_end=briefing_date,
                            show_price_axis=True,
                            theme_name=theme_name,
                        ),
                        "trade_date": latest.date,
                        "is_stale": (latest.date < briefing_date),
                    }
                )
        if custom_cards:
            c_eps: list[dict[str, object]] = []
            c_svg, c_log = render_overlay_chart_svg(
                custom_overlay,
                window_start=win_30d_start,
                window_end=briefing_date,
                multi_year=False,
                width=960,
                height=260,
                right_rail_gutter=TEXT_RAIL_GUTTER,
                out_endpoints=c_eps,
                theme_name=theme_name,
            )
            market_sections.append(
                {
                    "id": "custom_metrics",
                    "name": "自定义指标",
                    "description": "",
                    "note": "",
                    "cards": custom_cards,
                    "legend_groups": [custom_cards],
                    "hide_legend_bar": True,
                    "has_scale_toggle": False,
                    "tabs": [],
                    "logo_rail_linear": [],
                    "logo_rail_log": [],
                    "text_rail": _prepare_text_rail(c_eps),
                    "overlay_5y_svg": c_svg,
                    "overlay_5y_log_svg": "",
                    "overlay_5y_log": c_log,
                }
            )

    # Personnel sections: split strictly into today vs earlier (collapsed), tagged by administrative rank + event kind
    personnel_sections: list[dict[str, Any]] = []
    today_personnel_total = 0
    earlier_personnel_total = 0
    for scope_key, meta in config.personnel_scopes.items():
        raw_events = storage.get_personnel_events(
            scope=scope_key,
            as_of_date=briefing_date,
            lookback_days=config.site.personnel_lookback_days,
            only_threshold=True,
            limit=200,
        )

        def _norm_hl(text: str) -> str:
            return "".join((text or "").split()).replace("同志", "")

        ai_urls = {ev.get("url") for ev in raw_events if ev.get("extracted_by") == "ai" and ev.get("url")}
        ai_hls = {
            _norm_hl(ev.get("headline") or "")
            for ev in raw_events
            if ev.get("extracted_by") == "ai" and ev.get("headline")
        }

        events: list[dict[str, Any]] = []
        seen_hl_dates: dict[str, str] = {}
        seen_person_kind_dates: dict[tuple[str, str], str] = {}
        for ev in raw_events:
            hl_key = _norm_hl(ev.get("headline") or "")
            # Drop stale rule-fallback rows when the same URL/headline was later extracted by AI
            if ev.get("extracted_by") != "ai" and (
                (ev.get("url") and ev.get("url") in ai_urls)
                or (hl_key and hl_key in ai_hls)
            ):
                continue

            kind_label, kind_class = classify_personnel_event_kind(
                headline=ev.get("headline") or "",
                title_change=ev.get("title_change") or "",
                summary=ev.get("summary") or "",
                source_id=ev.get("source_id") or "",
            )
            ev_date = ev.get("published_date") or ev.get("first_seen_date") or briefing_date

            # Deduplicate identical headlines or identical (person, kind) across mirrors within 4 days
            def _within_days(d1: str, d2: str, max_days: int = 4) -> bool:
                try:
                    return abs((date.fromisoformat(d1) - date.fromisoformat(d2)).days) <= max_days
                except ValueError:
                    return d1 == d2

            if hl_key and hl_key in seen_hl_dates and _within_days(ev_date, seen_hl_dates[hl_key]):
                # Allow multiple distinct people extracted from a single multi-person appointment notice
                if ev.get("extracted_by") != "ai" or ev.get("person_name") in ("", "详见公告"):
                    continue
            pname = (ev.get("person_name") or "").strip()
            if pname and pname != "详见公告" and "多人任免" not in pname:
                pk = (pname, kind_label)
                if pk in seen_person_kind_dates and _within_days(ev_date, seen_person_kind_dates[pk]):
                    continue
                seen_person_kind_dates[pk] = ev_date
            if hl_key and hl_key not in seen_hl_dates:
                seen_hl_dates[hl_key] = ev_date

            pub = ev.get("published_date")
            is_today = (pub == briefing_date) if pub else (ev.get("first_seen_date") == briefing_date)
            ev["is_today"] = is_today
            is_single_subject_src = (ev.get("source_id") or "") in (
                "ccdi_zggb_sc",
                "ccdi_zggb_cf",
                "people_fanfu",
                "cpc_obituary",
            )
            rank_summary = (
                f"{ev.get('summary') or ''} {ev.get('raw_snippet') or ''}"
                if is_single_subject_src
                else (ev.get("summary") or "")
            )
            rank_label = normalize_rank_label(
                ev.get("rank_level") or "",
                headline=ev.get("headline") or "",
                title_change=ev.get("title_change") or "",
                summary=rank_summary,
                scope=scope_key,
            )
            ev["rank_label"] = rank_label
            ev["rank_class"] = _rank_css_class(rank_label)
            ev["kind_label"] = kind_label
            ev["kind_class"] = kind_class
            events.append(ev)

        today_events = [ev for ev in events if ev["is_today"]]
        earlier_events = [ev for ev in events if not ev["is_today"]]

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
        "market_cap_rows": market_cap_rows,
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

    series_cache = storage.load_series_cache()

    # 1. Render latest index.html
    latest_ctx = build_view_context(
        config,
        storage,
        briefing_date=briefing_date,
        generated_at=generated_at,
        is_archive_page=False,
        archive_days=all_days,
        series_cache=series_cache,
    )
    index_path = dist_dir / "index.html"
    index_path.write_text(briefing_tpl.render(**latest_ctx), encoding="utf-8")
    written.append(index_path)

    # 2. Render each archived day (including today) so static GitHub Pages links never 404
    for day in all_days:
        d_str = day["date"]
        d_gen = day.get("generated_at") or generated_at
        if d_str == briefing_date:
            day_ctx = {
                **latest_ctx,
                "is_archive_page": True,
                "root_prefix": "../",
                "generated_at": d_gen,
            }
        else:
            day_ctx = build_view_context(
                config,
                storage,
                briefing_date=d_str,
                generated_at=d_gen,
                is_archive_page=True,
                archive_days=all_days,
                series_cache=series_cache,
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
