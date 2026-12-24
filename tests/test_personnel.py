from __future__ import annotations

from daily_briefing.ai.processors import extract_personnel_by_rules
from daily_briefing.config import PersonnelSourceConfig
from daily_briefing.fetchers.base import RawArticle


def test_rule_extractor_identifies_vice_ministerial_and_filters_grassroots() -> None:
    nat_src = PersonnelSourceConfig(
        id="ce_sbj",
        name="中国经济网 · 省部级任免",
        scope="national_vice_ministerial",
        scope_label="全国省部级",
        url="http://district.ce.cn/zt/rwk/rw/sbj/",
        min_rank="副部级",
    )
    art1 = RawArticle(
        source_id="ce_sbj",
        source_name="中国经济网 · 省部级任免",
        scope="national_vice_ministerial",
        scope_label="全国省部级",
        title="卢军任四川省人民政府副省长",
        url="http://district.ce.cn/newarea/sddy/202612/t20261222_1.shtml",
        published_date="2026-12-22",
        body_text="四川省人大常委会决定任命卢军为四川省人民政府副省长。",
    )
    recs = extract_personnel_by_rules(art1, nat_src)
    assert len(recs) == 1
    assert recs[0].person_name == "卢军"
    assert recs[0].meets_threshold is True

    ly_src = PersonnelSourceConfig(
        id="liuyang_gov_rs",
        name="浏阳市政府门户网站",
        scope="hunan_local",
        scope_label="浏阳市",
        url="http://www.liuyang.gov.cn/zwgk/zfxxgk/fdzdgknr/rsxx/",
        min_rank="处级",
    )
    art2 = RawArticle(
        source_id="liuyang_gov_rs",
        source_name="浏阳市政府门户网站",
        scope="hunan_local",
        scope_label="浏阳市",
        title="中共浏阳市集里街道工委关于中层干部任职的通知",
        url="http://www.liuyang.gov.cn/example2.html",
        published_date="2026-12-20",
    )
    recs2 = extract_personnel_by_rules(art2, ly_src)
    assert len(recs2) == 1
    assert recs2[0].meets_threshold is False

    art3 = RawArticle(
        source_id="ce_zyrm",
        source_name="中国经济网 · 中央任免",
        scope="national_vice_ministerial",
        scope_label="中央高层/部委",
        title="全国人大常委会决定任命某同志为国务院副总理",
        url="http://www.ce.cn/example3.html",
        published_date="2026-12-24",
    )
    recs3 = extract_personnel_by_rules(art3, nat_src)
    assert len(recs3) == 1
    assert recs3[0].rank_level == "副国级"
    assert recs3[0].meets_threshold is True


def test_normalize_rank_label() -> None:
    from daily_briefing.ai.processors import normalize_rank_label

    assert normalize_rank_label("省部级/副部级+", headline="马正勇、柳森同志任中共四川省委常委") == "副部级"
    assert normalize_rank_label("副部级", headline="邢善萍任北京市政协党组书记", title_change="任北京市政协党组书记") == "正部级"
    assert normalize_rank_label("处级及以上", headline="湖南省人民政府任免工作人员") == "厅局级"
    assert normalize_rank_label("副部级", headline="全国人大常委会任命国务院总理") == "正国级"

