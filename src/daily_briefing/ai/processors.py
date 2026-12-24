from __future__ import annotations

import re
from typing import Any

from ..config import PersonnelSourceConfig
from ..fetchers.base import RawArticle
from ..storage import PersonnelRecord
from .client import OpenAICompatClient

RANK_ORDER = {
    "正国级": 90,
    "副国级": 85,
    "正部级": 80,
    "副部级": 70,
    "正厅级": 60,
    "副厅级": 50,
    "厅局级": 50,
    "厅级": 50,
    "正处级": 40,
    "副处级": 30,
    "厅处级": 30,
    "处级": 30,
    "科级及以下": 10,
    "待确认": 0,
}

NATIONAL_TOP_KEYWORDS = (
    "国家主席",
    "国家副主席",
    "国务院总理",
    "国务院副总理",
    "国务委员",
    "中共中央总书记",
    "政治局常委",
    "政治局委员",
    "中央书记处书记",
    "全国人大常委会委员长",
    "全国人大常委会副委员长",
    "全国政协主席",
    "全国政协副主席",
    "中央军委主席",
    "中央军委副主席",
    "最高人民法院院长",
    "最高人民检察院检察长",
    "国家监察委员会主任",
    "全国人大常委会决定任免",
)

VICE_MINISTERIAL_KEYWORDS = (
    "省委书记",
    "省委副书记",
    "省委常委",
    "省长",
    "副省长",
    "省人大常委会",
    "省政协主席",
    "省政协副主席",
    "市委书记",  # 仅直辖市/副省级城市，结合上下文判断
    "国务院任免",
    "部长",
    "副部长",
    "正部长级",
    "副部长级",
    "中管干部",
    "省委宣传部部长",
    "省委组织部部长",
    "省委政法委书记",
    "省纪委书记",
    "高级人民法院院长",
    "人民检察院检察长",
    "党组书记",
    "专职副主席",
)

PROVINCIAL_HALL_KEYWORDS = (
    "正厅",
    "副厅",
    "厅长",
    "副厅长",
    "省管干部",
    "省委管理干部",
    "巡视员",
    "地级市",
    "市长",
    "副市长",
    "代市长",
    "市政府党组成员",
    "市人大常委会主任",
    "市政协主席",
    "市纪委书记",
    "市委常委",
    "市委副书记",
)

DIVISION_KEYWORDS = (
    "正处",
    "副处",
    "处长",
    "副处长",
    "调研员",
    "县委书记",
    "县长",
    "区委书记",
    "区长",
    "市委管理干部",
    "市管干部",
    "浏阳",
    "长沙",
    "省政府任免",
    "湖南省人民政府任免",
    "局长",
    "主任",
)

GRASSROOTS_ONLY_KEYWORDS = (
    "街道工委",
    "村级河长",
    "中层干部",
    "股室",
    "社区",
    "镇人民政府关于同意",
    "公开招聘教师",
    "合同制工作人员",
    "拟录用人员",
)


def _rank_score(rank_label: str) -> int:
    for key, score in RANK_ORDER.items():
        if key in (rank_label or ""):
            return score
    return 0


PROVINCES_AND_CITIES = (
    "北京", "上海", "天津", "重庆", "广东", "江苏", "浙江", "山东", "河南", "四川",
    "湖北", "湖南", "河北", "福建", "安徽", "陕西", "辽宁", "江西", "广西", "云南",
    "贵州", "山西", "黑龙江", "吉林", "内蒙古", "新疆", "甘肃", "海南", "宁夏", "青海", "西藏",
    "深圳", "广州", "杭州", "南京", "武汉", "成都", "西安", "沈阳", "大连", "长春", "哈尔滨", "济南", "青岛", "宁波", "厦门",
)

INSTITUTION_PREFIXES = (
    "国务院", "中共", "中央", "全国", "湖南省", "长沙市", "浏阳市",
    "省委", "市委", "省政府", "市政府", "省人大", "市人大", "关于", "新一届", "中国",
)


def _detect_sub_region(article: RawArticle) -> str:
    title = article.title
    combined = f"{title} {article.body_text[:400]}"
    if "浏阳" in combined or article.source_id.startswith("liuyang"):
        return "浏阳市"
    if "长沙" in combined or "changsha" in article.source_id:
        return "长沙市"
    if article.scope == "hunan_local":
        for city in (
            "株洲", "湘潭", "衡阳", "邵阳", "岳阳", "常德", "张家界",
            "益阳", "郴州", "永州", "怀化", "娄底", "湘西",
        ):
            if city in title:
                return f"湖南·{city}"
        return "湖南省级"
    for region in PROVINCES_AND_CITIES:
        if region in title:
            return region
    if "国务院" in title or "中央" in title or "部" in title or article.source_id == "ce_zyrm":
        return "中央/部委"
    return "全国省部级"


STANDARD_RANKS = (
    "正国级",
    "副国级",
    "正部级",
    "副部级",
    "正厅级",
    "副厅级",
    "厅局级",
    "正处级",
    "副处级",
    "处级",
)

MINISTERIAL_FULL_KEYWORDS = (
    "省委书记",
    "市委书记",  # checked with municipality guard
    "省长",
    "省政协主席",
    "省政协党组书记",
    "市政协党组书记",  # checked with municipality guard
    "省人大常委会主任",
)

MUNICIPALITIES = ("北京", "上海", "天津", "重庆")

_POLITBURO_LOCAL_RE = re.compile(
    r"(?:(?:北京|上海|天津|重庆)市委(?:原)?(?:主要负责同志|(?:委员、常委、)?(?<!副)书记))"
    r"|(?:(?:广东|新疆)(?:维吾尔自治区|省)?(?:党委|省委)(?:原)?(?:主要负责同志|(?:委员、常委、)?(?<!副)书记))"
)
_FULL_MINISTERIAL_PATTERNS = (
    re.compile(r"正部长级|正部级"),
    re.compile(r"(?:第二十届|第十九届|二十届|十九届|十八届|十七届)?中央委员(?!会候补)"),
    re.compile(r"全国人大.{1,18}委员会(?:原)?(?:主任委员|副主任委员)"),
    re.compile(r"全国政协(?:原)?常委.{0,18}(?:主任|副主任)"),
    re.compile(
        r"(?:北京|上海|天津|重庆)[^，。；\n]{0,16}?(?:市政府|市政协|市人大常委会|市)(?:原)?(?:(?<!副)市长|(?<!副)主席|党组(?<!副)书记|(?<!副)主任)"
    ),
    re.compile(r"(?:省委|自治区党委)(?:原)?(?:主要负责同志|(?<!副)书记)"),
    re.compile(r"(?<!副)省长|省政协(?:原)?(?:(?<!副)主席|党组(?<!副)书记)|省人大常委会(?:原)?(?<!副)主任"),
    re.compile(r"(?:原)?国家(?:新闻出版)?广电总局(?:原)?(?:党组书记|局长)"),
)

_DISCIPLINE_TITLE_SUFFIX = (
    r"委员长|副委员长|副主任委员|主任委员|副主任|主任|副书记|书记|副省长|省长|"
    r"副市长|市长|副部长|部长|副局长|局长|副厅长|厅长|副主席|主席|副院长|院长|"
    r"副检察长|检察长|副县长|县长|副区长|区长|副州长|州长|常委|委员|一级巡视员|"
    r"二级巡视员|巡视员|纪检组组长|组长|董事长|副总经理|总经理|总会计师|副理事长|"
    r"理事长|总工程师|副总经济师|支队长|副总裁|总裁|副会长|秘书长|会长|助理|调研员"
)

_DISCIPLINE_SPLIT_RE = re.compile(
    r"^(.+?)(涉嫌严重违纪违法.+|严重违纪违法.+|严重职务违法.+|"
    r"接受(?:中央纪委国家监委|国家监委)?(?:纪律)?审查.+|"
    r"接受(?:国家监委)?监察调查.*|被[“\"]?双开[”\"]?.*|被开除党籍.*|被开除公职.*)$"
)
_OBITUARY_RE = re.compile(
    r"^(.{0,36}?)([\u4e00-\u9fa5·]{2,5}?)(?:同志|先生|女士)(?:因病)?(?:逝世|病逝|去世).*$"
)


def classify_personnel_event_kind(
    *,
    headline: str = "",
    title_change: str = "",
    summary: str = "",
    source_id: str = "",
) -> tuple[str, str]:
    """Return (label, css_class) for non-routine events (双开/处分/审查调查/逝世), or ('', '')."""
    primary = f"{headline} {title_change}"
    full = f"{primary} {summary}"
    if "双开" in primary or ("开除党籍" in primary and ("公职" in primary or "军籍" in primary)):
        return "双开", "kind-discipline"
    if any(k in primary for k in ("开除党籍", "开除公职", "开除军籍", "撤职", "罢免", "政务处分", "党纪处分")):
        return "处分", "kind-discipline"
    if any(k in primary for k in ("审查调查", "纪律审查", "监察调查", "涉嫌严重违纪违法", "被查", "落马")):
        return "审查调查", "kind-probe"
    if any(k in primary for k in ("逝世", "病逝", "去世", "讣告")) or source_id == "cpc_obituary":
        return "逝世", "kind-obituary"
    if "双开" in full or ("开除党籍" in full and "开除公职" in full):
        return "双开", "kind-discipline"
    if any(k in full for k in ("开除党籍", "开除公职")):
        return "处分", "kind-discipline"
    if any(k in full for k in ("接受中央纪委国家监委", "纪律审查和监察调查")):
        return "审查调查", "kind-probe"
    if "逝世" in full:
        return "逝世", "kind-obituary"
    return "", ""


_VICE_ROLE_ONLY_RE = re.compile(
    r"副省长|省委副书记|自治区党委(?:原)?副书记|市委(?:原)?副书记|省委常委|市委常委|"
    r"自治区党委(?:原)?常委|省纪委书记|自治区纪委书记|纪律检查委员会书记|"
    r"宣传部(?:原)?部长|组织部(?:原)?部长|统战部(?:原)?部长|政法委(?:原)?书记|省委秘书长|"
    r"副部长|副局长|副市长|政协(?:原)?副主席|人大常委会(?:原)?副主任|副台长|副司令员|副政委|"
    r"政府副主席|自治区政府副主席|副会长|副院长|副总经理|总会计师|纪检组组长"
)


def _match_top_rank(text: str) -> str | None:
    if any(
        k in text
        for k in (
            "国家主席",
            "国务院总理",
            "中共中央总书记",
            "政治局常委",
            "全国人大常委会委员长",
            "全国政协主席",
            "中央军委主席",
        )
    ):
        return "正国级"
    if any(
        k in text
        for k in (
            "国家副主席",
            "国务院副总理",
            "国务委员",
            "政治局委员",
            "中央书记处书记",
            "全国人大常委会副委员长",
            "全国政协副主席",
            "中央军委副主席",
            "最高人民法院院长",
            "最高人民检察院检察长",
            "国家监察委员会主任",
        )
    ) or _POLITBURO_LOCAL_RE.search(text):
        return "副国级"
    if any(pat.search(text) for pat in _FULL_MINISTERIAL_PATTERNS):
        return "正部级"
    return None


def normalize_rank_label(
    rank_level: str,
    *,
    headline: str = "",
    title_change: str = "",
    summary: str = "",
    scope: str = "",
) -> str:
    """Normalize verbose or legacy rank strings into crisp standard Chinese administrative grades."""
    raw = (rank_level or "").strip()
    tc = (title_change or "").strip()

    # 1. Always inspect the individual's own title_change first so multi-person headlines never leak a higher rank onto deputies
    if tc:
        tc_rank = _match_top_rank(tc)
        if tc_rank:
            return tc_rank
        if _VICE_ROLE_ONLY_RE.search(tc):
            # Explicit deputy role in title_change (e.g., 副省长 / 省委副书记 / 省委常委) — do not let headline/body upgrade it
            if raw in ("副部级", "正厅级", "副厅级", "厅局级", "正处级", "副处级", "处级"):
                return raw
            return "副部级" if scope == "national_vice_ministerial" else "厅局级"

    # 2. Fall back to headline + summary for single-subject or vague title_change (e.g., 职务调整 / 审查调查 / 逝世)
    ctx = f"{headline} {tc} {summary}"
    ctx_rank = _match_top_rank(ctx)
    if ctx_rank:
        return ctx_rank

    if raw in STANDARD_RANKS:
        return raw

    # Map verbose/legacy strings cleanly
    if "正国" in raw:
        return "正国级"
    if "副国" in raw:
        return "副国级"
    if "正部" in raw:
        return "正部级"
    if "省部" in raw or "副部" in raw or "中管" in raw:
        return "副部级"
    if "正厅" in raw:
        return "正厅级"
    if "副厅" in raw:
        return "副厅级"
    if "厅" in raw:
        return "厅局级"
    if "正处" in raw:
        return "正处级"
    if "副处" in raw:
        return "副处级"
    if "处" in raw:
        if "省人民政府任免" in ctx or "省政府" in ctx:
            return "厅局级"
        return "处级"

    # Fallback inference from context / scope
    if "全国人民代表大会常务委员会任免" in ctx or "全国人大常委会" in ctx:
        return "副部级"
    if "中央纪委国家监委" in ctx or "中管干部" in ctx:
        return "副部级"
    if "省人民政府任免" in ctx or "省政府最新人事任免" in ctx:
        return "厅局级"
    if scope == "national_vice_ministerial":
        return "副部级"
    if scope == "hunan_local":
        return "厅处级"
    return "待确认"


def _infer_rank_by_rules(article: RawArticle, source: PersonnelSourceConfig) -> tuple[str, bool]:
    body_head = article.body_text[:1200]
    text = f"{article.title}\n{body_head}"
    min_score = _rank_score(source.min_rank)

    if any(kw in article.title for kw in GRASSROOTS_ONLY_KEYWORDS):
        return "科级及以下", False
    if any(kw in article.title for kw in ("八项规定", "典型问题", "问题情况通报")):
        return "待确认", False

    # Highest national leadership (副国级 / 正国级)
    if any(kw in text for kw in NATIONAL_TOP_KEYWORDS) or _POLITBURO_LOCAL_RE.search(text):
        if any(
            k in text
            for k in (
                "国家主席",
                "国务院总理",
                "中共中央总书记",
                "政治局常委",
                "全国人大常委会委员长",
                "全国政协主席",
                "中央军委主席",
            )
        ):
            rank = "正国级"
        else:
            rank = "副国级"
        return rank, _rank_score(rank) >= min_score

    # Dedicated national central-cadre anti-corruption & obituary channels
    if source.id in ("ccdi_zggb_sc", "ccdi_zggb_cf", "cpc_obituary") or "中央纪委国家监委" in article.title:
        rank = normalize_rank_label(
            "副部级",
            headline=article.title,
            summary=body_head,
            scope=source.scope,
        )
        return rank, _rank_score(rank) >= min_score

    # Dedicated Hunan CCDI anti-corruption channels (处级及以上)
    if source.id in ("sxfj_zjsc", "sxfj_djcf"):
        if any(pat.search(text) for pat in _FULL_MINISTERIAL_PATTERNS):
            rank = "正部级"
        elif any(k in text for k in ("省政协原副主席", "省政协副主席", "省人大常委会原副主任", "省人大常委会副主任", "副省长", "省委常委")):
            rank = "副部级"
        elif any(
            k in text
            for k in (
                "厅原", "省司法厅", "省生态环境厅", "省商务厅", "省体育局", "省人民政府办公厅",
                "市委原常委", "市委常委", "市政协原", "市人大常委会原", "原一级巡视员", "一级巡视员",
                "集团有限责任公司原党委书记", "集团原党委书记", "开放大学原党委书记", "农信社", "农村信用社",
            )
        ):
            rank = "厅局级"
        else:
            rank = "处级"
        return rank, _rank_score(rank) >= min_score

    # Source-specific strong signals
    if source.id == "ce_sbj":
        rank = normalize_rank_label("省部级/副部级+", headline=article.title, summary=body_head, scope=source.scope)
        return rank, True
    if source.id == "ce_zyrm" and ("国务院任免" in text or "部" in article.title or "局" in article.title):
        rank = normalize_rank_label("省部级/中管", headline=article.title, summary=body_head, scope=source.scope)
        return rank, True

    if any(kw in text for kw in VICE_MINISTERIAL_KEYWORDS) or any(pat.search(text) for pat in _FULL_MINISTERIAL_PATTERNS):
        # Avoid falsely tagging prefecture-level 市委书记 as vice-ministerial unless deputy-provincial/municipality
        if "市委书记" in article.title and not any(
            city in article.title
            for city in (
                "北京", "上海", "天津", "重庆", "广州", "深圳", "杭州", "南京",
                "武汉", "成都", "西安", "沈阳", "大连", "长春", "哈尔滨", "济南",
                "青岛", "宁波", "厦门", "长沙",
            )
        ):
            rank = "正厅级"
        else:
            rank = normalize_rank_label("副部级及以上", headline=article.title, summary=body_head, scope=source.scope)
        return rank, _rank_score(rank) >= min_score

    if any(kw in text for kw in PROVINCIAL_HALL_KEYWORDS):
        rank = "厅局级"
        return rank, _rank_score(rank) >= min_score

    if any(kw in text for kw in DIVISION_KEYWORDS):
        rank = normalize_rank_label("处级及以上", headline=article.title, summary=body_head, scope=source.scope)
        return rank, _rank_score(rank) >= min_score

    # If from a dedicated Hunan/Liuyang official portal with 任免/公示, keep as 厅处级
    if source.scope == "hunan_local" and any(k in article.title for k in ("任免", "任前公示", "干部调整")):
        return normalize_rank_label("待确认", headline=article.title, scope=source.scope), True

    return "待确认", min_score <= 0


def _extract_person_and_change(title: str) -> tuple[str, str]:
    """Heuristically split Chinese headlines for appointments, anti-corruption, expulsions, and obituaries."""
    # 1. Anti-corruption / disciplinary investigation / expulsion headlines
    dm = _DISCIPLINE_SPLIT_RE.match(title)
    if dm:
        prefix = dm.group(1).strip()
        action = dm.group(2).strip()
        # Clean concise action label
        if "被“双开”" in action or '被"双开"' in action or "被双开" in action:
            action_short = "被“双开”"
        elif "开除党籍和公职" in action:
            action_short = "严重违纪违法被开除党籍和公职"
        elif "开除党籍军籍" in action:
            action_short = "严重违纪违法被开除党籍军籍"
        elif "开除党籍" in action:
            action_short = "严重违纪违法被开除党籍"
        elif "开除公职" in action:
            action_short = "严重职务违法被开除公职"
        elif "纪律审查和监察调查" in action:
            action_short = "接受纪律审查和监察调查"
        elif "审查调查" in action:
            action_short = "接受审查调查"
        elif "监察调查" in action:
            action_short = "接受监察调查"
        else:
            action_short = action[:40]

        # Pure name prefix (e.g. "陈吉宁", "张又侠、刘振立")
        if re.fullmatch(r"[\u4e00-\u9fa5·、]{2,11}", prefix) and not any(
            tok in prefix for tok in ("省", "市", "委", "局", "厅", "部", "院", "集团", "公司")
        ):
            return prefix, action_short

        # "<role_title><person_name>" (e.g. "十四届全国人大社会建设委员会副主任委员沈晓明")
        role_m = re.match(
            rf"^(.+(?:{_DISCIPLINE_TITLE_SUFFIX}))([\u4e00-\u9fa5·]{{2,4}})$",
            prefix,
        )
        if role_m:
            role_part = role_m.group(1).strip("，、 ")
            name_part = role_m.group(2).strip()
            return name_part, f"{role_part}，{action_short}"
        return "详见公告", title

    # 2. Official obituary headlines (e.g. "刘国光同志逝世", "董建华先生逝世")
    om = _OBITUARY_RE.match(title)
    if om:
        role_prefix = om.group(1).strip("，、 ")
        name_part = om.group(2).strip()
        if not any(tok in name_part for tok in ("中央", "市委", "省委", "政府", "全国")):
            change_txt = f"{role_prefix}，因病逝世" if role_prefix else "逝世"
            return name_part, change_txt

    # 3. Standard appointment / removal headlines
    if any(title.startswith(prefix) for prefix in INSTITUTION_PREFIXES):
        return "详见公告", title
    m = re.match(r"^([\u4e00-\u9fa5·、，]{2,14}?)(?:同志)?(任|出任|兼任|调任|当选|辞去|拟任|免去)(.+)$", title)
    if m:
        candidate = m.group(1).strip("、，")
        if any(tok in candidate for tok in ("政府", "人民", "委员会", "组织部", "常委会", "国务院")):
            return "详见公告", title
        return candidate, f"{m.group(2)}{m.group(3)}".strip()
    return "详见公告", title


def _clean_rule_summary(raw_text: str, fallback: str) -> str:
    if not raw_text:
        return fallback
    cleaned = re.sub(r"\s+", " ", raw_text).strip()
    cleaned = re.split(r"[（(]\s*责任编辑|责任编辑[:：]|国务院组成部门\s+外交部", cleaned)[0].strip()
    return cleaned[:140] if cleaned else fallback


def extract_personnel_by_rules(
    article: RawArticle,
    source: PersonnelSourceConfig,
) -> list[PersonnelRecord]:
    """Deterministic zero-cost parser used when AI is disabled or as a safety fallback."""
    rank_label, meets = _infer_rank_by_rules(article, source)
    person, change = _extract_person_and_change(article.title)
    sub_region = _detect_sub_region(article)
    summary = _clean_rule_summary(article.body_text, article.title)

    return [
        PersonnelRecord(
            scope=source.scope,
            scope_label=source.scope_label,
            sub_region=sub_region,
            published_date=article.published_date,
            person_name=person,
            organization=sub_region,
            title_change=change[:90],
            rank_level=rank_label,
            meets_threshold=meets,
            headline=article.title,
            summary=summary,
            source_id=source.id,
            source_name=source.name,
            url=article.url,
            extracted_by="rule",
            raw_snippet=article.body_text[:400] or article.snippet[:400],
        )
    ]


PERSONNEL_SYSTEM_PROMPT = """你是一位严谨的政务人事信息结构化抽取助手。
请只根据提供的标题与正文，抽取明确的党政军领导干部人事变动信息，严禁编造正文未出现的人名或职务。
变动类型涵盖以下四类：
1. 常规职务任免、选举当选、拟任公示、辞职免职及高层职务调整（如「某某市委主要负责同志职务调整」）
2. 纪检监察审查调查（涉嫌严重违纪违法接受审查调查、被查）
3. 党纪政务处分（被“双开”、开除党籍、开除公职、开除党籍军籍、撤职、罢免等）
4. 副部级及以上（含离退休）党政军领导干部逝世/讣告

输出必须是严格的 JSON 对象，格式如下：
{
  "events": [
    {
      "person_name": "姓名（若单篇公告涉及超过3人且为批量任免，可写'多人任免（如张三、李四等）'）",
      "organization": "涉及地区或单位（如'中央/国务院'、'上海市'、'湖南省'、'长沙市'、'浏阳市'）",
      "title_change": "具体职务与变动结果（40字以内，反腐/逝世须保留原关键职务并注明'接受审查调查'/'被双开'/'开除党籍'/'因病逝世'）",
      "rank_level": "正国级|副国级|正部级|副部级|正厅级|副厅级|正处级|副处级|科级及以下|待确认",
      "meets_threshold": true,
      "sub_region": "中央/国家领导|中央/部委|外省|湖南省级|长沙市|浏阳市|湖南其他市州",
      "published_date": "YYYY-MM-DD 或 null",
      "summary": "一句客观摘要（55字以内）"
    }
  ]
}
行政级别判定要点：
- 正国级：国家主席、国务院总理、中央政治局常委、全国人大常委会委员长、全国政协主席、中央军委主席等。
- 副国级：中央政治局委员（含北京/上海/天津/重庆市委书记及广东/新疆省委书记）、国务院副总理、国务委员、全国人大副委员长、全国政协副主席、中央军委副主席、两高院长等。
- 正部级：各省省委书记/省长/省人大主任/省政协主席、直辖市市长/政协主席、部委部长、中央委员、全国人大专门委员会主任/副主任委员、正部长级离退休干部等。
- 副部级：省委常委/副省长/省人大副主任/省政协副主席、部委副部长、中管干部、副部长级离退休干部等。
注意：当监控门槛为「副部级及以上」时，必须涵盖副部级、正部级、副国级直至正国级的全部高层变动。
如果文章属于违反中央八项规定精神典型问题集体通报、公务员招聘、考试录用、培训动态、无更新说明等非个人职务/状态变动内容，返回 {"events": []}。"""


def extract_personnel_with_ai(
    article: RawArticle,
    source: PersonnelSourceConfig,
    client: OpenAICompatClient,
) -> list[PersonnelRecord]:
    """Use a single LLM JSON call to extract structured personnel records and rank filtering."""
    if not client.enabled or source.ai_mode != "ai_personnel":
        return extract_personnel_by_rules(article, source)

    body = (article.body_text or article.snippet or article.title)[:2800]
    user_prompt = (
        f"监控范围：{source.scope_label}（最低关注级别：{source.min_rank}及以上）\n"
        f"来源站点：{source.name}\n"
        f"文章标题：{article.title}\n"
        f"抓取到的日期线索：{article.published_date or '未知'}\n"
        f"文章正文：\n{body}\n\n"
        f"请抽取其中明确的人事任免、反腐审查、双开处分或高层讣告记录，并判断每条记录是否达到「{source.min_rank}及以上」门槛（meets_threshold）。"
    )

    try:
        data = client.chat_json(
            system_prompt=PERSONNEL_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            max_tokens=900,
        )
        raw_events = data.get("events", [])
        if not isinstance(raw_events, list):
            raise ValueError("'events' is not a list")
        records: list[PersonnelRecord] = []
        min_score = _rank_score(source.min_rank)
        for ev in raw_events[:5]:
            if not isinstance(ev, dict):
                continue
            raw_rank = str(ev.get("rank_level") or "待确认").strip()
            t_change = str(ev.get("title_change") or article.title).strip()[:100]
            summary_txt = str(ev.get("summary") or article.title).strip()[:160]
            rank_summary = f"{summary_txt} {body[:600]}" if len(raw_events) == 1 else summary_txt
            rank = (
                normalize_rank_label(
                    raw_rank,
                    headline=article.title,
                    title_change=t_change,
                    summary=rank_summary,
                    scope=source.scope,
                )
                if raw_rank != "科级及以下"
                else "科级及以下"
            )
            ai_meets = bool(ev.get("meets_threshold", False))
            # Guardrail: trust explicit rank score if clearly below threshold
            score = _rank_score(rank)
            meets = ai_meets if score == 0 else (score >= min_score)
            pub_date = ev.get("published_date")
            if isinstance(pub_date, str) and not re.match(r"^20\d{2}-\d{2}-\d{2}$", pub_date):
                pub_date = article.published_date
            records.append(
                PersonnelRecord(
                    scope=source.scope,
                    scope_label=source.scope_label,
                    sub_region=str(ev.get("sub_region") or _detect_sub_region(article)).strip(),
                    published_date=pub_date or article.published_date,
                    person_name=str(ev.get("person_name") or "详见公告").strip(),
                    organization=str(ev.get("organization") or source.scope_label).strip(),
                    title_change=t_change,
                    rank_level=rank,
                    meets_threshold=meets,
                    headline=article.title,
                    summary=summary_txt,
                    source_id=source.id,
                    source_name=source.name,
                    url=article.url,
                    extracted_by="ai",
                    raw_snippet=body[:400],
                )
            )
        return records
    except Exception:
        # Fail-soft to deterministic rule parser so the daily briefing never loses coverage
        return extract_personnel_by_rules(article, source)


METRIC_EXTRACT_SYSTEM_PROMPT = """你是一个精准的数值抽取器。请严格依据给定文本提取目标指标的数值，不要猜测。
返回严格 JSON：
{
  "value": 123.45,
  "unit": "单位或空字符串",
  "quote": "包含该数值的原文短句（30字内）",
  "confidence": "high|medium|low"
}
如果文本中找不到该数值，返回 {"value": null, "unit": "", "quote": "", "confidence": "low"}。"""


def extract_metric_with_ai(
    client: OpenAICompatClient,
    *,
    metric_name: str,
    instruction: str,
    text: str,
    min_value: float | None = None,
    max_value: float | None = None,
) -> tuple[float | None, str, str]:
    """Structured JSON metric extraction with type & range guardrails."""
    if not client.enabled:
        return None, "", "AI_API_KEY not configured for ai_extract"
    user_prompt = (
        f"目标指标：{metric_name}\n"
        f"抽取说明：{instruction or '提取该指标的最新数值'}\n"
        f"网页文本：\n{text[:3500]}"
    )
    try:
        res: dict[str, Any] = client.chat_json(
            system_prompt=METRIC_EXTRACT_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            max_tokens=250,
        )
        raw_val = res.get("value")
        if raw_val is None:
            return None, "", "LLM returned null value"
        val = float(raw_val)
        if min_value is not None and val < min_value:
            return None, "", f"Extracted value {val} < min_value {min_value}"
        if max_value is not None and val > max_value:
            return None, "", f"Extracted value {val} > max_value {max_value}"
        quote = str(res.get("quote") or "")[:120]
        return val, quote, ""
    except Exception as exc:
        return None, "", f"AI metric extraction failed: {exc}"
