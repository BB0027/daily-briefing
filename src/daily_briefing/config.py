from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv


@dataclass(slots=True)
class SiteConfig:
    title: str = "每日简报 · Daily Briefing"
    subtitle: str = "全球核心指数 · AI 焦点股价 · 政务人事追踪"
    timezone: str = "Asia/Shanghai"
    up_color: str = "red"  # "red" (A-share红涨绿跌) or "green" (国际绿涨红跌)
    theme: str = "swiss"  # swiss | broadsheet | obsidian | zen_ink
    trend_days: int = 30
    long_trend_years: int = 1
    personnel_lookback_days: int = 14
    archive_limit: int = 90


@dataclass(slots=True)
class AIConfig:
    base_url: str = "https://api.deepseek.com/v1"
    api_key: str = ""
    model: str = "deepseek-flash"
    timeout_seconds: int = 45
    max_articles_per_source: int = 8
    temperature: float = 0.1
    reasoning_effort: str | None = None

    @property
    def enabled(self) -> bool:
        return bool(self.api_key and self.base_url and self.model)


@dataclass(slots=True)
class MarketItemConfig:
    id: str
    name: str
    symbol: str
    market_tag: str = ""
    currency: str = ""
    unit: str = ""
    fallback_symbols: list[str] = field(default_factory=list)
    tencent_symbol: str | None = None
    akshare_index: str | None = None
    color: str = ""
    is_index: bool = False
    note: str = ""


@dataclass(slots=True)
class TimelineEventConfig:
    date: str
    label: str
    description: str = ""
    highlight: bool = False
    groups: list[str] = field(default_factory=list)


@dataclass(slots=True)
class ZoomWindowConfig:
    id: str
    title: str
    event_date: str
    event_label: str = ""
    subtitle: str = ""
    item_ids: list[str] = field(default_factory=list)


@dataclass(slots=True)
class SubGroupConfig:
    id: str
    name: str
    color: str = ""
    item_ids: list[str] = field(default_factory=list)


@dataclass(slots=True)
class MarketGroupConfig:
    id: str
    name: str
    description: str = ""
    note: str = ""
    items: list[MarketItemConfig] = field(default_factory=list)
    timeline_events: list[TimelineEventConfig] = field(default_factory=list)
    zoom_windows: list[ZoomWindowConfig] = field(default_factory=list)
    sub_groups: list[SubGroupConfig] = field(default_factory=list)
    sector_index_title: str = ""


@dataclass(slots=True)
class MacroItemConfig:
    id: str
    name: str
    provider: str
    frequency: str = "月度"
    unit: str = "%"
    delta_unit: str = "pp"  # "bp" (interest rates) or "pp" (YoY %)
    color: str = ""
    category_tag: str = ""
    source_note: str = ""
    enabled: bool = True


@dataclass(slots=True)
class MacroGroupConfig:
    id: str
    name: str
    description: str = ""
    loupe_mode: str = "solo_1y"  # "30d" or "solo_1y"
    show_zero_line: bool = True
    items: list[MacroItemConfig] = field(default_factory=list)


@dataclass(slots=True)
class CustomMetricConfig:
    id: str
    name: str
    group_id: str = "custom"
    group_name: str = "自定义追踪指标"
    url: str = ""
    fetcher: str = "web"  # "web" or "playwright"
    fallback_playwright: bool = True
    mode: str = "direct"  # "direct" (regex/css) or "ai_extract"
    selector: str = ""
    regex: str = r"([-+]?\d[\d,]*(?:\.\d+)?)"
    ai_instruction: str = ""
    unit: str = ""
    currency: str = ""
    min_value: float | None = None
    max_value: float | None = None
    wait_selector: str | None = None
    enabled: bool = True


@dataclass(slots=True)
class PersonnelSourceConfig:
    id: str
    name: str
    scope: str  # national_vice_ministerial | hunan_provincial | changsha | liuyang
    scope_label: str
    url: str
    fetcher: str = "web"  # "web" or "playwright"
    fallback_playwright: bool = True
    link_selector: str = "a"
    wait_selector: str | None = None
    include_keywords: list[str] = field(default_factory=list)
    exclude_keywords: list[str] = field(default_factory=list)
    region_keywords: list[str] = field(default_factory=list)
    min_rank: str = "处级"
    fetch_detail: bool = True
    ai_mode: str = "ai_personnel"  # "ai_personnel" or "rule_only"
    max_items: int = 10
    encoding: str | None = None
    fetch_interval_days: int = 1
    enabled: bool = True


@dataclass(slots=True)
class AppConfig:
    project_root: Path
    config_path: Path
    db_path: Path
    dist_dir: Path
    templates_dir: Path
    site: SiteConfig
    ai: AIConfig
    market_groups: list[MarketGroupConfig]
    macro_groups: list[MacroGroupConfig]
    custom_metrics: list[CustomMetricConfig]
    personnel_sources: list[PersonnelSourceConfig]
    personnel_scopes: dict[str, dict[str, str]]


def load_config(
    config_path: str | Path | None = None,
    project_root: str | Path | None = None,
) -> AppConfig:
    """Load YAML configuration and merge environment variables (.env + process env)."""
    root = Path(project_root) if project_root else Path.cwd()
    load_dotenv(root / ".env", override=False)

    cfg_file = Path(config_path) if config_path else root / "config" / "sources.yaml"
    if not cfg_file.is_absolute():
        cfg_file = root / cfg_file

    with cfg_file.open("r", encoding="utf-8") as f:
        raw: dict[str, Any] = yaml.safe_load(f) or {}

    site_raw = raw.get("site", {})
    site = SiteConfig(
        title=site_raw.get("title", SiteConfig.title),
        subtitle=site_raw.get("subtitle", SiteConfig.subtitle),
        timezone=os.getenv("BRIEFING_TIMEZONE") or site_raw.get("timezone", SiteConfig.timezone),
        up_color=site_raw.get("up_color", SiteConfig.up_color),
        theme=site_raw.get("theme", SiteConfig.theme),
        trend_days=int(site_raw.get("trend_days", SiteConfig.trend_days)),
        long_trend_years=int(site_raw.get("long_trend_years", SiteConfig.long_trend_years)),
        personnel_lookback_days=int(
            site_raw.get("personnel_lookback_days", SiteConfig.personnel_lookback_days)
        ),
        archive_limit=int(site_raw.get("archive_limit", SiteConfig.archive_limit)),
    )

    ai_raw = raw.get("ai", {})
    base_url_env = ai_raw.get("base_url_env", "AI_BASE_URL")
    api_key_env = ai_raw.get("api_key_env", "AI_API_KEY")
    model_env = ai_raw.get("model_env", "AI_MODEL")
    ai = AIConfig(
        base_url=(
            os.getenv(base_url_env)
            or ai_raw.get("default_base_url", AIConfig.base_url)
        ).rstrip("/"),
        api_key=(os.getenv(api_key_env) or "").strip(),
        model=(os.getenv(model_env) or ai_raw.get("default_model", AIConfig.model)).strip(),
        timeout_seconds=int(ai_raw.get("timeout_seconds", AIConfig.timeout_seconds)),
        max_articles_per_source=int(
            ai_raw.get("max_articles_per_source", AIConfig.max_articles_per_source)
        ),
        temperature=float(ai_raw.get("temperature", AIConfig.temperature)),
        reasoning_effort=os.getenv("AI_REASONING_EFFORT") or ai_raw.get("reasoning_effort"),
    )

    market_groups: list[MarketGroupConfig] = []
    for g in raw.get("markets", []):
        items = [
            MarketItemConfig(
                id=item["id"],
                name=item["name"],
                symbol=item["symbol"],
                market_tag=item.get("market_tag", ""),
                currency=item.get("currency", ""),
                unit=item.get("unit", ""),
                fallback_symbols=list(item.get("fallback_symbols", [])),
                tencent_symbol=item.get("tencent_symbol"),
                akshare_index=item.get("akshare_index"),
                color=item.get("color", ""),
                is_index=bool(item.get("is_index", False)),
                note=item.get("note", ""),
            )
            for item in g.get("items", [])
        ]
        timeline_events = [
            TimelineEventConfig(
                date=str(ev["date"]),
                label=str(ev["label"]),
                description=str(ev.get("description", "")),
                highlight=bool(ev.get("highlight", False)),
                groups=[str(x) for x in ev.get("groups", [])],
            )
            for ev in g.get("timeline_events", [])
        ]
        zoom_windows = [
            ZoomWindowConfig(
                id=str(zw["id"]),
                title=str(zw["title"]),
                event_date=str(zw["event_date"]),
                event_label=str(zw.get("event_label", "")),
                subtitle=str(zw.get("subtitle", "")),
                item_ids=[str(x) for x in zw.get("item_ids", [])],
            )
            for zw in g.get("zoom_windows", [])
        ]
        sub_groups = [
            SubGroupConfig(
                id=str(sg["id"]),
                name=str(sg["name"]),
                color=str(sg.get("color", "")),
                item_ids=[str(x) for x in sg.get("item_ids", [])],
            )
            for sg in g.get("sub_groups", [])
        ]
        market_groups.append(
            MarketGroupConfig(
                id=g["id"],
                name=g["name"],
                description=g.get("description", ""),
                note=g.get("note", ""),
                items=items,
                timeline_events=timeline_events,
                zoom_windows=zoom_windows,
                sub_groups=sub_groups,
                sector_index_title=str(g.get("sector_index_title", "")),
            )
        )

    macro_groups: list[MacroGroupConfig] = []
    for mg in raw.get("macro", []):
        m_items = [
            MacroItemConfig(
                id=item["id"],
                name=item["name"],
                provider=item["provider"],
                frequency=item.get("frequency", "月度"),
                unit=item.get("unit", "%"),
                delta_unit=item.get("delta_unit", "pp"),
                color=item.get("color", ""),
                category_tag=item.get("category_tag", ""),
                source_note=item.get("source_note", ""),
                enabled=bool(item.get("enabled", True)),
            )
            for item in mg.get("items", [])
        ]
        macro_groups.append(
            MacroGroupConfig(
                id=mg["id"],
                name=mg["name"],
                description=mg.get("description", ""),
                loupe_mode=mg.get("loupe_mode", "solo_1y"),
                show_zero_line=bool(mg.get("show_zero_line", True)),
                items=m_items,
            )
        )

    custom_metrics = [
        CustomMetricConfig(
            id=cm["id"],
            name=cm["name"],
            group_id=cm.get("group_id", "custom"),
            group_name=cm.get("group_name", "自定义追踪指标"),
            url=cm["url"],
            fetcher=cm.get("fetcher", "web"),
            fallback_playwright=bool(cm.get("fallback_playwright", True)),
            mode=cm.get("mode", "direct"),
            selector=cm.get("selector", ""),
            regex=cm.get("regex", r"([-+]?\d[\d,]*(?:\.\d+)?)"),
            ai_instruction=cm.get("ai_instruction", ""),
            unit=cm.get("unit", ""),
            currency=cm.get("currency", ""),
            min_value=cm.get("min_value"),
            max_value=cm.get("max_value"),
            wait_selector=cm.get("wait_selector"),
            enabled=bool(cm.get("enabled", True)),
        )
        for cm in raw.get("custom_metrics", [])
    ]

    personnel_scopes = raw.get(
        "personnel_scopes",
        {
            "national_vice_ministerial": {
                "title": "全国副部级及以上职位变动",
                "description": "聚合中经网省部级/中央任免与人民网组织人事频道，按行政级别筛选并去重",
            },
            "hunan_local": {
                "title": "湖南处级及以上职位变动（含长沙市、浏阳市）",
                "description": "覆盖湖南省级任免、省委组织部红星网、红网政务，以及长沙市与浏阳市公开任免信息",
            },
        },
    )

    personnel_sources = [
        PersonnelSourceConfig(
            id=ps["id"],
            name=ps["name"],
            scope=ps["scope"],
            scope_label=ps.get("scope_label", ps["scope"]),
            url=ps["url"],
            fetcher=ps.get("fetcher", "web"),
            fallback_playwright=bool(ps.get("fallback_playwright", True)),
            link_selector=ps.get("link_selector", "a"),
            wait_selector=ps.get("wait_selector"),
            include_keywords=list(ps.get("include_keywords", [])),
            exclude_keywords=list(ps.get("exclude_keywords", [])),
            region_keywords=list(ps.get("region_keywords", [])),
            min_rank=ps.get("min_rank", "处级"),
            fetch_detail=bool(ps.get("fetch_detail", True)),
            ai_mode=ps.get("ai_mode", "ai_personnel"),
            max_items=int(ps.get("max_items", 10)),
            encoding=ps.get("encoding"),
            fetch_interval_days=max(1, int(ps.get("fetch_interval_days", 1))),
            enabled=bool(ps.get("enabled", True)),
        )
        for ps in raw.get("personnel_sources", [])
    ]

    paths_raw = raw.get("paths", {})
    db_path = root / paths_raw.get("db_path", "data/briefing.db")
    dist_dir = root / paths_raw.get("dist_dir", "dist")
    templates_dir = root / paths_raw.get("templates_dir", "templates")

    return AppConfig(
        project_root=root,
        config_path=cfg_file,
        db_path=db_path,
        dist_dir=dist_dir,
        templates_dir=templates_dir,
        site=site,
        ai=ai,
        market_groups=market_groups,
        macro_groups=macro_groups,
        custom_metrics=custom_metrics,
        personnel_sources=personnel_sources,
        personnel_scopes=personnel_scopes,
    )
