from __future__ import annotations

from pathlib import Path

from daily_briefing.config import load_config
from daily_briefing.renderer.html import render_static_site
from daily_briefing.storage import BriefingStorage, PersonnelRecord


def test_render_static_site_produces_zero_js_html_and_archives(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    cfg = load_config(config_path=repo_root / "config" / "sources.yaml", project_root=repo_root)
    cfg.db_path = tmp_path / "briefing.db"
    cfg.dist_dir = tmp_path / "dist"

    with BriefingStorage(cfg.db_path) as store:
        store.upsert_metric_meta(
            metric_id="sp500",
            name="标普 500",
            group_id="us_market",
            group_name="美股",
            symbol="^GSPC",
            market_tag="美股",
            currency="USD",
        )
        store.upsert_metric_value(metric_id="sp500", date="2026-12-23", value=7000.0)
        store.upsert_metric_value(metric_id="sp500", date="2026-12-24", value=7070.0)

        store.upsert_metric_meta(
            metric_id="nasdaq",
            name="纳斯达克",
            group_id="indices",
            group_name="核心指数 · 黄金",
            symbol="^IXIC",
            market_tag="美股",
            currency="USD",
        )
        store.upsert_metric_value(metric_id="nasdaq", date="2026-12-23", value=20000.0)
        store.upsert_metric_value(metric_id="nasdaq", date="2026-12-24", value=21000.0)

        store.upsert_metric_meta(
            metric_id="nvda",
            name="英伟达",
            group_id="us_market",
            group_name="美股",
            symbol="NVDA",
            market_tag="NASDAQ",
            currency="USD",
            market_cap_usd=3_420_000_000_000.0,
        )
        store.upsert_metric_value(metric_id="nvda", date="2026-12-23", value=140.0)
        store.upsert_metric_value(metric_id="nvda", date="2026-12-24", value=154.0)

        store.upsert_metric_meta(
            metric_id="shop",
            name="Shopify",
            group_id="stocks",
            group_name="核心个股",
            symbol="SHOP",
            market_tag="美股",
            currency="USD",
            market_cap_usd=230_000_000_000.0,
        )
        store.upsert_metric_value(metric_id="shop", date="2026-12-18", value=160.0)
        store.upsert_metric_value(metric_id="shop", date="2026-12-21", value=168.0)
        store.upsert_metric_value(metric_id="shop", date="2026-12-24", value=176.0)

        store.upsert_metric_meta(
            metric_id="macro_cn10y",
            name="10Y 国债",
            group_id="macro_rates",
            group_name="宏观 · 货币利率",
            symbol="em_treasury",
            market_tag="利率",
            unit="%",
        )
        store.upsert_metric_value(metric_id="macro_cn10y", date="2026-12-23", value=1.5211)
        store.upsert_metric_value(metric_id="macro_cn10y", date="2026-12-24", value=1.5367)

        store.upsert_metric_meta(
            metric_id="macro_shrz_stock_yoy",
            name="社融存量同比",
            group_id="macro_credit_fiscal",
            group_name="宏观 · 信用与财政",
            symbol="pboc_credit",
            market_tag="信用",
            unit="%",
        )
        store.upsert_metric_value(metric_id="macro_shrz_stock_yoy", date="2026-10-31", value=7.2)
        store.upsert_metric_value(metric_id="macro_shrz_stock_yoy", date="2026-11-30", value=7.0)

        store.upsert_personnel_event(
            PersonnelRecord(
                scope="national_vice_ministerial",
                scope_label="全国省部级",
                sub_region="外省",
                published_date="2026-12-23",
                person_name="测试干部",
                organization="某省政府",
                title_change="任副省长",
                rank_level="副部级及以上",
                meets_threshold=True,
                headline="测试干部任某省副省长",
                summary="测试摘要",
                source_id="ce_sbj",
                source_name="中国经济网 · 省部级任免",
                url="http://district.ce.cn/example",
                extracted_by="rule",
            ),
            seen_date="2026-12-24",
        )
        store.upsert_personnel_event(
            PersonnelRecord(
                scope="national_vice_ministerial",
                scope_label="中管干部审查调查",
                sub_region="中央/部委",
                published_date="2026-12-02",
                person_name="沈晓明",
                organization="全国人大",
                title_change="十四届全国人大社会建设委员会副主任委员，接受纪律审查和监察调查",
                rank_level="正部级",
                meets_threshold=True,
                headline="十四届全国人大社会建设委员会副主任委员沈晓明接受中央纪委国家监委纪律审查和监察调查",
                summary="沈晓明涉嫌严重违纪违法，目前正接受中央纪委国家监委纪律审查和监察调查。",
                source_id="ccdi_zggb_sc",
                source_name="中纪委 · 中管干部审查调查",
                url="https://www.ccdi.gov.cn/scdcn/zggb/zjsc/202612/t20261202_525675.html",
                extracted_by="ai",
            ),
            seen_date="2026-12-24",
        )
        store.upsert_personnel_event(
            PersonnelRecord(
                scope="national_vice_ministerial",
                scope_label="人民网人事",
                sub_region="上海",
                published_date="2026-12-08",
                person_name="张国清",
                organization="上海市",
                title_change="兼任上海市委委员、常委、书记",
                rank_level="副部级",
                meets_threshold=True,
                headline="上海市委主要负责同志职务调整",
                summary="中共中央决定：张国清同志兼任上海市委委员、常委、书记。",
                source_id="people_rs",
                source_name="人民网 · 人事任免",
                url="http://cpc.people.com.cn/n1/2026/1208/c64094-40847467.html",
                extracted_by="ai",
            ),
            seen_date="2026-12-24",
        )
        store.record_briefing_day(
            date="2026-12-24",
            metrics_count=5,
            new_personnel_count=3,
            ok_sources=5,
            total_sources=5,
            ai_enabled=False,
        )

        written = render_static_site(
            cfg,
            store,
            briefing_date="2026-12-24",
            generated_at="2026-12-24 07:20:00",
        )

    assert len(written) == 3
    index_html = (cfg.dist_dir / "index.html").read_text(encoding="utf-8")
    archive_day_html = (cfg.dist_dir / "archive" / "2026-12-24.html").read_text(encoding="utf-8")
    archive_idx_html = (cfg.dist_dir / "archive" / "index.html").read_text(encoding="utf-8")

    # Strictly zero JavaScript tags
    assert "<script" not in index_html.lower()
    assert "<script" not in archive_day_html.lower()
    assert "<script" not in archive_idx_html.lower()

    # Contains inline SVG overlay curves, dynamic readout switch CSS, RS, macro boards, rank & kind badges
    assert "<svg" in index_html
    assert "英伟达" in index_html
    assert "测试干部" in index_html
    assert "沈晓明" in index_html
    assert "张国清" in index_html
    assert "badge-rank" in index_html
    assert "badge-kind kind-probe" in index_html
    assert ">审查调查<" in index_html
    assert ">副国级<" in index_html
    assert ">正部级<" in index_html
    assert "副部级" in index_html
    assert "readout-stage" in index_html
    assert "readout-sub" in index_html
    assert "跑赢标普" in index_html
    assert "总市值格局" not in index_html
    assert "3.42 万亿" in index_html
    assert "股价 154.00 USD" in index_html
    assert ">指数<" in index_html
    assert "核心个股" in index_html
    assert 'id="group-sector_indices"' not in index_html
    # Unified 指数 board combines broad market indices, gold, and equal-weight sector indices with linear/log toggle & right-edge text rail
    indices_section = index_html.split('id="group-indices"')[1].split('id="group-stocks"')[0]
    assert "跑赢标普" not in indices_section
    assert "跑输标普" not in indices_section
    assert 'id="scale-log-indices"' in indices_section
    assert "hero-view-linear" in indices_section
    assert "hero-view-log" in indices_section
    assert "累计 +5.00%" in indices_section
    assert 'id="tab-indices-all"' in indices_section
    assert 'id="tab-indices-broad"' in indices_section
    assert 'id="tab-indices-sector"' in indices_section
    assert 'data-series="sector_voyager"' in indices_section
    assert 'class="loupe-card has-zoom" data-series="sector_voyager"' in indices_section
    assert 'class="rail-text"' in indices_section
    assert 'class="legend-bar"' not in indices_section
    # Core stocks: group tabs, linear/log toggle, strict-height borderless logo rail, milestones, Voyager hover loupe
    stocks_section = index_html.split('id="group-stocks"')[1].split('id="group-macro_rates"')[0]
    assert "美元市值" in stocks_section
    assert 'id="tab-stocks-all"' in stocks_section
    assert 'id="tab-stocks-chips"' in stocks_section
    assert 'id="tab-stocks-voyager"' in stocks_section
    assert 'id="scale-log-stocks"' in stocks_section
    assert "hero-view-linear" in stocks_section
    assert "hero-view-log" in stocks_section
    assert ">0<" in stocks_section
    assert "万亿<" in stocks_section
    assert 'class="rail-logo"' in stocks_section
    assert 'class="legend-bar"' not in stocks_section
    assert ">Voyager 计划<" in stocks_section
    assert 'class="loupe-card has-zoom" data-series="shop"' in stocks_section
    assert "Voyager 计划以来" in stocks_section
    assert "+10.00%" in stocks_section
    assert "宏观 · 货币利率" in index_html
    assert "宏观 · 信用与财政" in index_html
    assert "宏观 · 实体与物价" in index_html
    macro_section = index_html.split('id="group-macro_rates"')[1].split('id="personnel-')[0]
    assert 'class="rail-text"' in macro_section
    assert 'class="legend-bar"' not in macro_section
    assert "+1.6 bp" in index_html
    assert "-0.2 pp" in index_html
    assert ':has([data-series="nvda"]:hover)' in index_html
    assert ':has([data-series="macro_cn10y"]:hover)' in index_html
    assert ">25-12<" in index_html
    assert ">26-06<" in index_html
    assert ">12-24<" in index_html
    assert "<nav" not in index_html.lower()
    assert "archive/2026-12-24.html" in index_html or "2026-12-24.html" in archive_idx_html
    assert (cfg.dist_dir / ".nojekyll").exists()


def test_equal_weight_sector_index_handles_holidays_and_midyear_ipo() -> None:
    from types import SimpleNamespace
    from daily_briefing.renderer.html import _compute_equal_weight_sector_index
    from daily_briefing.storage import MetricSeriesPoint

    # Stock A trades on d1, d2 (holiday for B), d3 (+10% on d2, flat on d3)
    # Stock B trades on d1, d3 (+10% on d3)
    # Stock C IPOs on d2 (should enter cleanly on d2 without cliff, then +20% on d3)
    a_pts = [
        MetricSeriesPoint(date="2026-01-01", value=100.0),
        MetricSeriesPoint(date="2026-01-02", value=110.0),
        MetricSeriesPoint(date="2026-01-03", value=110.0),
    ]
    b_pts = [
        MetricSeriesPoint(date="2026-01-01", value=100.0),
        MetricSeriesPoint(date="2026-01-03", value=110.0),
    ]
    c_pts = [
        MetricSeriesPoint(date="2026-01-02", value=50.0),
        MetricSeriesPoint(date="2026-01-03", value=60.0),
    ]
    loaded = {
        "a": (SimpleNamespace(name="A"), "#111", "", a_pts, a_pts[-1]),
        "b": (SimpleNamespace(name="B"), "#222", "", b_pts, b_pts[-1]),
        "c": (SimpleNamespace(name="C"), "#333", "", c_pts, c_pts[-1]),
    }
    pts, names = _compute_equal_weight_sector_index(
        ["a", "b", "c"], loaded, window_start="2026-01-01", window_end="2026-01-03"
    )
    assert names == ["A", "B", "C"]
    assert [p.date for p in pts] == ["2026-01-01", "2026-01-02", "2026-01-03"]
    # d1=100; d2: mean(+10%, 0%)=+5% -> 105 (C enters after d2 return);
    # d3: mean(0%, +10%, +20%)=+10% -> 105 * 1.1 = 115.5
    assert abs(pts[0].value - 100.0) < 1e-4
    assert abs(pts[1].value - 105.0) < 1e-4
    assert abs(pts[2].value - 115.5) < 1e-4

