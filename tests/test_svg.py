from __future__ import annotations

from daily_briefing.charts.svg import (
    COLOR_DOWN_GREEN,
    COLOR_UP_RED,
    pick_trend_color,
    render_compact_curve_svg,
    render_sparkline_svg,
    render_trend_chart_svg,
)
from daily_briefing.storage import MetricSeriesPoint


def test_color_conventions() -> None:
    assert pick_trend_color(1.5, up_color="red") == COLOR_UP_RED
    assert pick_trend_color(-1.5, up_color="red") == COLOR_DOWN_GREEN
    assert pick_trend_color(1.5, up_color="green") == COLOR_DOWN_GREEN
    assert pick_trend_color(-1.5, up_color="green") == COLOR_UP_RED


def test_svg_handles_empty_single_flat_and_multi_points() -> None:
    assert "<svg" in render_sparkline_svg([])
    assert "<circle" in render_sparkline_svg([MetricSeriesPoint(date="2026-12-24", value=100.0)])

    flat_pts = [
        MetricSeriesPoint(date="2026-12-22", value=50.0),
        MetricSeriesPoint(date="2026-12-23", value=50.0),
        MetricSeriesPoint(date="2026-12-24", value=50.0),
    ]
    svg_flat = render_trend_chart_svg(flat_pts, title="Flat", color=COLOR_UP_RED)
    assert "<polyline" in svg_flat
    assert "12-22" in svg_flat and "12-24" in svg_flat

    pts = [
        MetricSeriesPoint(date="2026-12-20", value=100.0),
        MetricSeriesPoint(date="2026-12-22", value=112.5),
        MetricSeriesPoint(date="2026-12-24", value=108.2),
    ]
    svg = render_trend_chart_svg(pts, title="NVDA", color=COLOR_UP_RED, unit="USD")
    assert "<script" not in svg.lower()
    assert "100.00" in svg and "112.50" in svg


def test_multi_year_downsampling_and_year_ticks() -> None:
    from datetime import date, timedelta

    base = date(2021, 12, 24)
    pts = [
        MetricSeriesPoint(date=(base + timedelta(days=i)).isoformat(), value=100.0 + (i % 50))
        for i in range(0, 1826, 2)
    ]
    svg = render_trend_chart_svg(pts, title="SP500 5Y", color=COLOR_UP_RED, multi_year=True)
    assert "<polyline" in svg
    assert "2021-12" in svg
    assert "2026-12" in svg
    assert len(svg) < 12000


def test_compact_curve_proportional_five_year_axis() -> None:
    import re

    pts = [
        MetricSeriesPoint(date="2026-11-19", value=120.0),
        MetricSeriesPoint(date="2026-12-05", value=135.0),
        MetricSeriesPoint(date="2026-12-24", value=142.0),
    ]
    svg = render_compact_curve_svg(
        pts,
        color=COLOR_UP_RED,
        width=240,
        height=76,
        label="Anthropic 5年",
        multi_year=True,
        window_start="2021-12-24",
        window_end="2026-12-24",
        theme_name="swiss",
    )
    assert ">2021<" in svg
    assert ">2026<" in svg
    match = re.search(r'<polyline points="([0-9.]+),', svg)
    assert match is not None
    first_x = float(match.group(1))
    assert first_x > 200.0, f"Expected short-history curve near right end of 5Y axis, got x={first_x}"


def test_overlay_chart_log_scale_and_proportional_short_series() -> None:
    import re
    from daily_briefing.charts.svg import OverlaySeries, render_overlay_chart_svg

    idx_series = OverlaySeries(
        series_id="sp500",
        name="标普 500",
        color="#111827",
        points=[
            MetricSeriesPoint(date="2021-12-24", value=4700.0),
            MetricSeriesPoint(date="2024-06-01", value=5300.0),
            MetricSeriesPoint(date="2026-12-24", value=7400.0),
        ],
        is_index=True,
    )
    long_series = OverlaySeries(
        series_id="mu",
        name="美光科技",
        color="#7c3aed",
        points=[
            MetricSeriesPoint(date="2021-12-24", value=100.0),
            MetricSeriesPoint(date="2024-06-01", value=250.0),
            MetricSeriesPoint(date="2026-12-24", value=820.0),
        ],
        is_index=False,
    )
    short_series = OverlaySeries(
        series_id="ant",
        name="Anthropic",
        color="#d97706",
        points=[
            MetricSeriesPoint(date="2026-11-19", value=100.0),
            MetricSeriesPoint(date="2026-12-24", value=160.0),
        ],
        is_index=False,
    )
    svg, used_log = render_overlay_chart_svg(
        [idx_series, long_series, short_series],
        window_start="2021-12-24",
        window_end="2026-12-24",
        multi_year=True,
        width=960,
        height=280,
        theme_name="swiss",
    )
    assert used_log is True
    assert 'data-series="sp500"' in svg and 'stroke-dasharray="5 3.5"' in svg
    assert 'data-series="mu"' in svg
    assert 'data-series="ant"' in svg
    assert svg.count(">2026<") == 1
    assert ">2021<" in svg and ">12-24<" in svg
    # Verify short series starts near right edge (>880 out of 960)
    m = re.search(r'data-series="ant".*?<polyline class="series-line" points="([0-9.]+),', svg, re.S)
    assert m is not None
    assert float(m.group(1)) > 880.0


def test_compact_curve_with_absolute_price_axis() -> None:
    pts = [
        MetricSeriesPoint(date="2026-11-24", value=615.2),
        MetricSeriesPoint(date="2026-12-10", value=782.4),
        MetricSeriesPoint(date="2026-12-24", value=770.9),
    ]
    svg = render_compact_curve_svg(
        pts,
        color="#7c3aed",
        width=256,
        height=86,
        label="美光科技 近30日",
        window_start="2026-11-24",
        window_end="2026-12-24",
        show_price_axis=True,
    )
    assert ">782.4<" in svg
    assert ">615.2<" in svg
    assert ">11-24<" in svg and ">12-24<" in svg


def test_overlay_chart_linear_market_cap_mode() -> None:
    import re
    from daily_briefing.charts.svg import OverlaySeries, render_overlay_chart_svg

    nvda = OverlaySeries(
        series_id="nvda",
        name="英伟达",
        color="#16a34a",
        points=[
            MetricSeriesPoint(date="2025-12-24", value=3.2),
            MetricSeriesPoint(date="2026-06-15", value=5.6),
            MetricSeriesPoint(date="2026-12-24", value=3.4),
        ],
    )
    ant = OverlaySeries(
        series_id="ant",
        name="Anthropic",
        color="#d97706",
        points=[
            MetricSeriesPoint(date="2026-11-19", value=1.1),
            MetricSeriesPoint(date="2026-12-24", value=2.1),
        ],
    )
    svg, used_log = render_overlay_chart_svg(
        [nvda, ant],
        window_start="2025-12-24",
        window_end="2026-12-24",
        multi_year=True,
        width=960,
        height=280,
        value_mode="market_cap",
        allow_log=False,
        theme_name="swiss",
    )
    assert used_log is False
    assert ">0<" in svg
    assert ">5万亿<" in svg
    assert "市值 3.40万亿美元" in svg
    # Short IPO series begins proportionally near right side of the 1-year X-axis
    m = re.search(r'data-series="ant".*?<polyline class="series-line" points="([0-9.]+),', svg, re.S)
    assert m is not None
    assert float(m.group(1)) > 850.0


def test_overlay_chart_timeline_markers_and_right_logos() -> None:
    from daily_briefing.charts.svg import OverlaySeries, TimelineEvent, render_overlay_chart_svg

    shop = OverlaySeries(
        series_id="shop",
        name="Shopify",
        color="#65a30d",
        points=[
            MetricSeriesPoint(date="2026-12-18", value=165.71),
            MetricSeriesPoint(date="2026-12-21", value=173.65),
            MetricSeriesPoint(date="2026-12-24", value=179.99),
        ],
        logo_data_uri="data:image/png;base64,AAAA",
        is_zoom_member=True,
    )
    svg, used_log = render_overlay_chart_svg(
        [shop],
        window_start="2026-12-18",
        window_end="2026-12-24",
        multi_year=False,
        width=620,
        height=192,
        value_mode="pct_change",
        allow_log=False,
        timeline_events=[TimelineEvent(date="2026-12-21", label="Voyager 宣布", highlight=True)],
        show_right_logos=True,
        show_vertex_dots=True,
        theme_name="swiss",
    )
    assert used_log is False
    assert "timeline-marker is-highlight" in svg
    assert ">Voyager 宣布<" in svg
    assert 'class="end-logo is-zoom-member"' in svg
    assert 'data:image/png;base64,AAAA' in svg
    assert ">12-18<" in svg and ">12-21<" in svg and ">12-24<" in svg

