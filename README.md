# 每日简报 · Daily Briefing

配置驱动的自动化每日简报项目，基于 **Python 3.12 + SQLite + Playwright + OpenAI 兼容 API + 零 JS 内联 SVG 静态页**，由 **GitHub Actions** 每日定时构建并发布到 **GitHub Pages**。

## 核心特性

1. **金融数值追踪（`direct` 零 AI 模式）**：
   - 美股 / 港股 / A 股标志性指数：`^GSPC`、`^IXIC`、`^DJI`、`^HSI`、`HSTECH.HK`、`000001.SS`、`000300.SS`、`399006.SZ`
   - AI 核心巨头：`NVDA`、`ANT`（Anthropic）、`MSFT`（微软 Azure）、`GOOGL`
   - OpenAI Voyager 计划上市合作方：`AMD`、`SHOP`、`DDOG`、`7261.T`（马自达）
   - 首次运行自动回填近 30 个交易日收盘价，支持红涨绿跌 / 绿涨红跌切换。
2. **三层网页采集（内置 Playwright 兜底）**：
   - 优先轻量 `httpx + BeautifulSoup4 + trafilatura`，遇反爬（如 HTTP 418/403 或 JS 动态页）自动切换 **Playwright 无头 Chromium**。
   - 单数据源独立容错，任一政务网站在海外节点超时均不阻塞简报生成，状态区清晰汇报。
3. **政务人事变动筛选（确定性流水线 + 可选单步 LLM）**：
   - 覆盖 **全国副部级及以上**（中经网省部级/中央任免、人民网人事）与 **湖南处级及以上（含长沙市、浏阳市）**（湖南省政府人事任免、红星网、红网政务/长沙站、长沙晚报网、中经网地方人事湖南过滤、浏阳市政府网）。
   - 配置 `AI_API_KEY` 后使用 OpenAI 兼容协议做 JSON Schema 结构化抽取与级别过滤；未配置 Key 时自动降级为确定性规则提取。
4. **单文件 SQLite 持久化 (`data/briefing.db`)**：
   - 采用 Git 友好的 `DELETE` 日志模式，按 `(metric_id, date)` 幂等覆盖、人事事件按哈希去重，便于随时用 SQL 做统计分析。
5. **纯 HTML + 内联 SVG（零 JS，兼顾邮件推送）**：
   - 生成 `dist/index.html`（最新一期）、`dist/archive/YYYY-MM-DD.html`（历史日刊）和 `dist/archive/index.html`（归档列表），无任何外部 CDN 或 JavaScript 依赖。

---

## 本地快速运行

```bash
# 1. 创建环境并安装依赖
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e ".[dev]"

# 2. 安装 Playwright Chromium（用于动态渲染或反爬页面）
.venv/bin/playwright install chromium

# 3. （可选）配置 OpenAI 兼容 AI 接口（DeepSeek / 通义千问 / OpenAI / Gemini 等）
cp .env.example .env
# 编辑 .env 填入 AI_BASE_URL / AI_API_KEY / AI_MODEL

# 4. 运行每日采集并生成静态 HTML 简报
.venv/bin/daily-briefing run

# 其他常用命令
.venv/bin/daily-briefing run --no-ai            # 纯规则模式，不调 AI
.venv/bin/daily-briefing run --skip-playwright  # 跳过无头浏览器，极速调试
.venv/bin/daily-briefing render                 # 仅根据现有 SQLite 重新渲染 HTML
.venv/bin/daily-briefing stats                  # 查看 SQLite 数据统计
```

生成后的页面位于 `dist/index.html`，直接用浏览器打开即可查看。

---

## GitHub Actions + GitHub Pages 自动部署

1. 将本目录推送到你的 **Public** GitHub 仓库。
2. 在仓库 `Settings -> Pages` 中，将 **Source** 设置为 **GitHub Actions**。
3. （可选）在 `Settings -> Secrets and variables -> Actions` 中添加以下 Secrets 以启用 AI 结构化抽取：
   - `AI_API_KEY`：你的大模型 API Key
   - `AI_BASE_URL`：例如 `https://api.deepseek.com/v1`（不填默认 DeepSeek）
   - `AI_MODEL`：例如 `deepseek-flash`（对应 DeepSeek-V4.1-Flash）
4. 定时任务默认每天 **北京时间 07:20**（UTC `23:20`）自动运行，也可在 `Actions -> Daily Briefing Build & Deploy` 中点击 **Run workflow** 手动触发。

---

## 目录结构

```text
daily-briefing/
├── config/sources.yaml           # 全部指数、股票、自定义指标与人事信源配置
├── data/briefing.db              # 单文件 SQLite 历史库（Actions 自动提交更新）
├── src/daily_briefing/
│   ├── config.py                 # 配置加载与环境变量合并
│   ├── storage.py                # SQLite Schema、幂等写入与历史趋势查询
│   ├── fetchers/
│   │   ├── market.py             # yfinance 行情与 30 日历史回填
│   │   ├── web.py                # httpx + BS4 + trafilatura 采集与编码处理
│   │   └── browser.py            # Playwright 无头 Chromium 管理器
│   ├── ai/
│   │   ├── client.py             # 统一 OpenAI 兼容客户端
│   │   └── processors.py         # 结构化人事/数值抽取与离线规则兜底
│   ├── charts/svg.py             # 纯 Python 内联 SVG 迷你图与 30 日折线图
│   ├── renderer/html.py          # Jinja2 静态站与归档页构建
│   ├── pipeline.py               # 端到端编排
│   └── cli.py                    # 命令行入口
├── templates/                    # 零 JS HTML 模板
├── tests/                        # pytest 单元测试
└── .github/workflows/daily-briefing.yml
```

---

## 常用 SQLite 查询示例

```bash
# 查看近 5 天英伟达收盘与涨跌幅
sqlite3 data/briefing.db "SELECT date, value, change_pct FROM metric_values WHERE metric_id='nvda' ORDER BY date DESC LIMIT 5;"

# 查看最近收录的湖南/长沙/浏阳人事变动
sqlite3 data/briefing.db "SELECT published_date, sub_region, rank_level, headline FROM personnel_events WHERE scope='hunan_local' ORDER BY published_date DESC LIMIT 15;"
```
