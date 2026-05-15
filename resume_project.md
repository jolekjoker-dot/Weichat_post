# AI Agent GitHub 项目抓取与微信公众号自动发布系统

## 基本信息

| 项目 | 说明 |
|------|------|
| **项目名称** | AI Agent GitHub 项目抓取与微信公众号自动发布系统 |
| **角色** | 独立开发者（全栈：系统架构 + 后端工程 + AI 集成 + 自动化） |
| **代码规模** | ~8,000 行 Python（不含第三方依赖与克隆仓库） |
| **核心语言** | Python 3.10+ |
| **运行模式** | 生产级定时任务 / 自然语言交互式 CLI / 单 Agent 独立调试 |

---

## 项目概述

独立设计并实现了一套基于**多智能体协作（Multi-Agent）**与**声明式 DAG 工作流引擎**的全自动内容生产流水线。系统每日自动抓取 GitHub 上 AI Agent 领域的开源项目，通过 LLM 对源码进行深度技术分析，改写为快报风格的微信公众号推文（一段话总结 + 要点提炼），自动生成封面图、摘要卡片图、技术栈图、对比矩阵图等视觉素材，并通过浏览器自动化半自动发布至微信公众平台草稿箱。

实现了从**数据采集 → 代码级深度分析 → 内容生成 → 多媒体素材制作 → 平台发布**的五阶段全链路闭环。

---

## 核心技术架构

### 一、自研声明式工作流引擎（Workflow Engine）

#### 1.1 设计思想

不引入 Airflow / Prefect 等重型框架，基于标准库自研轻量级工作流引擎。核心思路：**YAML 声明式定义依赖关系 → 引擎自动推导执行计划 → 分层并行调度 → 状态持久化支持断点恢复**。

#### 1.2 关键技术实现

- **拓扑排序（Kahn 算法）**：解析 YAML 中的 `depends` 字段构建 DAG，以 BFS 方式维护入度表，检测循环依赖并拒绝执行
- **分层并行调度**：将拓扑序列按"入度为 0 的同层节点"分组，同层无依赖步骤通过 `ThreadPoolExecutor` 并发执行（如 `rewrite` 与 `cover` 同时产出推文和图片）
- **步骤级超时控制**：每个步骤声明独立 `timeout`，超时后自动标记失败并继续执行后续步骤（可选 `retry: {max_attempts, fallback}` 策略）
- **状态持久化与断点恢复**：`WorkflowState` 数据类封装运行 ID、步骤结果、错误堆栈、元数据，每步完成后实时写入 JSON 文件；恢复时自动跳过已完成步骤
- **并行结果安全合并**：并行步骤各自 `deepcopy` 状态副本，执行完成后按策略合并（`step_results` 直接覆盖，`metadata` list 去重 extend）
- **声明式配置驱动**：所有步骤的 ID、依赖、描述、超时、重试策略均在 YAML 中声明，新增步骤无需修改引擎代码
- **DAG 可视化**：引擎提供 `get_graph()` 输出 ASCII 分层流程图，`--dry-run` 预览完整执行计划（标注已完成/待执行/超时值）
- **复用模式**：支持跳过抓取→分析，直接基于已有分析数据重新生成推文和封面

#### 1.3 涉及知识点

> DAG（有向无环图）、拓扑排序、Kahn 算法、分层并行调度、状态机设计模式、JSON Schema 序列化/反序列化、声明式配置驱动、ThreadPoolExecutor 并发控制、超时与重试策略、Deep Copy 状态隔离、增量合并、幂等性设计、工作流可视化

---

### 二、多智能体协作系统（Multi-Agent Architecture）

#### 2.1 Agent 角色设计

系统拆分为 6 个专业化 Agent，每个 Agent 具备独立的 Prompt 配置、LLM 参数、并发策略和输入输出契约：

| Agent | 职责 | 核心技术点 |
|-------|------|-----------|
| `github_scraper` | 并行搜索 GitHub API（最多星 + 最新），每个类别最多 100 个项目 | GitHub REST API v3 / Token 鉴权 / `ThreadPoolExecutor` 并发搜索 / 结构化提取 |
| `translator` | 英文项目描述 → 中文翻译 | LLM 翻译 / 英文检测（ASCII 占比 > 50%）/ 已翻译跳过 / 可配置并发度（`max_workers`） |
| `analyzer` | 克隆仓库 → 文件树扫描 → 关键文件提取 → LLM 深度源码级分析 | Git zip 下载（多 CDN 容错） / 文件系统遍历（`max_depth`/`max_files` 裁剪） / RAG-like 上下文拼接 / 代码级 Prompt 构建 / 下载串行 + 扫描串行 + LLM 并发三级流水 |
| `wechat_rewriter` | 技术分析报告 → 快报风格公众号推文（一段话总结 150-200 字 + 2-3 条要点） | Prompt Engineering（三段式输出结构约束） / 正则解析分析报告为独立项目 / Markdown → 移动端优化 HTML（内联 CSS、640px 宽度） |
| `cover_generator` | HTML → PNG 封面图 + 科技风摘要卡片 + 技术栈标签云 + 项目对比矩阵 | HTML/CSS 设计（暗色主题、渐变光晕、网格背景） / Playwright 无头截图 / 正则解析分析报告提取结构化数据（名称、类型、技术栈、亮点） |
| `wechat_publisher` | 浏览器半自动发布至微信草稿箱 | Playwright 浏览器自动化 / Cookie 持久化 / ProseMirror 编辑器 DOM 操作 / CDP 协议文件拖拽上传 / 原创声明、创作来源、合集自动配置 |

#### 2.2 Agent 独立可调试设计

每个 Agent 均支持独立运行入口（`python -m paperflow.agents.<name>.agent`），便于 Prompt 调优、单步验证和错误排查，无需跑完整流水线。

#### 2.3 涉及知识点

> Multi-Agent Architecture、Agent Role Design、关注点分离（Separation of Concerns）、Agent 独立可测试性、LLM Prompt Engineering（System Prompt / User Prompt 分层、Constraints 约束、Output Structure 输出格式约束）、上下文窗口管理（token 预算裁剪）、正则表达式结构化解析、HTML/CSS 渲染引擎集成

---

### 三、Agent CLI —— 自然语言驱动的智能交互层

#### 3.1 设计思路

在传统 CLI（`--resume`、`--retry-step` 等 12 个命令）之上，构建了一层基于 LLM Function Calling 的自然语言交互接口。用户无需记忆命令，用中文描述意图即可。

#### 3.2 关键技术实现

- **工具注册与发现**：8 个工具函数（`run_full_pipeline`、`resume_pipeline`、`retry_step`、`run_reuse_mode`、`check_environment`、`show_status`、`show_graph`、`dry_run`），每个工具附带 JSON Schema 参数描述供 LLM 理解
- **ReAct-like 决策循环**：`Observe（状态注入 + 用户输入） → Plan（LLM 选择工具 + 参数） → Act（执行工具） → Observe（工具结果反馈）`，最大 5 轮
- **动态上下文注入**：每轮自动注入当前项目状态摘要（已完成步骤、失败步骤、历史错误） + 环境检查结果（API Key、Playwright、配置文件状态），让 LLM 基于真实状态决策
- **分层决策原则**：LLM 先调 `show_status` 了解状态，再根据状态决定调用 `resume` 还是 `full` 或 `retry_step`
- **JSON 容错解析**：支持纯 JSON、```json``` 代码块、嵌入文本中的 JSON 三种格式提取
- **全部工具调用底层复用**：Agent CLI 是薄壳，所有工具最终调用 `main.py` 和 `engine.py`，不重复实现逻辑

#### 3.3 涉及知识点

> LLM Function Calling（Tool Use）、ReAct Agent 模式、工具注册与发现（Tool Registry Pattern）、动态上下文注入、状态驱动的决策（State-Aware Decision Making）、JSON Mode / 结构化输出解析、多轮对话状态管理、自然语言意图识别、Agent 编排（Orchestration）

---

### 四、LLM API 工程化封装

#### 4.1 设计目标

将 translator、analyzer、wechat_rewriter 三个 Agent 中重复的 HTTP 调用逻辑统一为一个共享模块，消除 copy-paste。

#### 4.2 关键技术实现

- **指数退避重试**：`1s → 2s → 4s`（`backoff = 2^(attempt-1) + random jitter`），避免惊群效应
- **错误可重试性分类**：
  - 可重试：HTTP 429（限流）、5xx（服务端错误）、`Timeout`、`ConnectionError`
  - 不可重试：HTTP 401/403 等客户端错误，立即失败
- **统一配置接口**：api_key、base_url、model、max_tokens、temperature、timeout、retry_attempts 均从 Agent 的 `config.json` 读取
- **共享复用**：三个 Agent 共用一个 `call_llm()` 函数，各自传入不同的 `config` 和 `messages`

#### 4.3 涉及知识点

> 指数退避（Exponential Backoff）、Jitter（随机抖动）、重试策略分类（Retryable vs Non-Retryable Errors）、API 限流应对（Rate Limiting）、OpenAI 兼容 API 协议、DRY 原则、HTTP 错误码语义

---

### 五、并行执行优化

#### 5.1 步骤间并行（Inter-Step Parallelism）

工作流引擎自动将同层无依赖步骤并发执行（`ThreadPoolExecutor`），例如 `rewrite` || `cover` 同时产出推文和图片，`report` || `select` 同时生成报告和选择项目。

#### 5.2 步骤内并行（Intra-Step Parallelism）

translator、analyzer、wechat_rewriter 三个 Agent 内部对多项目并发处理，`max_workers` 可配置（默认 4），实测 3-4x 提速：

- translator：ThreadPoolExecutor 并发翻译多项目描述
- analyzer：下载串行（GitHub 限流） + 文件扫描串行（磁盘 I/O） + LLM 分析并发（API 调用）
- wechat_rewriter：ThreadPoolExecutor 并发改写多项目

#### 5.3 涉及知识点

> I/O Bound 并发优化、ThreadPoolExecutor、GIL 特性与 Python 并发模型选择、生产者-消费者模式（下载→扫描→分析流水线）、并发度调优（max_workers 与 API Rate Limit 平衡）

---

### 六、浏览器自动化（Playwright + CDP）

#### 6.1 微信公众号发布自动化

- **Cookie 持久化**：首次扫码登录后保存 Cookie JSON，后续运行自动恢复，过期后提示重新扫码
- **ProseMirror 编辑器操作**：通过 JS evaluate 直接注入 HTML 内容到微信编辑器
- **CDP 协议文件拖拽**：封面图通过 Chrome DevTools Protocol 的 `Input.dispatchDragEvent` 实现拖拽上传，绕过非标准文件选择器
- **UI 自适应**：多层级选择器 fallback（CSS selector → JS evaluate text match → 弹窗 DOM dump 诊断）
- **诊断工具链**：失败时自动 dump 当前 DOM 状态到 JSON 文件供调试

#### 6.2 涉及知识点

> Playwright 浏览器自动化、Chrome DevTools Protocol (CDP)、Cookie-based Session 持久化、ProseMirror 富文本编辑器 DOM 操作、Headless Browser 截图渲染、弹窗交互自动化、页面状态诊断与 Debug 工具

---

### 七、可观测性与运维设计

- **双通道日志**：终端实时输出 + `RotatingFileHandler` 文件持久化（10MB × 3 轮转）
- **前置检查（Preflight）**：启动前自动验证 API Key、pipeline.yaml 格式、output 目录写权限、Playwright 安装状态、Agent config.json 完整性
- **失败通知**：关键步骤失败后写入 `PIPELINE_FAILED.txt` 醒目文件，日志同步 ERROR
- **状态查询**：`--status` 展示各步骤状态与耗时，快速定位瓶颈
- **执行计划预览**：`--dry-run` 展示完整分层执行计划，标注已完成/待执行步骤
- **单步重试**：`--retry-step <step_id>` 仅重试失败步骤，不重跑已成功步骤

---

## 完整技术栈

| 层级 | 技术 | 具体用途 |
|------|------|----------|
| **语言** | Python 3.10+ | 全局，type hints / `dataclass` / `concurrent.futures` / `argparse` / `re` / `zipfile` |
| **工作流引擎** | Kahn 算法 + YAML + `ThreadPoolExecutor` | DAG 拓扑排序 / 分层并行调度 / 声明式定义 / 断点续跑 |
| **LLM 集成** | OpenAI 兼容 API | 翻译、源码深度分析、风格改写、Agent CLI 意图理解与工具选择 |
| **外部 API** | GitHub REST API v3 | 仓库搜索（stars/created 排序）、元数据抓取、Token 鉴权 |
| **浏览器自动化** | Playwright + CDP | 无头截图（封面/卡片）、微信后台半自动发布、ProseMirror DOM 操作 |
| **配置管理** | YAML + python-dotenv | 工作流定义、Agent 配置（Prompt/参数）、密钥管理 |
| **图像处理** | Pillow + NumPy | 图像后期处理与合成 |
| **日志与运维** | `logging` (RotatingFileHandler) | 双通道日志、失败通知、状态持久化 |
| **测试** | Pytest | 单元测试与集成测试 |
| **序列化** | JSON + dataclass | 工作流状态、项目数据库、Cookie 持久化 |

---

## 架构图

### 数据流

```
                          ┌──────────────┐
                          │ pipeline.yaml │  (声明式定义)
                          └──────┬───────┘
                                 │
                                 ▼
┌──────────────────────────────────────────────────────────────┐
│                     WorkflowEngine                            │
│                                                               │
│   Step 1: 拓扑排序 (Kahn) → Step 2: 分层分组 → Step 3: 并行执行  │
│                                                               │
│   ┌─────────┐    ┌──────────────────┐    ┌─────────────┐     │
│   │  scrape  │───▶│  report  │ select │───▶│  translate  │     │
│   │ (GitHub) │    │  (并行)           │    │   (LLM)     │     │
│   └─────────┘    └──────────────────┘    └──────┬──────┘     │
│                                                  │            │
│                                                  ▼            │
│                                            ┌──────────┐      │
│                                            │ analyze  │      │
│                                            │ (LLM+Git)│      │
│                                            └────┬─────┘      │
│                                                 │             │
│                                   ┌─────────────┼────────┐    │
│                                   ▼             ▼        │    │
│                             ┌─────────┐  ┌───────────┐  │    │
│                             │ rewrite │  │   cover    │  │    │
│                             │ (LLM)   │  │ (HTML→PNG) │  │    │
│                             └────┬────┘  └─────┬─────┘  │    │
│                                  └──────┬───────┘        │    │
│                                         ▼                │    │
│                                   ┌──────────┐           │    │
│                                   │ publish  │ (optional)│    │
│                                   │(Playwright)│         │    │
│                                   └──────────┘           │    │
└──────────────────────────────────────────────────────────────┘
                                 │
                                 ▼
                      ┌──────────────────┐
                      │  WorkflowState    │
                      │  (JSON 持久化)     │
                      │  → 断点续跑       │
                      └──────────────────┘
```

### 用户接口层

```
  ┌─ 传统 CLI (main.py) ──── 12 个子命令 (--resume/--retry-step/--dry-run/--status/--graph/...)
  ├─ Agent CLI (cli.py) ──── 自然语言 → ReAct Loop (LLM 选 Tool → 执行 → 反馈)
  └─ 单 Agent 调用 ────────── python -m paperflow.agents.<name>.agent (独立调试)
```

---

## 简历要点（可直接摘取）

**项目**：AI Agent GitHub 项目抓取与微信公众号自动发布系统 | 独立开发 | Python 3.10+

- 设计并实现**声明式 DAG 工作流引擎**，基于 Kahn 拓扑排序算法实现 8 步骤的自动依赖解析与分层并行调度，支持超时控制、步骤级重试、断点恢复和 DAG 可视化
- 构建**多智能体协作系统**，包含 6 个专业化 Agent（数据采集/翻译/代码分析/内容改写/封面生成/浏览器发布），每个 Agent 独立可调试，通过 ThreadPoolExecutor 实现步骤间 + 步骤内双级并发
- 基于 **LLM Function Calling** 实现自然语言驱动的 Agent CLI，采用 ReAct 模式进行意图理解→工具选择→执行反馈的多轮决策循环，自动注入运行时状态上下文
- 封装 **OpenAI 兼容 API 统一调用层**，内置指数退避重试（Jitter 防惊群）、可重试错误分类（429/5xx/Timeout/ConnectionError），消除多 Agent 间重复代码
- 集成 **Playwright + CDP 协议** 实现微信公众号半自动发布，包括 Cookie 持久化、ProseMirror 富文本编辑器 HTML 注入、封面图 CDP 拖拽上传
- 全链路覆盖：**GitHub API 数据采集 → Git 克隆源码级 LLM 分析 → Prompt Engineering 风格改写 → HTML→PNG 多媒体素材生成 → 浏览器自动化平台发布**

**关键词**：DAG 工作流引擎、Kahn 拓扑排序、Multi-Agent 协作、LLM Function Calling、ReAct Agent、指数退避重试、ThreadPoolExecutor 并发、Playwright 浏览器自动化、CDP 协议、Prompt Engineering、声明式配置驱动、断点恢复、状态机
