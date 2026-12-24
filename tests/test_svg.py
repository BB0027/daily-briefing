from __future__ import annotations

from daily_briefing.charts.svg import (
    COLOR_DOWN_GREEN,
    COLOR_UP_RED,
    pick_trend_color,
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

