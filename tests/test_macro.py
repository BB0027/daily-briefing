from __future__ import annotations

from daily_briefing.charts.svg import OverlaySeries, render_overlay_chart_svg
from daily_briefing.fetchers.macro import (
    compute_same_cohort_yoy,
    parse_mof_broad_fiscal_yoy,
    parse_mof_period_date,
    parse_pboc_afre_flow_table,
    parse_pboc_afre_stock_table,
    parse_pboc_credit_balance_table,
)
from daily_briefing.storage import MetricSeriesPoint


def test_parse_pboc_afre_stock_and_flow_tables() -> None:
    stock_html = """
    <table>
      <tr><td>社会融资规模存量统计表</td></tr>
      <tr><td>项目</td><td>2026.1</td><td>2026.2</td><td>2026.3</td></tr>
      <tr><td>社会融资规模存量 AFRE(stock)</td><td>449.11</td><td>8.2</td><td>451.40</td><td>8.2</td><td>456.46</td><td>7.9</td></tr>
      <tr><td>政府债券 Government bonds</td><td>95.90</td><td>17.3</td><td>97.30</td><td>16.6</td><td>98.47</td><td>15.9</td></tr>
    </table>
    """
    shrz, gov = parse_pboc_afre_stock_table(stock_html)
    assert shrz == {"2026-01": 8.2, "2026-02": 8.2, "2026-03": 7.9}
    assert gov == {"2026-01": 17.3, "2026-02": 16.6, "2026-03": 15.9}

    flow_html = """
    <table>
      <tr><td>社会融资规模增量统计表</td></tr>
      <tr><td>2026.01</td><td>72185</td><td>49016</td></tr>
      <tr><td>2026.02</td><td>23837</td><td>8458</td></tr>
    </table>
    """
    flows = parse_pboc_afre_flow_table(flow_html)
    assert flows == {"2026-01": 72185.0, "2026-02": 23837.0}


def test_parse_pboc_credit_balance_targets_enterprise_not_household() -> None:
    html = """
    <table>
      <tr><td>金融机构本外币信贷收支表</td></tr>
      <tr><td>项目 Item</td><td>2026.01</td><td>2026.02</td></tr>
      <tr><td>1. 住户贷款</td><td>800000</td><td>801000</td></tr>
      <tr><td>（2）中长期贷款 Mid & Long-term Loans</td><td>632226.65</td><td>630412.27</td></tr>
      <tr><td>2. 企（事）业单位贷款</td><td>1906943.53</td><td>1921788.18</td></tr>
      <tr><td>（1）短期贷款</td><td>600000</td><td>605000</td></tr>
      <tr><td>（2）中长期贷款 Mid & Long-term Loans</td><td>1215601.41</td><td>1224541.74</td></tr>
    </table>
    """
    bal = parse_pboc_credit_balance_table(html)
    assert bal == {"2026-01": 1215601.41, "2026-02": 1224541.74}


def test_parse_mof_broad_fiscal_period_and_combined_yoy() -> None:
    assert parse_mof_period_date("2026年1-11月财政收支情况") == "2026-11-30"
    assert parse_mof_period_date("2026年前三季度财政收支情况") == "2026-09-30"
    assert parse_mof_period_date("2026年上半年财政收支情况") == "2026-06-30"
    assert parse_mof_period_date("2026年一季度财政收支情况") == "2026-03-31"
    assert parse_mof_period_date("2025年财政收支情况") == "2025-12-31"

    html = """
    <p>1-11月，全国一般公共预算支出250293亿元，同比增长0.7%。</p>
    <p>1-11月，全国政府性基金预算支出80004亿元，同比下降13.2%。</p>
    """
    yoy = parse_mof_broad_fiscal_yoy(html)
    assert yoy is not None
    assert -3.2 < yoy < -2.9


def test_compute_same_cohort_yoy_excludes_unmatched_stocks() -> None:
    curr = {
        "000001": (120.0, 220.0),
        "000002": (80.0, 180.0),
        "999999": (500.0, 500.0),  # New IPO not in prev year -> must be ignored
    }
    prev = {
        "000001": (100.0, 200.0),
        "000002": (100.0, 200.0),
    }
    capex_yoy, pay_yoy, matched = compute_same_cohort_yoy(curr, prev, min_companies=2)
    assert matched == 2
    assert capex_yoy == 0.0
    assert pay_yoy == 0.0


def test_render_overlay_raw_mode_and_1y_bimonthly_ticks() -> None:
    s1 = OverlaySeries(
        series_id="macro_broad_fiscal_yoy",
        name="广义财政支出同比",
        color="#dc2626",
        points=[
            MetricSeriesPoint(date="2025-12-31", value=3.5),
            MetricSeriesPoint(date="2026-06-30", value=-1.2),
            MetricSeriesPoint(date="2026-11-30", value=-3.06),
        ],
    )
    svg, used_log = render_overlay_chart_svg(
        [s1],
        window_start="2025-12-24",
        window_end="2026-12-24",
        multi_year=True,
        width=960,
        height=268,
        value_mode="raw",
        unit_suffix="%",
        show_zero_line=True,
        show_tail_band=False,
    )
    assert used_log is False
    assert "<script" not in svg.lower()
    assert 'data-series="macro_broad_fiscal_yoy"' in svg
    assert "0%" in svg
    assert "26-02" in svg
    assert "26-06" in svg
    assert "26-10" in svg
