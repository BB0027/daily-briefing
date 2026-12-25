from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from html import escape

from ..storage import MetricSeriesPoint


@lru_cache(maxsize=4096)
def _parse_iso_date(date_str: str) -> date:
    return date.fromisoformat(date_str)


@lru_cache(maxsize=4096)
def _parse_iso_ordinal(date_str: str) -> int:
    return date.fromisoformat(date_str).toordinal()

DEFAULT_SERIES_PALETTE: tuple[str, ...] = (
    "#111827",
    "#2563eb",
    "#dc2626",
    "#16a34a",
    "#d97706",
    "#7c3aed",
    "#0891b2",
    "#e11d48",
    "#0284c7",
    "#65a30d",
    "#9333ea",
    "#64748b",
)


@dataclass(frozen=True, slots=True)
class OverlaySeries:
    series_id: str
    name: str
    color: str
    points: list[MetricSeriesPoint]
    is_index: bool = False
    logo_data_uri: str = ""
    is_zoom_member: bool = False


@dataclass(frozen=True, slots=True)
class TimelineEvent:
    date: str
    label: str
    description: str = ""
    highlight: bool = False


COLOR_UP_RED = "#b42318"
COLOR_DOWN_GREEN = "#126b4a"
COLOR_FLAT = "#64748b"


@dataclass(frozen=True, slots=True)
class SvgTheme:
    up_red: str = "#b42318"
    down_green: str = "#126b4a"
    flat: str = "#64748b"
    grid: str = "#eae6dc"
    axis_line: str = "#d6d1c4"
    axis_text: str = "#78756c"
    meta_text: str = "#5c5b55"
    marker_dot: str = "#5c5b55"
    dot_halo: str = "#ffffff"
    fill_opacity: float = 0.09


SVG_THEMES: dict[str, SvgTheme] = {
    "broadsheet": SvgTheme(
        up_red="#b42318",
        down_green="#126b4a",
        flat="#6b675e",
        grid="#ece7db",
        axis_line="#cfc8b8",
        axis_text="#7a7468",
        meta_text="#59544b",
        marker_dot="#4b463d",
        dot_halo="#fffdf9",
        fill_opacity=0.08,
    ),
    "swiss": SvgTheme(
        up_red="#dc2626",
        down_green="#059669",
        flat="#64748b",
        grid="#eef0f4",
        axis_line="#d8dce3",
        axis_text="#717784",
        meta_text="#525866",
        marker_dot="#4b5563",
        dot_halo="#ffffff",
        fill_opacity=0.08,
    ),
    "obsidian": SvgTheme(
        up_red="#f06458",
        down_green="#34c78a",
        flat="#8b95a7",
        grid="#232936",
        axis_line="#31394a",
        axis_text="#7f8a9e",
        meta_text="#9da7b8",
        marker_dot="#9da7b8",
        dot_halo="#151922",
        fill_opacity=0.14,
    ),
    "zen_ink": SvgTheme(
        up_red="#b83227",
        down_green="#1f6f5b",
        flat="#5c6b73",
        grid="#dfe5e2",
        axis_line="#c3cec9",
        axis_text="#68777c",
        meta_text="#45555c",
        marker_dot="#253b4a",
        dot_halo="#f9fbfa",
        fill_opacity=0.09,
    ),
}


def get_svg_theme(theme_name: str) -> SvgTheme:
    return SVG_THEMES.get(theme_name, SVG_THEMES["broadsheet"])


def pick_trend_color(
    change_pct: float | None,
    *,
    up_color: str = "red",
    theme_name: str = "broadsheet",
) -> str:
    """Return semantic trend color calibrated for both light and dark themes."""
    palette = get_svg_theme(theme_name)
    if change_pct is None or abs(change_pct) < 1e-6:
        return palette.flat
    is_up = change_pct > 0
    if up_color == "green":
        return palette.down_green if is_up else palette.up_red
    return palette.up_red if is_up else palette.down_green


def format_number(val: float) -> str:
    abs_v = abs(val)
    if abs_v >= 10000:
        return f"{val:,.0f}"
    return f"{val:,.2f}"


def render_sparkline_svg(
    points: list[MetricSeriesPoint],
    *,
    color: str = COLOR_FLAT,
    width: int = 220,
    height: int = 44,
    label: str = "",
    theme_name: str = "broadsheet",
) -> str:
    """Render a crisp, zero-JS, email-safe inline SVG sparkline."""
    palette = get_svg_theme(theme_name)
    title_text = escape(label or "趋势迷你图")
    if not points:
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
            f'width="100%" height="{height}" role="img" aria-label="{title_text}" '
            f'style="display:block;width:100%;height:{height}px;">'
            f"<title>{title_text}</title>"
            f'<line x1="6" y1="{height // 2}" x2="{width - 6}" y2="{height // 2}" '
            f'stroke="{palette.grid}" stroke-width="1.4" stroke-dasharray="3 3" />'
            f"</svg>"
        )

    pad_x = 5.0
    pad_y = 6.0
    plot_w = width - 2 * pad_x
    plot_h = height - 2 * pad_y

    values = [p.value for p in points]
    if len(points) == 1:
        cx = width / 2.0
        cy = height / 2.0
        tip = escape(f"{label} {points[0].date}: {format_number(points[0].value)}")
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
            f'width="100%" height="{height}" role="img" aria-label="{tip}" '
            f'style="display:block;width:100%;height:{height}px;">'
            f"<title>{tip}</title>"
            f'<line x1="{pad_x}" y1="{cy:.1f}" x2="{width - pad_x}" y2="{cy:.1f}" '
            f'stroke="{palette.grid}" stroke-width="1.2" />'
            f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="3.4" fill="{color}" />'
            f"</svg>"
        )

    vmin = min(values)
    vmax = max(values)
    if abs(vmax - vmin) < 1e-9:
        vmin -= 1.0
        vmax += 1.0

    coords: list[tuple[float, float]] = []
    n = len(points)
    for i, p in enumerate(points):
        x = pad_x + (plot_w * i / (n - 1))
        ratio = (p.value - vmin) / (vmax - vmin)
        y = pad_y + plot_h * (1.0 - ratio)
        coords.append((x, y))

    line_pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in coords)
    baseline_y = height - pad_y + 2.0
    area_pts = (
        f"{coords[0][0]:.1f},{baseline_y:.1f} "
        + line_pts
        + f" {coords[-1][0]:.1f},{baseline_y:.1f}"
    )
    last_x, last_y = coords[-1]
    tip = escape(
        f"{label} ({points[0].date} ~ {points[-1].date}) "
        f"最低 {format_number(min(values))} / 最高 {format_number(max(values))} / 最新 {format_number(values[-1])}"
    )

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="100%" height="{height}" role="img" aria-label="{tip}" '
        f'style="display:block;width:100%;height:{height}px;">'
        f"<title>{tip}</title>"
        f'<polygon points="{area_pts}" fill="{color}" fill-opacity="{palette.fill_opacity}" />'
        f'<polyline points="{line_pts}" fill="none" stroke="{color}" '
        f'stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" />'
        f'<circle cx="{last_x:.1f}" cy="{last_y:.1f}" r="3.1" fill="{color}" '
        f'stroke="{palette.dot_halo}" stroke-width="1.5" />'
        f"</svg>"
    )


def _downsample_series(
    points: list[MetricSeriesPoint],
    max_points: int = 180,
) -> list[MetricSeriesPoint]:
    """Peak-preserving min-max decimation so 5-year daily curves stay compact yet exact."""
    n = len(points)
    if n <= max_points or max_points < 4:
        return points

    buckets = max(1, (max_points - 2) // 2)
    interior = points[1:-1]
    step = len(interior) / buckets
    selected_indices: list[int] = [0]

    for b in range(buckets):
        start_i = int(b * step)
        end_i = int((b + 1) * step)
        if b == buckets - 1:
            end_i = len(interior)
        if start_i >= end_i:
            continue
        chunk = interior[start_i:end_i]
        min_rel = min(range(len(chunk)), key=lambda i: chunk[i].value)
        max_rel = max(range(len(chunk)), key=lambda i: chunk[i].value)
        pair = sorted({start_i + min_rel + 1, start_i + max_rel + 1})
        selected_indices.extend(pair)

    selected_indices.append(n - 1)
    return [points[i] for i in selected_indices]


def compact_price(val: float) -> str:
    """Compact human-readable absolute price label for tight SVG Y-axes & range strings."""
    abs_v = abs(val)
    if abs_v >= 100_000:
        return f"{val / 10_000:.1f}万"
    if abs_v >= 1_000:
        return f"{val:,.0f}"
    if abs_v >= 100:
        return f"{val:.1f}"
    return f"{val:.2f}"


def _clip_points_to_window_start(
    points: list[MetricSeriesPoint],
    window_start: str,
) -> list[MetricSeriesPoint]:
    """Linearly interpolate the entry point at window_start if an earlier anchor exists.

    Avoids artificial vertical hooks when a quarterly/monthly anchor precedes window_start.
    """
    if len(points) < 2 or points[0].date >= window_start:
        return points
    inside_idx = next((i for i, p in enumerate(points) if p.date >= window_start), None)
    if inside_idx is None:
        return points[-1:]
    if inside_idx == 0:
        return points
    p_before = points[inside_idx - 1]
    p_after = points[inside_idx]
    if p_after.date == window_start:
        return points[inside_idx:]
    d0 = _parse_iso_ordinal(p_before.date)
    d1 = _parse_iso_ordinal(p_after.date)
    dw = _parse_iso_ordinal(window_start)
    span = max(1.0, float(d1 - d0))
    t = max(0.0, min(1.0, (dw - d0) / span))
    interp_val = p_before.value + t * (p_after.value - p_before.value)
    entry_pt = MetricSeriesPoint(date=window_start, value=round(interp_val, 6))
    return [entry_pt, *points[inside_idx:]]


def render_compact_curve_svg(
    points: list[MetricSeriesPoint],
    *,
    color: str = COLOR_FLAT,
    width: int = 240,
    height: int = 76,
    label: str = "",
    multi_year: bool = False,
    window_start: str | None = None,
    window_end: str | None = None,
    show_price_axis: bool = False,
    unit_suffix: str = "",
    show_zero_line: bool = False,
    signed_pct: bool = False,
    event_date: str | None = None,
    theme_name: str = "swiss",
) -> str:
    """Render an ultra-clean curve mapped by real calendar dates across [window_start, window_end].

    When show_price_axis=True (e.g., single-stock 30-day loupe, Voyager event loupe, or macro solo-scale loupe),
    displays exact high/low absolute ticks on the left Y-axis.
    """
    palette = get_svg_theme(theme_name)
    if not points:
        return render_sparkline_svg(
            [],
            color=color,
            width=width,
            height=height,
            label=label,
            theme_name=theme_name,
        )

    clipped = _clip_points_to_window_start(points, window_start) if window_start else points
    full_values = [p.value for p in clipped]
    raw_min = min(full_values)
    raw_max = max(full_values)
    if show_zero_line:
        raw_min = min(raw_min, 0.0)
        raw_max = max(raw_max, 0.0)
    full_start = clipped[0].date
    full_end = clipped[-1].date

    axis_start_str = window_start or full_start
    axis_end_str = window_end or full_end
    axis_start_ord = _parse_iso_ordinal(axis_start_str)
    axis_end_ord = _parse_iso_ordinal(axis_end_str)
    total_span_days = max(1.0, float(axis_end_ord - axis_start_ord))

    plot_points = _downsample_series(clipped, max_points=140)
    pad_left = 46.0 if show_price_axis else 4.0
    pad_right = 6.0 if show_price_axis else 4.0
    pad_top = 8.0 if show_price_axis else 6.0
    pad_bottom = 18.0
    plot_w = width - pad_left - pad_right
    plot_h = height - pad_top - pad_bottom

    span = raw_max - raw_min
    if show_price_axis:
        if span < 1e-9:
            pad_v = max(abs(raw_max) * 0.05, 0.25)
            vmin = raw_min - pad_v
            vmax = raw_max + pad_v
        else:
            vmin = raw_min
            vmax = raw_max
    else:
        pad_v = max(abs(raw_max) * 0.02, 1.0) if span < 1e-9 else span * 0.10
        vmin = raw_min - pad_v
        if raw_min >= 0 and vmin < 0:
            vmin = 0.0
        vmax = raw_max + pad_v

    coords: list[tuple[float, float]] = []
    for p in plot_points:
        x_ratio = (_parse_iso_ordinal(p.date) - axis_start_ord) / total_span_days
        x_ratio = max(0.0, min(1.0, x_ratio))
        x = pad_left + plot_w * x_ratio
        y_ratio = (p.value - vmin) / max(vmax - vmin, 1e-9)
        y = pad_top + plot_h * (1.0 - y_ratio)
        coords.append((x, y))

    baseline_y = pad_top + plot_h
    last_x, last_y = coords[-1]

    if multi_year and total_span_days > 420:
        start_lbl = axis_start_str[:4]
        end_lbl = axis_end_str[:4]
    elif total_span_days > 90:
        start_lbl = axis_start_str[2:7]
        end_lbl = axis_end_str[2:7]
    else:
        start_lbl = axis_start_str[5:]
        end_lbl = axis_end_str[5:]

    def _fmt_tick(v: float) -> str:
        if signed_pct:
            if abs(v) < 0.05:
                return "0%"
            sign = "+" if v > 0 else ""
            return f"{sign}{v:.1f}%"
        if unit_suffix == "%":
            return f"{v:.2f}%" if abs(vmax - vmin) < 2.5 else f"{v:.1f}%"
        return f"{compact_price(v)}{unit_suffix}"

    tip = escape(
        f"{label} ({full_start} ~ {full_end}) "
        f"最低 {format_number(raw_min)}{unit_suffix} / 最高 {format_number(raw_max)}{unit_suffix} / 最新 {format_number(full_values[-1])}{unit_suffix}"
    )

    axis_markup = ""
    if show_price_axis:
        mid_y = pad_top + plot_h * 0.5
        zero_markup = ""
        if show_zero_line and vmin < 0.0 < vmax:
            z_ratio = (0.0 - vmin) / max(vmax - vmin, 1e-9)
            zy = pad_top + plot_h * (1.0 - z_ratio)
            zero_markup = (
                f'<line x1="{pad_left:.1f}" y1="{zy:.1f}" x2="{width - pad_right:.1f}" y2="{zy:.1f}" '
                f'stroke="{palette.axis_line}" stroke-width="0.9" stroke-dasharray="3 2.5" />'
            )
        axis_markup = (
            f'<line x1="{pad_left:.1f}" y1="{pad_top:.1f}" x2="{width - pad_right:.1f}" y2="{pad_top:.1f}" '
            f'stroke="{palette.grid}" stroke-width="0.9" />'
            f'<line x1="{pad_left:.1f}" y1="{mid_y:.1f}" x2="{width - pad_right:.1f}" y2="{mid_y:.1f}" '
            f'stroke="{palette.grid}" stroke-width="0.8" stroke-dasharray="2.5 2.5" />'
            + zero_markup
            + f'<text x="{pad_left - 5:.1f}" y="{pad_top + 3.5:.1f}" text-anchor="end" '
            f'font-size="9" fill="{palette.axis_text}" font-family="-apple-system,BlinkMacSystemFont,sans-serif">'
            f"{escape(_fmt_tick(raw_max))}</text>"
            f'<text x="{pad_left - 5:.1f}" y="{baseline_y + 3:.1f}" text-anchor="end" '
            f'font-size="9" fill="{palette.axis_text}" font-family="-apple-system,BlinkMacSystemFont,sans-serif">'
            f"{escape(_fmt_tick(raw_min))}</text>"
        )

    event_markup = ""
    if event_date and axis_start_str <= event_date <= axis_end_str:
        ev_ord = _parse_iso_ordinal(event_date)
        ex = pad_left + plot_w * max(0.0, min(1.0, (ev_ord - axis_start_ord) / total_span_days))
        event_markup = (
            f'<line x1="{ex:.1f}" y1="{pad_top:.1f}" x2="{ex:.1f}" y2="{baseline_y:.1f}" '
            f'stroke="#d97706" stroke-opacity="0.72" stroke-width="1.05" stroke-dasharray="2.5 2.5" />'
            f'<circle cx="{ex:.1f}" cy="{pad_top:.1f}" r="2.0" fill="#d97706" />'
        )

    series_markup = ""
    if len(coords) >= 2:
        line_pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in coords)
        area_base_y = baseline_y
        if show_zero_line and vmin <= 0.0 <= vmax:
            z_ratio = (0.0 - vmin) / max(vmax - vmin, 1e-9)
            area_base_y = pad_top + plot_h * (1.0 - z_ratio)
        area_pts = (
            f"{coords[0][0]:.1f},{area_base_y:.1f} "
            + line_pts
            + f" {coords[-1][0]:.1f},{area_base_y:.1f}"
        )
        sparse_dots = ""
        if len(coords) <= 15:
            sparse_dots = "".join(
                f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="2.0" fill="{color}" />'
                for cx, cy in coords[:-1]
            )
        series_markup = (
            f'<polygon points="{area_pts}" fill="{color}" fill-opacity="{palette.fill_opacity}" />'
            f'<polyline points="{line_pts}" fill="none" stroke="{color}" '
            f'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />'
            + sparse_dots
        )

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="100%" height="{height}" role="img" aria-label="{tip}" '
        f'style="display:block;width:100%;height:auto;">'
        f"<title>{tip}</title>"
        + axis_markup
        + f'<line x1="{pad_left:.1f}" y1="{baseline_y:.1f}" x2="{width - pad_right:.1f}" y2="{baseline_y:.1f}" '
        f'stroke="{palette.axis_line}" stroke-width="0.9" />'
        + event_markup
        + series_markup
        + f'<circle cx="{last_x:.1f}" cy="{last_y:.1f}" r="2.9" fill="{color}" '
        f'stroke="{palette.dot_halo}" stroke-width="1.4" />'
        f'<text x="{pad_left:.1f}" y="{height - 3:.1f}" text-anchor="start" '
        f'font-size="9" fill="{palette.axis_text}" font-family="-apple-system,BlinkMacSystemFont,sans-serif">'
        f"{escape(start_lbl)}</text>"
        f'<text x="{width - pad_right:.1f}" y="{height - 3:.1f}" text-anchor="end" '
        f'font-size="9" fill="{palette.axis_text}" font-family="-apple-system,BlinkMacSystemFont,sans-serif">'
        f"{escape(end_lbl)}</text>"
        f"</svg>"
    )


def render_trend_chart_svg(
    points: list[MetricSeriesPoint],
    *,
    title: str,
    color: str = COLOR_FLAT,
    unit: str = "",
    width: int = 500,
    height: int = 160,
    multi_year: bool = False,
    theme_name: str = "broadsheet",
) -> str:
    """Render a detailed zero-JS inline SVG line chart calibrated to the active theme."""
    palette = get_svg_theme(theme_name)
    if len(points) < 2:
        return render_sparkline_svg(
            points,
            color=color,
            width=width,
            height=90,
            label=title,
            theme_name=theme_name,
        )

    full_values = [p.value for p in points]
    raw_min = min(full_values)
    raw_max = max(full_values)
    full_start_date = points[0].date
    full_end_date = points[-1].date
    latest_val = full_values[-1]

    plot_points = _downsample_series(points, max_points=180)
    values = [p.value for p in plot_points]

    pad_left = 48.0
    pad_right = 10.0
    pad_top = 10.0
    pad_bottom = 22.0
    plot_w = width - pad_left - pad_right
    plot_h = height - pad_top - pad_bottom

    span = raw_max - raw_min
    pad_v = max(abs(raw_max) * 0.02, 1.0) if span < 1e-9 else span * 0.12
    vmin = raw_min - pad_v
    if raw_min >= 0 and vmin < 0:
        vmin = 0.0
    vmax = raw_max + pad_v

    coords: list[tuple[float, float]] = []
    n = len(plot_points)
    for i, p in enumerate(plot_points):
        x = pad_left + (plot_w * i / (n - 1))
        ratio = (p.value - vmin) / (vmax - vmin)
        y = pad_top + plot_h * (1.0 - ratio)
        coords.append((x, y))

    def _compact_axis(v: float) -> str:
        return f"{v:,.0f}" if abs(v) >= 100 else f"{v:,.1f}"

    # Minimalist 2-tick Y-axis (top & bottom) + quiet mid hairline
    mid_y = pad_top + plot_h * 0.5
    grid_parts = [
        f'<line x1="{pad_left:.1f}" y1="{pad_top:.1f}" x2="{width - pad_right:.1f}" y2="{pad_top:.1f}" '
        f'stroke="{palette.grid}" stroke-width="1" />',
        f'<line x1="{pad_left:.1f}" y1="{mid_y:.1f}" x2="{width - pad_right:.1f}" y2="{mid_y:.1f}" '
        f'stroke="{palette.grid}" stroke-width="1" stroke-dasharray="3 3" />',
        f'<text x="{pad_left - 8:.1f}" y="{pad_top + 4:.1f}" text-anchor="end" '
        f'font-size="10" fill="{palette.axis_text}" font-family="-apple-system,BlinkMacSystemFont,sans-serif">'
        f"{escape(_compact_axis(vmax))}</text>",
        f'<text x="{pad_left - 8:.1f}" y="{pad_top + plot_h + 3:.1f}" text-anchor="end" '
        f'font-size="10" fill="{palette.axis_text}" font-family="-apple-system,BlinkMacSystemFont,sans-serif">'
        f"{escape(_compact_axis(vmin))}</text>",
    ]

    is_long = multi_year or (full_start_date[:4] != full_end_date[:4] and len(points) > 120)
    tick_indices = sorted({0, n // 2, n - 1})

    x_parts: list[str] = []
    for idx in tick_indices:
        tx = coords[idx][0]
        anchor = "start" if idx == 0 else ("end" if idx == n - 1 else "middle")
        date_label = plot_points[idx].date[:7] if is_long else plot_points[idx].date[5:]
        x_parts.append(
            f'<text x="{tx:.1f}" y="{height - 5:.1f}" text-anchor="{anchor}" '
            f'font-size="10" fill="{palette.axis_text}" font-family="-apple-system,BlinkMacSystemFont,sans-serif">'
            f"{escape(date_label)}</text>"
        )

    line_pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in coords)
    baseline_y = pad_top + plot_h
    area_pts = (
        f"{coords[0][0]:.1f},{baseline_y:.1f} "
        + line_pts
        + f" {coords[-1][0]:.1f},{baseline_y:.1f}"
    )

    last_x, last_y = coords[-1]
    summary_tip = escape(
        f"{title}: {full_start_date} 至 {full_end_date}，"
        f"最低 {format_number(raw_min)}，最高 {format_number(raw_max)}，最新 {format_number(latest_val)}"
    )

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="100%" role="img" aria-label="{summary_tip}" '
        f'style="display:block;max-width:100%;height:auto;">'
        f"<title>{summary_tip}</title>"
        + "".join(grid_parts)
        + f'<line x1="{pad_left:.1f}" y1="{baseline_y:.1f}" x2="{width - pad_right:.1f}" y2="{baseline_y:.1f}" '
        f'stroke="{palette.axis_line}" stroke-width="1" />'
        + f'<polygon points="{area_pts}" fill="{color}" fill-opacity="{palette.fill_opacity}" />'
        + f'<polyline points="{line_pts}" fill="none" stroke="{color}" '
        f'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />'
        + f'<circle cx="{last_x:.1f}" cy="{last_y:.1f}" r="3.4" fill="{color}" '
        f'stroke="{palette.dot_halo}" stroke-width="1.6" />'
        + "".join(x_parts)
        + "</svg>"
    )


def _format_pct_tick(pct: float) -> str:
    if abs(pct) < 0.5:
        return "0%"
    sign = "+" if pct > 0 else ""
    if abs(pct) >= 1000:
        return f"{sign}{pct:,.0f}%"
    return f"{sign}{pct:.0f}%"


def _format_raw_tick(val: float, *, unit_suffix: str = "%", step: float = 1.0, signed: bool = False) -> str:
    if abs(val) < 1e-6:
        return f"0{unit_suffix}"
    sign = "+" if (signed and val > 0) else ""
    if step < 0.5:
        return f"{sign}{val:.2f}{unit_suffix}"
    if step < 1.0:
        return f"{sign}{val:.1f}{unit_suffix}"
    return f"{sign}{val:.0f}{unit_suffix}"


def _format_market_cap_tick(trillions: float) -> str:
    """Format a USD market cap tick (input in Trillions USD) cleanly in 亿 / 万亿."""
    if abs(trillions) < 1e-6:
        return "0"
    if trillions >= 1.0 - 1e-6:
        if abs(trillions - round(trillions)) < 0.05:
            return f"{trillions:.0f}万亿"
        return f"{trillions:.1f}万亿"
    yi = trillions * 10_000.0
    if yi >= 100:
        return f"{yi:.0f}亿"
    return f"{yi:.1f}亿"


def _format_market_cap_compact(trillions: float) -> str:
    """Compact market cap string (input in Trillions USD) for tooltips and 1Y ranges."""
    if trillions >= 1.0:
        return f"{trillions:.2f}万亿"
    yi = trillions * 10_000.0
    if yi >= 100:
        return f"{yi:,.0f}亿"
    return f"{yi:.1f}亿"


def _pick_linear_ticks(
    ymin: float,
    ymax: float,
    *,
    nice_steps: tuple[float, ...],
    include_zero: bool = True,
    target_ticks: float = 4.2,
) -> tuple[list[float], float]:
    span = max(ymax - ymin, nice_steps[0])
    raw_step = span / target_ticks
    step = nice_steps[-1]
    for s in nice_steps:
        if s >= raw_step:
            step = s
            break
    start_k = math.ceil(ymin / step)
    end_k = math.floor(ymax / step)
    ticks = [round(k * step, 6) for k in range(start_k, end_k + 1)]
    if include_zero and 0.0 not in ticks and ymin <= 0.0 <= ymax:
        ticks.append(0.0)
    return sorted(set(ticks)), step


def _pick_linear_pct_ticks(ymin: float, ymax: float) -> list[float]:
    ticks, _ = _pick_linear_ticks(
        ymin,
        ymax,
        nice_steps=(2.0, 5.0, 10.0, 15.0, 20.0, 25.0, 50.0, 100.0, 200.0, 500.0),
        include_zero=True,
    )
    return ticks


def _estimate_label_width(text: str, font_px: float = 9.0) -> float:
    w = 0.0
    for ch in text:
        w += font_px * 1.05 if ord(ch) > 127 else font_px * 0.62
    return w


def _render_timeline_annotations(
    events: list[TimelineEvent],
    *,
    axis_start_dt: date,
    total_span_days: float,
    pad_left: float,
    plot_w: float,
    pad_top: float,
    baseline_y: float,
    palette: SvgTheme,
) -> str:
    """Render vertical milestone hairlines with non-overlapping 1-2 lane micro-labels above the plot."""
    if not events:
        return ""
    plot_right = pad_left + plot_w
    axis_start_ord = axis_start_dt.toordinal()
    positioned: list[tuple[float, TimelineEvent]] = []
    for ev in events:
        try:
            ev_ord = _parse_iso_ordinal(ev.date)
        except ValueError:
            continue
        xr = (ev_ord - axis_start_ord) / total_span_days
        if -0.01 <= xr <= 1.01:
            ex = pad_left + plot_w * max(0.0, min(1.0, xr))
            positioned.append((ex, ev))
    if not positioned:
        return ""

    positioned.sort(key=lambda t: t[0])
    # Two horizontal lanes in pad_top strip when >=2 events, else single lane right above plot
    lane_ys = (12.0, 24.5) if len(positioned) >= 2 else (14.5,)
    lane_right_edges = [-1e9 for _ in lane_ys]
    parts: list[str] = []

    for ex, ev in positioned:
        lbl = ev.label
        est_w = _estimate_label_width(lbl, 9.0)
        if ex - est_w * 0.5 < pad_left:
            anchor = "start"
            tx = max(pad_left, ex - 2.0)
            x0, x1 = tx, tx + est_w
        elif ex + est_w * 0.5 > plot_right:
            anchor = "end"
            tx = min(plot_right, ex + 2.0)
            x0, x1 = tx - est_w, tx
        else:
            anchor = "middle"
            tx = ex
            x0, x1 = tx - est_w * 0.5, tx + est_w * 0.5

        chosen_lane = 0
        for li, right_edge in enumerate(lane_right_edges):
            if x0 >= right_edge + 10.0:
                chosen_lane = li
                break
        else:
            # Pick whichever lane frees up soonest
            chosen_lane = min(range(len(lane_right_edges)), key=lambda i: lane_right_edges[i])
        lane_right_edges[chosen_lane] = max(lane_right_edges[chosen_lane], x1)
        ly = lane_ys[chosen_lane]

        if ev.highlight:
            line_col = "#d97706"
            line_op = "0.72"
            line_sw = "1.15"
            text_col = "#b45309"
            fw = "600"
            dot_r = "2.5"
        else:
            line_col = palette.axis_line
            line_op = "0.85"
            line_sw = "0.95"
            text_col = palette.axis_text
            fw = "500"
            dot_r = "2.0"

        tip_text = f"{ev.date} · {ev.label}" + (f" — {ev.description}" if ev.description else "")
        parts.append(
            f'<g class="timeline-marker{" is-highlight" if ev.highlight else ""}">'
            f"<title>{escape(tip_text)}</title>"
            f'<line x1="{ex:.1f}" y1="{ly + 3.0:.1f}" x2="{ex:.1f}" y2="{baseline_y:.1f}" '
            f'stroke="{line_col}" stroke-opacity="{line_op}" stroke-width="{line_sw}" stroke-dasharray="2.5 3" />'
            f'<circle cx="{ex:.1f}" cy="{pad_top:.1f}" r="{dot_r}" fill="{line_col}" />'
            f'<text x="{tx:.1f}" y="{ly:.1f}" text-anchor="{anchor}" '
            f'font-size="9" font-weight="{fw}" fill="{text_col}" '
            f'font-family="-apple-system,BlinkMacSystemFont,sans-serif">{escape(lbl)}</text>'
            f"</g>"
        )
    return "".join(parts)


def _render_right_logo_dock(
    endpoints: list[tuple[OverlaySeries, float, float, str]],
    *,
    plot_right: float,
    pad_top: float,
    baseline_y: float,
    palette: SvgTheme,
) -> str:
    """Pack official company logo badges beside the right edge of curves at each tier's true Y-level."""
    if not endpoints:
        return ""

    box = 20.0
    half = box / 2.0
    col_step = 24.0
    max_cols = 5
    merge_dy = 13.5
    min_row_gap = 22.5
    x_first_center = plot_right + 16.0 + half

    # Sort descending by value (ascending by SVG y: top = highest market cap)
    ordered = sorted(endpoints, key=lambda e: e[2])

    # Cluster nearby endpoints into horizontal tier rows (up to 5 logos per row)
    rows: list[list[tuple[OverlaySeries, float, float, str]]] = []
    for ep in ordered:
        if (
            rows
            and len(rows[-1]) < max_cols
            and abs(ep[2] - rows[-1][0][2]) <= merge_dy
        ):
            rows[-1].append(ep)
        else:
            rows.append([ep])

    # Compute ideal row center Y and relax vertically to prevent any row overlap
    row_ys = [sum(ep[2] for ep in r) / len(r) for r in rows]
    min_y = pad_top + half
    max_y = baseline_y + 4.0

    # Bottom-up pass first (pushes crowded bottom tiers gently upward so nothing clips below X-axis)
    if row_ys:
        row_ys[-1] = min(row_ys[-1], max_y)
        for i in range(len(row_ys) - 2, -1, -1):
            if row_ys[i + 1] - row_ys[i] < min_row_gap:
                row_ys[i] = row_ys[i + 1] - min_row_gap
        # Top-down clamp so top rows never exceed pad_top
        row_ys[0] = max(row_ys[0], min_y)
        for i in range(1, len(row_ys)):
            if row_ys[i] - row_ys[i - 1] < min_row_gap:
                row_ys[i] = row_ys[i - 1] + min_row_gap

    parts: list[str] = []
    for row, ry in zip(rows, row_ys):
        for col_idx, (s, last_x, last_y, tip_text) in enumerate(row):
            cx = x_first_center + col_idx * col_step
            cy = ry
            bx = cx - half
            by = cy - half
            sid = escape(s.series_id)
            col = escape(s.color)
            zoom_cls = " is-zoom-member" if s.is_zoom_member else ""
            primary_cls = " is-row-lead" if col_idx == 0 else ""

            # Crisp elbow leader connecting curve endpoint to its borderless logo
            mid_x = plot_right + 8.0
            leader_pts = f"{last_x:.1f},{last_y:.1f} {mid_x:.1f},{cy:.1f} {bx:.1f},{cy:.1f}"
            leader = (
                f'<polyline class="end-logo-leader{primary_cls}" points="{leader_pts}" '
                f'fill="none" stroke="{col}" stroke-width="1.05" stroke-linecap="round" stroke-linejoin="round" />'
            )

            if s.logo_data_uri:
                img_pad = 1.5
                inner = (
                    f'<image class="end-logo-img" href="{escape(s.logo_data_uri)}" '
                    f'x="{bx + img_pad:.1f}" y="{by + img_pad:.1f}" '
                    f'width="{box - 2 * img_pad:.1f}" height="{box - 2 * img_pad:.1f}" '
                    f'preserveAspectRatio="xMidYMid meet" />'
                )
            else:
                abbr = escape((s.name[:2] if len(s.name) <= 2 else s.name[:1]).upper())
                inner = (
                    f'<text x="{cx:.1f}" y="{cy + 3.2:.1f}" text-anchor="middle" '
                    f'font-size="9" font-weight="700" fill="{col}" '
                    f'font-family="-apple-system,BlinkMacSystemFont,sans-serif">{abbr}</text>'
                )

            voyager_dot = (
                f'<circle cx="{bx + box - 1.5:.1f}" cy="{by + 1.5:.1f}" r="2.2" '
                f'fill="#d97706" stroke="{palette.dot_halo}" stroke-width="0.9" />'
                if s.is_zoom_member
                else ""
            )

            parts.append(
                f'<g class="end-logo{zoom_cls}" tabindex="0" data-series="{sid}">'
                f"<title>{tip_text}</title>"
                f"{leader}"
                f'<rect x="{bx:.1f}" y="{by:.1f}" width="{box:.1f}" height="{box:.1f}" fill="transparent" />'
                f"{inner}"
                f"{voyager_dot}"
                f"</g>"
            )

    return "".join(parts)


def render_overlay_chart_svg(
    series_list: list[OverlaySeries],
    *,
    window_start: str,
    window_end: str,
    multi_year: bool = False,
    width: int = 480,
    height: int = 215,
    value_mode: str = "pct_change",
    unit_suffix: str = "%",
    show_zero_line: bool = True,
    show_tail_band: bool = True,
    allow_log: bool = True,
    force_log: bool = False,
    timeline_events: list[TimelineEvent] | None = None,
    show_right_logos: bool = False,
    logo_rail_gutter: bool = False,
    right_rail_gutter: float = 0.0,
    out_endpoints: list[dict[str, object]] | None = None,
    show_vertex_dots: bool = False,
    theme_name: str = "swiss",
) -> tuple[str, bool]:
    """Render a multi-series overlay SVG with zero-JS hover hooks.

    - value_mode="pct_change": normalizes each series to 0% at its first visible trading day
      (pure linear when allow_log=False; optional log scale for multi-year multi-baggers > 150%).
    - value_mode="raw": plots true absolute values (e.g., interest rates % or macro YoY %)
      directly on a linear Y-axis with optional 0% dashed baseline.
    - value_mode="market_cap": plots USD total market cap (input in Trillions USD) on a pure
      linear Y-axis anchored at 0, or on a logarithmic scale when force_log=True.
    Returns (svg_html, used_log_scale).
    """
    palette = get_svg_theme(theme_name)
    is_raw = value_mode == "raw"
    is_mcap = value_mode == "market_cap"
    is_abs = is_raw or is_mcap
    valid_series: list[tuple[OverlaySeries, float, list[MetricSeriesPoint]]] = []
    all_y_raw: list[float] = []

    for s in series_list:
        raw_pts = list(s.points) if is_raw else [p for p in s.points if p.value > 0]
        pts = _clip_points_to_window_start(raw_pts, window_start) if is_raw else raw_pts
        if not pts:
            continue
        base = 1.0 if is_abs else pts[0].value
        for p in pts:
            all_y_raw.append(p.value if is_abs else (p.value / base))
        valid_series.append((s, base, pts))

    if not valid_series:
        return (
            render_sparkline_svg([], width=width, height=height, label="暂无走势数据", theme_name=theme_name),
            False,
        )

    use_log = False
    if is_mcap:
        use_log = bool(force_log)
    elif not is_abs and allow_log:
        max_pct = (max(all_y_raw) - 1.0) * 100.0
        use_log = bool(force_log) or (multi_year and max_pct > 150.0)

    def to_y_space(val_or_ratio: float) -> float:
        if is_mcap:
            return math.log(max(val_or_ratio, 1e-4)) if use_log else val_or_ratio
        if is_raw:
            return val_or_ratio
        if use_log:
            return math.log(max(val_or_ratio, 0.05))
        return (val_or_ratio - 1.0) * 100.0

    y_vals = [to_y_space(v) for v in all_y_raw]
    if is_mcap and use_log:
        raw_ymin = min(y_vals)
        raw_ymax = max(y_vals)
        y_span = max(raw_ymax - raw_ymin, 0.5)
        y_pad = y_span * 0.08
        ymin = raw_ymin - y_pad
        ymax = raw_ymax + y_pad
    elif is_mcap:
        raw_ymin = 0.0
        raw_ymax = max(max(y_vals), 0.01)
        ymin = 0.0
        ymax = raw_ymax * 1.07
    elif is_raw:
        raw_ymin = min(y_vals)
        raw_ymax = max(y_vals)
        if show_zero_line:
            raw_ymin = min(raw_ymin, 0.0)
            raw_ymax = max(raw_ymax, 0.0)
        y_span = raw_ymax - raw_ymin
        y_pad = max(y_span * 0.11, 0.12 if y_span < 3.0 else 1.2)
        ymin = raw_ymin - y_pad
        ymax = raw_ymax + y_pad
    else:
        raw_ymin = min(min(y_vals), 0.0)
        raw_ymax = max(max(y_vals), 0.0)
        y_span = raw_ymax - raw_ymin
        y_pad = max(y_span * 0.10, 0.08 if use_log else (1.5 if show_vertex_dots else 2.5))
        ymin = raw_ymin - y_pad
        ymax = raw_ymax + y_pad

    axis_start_dt = _parse_iso_date(window_start)
    axis_end_dt = _parse_iso_date(window_end)
    axis_start_ord = axis_start_dt.toordinal()
    total_span_days = max(1.0, float(axis_end_dt.toordinal() - axis_start_ord))

    visible_events = [
        ev for ev in (timeline_events or [])
        if window_start <= ev.date <= window_end
    ]
    has_right_logos = (
        show_right_logos and (not logo_rail_gutter) and (right_rail_gutter <= 0) and len(valid_series) > 0
    )

    pad_left = 48.0 if is_abs else 46.0
    if right_rail_gutter > 0:
        pad_right = float(right_rail_gutter)
    elif logo_rail_gutter:
        pad_right = 44.0
    elif has_right_logos:
        pad_right = 148.0
    else:
        pad_right = 12.0
    if len(visible_events) >= 2:
        pad_top = 36.0
    elif len(visible_events) == 1:
        pad_top = 24.0
    else:
        pad_top = 12.0
    pad_bottom = 24.0
    plot_w = width - pad_left - pad_right
    plot_h = height - pad_top - pad_bottom
    plot_right = width - pad_right
    baseline_y = pad_top + plot_h

    def map_y(yv: float) -> float:
        ratio = (yv - ymin) / max(ymax - ymin, 1e-9)
        return pad_top + plot_h * (1.0 - ratio)

    # Pick clean non-overlapping horizontal gridlines
    raw_step = 1.0
    if is_mcap and use_log:
        candidate_caps = [0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1.0, 2.0, 5.0, 10.0]
        in_range = [c for c in candidate_caps if ymin <= to_y_space(c) <= ymax]
    elif is_mcap:
        in_range, raw_step = _pick_linear_ticks(
            ymin,
            ymax,
            nice_steps=(0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.25, 0.5, 1.0, 1.5, 2.0, 2.5, 5.0),
            include_zero=True,
            target_ticks=6.4,
        )
    elif is_raw:
        in_range, raw_step = _pick_linear_ticks(
            ymin,
            ymax,
            nice_steps=(0.1, 0.2, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0, 15.0, 20.0, 25.0, 50.0),
            include_zero=show_zero_line,
        )
    elif use_log:
        candidate_pcts = [
            -75.0,
            -50.0,
            -25.0,
            -10.0,
            0.0,
            10.0,
            25.0,
            50.0,
            100.0,
            200.0,
            300.0,
            500.0,
            1000.0,
            2000.0,
            3000.0,
        ]
        in_range = [p for p in candidate_pcts if ymin <= to_y_space(1.0 + p / 100.0) <= ymax]
    else:
        in_range = _pick_linear_pct_ticks(ymin, ymax)

    # Prioritize 0% / round powers of 10, keeping >= 24px vertical spacing
    selected_ticks: list[tuple[float, float]] = []
    if is_mcap and use_log:
        round_anchors = {0.01, 0.1, 1.0, 5.0}
        prioritized = sorted(in_range, key=lambda v: (0 if v in round_anchors else 1, -v))
    elif (not is_abs) and use_log:
        major_pct_anchors = {0.0, -50.0, -25.0, 50.0, 100.0, 200.0, 500.0, 1000.0}
        prioritized = sorted(
            in_range,
            key=lambda v: (
                0 if abs(v) < 1e-6 else (1 if v in major_pct_anchors else 2),
                -abs(v),
            ),
        )
    else:
        prioritized = sorted(
            in_range,
            key=lambda v: (0 if ((show_zero_line or is_mcap) and abs(v) < 1e-6) else 1, -abs(v)),
        )
    min_tick_gap = 26.0 if (is_mcap and use_log) else 24.0
    for tick_val in prioritized:
        py = map_y(to_y_space(tick_val) if is_abs else to_y_space(1.0 + tick_val / 100.0))
        if all(abs(py - existing_y) >= min_tick_gap for _, existing_y in selected_ticks):
            selected_ticks.append((tick_val, py))
    selected_ticks.sort(key=lambda t: t[1])

    grid_parts: list[str] = []
    for tick_val, py in selected_ticks:
        is_zero = (not is_mcap) and show_zero_line and abs(tick_val) < (1e-6 if is_raw else 0.5)
        stroke = palette.axis_line if is_zero else palette.grid
        dash = ' stroke-dasharray="3 3"' if is_zero else ""
        if is_mcap:
            tick_lbl = _format_market_cap_tick(tick_val)
        elif is_raw:
            tick_lbl = _format_raw_tick(
                tick_val,
                unit_suffix=unit_suffix,
                step=raw_step,
                signed=show_zero_line,
            )
        else:
            tick_lbl = _format_pct_tick(tick_val)
        grid_line = (
            ""
            if (is_mcap and (not use_log) and abs(tick_val) < 1e-6)
            else (
                f'<line x1="{pad_left:.1f}" y1="{py:.1f}" x2="{plot_right:.1f}" y2="{py:.1f}" '
                f'stroke="{stroke}" stroke-width="1"{dash} />'
            )
        )
        grid_parts.append(
            f"{grid_line}"
            f'<text x="{pad_left - 7:.1f}" y="{py + 3.5:.1f}" text-anchor="end" '
            f'font-size="9.5" fill="{palette.axis_text}" font-family="-apple-system,BlinkMacSystemFont,sans-serif">'
            f"{escape(tick_lbl)}</text>"
        )

    # Subtle trailing 30-day highlight band on hero canvases that use a 30-day hover loupe
    tail_band = ""
    if show_tail_band and multi_year and total_span_days > 90:
        band_x_ratio = max(0.0, (total_span_days - 30.0) / total_span_days)
        band_x = pad_left + plot_w * band_x_ratio
        band_w = max(4.0, plot_right - band_x)
        tail_band = (
            f'<rect x="{band_x:.1f}" y="{pad_top:.1f}" width="{band_w:.1f}" height="{plot_h:.1f}" '
            f'fill="{palette.axis_line}" fill-opacity="0.22" />'
        )

    x_axis_parts = [
        f'<line x1="{pad_left:.1f}" y1="{baseline_y:.1f}" x2="{plot_right:.1f}" y2="{baseline_y:.1f}" '
        f'stroke="{palette.axis_line}" stroke-width="1" />',
    ]

    if multi_year and width >= 680:
        placed_x: list[float] = []

        def _add_x_tick(tx: float, lbl: str, anchor: str = "middle", min_gap: float = 42.0) -> bool:
            if any(abs(tx - px) < min_gap for px in placed_x):
                return False
            placed_x.append(tx)
            x_axis_parts.append(
                f'<text x="{tx:.1f}" y="{height - 5:.1f}" text-anchor="{anchor}" '
                f'font-size="10" fill="{palette.axis_text}" font-family="-apple-system,BlinkMacSystemFont,sans-serif">'
                f"{escape(lbl)}</text>"
            )
            return True

        if total_span_days <= 420:
            _add_x_tick(pad_left, window_start[2:7], "start")
            _add_x_tick(plot_right, window_end[5:], "end")
            cur_y, cur_m = axis_start_dt.year, axis_start_dt.month
            for _ in range(15):
                cur_m += 1
                if cur_m > 12:
                    cur_m = 1
                    cur_y += 1
                m_dt = date(cur_y, cur_m, 1)
                if m_dt >= axis_end_dt:
                    break
                if cur_m % 2 != 0:
                    continue
                xr = (m_dt.toordinal() - axis_start_ord) / total_span_days
                if 0.06 < xr < 0.94:
                    tx = pad_left + plot_w * xr
                    if all(abs(tx - px) >= 64.0 for px in placed_x):
                        x_axis_parts.append(
                            f'<line x1="{tx:.1f}" y1="{pad_top:.1f}" x2="{tx:.1f}" y2="{baseline_y:.1f}" '
                            f'stroke="{palette.grid}" stroke-width="0.8" />'
                        )
                        _add_x_tick(tx, f"{cur_y % 100:02d}-{cur_m:02d}", "middle", min_gap=52.0)
        else:
            start_yr = axis_start_dt.year
            end_yr = axis_end_dt.year
            _add_x_tick(pad_left, str(start_yr), "start")
            _add_x_tick(plot_right, window_end[5:], "end")
            for yr in range(start_yr + 1, end_yr + 1):
                yr_dt = date(yr, 1, 1)
                xr = (yr_dt.toordinal() - axis_start_ord) / total_span_days
                if 0.04 < xr < 0.96:
                    tx = pad_left + plot_w * xr
                    if all(abs(tx - px) >= 48.0 for px in placed_x):
                        x_axis_parts.append(
                            f'<line x1="{tx:.1f}" y1="{pad_top:.1f}" x2="{tx:.1f}" y2="{baseline_y:.1f}" '
                            f'stroke="{palette.grid}" stroke-width="0.8" />'
                        )
                        _add_x_tick(tx, str(yr), "middle", min_gap=48.0)
    elif total_span_days <= 20 and show_vertex_dots:
        # Short event zoom window: mark actual trading dates cleanly without collisions
        all_dates = sorted({p.date for _, _, pts in valid_series for p in pts if window_start <= p.date <= window_end})
        placed_x_short: list[float] = []
        for idx_d, d_str in enumerate(all_dates):
            xr = max(0.0, min(1.0, (_parse_iso_ordinal(d_str) - axis_start_ord) / total_span_days))
            tx = pad_left + plot_w * xr
            anchor = "start" if idx_d == 0 else ("end" if idx_d == len(all_dates) - 1 else "middle")
            if all(abs(tx - px) >= 44.0 for px in placed_x_short) or idx_d in (0, len(all_dates) - 1):
                if idx_d == len(all_dates) - 1 and placed_x_short and abs(tx - placed_x_short[-1]) < 40.0:
                    continue
                placed_x_short.append(tx)
                x_axis_parts.append(
                    f'<text x="{tx:.1f}" y="{height - 5:.1f}" text-anchor="{anchor}" '
                    f'font-size="9.5" fill="{palette.axis_text}" font-family="-apple-system,BlinkMacSystemFont,sans-serif">'
                    f"{escape(d_str[5:])}</text>"
                )
    else:
        mid_dt = axis_start_dt + (axis_end_dt - axis_start_dt) / 2
        if multi_year and total_span_days <= 420:
            start_lbl = window_start[2:7]
            mid_lbl = mid_dt.strftime("%y-%m")
            end_lbl = window_end[2:7]
        elif multi_year:
            start_lbl = window_start[:4]
            mid_lbl = mid_dt.strftime("%Y")
            end_lbl = window_end[:4]
        else:
            start_lbl = window_start[5:]
            mid_lbl = mid_dt.strftime("%m-%d")
            end_lbl = window_end[5:]
        x_axis_parts.extend(
            [
                f'<text x="{pad_left:.1f}" y="{height - 5:.1f}" text-anchor="start" '
                f'font-size="9.5" fill="{palette.axis_text}" font-family="-apple-system,BlinkMacSystemFont,sans-serif">'
                f"{escape(start_lbl)}</text>",
                f'<text x="{pad_left + plot_w * 0.5:.1f}" y="{height - 5:.1f}" text-anchor="middle" '
                f'font-size="9.5" fill="{palette.axis_text}" font-family="-apple-system,BlinkMacSystemFont,sans-serif">'
                f"{escape(mid_lbl)}</text>",
                f'<text x="{plot_right:.1f}" y="{height - 5:.1f}" text-anchor="end" '
                f'font-size="9.5" fill="{palette.axis_text}" font-family="-apple-system,BlinkMacSystemFont,sans-serif">'
                f"{escape(end_lbl)}</text>",
            ]
        )

    timeline_markup = _render_timeline_annotations(
        visible_events,
        axis_start_dt=axis_start_dt,
        total_span_days=total_span_days,
        pad_left=pad_left,
        plot_w=plot_w,
        pad_top=pad_top,
        baseline_y=baseline_y,
        palette=palette,
    )

    has_mixed_kinds = (
        not is_abs
        and any(s.is_index for s, _, _ in valid_series)
        and any(not s.is_index for s, _, _ in valid_series)
    )
    max_pts = 220 if width >= 700 else 120
    series_groups: list[str] = []
    logo_endpoints: list[tuple[OverlaySeries, float, float, str]] = []
    for s, base, full_pts in valid_series:
        plot_pts = _downsample_series(full_pts, max_points=max_pts)
        coords: list[tuple[float, float]] = []
        for p in plot_pts:
            x_ratio = max(0.0, min(1.0, (_parse_iso_ordinal(p.date) - axis_start_ord) / total_span_days))
            x = pad_left + plot_w * x_ratio
            y = map_y(to_y_space(p.value if is_abs else (p.value / base)))
            coords.append((x, y))

        if is_mcap:
            vals_all = [p.value for p in full_pts]
            end_cap = _format_market_cap_compact(vals_all[-1])
            min_cap = _format_market_cap_compact(min(vals_all))
            max_cap = _format_market_cap_compact(max(vals_all))
            tip = escape(
                f"{s.name}（{full_pts[0].date} ~ {full_pts[-1].date}）市值 {end_cap}美元（区间 {min_cap}–{max_cap}）"
            )
        elif is_raw:
            end_val = full_pts[-1].value
            sign = "+" if (show_zero_line and end_val > 0) else ""
            tip = escape(
                f"{s.name}（{full_pts[0].date} ~ {full_pts[-1].date}）最新 {sign}{end_val:.2f}{unit_suffix}"
            )
        else:
            end_pct = (full_pts[-1].value / base - 1.0) * 100.0
            sign = "+" if end_pct > 0 else ""
            kind_lbl = "指数" if s.is_index else "个股"
            tip = escape(
                f"{s.name}（{kind_lbl}，{full_pts[0].date} ~ {full_pts[-1].date}）区间 {sign}{end_pct:.1f}%"
            )
        sid = escape(s.series_id)
        col = escape(s.color)
        last_x, last_y = coords[-1]
        zoom_cls = " is-zoom-member" if s.is_zoom_member else ""
        group_cls = ("series-group is-index" if s.is_index else "series-group is-stock") + zoom_cls
        dash_attr = ' stroke-dasharray="5 3.5"' if (s.is_index and has_mixed_kinds) else ""
        if show_vertex_dots:
            base_sw = "1.7"
        elif is_raw:
            base_sw = "1.35"
        elif is_mcap:
            base_sw = "1.15"
        else:
            base_sw = "1.25" if s.is_index else "1.05"

        if len(coords) >= 2:
            line_pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in coords)
            poly_markup = (
                f'<polyline class="series-hit" points="{line_pts}" fill="none" '
                f'stroke="transparent" stroke-width="10" pointer-events="stroke" />'
                f'<polyline class="series-line" points="{line_pts}" fill="none" stroke="{col}" '
                f'stroke-width="{base_sw}"{dash_attr} stroke-linecap="round" stroke-linejoin="round" />'
            )
        else:
            poly_markup = ""

        # Subtle vertex nodes on monthly/quarterly macro series or short event zoom windows
        vertex_dots = ""
        if (is_raw and 2 <= len(coords) <= 18) or (show_vertex_dots and 2 <= len(coords) <= 35):
            r_dot = "2.4" if show_vertex_dots else "2.1"
            vertex_dots = "".join(
                f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r_dot}" fill="{col}" stroke="{palette.dot_halo}" stroke-width="0.9" />'
                for cx, cy in coords[:-1]
            )

        series_groups.append(
            f'<g class="{group_cls}" data-series="{sid}">'
            f"<title>{tip}</title>"
            f"{poly_markup}"
            f"{vertex_dots}"
            f'<circle class="series-dot" cx="{last_x:.1f}" cy="{last_y:.1f}" r="3.4" '
            f'fill="{col}" stroke="{palette.dot_halo}" stroke-width="1.5" />'
            f"</g>"
        )
        if has_right_logos:
            logo_endpoints.append((s, last_x, last_y, tip))
        if out_endpoints is not None:
            if is_mcap:
                raw_tip = f"{s.name} · 市值 {_format_market_cap_compact(full_pts[-1].value)}美元"
            elif is_raw:
                raw_tip = f"{s.name} · {full_pts[-1].value:.2f}{unit_suffix}"
            else:
                pct_val = ((full_pts[-1].value / base) - 1.0) * 100.0 if base > 0 else 0.0
                raw_tip = f"{s.name} · {pct_val:+.2f}%"
            out_endpoints.append(
                {
                    "id": s.series_id,
                    "name": s.name,
                    "color": s.color,
                    "logo_uri": s.logo_data_uri,
                    "is_zoom_member": s.is_zoom_member,
                    "last_y": last_y,
                    "y_pct": round((last_y / height) * 100.0, 4),
                    "tip": raw_tip,
                }
            )

    right_logos_markup = (
        _render_right_logo_dock(
            logo_endpoints,
            plot_right=plot_right,
            pad_top=pad_top,
            baseline_y=baseline_y,
            palette=palette,
        )
        if has_right_logos
        else ""
    )

    if is_mcap:
        svg_label = escape("核心个股1年期美元总市值走势（对数坐标）" if use_log else "核心个股1年期美元总市值走势（线性坐标）")
    elif is_raw:
        svg_label = escape("宏观指标1年期绝对走势叠加")
    else:
        svg_label = escape("1年期归一化走势叠加" if (multi_year and total_span_days <= 420) else ("5年期归一化走势叠加" if multi_year else "30日归一化走势叠加"))
    svg = (
        f'<svg class="overlay-svg" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="100%" role="img" aria-label="{svg_label}" '
        f'style="display:block;width:100%;height:auto;">'
        + tail_band
        + "".join(grid_parts)
        + "".join(x_axis_parts)
        + timeline_markup
        + "".join(series_groups)
        + right_logos_markup
        + "</svg>"
    )
    return svg, use_log


