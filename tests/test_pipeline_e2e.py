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
            metric_id="nvda",
            name="英伟达 NVIDIA",
            group_id="ai_giants",
            group_name="AI 核心巨头",
            symbol="NVDA",
            market_tag="NASDAQ",
            currency="USD",
        )
        store.upsert_metric_value(metric_id="nvda", date="2026-12-23", value=140.0)
        store.upsert_metric_value(metric_id="nvda", date="2026-12-24", value=143.5)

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
        store.record_briefing_day(
            date="2026-12-24",
            metrics_count=1,
            new_personnel_count=1,
            ok_sources=2,
            total_sources=2,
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

    # Contains inline SVG overlay curves, dynamic readout switch CSS, rank badges, and 5-year axis 2021..2026
    assert "<svg" in index_html
    assert "英伟达" in index_html
    assert "测试干部" in index_html
    assert "badge-rank" in index_html
    assert "副部级" in index_html
    assert "readout-stage" in index_html
    assert ':has([data-series="nvda"]:hover)' in index_html
    assert ">2021<" in index_html
    assert ">2026<" in index_html
    assert "<nav" not in index_html.lower()
    assert "archive/2026-12-24.html" in index_html or "2026-12-24.html" in archive_idx_html
    assert (cfg.dist_dir / ".nojekyll").exists()
