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
    # Politburo-level municipality party secretaries must upgrade to 副国级
    assert (
        normalize_rank_label(
            "副部级",
            headline="上海市委主要负责同志职务调整",
            title_change="兼任上海市委委员、常委、书记",
        )
        == "副国级"
    )
    assert (
        normalize_rank_label(
            "副部级",
            headline="陈吉宁涉嫌严重违纪违法正接受中央纪委国家监委审查调查",
            summary="中央政治局委员、上海市委书记陈吉宁涉嫌严重违纪违法，目前正接受中央纪委国家监委审查调查。",
        )
        == "副国级"
    )
    # Full-ministerial anti-corruption cases (NPC special committee vice-chair / municipality mayor / central committee member)
    assert (
        normalize_rank_label(
            "副部级",
            headline="十四届全国人大社会建设委员会副主任委员沈晓明接受中央纪委国家监委纪律审查和监察调查",
        )
        == "正部级"
    )
    assert (
        normalize_rank_label(
            "副部级",
            headline="重庆市委原副书记、市政府原市长胡衡华严重违纪违法被开除党籍和公职",
            summary="中央纪委国家监委对第二十届中央委员，重庆市委原副书记、市政府原市长胡衡华立案审查调查。",
        )
        == "正部级"
    )
    # Multi-person articles mentioning 省委书记/省长 must NOT upgrade vice-ministerial deputies to 正部级
    assert (
        normalize_rank_label(
            "副部级",
            headline="许昆林当选辽宁省委书记",
            title_change="当选辽宁省委副书记",
            summary="许昆林当选省委书记，王新伟、霍步刚当选省委副书记。",
        )
        == "副部级"
    )
    assert (
        normalize_rank_label(
            "副部级",
            headline="卢军任四川省人民政府副省长",
            title_change="任四川省人民政府副省长",
            summary="四川省省长施小琳主持会议，决定任命卢军为副省长。",
        )
        == "副部级"
    )


def test_anti_corruption_expulsion_and_obituary_extraction() -> None:
    from daily_briefing.ai.processors import classify_personnel_event_kind

    ccdi_sc = PersonnelSourceConfig(
        id="ccdi_zggb_sc",
        name="中纪委 · 中管干部审查调查",
        scope="national_vice_ministerial",
        scope_label="中管干部审查调查",
        url="https://www.ccdi.gov.cn/scdcn/zggb/zjsc/",
        min_rank="副部级",
    )
    art_shen = RawArticle(
        source_id="ccdi_zggb_sc",
        source_name="中纪委 · 中管干部审查调查",
        scope="national_vice_ministerial",
        scope_label="中管干部审查调查",
        title="十四届全国人大社会建设委员会副主任委员沈晓明接受中央纪委国家监委纪律审查和监察调查",
        url="https://www.ccdi.gov.cn/scdcn/zggb/zjsc/202612/t20261202_525675.html",
        published_date="2026-12-02",
    )
    recs_shen = extract_personnel_by_rules(art_shen, ccdi_sc)
    assert recs_shen[0].person_name == "沈晓明"
    assert recs_shen[0].rank_level == "正部级"
    assert recs_shen[0].meets_threshold is True
    assert classify_personnel_event_kind(headline=art_shen.title)[0] == "审查调查"

    art_chen = RawArticle(
        source_id="ccdi_zggb_sc",
        source_name="中纪委 · 中管干部审查调查",
        scope="national_vice_ministerial",
        scope_label="中管干部审查调查",
        title="陈吉宁涉嫌严重违纪违法正接受中央纪委国家监委审查调查",
        url="https://www.ccdi.gov.cn/toutiaon/202611/t20261124_524167.html",
        published_date="2026-11-24",
        body_text="中央政治局委员、上海市委书记陈吉宁涉嫌严重违纪违法，目前正接受中央纪委国家监委审查调查。",
    )
    recs_chen = extract_personnel_by_rules(art_chen, ccdi_sc)
    assert recs_chen[0].person_name == "陈吉宁"
    assert recs_chen[0].rank_level == "副国级"
    assert recs_chen[0].meets_threshold is True

    ccdi_cf = PersonnelSourceConfig(
        id="ccdi_zggb_cf",
        name="中纪委 · 中管干部党纪政务处分",
        scope="national_vice_ministerial",
        scope_label="中管干部处分",
        url="https://www.ccdi.gov.cn/scdcn/zggb/djcf/",
        min_rank="副部级",
    )
    art_hu = RawArticle(
        source_id="ccdi_zggb_cf",
        source_name="中纪委 · 中管干部党纪政务处分",
        scope="national_vice_ministerial",
        scope_label="中管干部处分",
        title="重庆市委原副书记、市政府原市长胡衡华严重违纪违法被开除党籍和公职",
        url="https://www.ccdi.gov.cn/toutiaon/202612/t20261223_529281.html",
        published_date="2026-12-23",
    )
    recs_hu = extract_personnel_by_rules(art_hu, ccdi_cf)
    assert recs_hu[0].person_name == "胡衡华"
    assert recs_hu[0].rank_level == "正部级"
    assert classify_personnel_event_kind(headline=art_hu.title)[0] == "双开"

    ob_src = PersonnelSourceConfig(
        id="cpc_obituary",
        name="中国共产党新闻网 · 高层讣告",
        scope="national_vice_ministerial",
        scope_label="高层讣告",
        url="https://cpc.people.com.cn/GB/64093/87393/index.html",
        min_rank="副部级",
    )
    art_ob = RawArticle(
        source_id="cpc_obituary",
        source_name="中国共产党新闻网 · 高层讣告",
        scope="national_vice_ministerial",
        scope_label="高层讣告",
        title="刘国光同志逝世",
        url="https://cpc.people.com.cn/n1/2026/1220/c87393-40854425.html",
        published_date="2026-12-20",
        body_text="中国社会科学院原副院长、党委委员刘国光同志，因病于2026年11月21日在北京逝世，享年103岁。",
    )
    recs_ob = extract_personnel_by_rules(art_ob, ob_src)
    assert recs_ob[0].person_name == "刘国光"
    assert recs_ob[0].rank_level == "副部级"
    assert recs_ob[0].meets_threshold is True
    assert classify_personnel_event_kind(headline=art_ob.title, source_id="cpc_obituary")[0] == "逝世"

    sxfj_src = PersonnelSourceConfig(
        id="sxfj_djcf",
        name="三湘风纪 · 湖南党纪政务处分",
        scope="hunan_local",
        scope_label="湖南双开处分",
        url="https://www.sxfj.gov.cn/shen_cha_diao_cha/dang_ji_zheng_wu_chu_fen/",
        min_rank="处级",
    )
    art_hn = RawArticle(
        source_id="sxfj_djcf",
        source_name="三湘风纪 · 湖南党纪政务处分",
        scope="hunan_local",
        scope_label="湖南双开处分",
        title="湖南建设投资集团有限责任公司原党委书记、董事长蔡典维被“双开”",
        url="https://www.sxfj.gov.cn/shen_cha_diao_cha/dang_ji_zheng_wu_chu_fen/883226807849029.shtml",
        published_date="2026-12-18",
    )
    recs_hn = extract_personnel_by_rules(art_hn, sxfj_src)
    assert recs_hn[0].person_name == "蔡典维"
    assert recs_hn[0].rank_level == "厅局级"
    assert recs_hn[0].meets_threshold is True
    assert classify_personnel_event_kind(headline=art_hn.title)[0] == "双开"

    art_noise = RawArticle(
        source_id="sxfj_zjsc",
        source_name="三湘风纪 · 湖南执纪审查",
        scope="hunan_local",
        scope_label="湖南执纪审查",
        title="2026年11月全省查处违反中央八项规定精神问题情况通报",
        url="https://www.sxfj.gov.cn/example.shtml",
        published_date="2026-12-10",
    )
    assert extract_personnel_by_rules(art_noise, sxfj_src)[0].meets_threshold is False


