# AI Agent GitHub 项目抓取系统

自动抓取 GitHub 上 AI Agent 相关项目，LLM 深度分析后改写成快报风格的微信公众号推文（每项目一段话总结），并生成项目摘要卡片图。

## 工作流

```
scrape           GitHub 项目抓取（最多星 + 最新）
  ├── report     生成完整项目列表 Markdown 报告
  └── select     按轮换逻辑选择今日待分析项目
        └── translate  翻译英文描述为中文
              └── analyze   下载源码 + LLM 深度分析
                    ├── rewrite  改写为快报风格推文（一段话总结 + 要点，Markdown + HTML）
                    ├── cover    生成封面图 + 项目摘要卡片图（PNG）
                    └── publish  浏览器半自动发布到微信草稿箱（可选）
```

- 7 个步骤声明在 [pipeline.yaml](pipeline.yaml)，引擎自动分层并行执行
- 同层级互不依赖的步骤（report || select、rewrite || cover）自动并发
- Agent 内多项目并发翻译/分析/改写（ThreadPoolExecutor，3-4x 提速）
- LLM API 调用内置指数退避重试（1s → 2s → 4s）
- 每步完成后自动持久化状态，支持断点续跑

## 项目结构

```
wechat_paper1/
├── paperflow/                  # 所有 Python 代码
│   ├── __init__.py
│   ├── main.py                 # 传统 CLI 入口
│   ├── cli.py                  # Agent CLI 入口（自然语言接口）
│   ├── engine.py               # 工作流引擎（拓扑排序 + 分层并行 + 断点续跑）
│   ├── tools.py                # 工具定义（Agent CLI 调用的 8 个工具）
│   ├── state.py                # 工作流状态容器
│   ├── preflight.py            # 前置检查（API Key / 目录 / Playwright / config）
│   └── agents/                 # 5 个子 agent + 共享工具
│       ├── llm_utils.py        # 指数退避重试 + 统一 LLM 调用
│       ├── github_scraper/     # GitHub API 项目抓取（并行搜索）
│       ├── translator/         # 英文描述 → 中文翻译（LLM，并发）
│       ├── analyzer/           # 源码下载 + 深度分析（LLM，并发）
│       ├── wechat_rewriter/    # 分析报告 → 快报风格推文（LLM，并发）
│       ├── cover_generator/    # HTML → PNG 封面图 + 摘要卡片
│       └── wechat_publisher/   # 浏览器半自动发布到微信草稿箱
├── pipeline.yaml               # 声明式工作流定义
├── .env / .env.example         # API Key 配置
├── .gitignore
├── requirements.txt
├── README.md
├── output/                     # 项目数据库 + 报告 + 日志
├── analysis/                   # 深度分析报告
├── articles/                   # 公众号推文（Markdown + HTML）
└── covers/                     # 封面图 + 项目摘要卡片图（PNG）
```

## 环境配置

### 1. 安装依赖

```bash
pip install -r requirements.txt
playwright install chromium
```

### 2. 配置 API Key

```bash
cp .env.example .env
# 编辑 .env 填入真实的 API Key
```

`.env` 内容：

```env
OPENAI_API_KEY=你的API-Key
GITHUB_TOKEN=     # 可选，提高 GitHub API 速率限制
```

## 运行方式

### 正常模式（完整 7 步流程）

```bash
python -m paperflow.main
```

### 复用模式（跳过抓取→分析，直接基于上次报告改写+生成封面）

```bash
python -m paperflow.main --reuse
```

### 断点续跑（从上次中断的步骤继续）

```bash
python -m paperflow.main --resume
```

适用场景：analyzer 正在下载大仓库时网络中断，无需重跑前面 4 步。

### 查询命令

```bash
python -m paperflow.main --check          # 前置检查（API Key / 目录 / Playwright / config）
python -m paperflow.main --status         # 查看上次运行状态（各步骤耗时）
python -m paperflow.main --graph          # 打印 DAG 分层流程图
python -m paperflow.main --dry-run        # 预览执行计划（不真正执行）
python -m paperflow.main --fresh          # 重置所有项目，从第一个重新开始
```

### 重试失败步骤

```bash
python -m paperflow.main --retry-step analyze   # 单独重试 analyze 步骤
```

需先有一次完整运行（生成状态文件）。仅对状态为 `failed` 的步骤有效。

### Agent CLI（自然语言入口）

无需记命令，用自然语言描述意图：

```bash
# 单次模式
python -m paperflow.cli "从断点继续"
python -m paperflow.cli "analyze 失败了帮我重试"
python -m paperflow.cli "检查环境是否就绪"
python -m paperflow.cli "预览执行计划"

# 交互模式（多轮对话）
python -m paperflow.cli
> 看看上次运行状态
> analyze 重试一下
> /quit
```

Agent CLI 内部流程：

```
用户自然语言 → LLM 理解意图 → 选择工具 → 执行 → 反馈结果
                                   ↑ 可多轮循环
```

8 个可用工具定义在 [paperflow/tools.py](paperflow/tools.py)：`run_full_pipeline`、`resume_pipeline`、`retry_step`、`run_reuse_mode`、`check_environment`、`show_status`、`show_graph`、`dry_run`。LLM 根据当前状态自主决策调用哪个。

传统 CLI（`python -m paperflow.main --resume`）仍然可用，适合脚本和定时任务。

### 单独验证某个步骤

每个 Agent 都可以独立运行，便于调试和验证：

```bash
# 步骤 1：仅抓取 GitHub 项目
python -m paperflow.agents.github_scraper.agent
# 输入：无（从 config.json 读取关键词）
# 输出：agents/github_scraper/scraped_data.json

# 步骤 4：仅翻译项目描述
python -m paperflow.agents.translator.agent [scraped_data.json]
# 输入：scraped_data.json（默认 github_scraper 的输出）
# 输出：output/translated_data.json

# 步骤 5：仅下载并分析项目
python -m paperflow.agents.analyzer.agent
# 输入：output/project_database.json（取前 2 个未分析项目）
# 输出：analysis/<日期>/ 目录下的分析报告

# 步骤 6：仅改写分析报告为推文
python -m paperflow.agents.wechat_rewriter.agent
# 输入：analysis/ 下最新的分析报告
# 输出：articles/<日期>/ 目录下的 Markdown + HTML 推文

# 步骤 7：仅生成封面图和摘要卡片
python -m paperflow.agents.cover_generator.agent
# 输入：analysis/ 下最新的分析报告
# 输出：covers/<日期>/ 目录下的封面图 + 摘要卡片 PNG
```

**验证流程示例**（修改了 analyzer 的 prompt 后只想测试分析→改写→封面）：

```bash
python -m paperflow.agents.analyzer.agent      # 1. 重分析
python -m paperflow.agents.wechat_rewriter.agent  # 2. 重改写
python -m paperflow.agents.cover_generator.agent  # 3. 重生图
python -m paperflow.agents.wechat_publisher.agent  # 4. 发布到微信草稿箱
```

### 发布到微信草稿箱（浏览器半自动）

需安装 pyperclip：

```bash
pip install pyperclip
```

首次使用或 Cookie 过期时，需要人工扫码登录：

```bash
python -m paperflow.agents.wechat_publisher.agent

# 或指定文章和封面
python -m paperflow.agents.wechat_publisher.agent \
    --article articles/2026-05-09/2026-05-09_most_starred_wechat_article.html \
    --cover covers/2026-05-09/cover_most_starred.png
```

流程：打开浏览器 → 扫码登录（仅首次）→ 自动完成以下操作：

- 标题：「每日三分钟之最受关注的项目 05月09日」或「每日三分钟之最新发布的项目 05月09日」（根据文章分类自动选择）
- 作者：「小J学agent」
- 原创声明：自动开启
- 创作来源：「个人看法，仅供参考」
- 合集：自动加入「一段话看懂最新关注的项目」或「一段话看懂最新涌现的项目」
- 逐段粘贴正文 + 插入卡片图 → 上传封面 → 保存草稿

配置在 [paperflow/agents/wechat_publisher/config.json](paperflow/agents/wechat_publisher/config.json) 中修改。

也可以在完整 pipeline 中自动执行（publish 步骤依赖 rewrite + cover，需 `pipeline.yaml` 中未标记 `optional: false`）。

### 调整并发数

在对应 agent 的 `config.json` 中添加 `max_workers` 字段（默认 4）：

```json
{
    "config": {
        "max_workers": 6
    }
}
```

`translator` / `analyzer` / `wechat_rewriter` 均支持。每个 worker 一个 LLM 连接，值越大越快但 API 限流风险越高。

## 日志

运行日志同时输出到终端和 `output/pipeline.log`，格式：

```
2026-05-08 21:12:09 [INFO ] github_scraper: 开始搜索关键词: AI agent
2026-05-08 21:12:15 [INFO ] github_scraper: 完成: 100 个最多星项目, 100 个最新项目
```

## 产出文件

运行完成后在以下目录查看结果：

| 目录 | 内容 |
|------|------|
| `output/2026-05-08/` | 项目列表报告 + 数据库 + 日志 |
| `analysis/2026-05-08/` | 深度分析报告（Markdown） |
| `articles/2026-05-08/` | 公众号推文（Markdown + HTML） |
| `covers/2026-05-08/` | 封面图（most_starred / newest）+ 各项目摘要卡片图（PNG） |
