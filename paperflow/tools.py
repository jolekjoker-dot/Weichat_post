"""Agent CLI 工具集：8 个工具的定义与执行绑定。

每个工具包装 main.py 中已有的函数，添加 JSON Schema 描述供 LLM 理解。
所有现有代码完全不动。
"""

from __future__ import annotations

import io
import json
import os
import sys
import datetime
import logging

from paperflow.state import WorkflowState
from paperflow.engine import WorkflowEngine
from paperflow.preflight import check as preflight_check

logger = logging.getLogger("tools")

PAPERFLOW_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(PAPERFLOW_DIR)
STATE_PATH = os.path.normpath(os.path.join(PROJECT_ROOT, "output", "workflow_state.json"))
PIPELINE_PATH = os.path.normpath(os.path.join(PROJECT_ROOT, "pipeline.yaml"))


# ============================================================
# 工具包装函数（捕获输出，返回结构化结果）
# ============================================================

def _capture_stdout(fn, *args, **kwargs) -> str:
    """捕获 fn 的 print/stdout 输出为字符串"""
    buf = io.StringIO()
    old = sys.stdout
    sys.stdout = buf
    try:
        fn(*args, **kwargs)
    finally:
        sys.stdout = old
    return buf.getvalue()


def _full_pipeline() -> str:
    """执行完整 7 步流程"""
    from paperflow.main import _FULL_HANDLERS, _get_logger

    state = WorkflowState(
        timestamp=datetime.datetime.now().strftime("%Y-%m-%d"),
        mode="full",
    )
    engine = WorkflowEngine(PIPELINE_PATH)
    state = engine.run(_FULL_HANDLERS, state)
    state.save(STATE_PATH)

    lines = ["完整流程执行完毕。"]
    for sid, sr in state.step_results.items():
        icon = "+" if sr.status == "success" else "!"
        lines.append(f"  [{icon}] {sid}: {sr.status}")
    if state.errors:
        lines.append(f"  失败: {len(state.errors)} 个错误")
        for e in state.errors:
            lines.append(f"    - [{e['step_id']}] {e['message']}")
    return "\n".join(lines)


def _resume_pipeline() -> str:
    """从断点继续执行"""
    from paperflow.main import _FULL_HANDLERS

    saved = WorkflowState.load(STATE_PATH)
    if not saved:
        return "未找到断点文件。请先运行一次完整流程（run_full_pipeline）。"

    already = saved.completed_steps
    if all(saved.step_results.get(s["id"]) and saved.step_results[s["id"]].status == "success"
           for s in WorkflowEngine(PIPELINE_PATH).steps):
        return f"所有步骤已在 {saved.timestamp} 完成，无需继续。"

    saved.timestamp = datetime.datetime.now().strftime("%Y-%m-%d")
    engine = WorkflowEngine(PIPELINE_PATH)
    state = engine.run(_FULL_HANDLERS, saved)
    state.save(STATE_PATH)

    lines = ["断点续跑完成。"]
    for sid, sr in state.step_results.items():
        icon = "+" if sr.status == "success" else "!"
        lines.append(f"  [{icon}] {sid}: {sr.status}")
    return "\n".join(lines)


def _retry_step(step_id: str) -> str:
    """重试单个失败步骤"""
    from paperflow.main import _FULL_HANDLERS, _get_logger

    saved = WorkflowState.load(STATE_PATH)
    if not saved:
        return "未找到状态文件，请先运行一次完整流程。"

    if step_id not in saved.step_results:
        return f"步骤 '{step_id}' 不存在。可用步骤: {', '.join(saved.step_results.keys())}"

    sr = saved.step_results[step_id]
    if sr.status == "success":
        return f"步骤 '{step_id}' 上次已成功，无需重试。"

    if sr.status != "failed":
        return f"步骤 '{step_id}' 状态为 '{sr.status}'，不是 'failed'。"

    saved.step_results.pop(step_id, None)
    saved.errors = [e for e in saved.errors if e.get("step_id") != step_id]
    saved.timestamp = datetime.datetime.now().strftime("%Y-%m-%d")

    engine = WorkflowEngine(PIPELINE_PATH)
    state = engine.run(_FULL_HANDLERS, saved)
    state.save(STATE_PATH)

    if state.is_step_done(step_id):
        return f"步骤 '{step_id}' 重试成功。"
    return f"步骤 '{step_id}' 重试后仍然失败。"


def _reuse_mode() -> str:
    """复用上次分析报告"""
    from paperflow.main import run_reuse_mode, _get_logger

    state = WorkflowState(
        timestamp=datetime.datetime.now().strftime("%Y-%m-%d"),
        mode="reuse",
    )
    state = run_reuse_mode(state)
    state.save(STATE_PATH)

    if state.errors:
        return f"复用模式失败: {state.errors}"
    return "复用模式完成。已基于上次分析报告生成推文和封面图。"


def _check_env() -> str:
    """前置检查"""
    report = preflight_check()
    ok = sum(1 for r in report.results if r.passed)
    total = len(report.results)
    lines = [f"前置检查: {ok}/{total} 通过"]
    for r in report.results:
        icon = "+" if r.passed else "!"
        lines.append(f"  [{icon}] {r.name}: {r.detail}")
        if r.fix:
            lines.append(f"       修复: {r.fix}")
    return "\n".join(lines)


def _show_status() -> str:
    """查看运行状态"""
    saved = WorkflowState.load(STATE_PATH)
    if not saved:
        return "尚未有过运行记录。"

    lines = [
        f"运行ID: {saved.run_id}",
        f"日期: {saved.timestamp}",
        f"模式: {saved.mode}",
        f"已完成: {len(saved.completed_steps)} 步骤",
    ]
    for sid, sr in saved.step_results.items():
        icon = "+" if sr.status == "success" else "!"
        lines.append(f"  [{icon}] {sid}: {sr.status}")
    if saved.errors:
        lines.append(f"错误 ({len(saved.errors)}):")
        for e in saved.errors:
            lines.append(f"  - [{e['step_id']}] {e['message']}")
    return "\n".join(lines)


def _show_graph() -> str:
    """打印 DAG 流程图"""
    engine = WorkflowEngine(PIPELINE_PATH)
    return engine.pipeline_name + "\n" + engine.get_graph()


def _dry_run() -> str:
    """预览执行计划"""
    engine = WorkflowEngine(PIPELINE_PATH)
    layers = engine._group_into_layers(engine.steps)
    saved = WorkflowState.load(STATE_PATH)

    lines = [f"Pipeline: {engine.pipeline_name} ({len(engine.steps)} 步骤, {len(layers)} 层)"]
    for i, layer in enumerate(layers):
        for step in layer:
            sid = step["id"]
            done = saved and saved.is_step_done(sid)
            mark = " [已完成]" if done else " [待执行]"
            timeout = f" (timeout={step['timeout']}s)" if step.get("timeout") else ""
            lines.append(f"  Layer{i + 1}: {sid:12s} {step.get('description', '')}{timeout}{mark}")
    return "\n".join(lines)


# ============================================================
# 工具注册表
# ============================================================

TOOLS = [
    {
        "name": "run_full_pipeline",
        "description": "执行完整的 7 步流程：抓取 → 报告 → 选择 → 翻译 → 分析 → 改写 → 封面。首次运行或想重新跑全套时使用。",
        "parameters": {},
        "handler": _full_pipeline,
    },
    {
        "name": "resume_pipeline",
        "description": "从上次中断的步骤继续执行。如果之前某步失败或中断，用这个接续跑。",
        "parameters": {},
        "handler": _resume_pipeline,
    },
    {
        "name": "retry_step",
        "description": "重试单个失败的步骤。当某步骤因 API 限流或网络波动失败时使用。",
        "parameters": {
            "step_id": {
                "type": "string",
                "description": "要重试的步骤名，如 scrape / analyze / rewrite / cover",
            }
        },
        "handler": lambda **kw: _retry_step(kw.get("step_id", "")),
    },
    {
        "name": "run_reuse_mode",
        "description": "复用上次分析报告，跳过抓取→分析步骤，直接改写推文和生成封面。适用于已有分析报告、只想换一种风格出推文的场景。",
        "parameters": {},
        "handler": _reuse_mode,
    },
    {
        "name": "check_environment",
        "description": "运行前置检查：验证 API Key、目录权限、Playwright、配置文件是否就绪。",
        "parameters": {},
        "handler": _check_env,
    },
    {
        "name": "show_status",
        "description": "查看上次运行状态：哪些步骤已完成、哪些失败、耗时如何。",
        "parameters": {},
        "handler": _show_status,
    },
    {
        "name": "show_graph",
        "description": "打印工作流 DAG 分层图，展示 7 个步骤的依赖关系和并行层级。",
        "parameters": {},
        "handler": _show_graph,
    },
    {
        "name": "dry_run",
        "description": "预览执行计划（不真正执行）：展示每层有哪些步骤、是否已完成、timeout 值。",
        "parameters": {},
        "handler": _dry_run,
    },
]

TOOL_MAP: dict[str, dict] = {t["name"]: t for t in TOOLS}


def build_tools_prompt() -> str:
    """构建 LLM system prompt 中的工具列表部分"""
    lines = ["## 可用工具"]
    for i, t in enumerate(TOOLS, 1):
        lines.append(f"\n{i}. **{t['name']}** — {t['description']}")
        if t.get("parameters"):
            for pname, pinfo in t["parameters"].items():
                lines.append(f"   - `{pname}` ({pinfo['type']}): {pinfo['description']}")
    return "\n".join(lines)
