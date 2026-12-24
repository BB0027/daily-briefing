from __future__ import annotations

from dataclasses import dataclass
from html import escape

from ..storage import MetricSeriesPoint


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
    theme_name: str = "swiss",
) -> str:
    """Render an ultra-clean curve mapped by real calendar dates across [window_start, window_end].

    When an asset has less history than the window (e.g., < 5 years), the X-axis still spans the
    full [window_start, window_end] scale and the earlier missing portion remains cleanly blank.
    """
    from datetime import datetime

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

    full_values = [p.value for p in points]
    raw_min = min(full_values)
    raw_max = max(full_values)
    full_start = points[0].date
    full_end = points[-1].date

    axis_start_str = window_start or full_start
    axis_end_str = window_end or full_end
    axis_start_dt = datetime.strptime(axis_start_str, "%Y-%m-%d")
    axis_end_dt = datetime.strptime(axis_end_str, "%Y-%m-%d")
    total_span_days = max(1.0, float((axis_end_dt - axis_start_dt).days))

    plot_points = _downsample_series(points, max_points=140)
    pad_x = 4.0
    pad_top = 6.0
    pad_bottom = 18.0
    plot_w = width - 2 * pad_x
    plot_h = height - pad_top - pad_bottom

    span = raw_max - raw_min
    pad_v = max(abs(raw_max) * 0.02, 1.0) if span < 1e-9 else span * 0.10
    vmin = raw_min - pad_v
    if raw_min >= 0 and vmin < 0:
        vmin = 0.0
    vmax = raw_max + pad_v

    coords: list[tuple[float, float]] = []
    for p in plot_points:
        p_dt = datetime.strptime(p.date, "%Y-%m-%d")
        x_ratio = (p_dt - axis_start_dt).days / total_span_days
        x_ratio = max(0.0, min(1.0, x_ratio))
        x = pad_x + plot_w * x_ratio
        y_ratio = (p.value - vmin) / (vmax - vmin)
        y = pad_top + plot_h * (1.0 - y_ratio)
        coords.append((x, y))

    baseline_y = pad_top + plot_h
    last_x, last_y = coords[-1]

    start_lbl = axis_start_str[:4] if multi_year else axis_start_str[5:]
    end_lbl = axis_end_str[:4] if multi_year else axis_end_str[5:]
    tip = escape(
        f"{label} ({full_start} ~ {full_end}) "
        f"最低 {format_number(raw_min)} / 最高 {format_number(raw_max)} / 最新 {format_number(full_values[-1])}"
    )

    series_markup = ""
    if len(coords) >= 2:
        line_pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in coords)
        area_pts = (
            f"{coords[0][0]:.1f},{baseline_y:.1f} "
            + line_pts
            + f" {coords[-1][0]:.1f},{baseline_y:.1f}"
        )
        series_markup = (
            f'<polygon points="{area_pts}" fill="{color}" fill-opacity="{palette.fill_opacity}" />'
            f'<polyline points="{line_pts}" fill="none" stroke="{color}" '
            f'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />'
        )

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="100%" height="{height}" role="img" aria-label="{tip}" '
        f'style="display:block;width:100%;height:auto;">'
        f"<title>{tip}</title>"
        f'<line x1="{pad_x:.1f}" y1="{baseline_y:.1f}" x2="{width - pad_x:.1f}" y2="{baseline_y:.1f}" '
        f'stroke="{palette.grid}" stroke-width="1" />'
        + series_markup
        + f'<circle cx="{last_x:.1f}" cy="{last_y:.1f}" r="3.1" fill="{color}" '
        f'stroke="{palette.dot_halo}" stroke-width="1.5" />'
        f'<text x="{pad_x:.1f}" y="{height - 3:.1f}" text-anchor="start" '
        f'font-size="9.5" fill="{palette.axis_text}" font-family="-apple-system,BlinkMacSystemFont,sans-serif">'
        f"{escape(start_lbl)}</text>"
        f'<text x="{width - pad_x:.1f}" y="{height - 3:.1f}" text-anchor="end" '
        f'font-size="9.5" fill="{palette.axis_text}" font-family="-apple-system,BlinkMacSystemFont,sans-serif">'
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
