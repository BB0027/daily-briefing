from __future__ import annotations

from pathlib import Path

from daily_briefing.storage import BriefingStorage, PersonnelRecord


def test_metric_upsert_is_idempotent_and_computes_delta(tmp_path: Path) -> None:
    db_file = tmp_path / "test.db"
    with BriefingStorage(db_file) as store:
        store.upsert_metric_meta(
            metric_id="nvda",
            name="英伟达",
            group_id="ai_giants",
            group_name="AI 核心巨头",
            symbol="NVDA",
            currency="USD",
        )
        store.upsert_metric_value(metric_id="nvda", date="2026-12-23", value=100.0)
        store.upsert_metric_value(metric_id="nvda", date="2026-12-24", value=110.0)
        # Re-run same day with corrected value -> must overwrite cleanly without duplicating
        store.upsert_metric_value(metric_id="nvda", date="2026-12-24", value=105.0)

        series = store.get_metric_series("nvda", end_date="2026-12-24", limit_days=10)
        assert len(series) == 2
        assert series[-1].value == 105.0
        assert series[-1].prev_value == 100.0
        assert series[-1].change_abs == 5.0
        assert series[-1].change_pct == 5.0


def test_personnel_deduplication_and_ai_upgrade(tmp_path: Path) -> None:
    db_file = tmp_path / "test.db"
    with BriefingStorage(db_file) as store:
        rule_rec = PersonnelRecord(
            scope="national_vice_ministerial",
            scope_label="全国省部级",
            sub_region="全国省部级",
            published_date="2026-12-23",
            person_name="张三",
            organization="某省",
            title_change="任副省长",
            rank_level="副部级及以上",
            meets_threshold=True,
            headline="张三任某省副省长",
            summary="规则摘要",
            source_id="ce_sbj",
            source_name="中国经济网",
            url="http://example.com/1",
            extracted_by="rule",
        )
        assert store.upsert_personnel_event(rule_rec, seen_date="2026-12-23") is True
        # Same item seen next day -> not new
        assert store.upsert_personnel_event(rule_rec, seen_date="2026-12-24") is False

        # Upgrade same item via AI extraction
        ai_rec = PersonnelRecord(
            scope="national_vice_ministerial",
            scope_label="全国省部级",
            sub_region="外省",
            published_date="2026-12-23",
            person_name="张三",
            organization="某省政府",
            title_change="任副省长",
            rank_level="副部级",
            meets_threshold=True,
            headline="张三任某省副省长",
            summary="AI 精准摘要",
            source_id="ce_sbj",
            source_name="中国经济网",
            url="http://example.com/1",
            extracted_by="ai",
        )
        assert store.upsert_personnel_event(ai_rec, seen_date="2026-12-24") is False
        events = store.get_personnel_events(
            scope="national_vice_ministerial",
            as_of_date="2026-12-24",
            lookback_days=7,
        )
        assert len(events) == 1
        assert events[0]["extracted_by"] == "ai"
        assert events[0]["summary"] == "AI 精准摘要"
        assert events[0]["is_new"] is False


def test_five_year_window_requires_full_span(tmp_path: Path) -> None:
    db_file = tmp_path / "test_5y.db"
    with BriefingStorage(db_file) as store:
        store.upsert_metric_meta(
            metric_id="sp500",
            name="标普 500",
            group_id="indices",
            group_name="核心市场指数",
            symbol="^GSPC",
        )
        store.upsert_metric_meta(
            metric_id="ant",
            name="Anthropic",
            group_id="ai_giants",
            group_name="AI 核心巨头",
            symbol="ANT",
        )
        store.upsert_metric_values_bulk(
            metric_id="sp500",
            history=[
                ("2020-12-24", 3700.0),
                ("2021-12-23", 4725.0),
                ("2024-06-24", 5447.0),
                ("2026-11-24", 7300.0),
                ("2026-12-24", 7428.0),
            ],
        )
        store.upsert_metric_values_bulk(
            metric_id="ant",
            history=[
                ("2026-11-19", 95.0),
                ("2026-12-24", 159.0),
            ],
        )

        pts_5y_sp, has_5y_sp = store.get_metric_series_by_window(
            "sp500", end_date="2026-12-24", calendar_days=5 * 365 + 1, require_full_span=True
        )
        assert has_5y_sp is True
        assert pts_5y_sp[0].date == "2021-12-23"
        assert pts_5y_sp[-1].date == "2026-12-24"

        pts_5y_ant, has_5y_ant = store.get_metric_series_by_window(
            "ant", end_date="2026-12-24", calendar_days=5 * 365 + 1, require_full_span=True
        )
        assert has_5y_ant is False
        assert pts_5y_ant == []

