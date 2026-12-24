# 每日简报 · Daily Briefing

配置驱动的自动化每日简报项目，基于 **Python 3.12 + SQLite + Playwright + OpenAI 兼容 API + 零 JS 内联 SVG 静态页**，由 **GitHub Actions** 每日定时构建并发布到 **GitHub Pages**。

## 核心特性

1. **核心指数·黄金 & 焦点个股（`direct` 零 AI 模式，1 年主图 + 悬停 30 日绝对价格放大镜）**：
   - 美股 / A 股 / 港股八大核心指数与国际/国内黄金同轴对比
   - AI 算力、存储芯片（长鑫科技、SK 海力士、美光、英特尔）与生态龙头同台对比，展示 1 年高低区间、相对基准强弱（RS）与统一美元市值
2. **宏观「三板斧」（央行 / 财政部 / 中国货币网 / 东财全A季报直连，1 年绝对刻度）**：
   - **宏观 · 货币利率**：DR007 (`FDR007`)、10Y 国债收益率、2Y 国债收益率（日度，`bp` 变动）
   - **宏观 · 信用与财政**：社融存量同比、新增社融 12M 滚动同比、企业中长期贷款同比、政府债存量同比、广义财政支出同比（月度，`pp` 变动）
   - **宏观 · 实体与物价**：大宗商品价格指数 BPI 同比、海关出口同比、社零消费同比、全A非金融同口径 Capex 同比、全A非金融职工薪酬支出同比
3. **三层网页采集与政务人事变动筛选（确定性流水线 + DeepSeek 单步结构化）**：
   - 覆盖 **全国副部级及以上（直至正国级）** 与 **湖南 / 长沙 / 浏阳（处级及以上）**，自动归一化行政级别标签、今日展开 / 往期折叠。
4. **单文件 SQLite 持久化 (`data/briefing.db`) + 纯 HTML/SVG（零 JS）**：
   - 采用 Git 友好的 `DELETE` 日志模式，按 `(metric_id, date)` 幂等覆盖、季报自动缓存；纯 CSS `:has()` 悬停高亮与动态切换，无任何外部 CDN 或 JavaScript 依赖。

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
