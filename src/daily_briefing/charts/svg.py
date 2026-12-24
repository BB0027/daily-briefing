from __future__ import annotations

from html import escape

from ..storage import MetricSeriesPoint


COLOR_UP_RED = "#c93b2b"
COLOR_DOWN_GREEN = "#1c7c54"
COLOR_FLAT = "#64748b"


def pick_trend_color(change_pct: float | None, *, up_color: str = "red") -> str:
    """Return semantic trend color based on A-share (red up) or global (green up) convention."""
    if change_pct is None or abs(change_pct) < 1e-6:
        return COLOR_FLAT
    is_up = change_pct > 0
    if up_color == "green":
        return COLOR_DOWN_GREEN if is_up else COLOR_UP_RED
    return COLOR_UP_RED if is_up else COLOR_DOWN_GREEN


def format_number(val: float) -> str:
    abs_v = abs(val)
    if abs_v >= 10000:
        return f"{val:,.0f}"
    if abs_v >= 100:
        return f"{val:,.2f}"
    return f"{val:,.2f}"


def render_sparkline_svg(
    points: list[MetricSeriesPoint],
    *,
    color: str = COLOR_FLAT,
    width: int = 220,
    height: int = 44,
    label: str = "",
) -> str:
    """Render a crisp, zero-JS, email-safe inline SVG sparkline."""
    title_text = escape(label or "趋势迷你图")
    if not points:
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
            f'width="100%" height="{height}" role="img" aria-label="{title_text}" '
            f'style="display:block;width:100%;height:{height}px;">'
            f'<title>{title_text}</title>'
            f'<line x1="6" y1="{height // 2}" x2="{width - 6}" y2="{height // 2}" '
            f'stroke="#d8d4c8" stroke-width="1.5" stroke-dasharray="3 3" />'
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
            f'stroke="#e6e2d8" stroke-width="1.2" />'
            f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="3.5" fill="{color}" />'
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
        f'<polygon points="{area_pts}" fill="{color}" fill-opacity="0.10" />'
        f'<polyline points="{line_pts}" fill="none" stroke="{color}" '
        f'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />'
        f'<circle cx="{last_x:.1f}" cy="{last_y:.1f}" r="3.2" fill="{color}" '
        f'stroke="#ffffff" stroke-width="1.5" />'
        f"</svg>"
    )


def render_trend_chart_svg(
    points: list[MetricSeriesPoint],
    *,
    title: str,
    color: str = COLOR_FLAT,
    unit: str = "",
    width: int = 540,
    height: int = 170,
) -> str:
    """Render a detailed zero-JS inline SVG line chart with gridlines, Y-axis, and date ticks."""
    safe_title = escape(title)
    if len(points) < 2:
        return render_sparkline_svg(points, color=color, width=width, height=90, label=title)

    pad_left = 58.0
    pad_right = 18.0
    pad_top = 18.0
    pad_bottom = 28.0
    plot_w = width - pad_left - pad_right
    plot_h = height - pad_top - pad_bottom

    values = [p.value for p in points]
    raw_min = min(values)
    raw_max = max(values)
    span = raw_max - raw_min
    if span < 1e-9:
        pad_v = max(abs(raw_max) * 0.02, 1.0)
    else:
        pad_v = span * 0.12
    vmin = raw_min - pad_v
    vmax = raw_max + pad_v

    coords: list[tuple[float, float]] = []
    n = len(points)
    for i, p in enumerate(points):
        x = pad_left + (plot_w * i / (n - 1))
        ratio = (p.value - vmin) / (vmax - vmin)
        y = pad_top + plot_h * (1.0 - ratio)
        coords.append((x, y))

    # Y-axis gridlines (top, mid, bottom)
    grid_parts: list[str] = []
    for frac, y_val in ((0.0, vmax), (0.5, (vmax + vmin) / 2.0), (1.0, vmin)):
        gy = pad_top + plot_h * frac
        grid_parts.append(
            f'<line x1="{pad_left:.1f}" y1="{gy:.1f}" x2="{width - pad_right:.1f}" y2="{gy:.1f}" '
            f'stroke="#eae6dc" stroke-width="1" stroke-dasharray="3 3" />'
        )
        grid_parts.append(
            f'<text x="{pad_left - 8:.1f}" y="{gy + 3.5:.1f}" text-anchor="end" '
            f'font-size="10.5" fill="#78756c" font-family="-apple-system,BlinkMacSystemFont,sans-serif">'
            f"{escape(format_number(y_val))}</text>"
        )

    # X-axis date ticks (start, mid, end)
    tick_indices = sorted({0, n // 2, n - 1})
    x_parts: list[str] = []
    for idx in tick_indices:
        tx = coords[idx][0]
        anchor = "start" if idx == 0 else ("end" if idx == n - 1 else "middle")
        date_short = points[idx].date[5:]  # MM-DD
        x_parts.append(
            f'<text x="{tx:.1f}" y="{height - 8:.1f}" text-anchor="{anchor}" '
            f'font-size="10.5" fill="#78756c" font-family="-apple-system,BlinkMacSystemFont,sans-serif">'
            f"{escape(date_short)}</text>"
        )

    line_pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in coords)
    baseline_y = pad_top + plot_h
    area_pts = (
        f"{coords[0][0]:.1f},{baseline_y:.1f} "
        + line_pts
        + f" {coords[-1][0]:.1f},{baseline_y:.1f}"
    )

    last_x, last_y = coords[-1]
    min_idx = values.index(raw_min)
    max_idx = values.index(raw_max)
    min_x, min_y = coords[min_idx]
    max_x, max_y = coords[max_idx]

    unit_suffix = f" {escape(unit)}" if unit else ""
    summary_tip = escape(
        f"{title}: {points[0].date} 至 {points[-1].date}，"
        f"区间最低 {format_number(raw_min)}，最高 {format_number(raw_max)}，最新 {format_number(values[-1])}"
    )

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="100%" role="img" aria-label="{summary_tip}" '
        f'style="display:block;max-width:100%;height:auto;">'
        f"<title>{summary_tip}</title>"
        + "".join(grid_parts)
        + f'<line x1="{pad_left:.1f}" y1="{baseline_y:.1f}" x2="{width - pad_right:.1f}" y2="{baseline_y:.1f}" '
        f'stroke="#d8d4c8" stroke-width="1" />'
        + f'<polygon points="{area_pts}" fill="{color}" fill-opacity="0.09" />'
        + f'<polyline points="{line_pts}" fill="none" stroke="{color}" '
        f'stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" />'
        + f'<circle cx="{max_x:.1f}" cy="{max_y:.1f}" r="2.6" fill="#5c5b55" />'
        + f'<circle cx="{min_x:.1f}" cy="{min_y:.1f}" r="2.6" fill="#5c5b55" />'
        + f'<circle cx="{last_x:.1f}" cy="{last_y:.1f}" r="4" fill="{color}" '
        f'stroke="#ffffff" stroke-width="1.8" />'
        + f'<text x="{width - pad_right:.1f}" y="12.5" text-anchor="end" '
        f'font-size="10.5" fill="#5c5b55" font-family="-apple-system,BlinkMacSystemFont,sans-serif">'
        f"区间 {escape(format_number(raw_min))} – {escape(format_number(raw_max))}{unit_suffix}</text>"
        + "".join(x_parts)
        + "</svg>"
    )
