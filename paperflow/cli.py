"""Agent CLI — 自然语言入口。

用法:
    python -m paperflow.cli                         # 交互模式
    python -m paperflow.cli "从断点继续"              # 单次模式
    python -m paperflow.cli "analyze 失败了帮我重试"   # 单次模式

LLM 理解用户意图 → 选择工具 → 执行 → 反馈结果。
所有工具调用底层复用 main.py 和 engine.py，不改动现有代码。
"""

from __future__ import annotations

import json
import os
import re
import sys
import logging
from logging.handlers import RotatingFileHandler
import datetime

from dotenv import load_dotenv

load_dotenv()

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from paperflow.agents.llm_utils import call_llm
from paperflow.state import WorkflowState
from paperflow.tools import TOOLS, TOOL_MAP, build_tools_prompt
from paperflow.preflight import check as preflight_check

logger = logging.getLogger("agent_cli")

PAPERFLOW_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(PAPERFLOW_DIR)
STATE_PATH = os.path.normpath(os.path.join(PROJECT_ROOT, "output", "workflow_state.json"))


# ============================================================
# 状态摘要
# ============================================================

def _build_state_summary() -> str:
    """构建当前项目状态的摘要，注入到 LLM 上下文中"""
    saved = WorkflowState.load(STATE_PATH)

    lines = ["## 当前项目状态"]

    if not saved:
        lines.append("- 尚无运行记录，首次使用请执行完整流程")
        return "\n".join(lines)

    lines.append(f"- 上次运行: {saved.timestamp} (ID: {saved.run_id})")
    lines.append(f"- 模式: {saved.mode}")

    done = saved.completed_steps
    failed = [sid for sid, sr in saved.step_results.items() if sr.status == "failed"]
    pending = [sid for sid, sr in saved.step_results.items() if sr.status not in ("success", "failed")]
    all_steps = list(saved.step_results.keys())

    if done:
        lines.append(f"- 已完成: {', '.join(done)}")
    if failed:
        lines.append(f"- 失败: {', '.join(failed)}")
        for fid in failed:
            sr = saved.step_results[fid]
            lines.append(f"  - {fid}: {sr.error or '未知错误'}")
    if pending:
        lines.append(f"- 其他: {', '.join(pending)}")

    if saved.errors:
        lines.append(f"- 历史错误 ({len(saved.errors)} 条):")
        for e in saved.errors[-5:]:
            lines.append(f"  - [{e.get('step_id', '?')}] {e.get('message', '')}")

    return "\n".join(lines)


def _build_preflight_summary() -> str:
    """构建前置检查摘要"""
    report = preflight_check()
    ok = sum(1 for r in report.results if r.passed)
    total = len(report.results)
    lines = ["## 环境状态"]
    lines.append(f"- 前置检查: {ok}/{total} 通过")
    for r in report.failures:
        lines.append(f"  - ! {r.name}: {r.detail}")
    return "\n".join(lines)


# ============================================================
# Agent 核心循环
# ============================================================

def _build_system_prompt() -> str:
    return f"""你是一个 AI Agent GitHub 项目抓取系统的智能助手。你的任务是根据用户的自然语言输入，选择合适的工具执行操作。

{_build_state_summary()}

{_build_preflight_summary()}

{build_tools_prompt()}

## 响应格式

你必须严格按以下 JSON 格式回复（只输出 JSON，不要输出其他内容）：

### 调用工具时：
{{"action": "tool_call", "tool": "<工具名>", "params": {{}}}}

### 任务完成时（向用户汇报结果）：
{{"action": "done", "message": "<自然语言回复>"}}

### 需要用户澄清时：
{{"action": "clarify", "question": "<你的问题>"}}

## 决策原则

1. 先调用 show_status 了解当前状态，再决定做什么
2. 如果已有断点（有已完成步骤），优先建议 resume_pipeline 而非 run_full_pipeline
3. 如果用户说"继续"或"从断点跑"，直接用 resume_pipeline
4. 如果某步骤失败且状态中显示是 API 限流，建议 retry_step
5. 用户说"重试分析"或"重试某步"时，先用 show_status 确认该步骤确实是 failed，再 retry_step
6. 完成任务后用 action: done 回复用户
7. 不要连续调用多个工具而不汇报中间结果，每次最多调用一个工具
8. 回复用中文"""


def _extract_json(text: str) -> dict | None:
    """从 LLM 回复中提取 JSON 对象"""
    # 尝试直接解析
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # 尝试从 ```json ... ``` 代码块中提取
    match = re.search(r'```(?:json)?\s*\n?(.*?)\n?```', text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(1).strip())
        except json.JSONDecodeError:
            pass

    # 尝试从文本中匹配 { ... }
    match = re.search(r'\{[^{}]*"action"[^{}]*\}', text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(0))
        except json.JSONDecodeError:
            pass

    return None


def _get_agent_config() -> dict:
    """获取 agent 的 LLM 配置（复用 translator 的 API 端点）"""
    import json as _json
    config_path = os.path.join(PAPERFLOW_DIR, "agents", "translator", "config.json")
    with open(config_path, "r", encoding="utf-8") as f:
        cfg = _json.load(f)

    api_key = os.getenv("OPENAI_API_KEY") or cfg.get("config", {}).get("api_key", "")
    cfg["config"]["api_key"] = api_key
    cfg["config"]["temperature"] = 0.1  # agent 决策需要确定性
    cfg["config"]["max_tokens"] = 800
    return cfg


def _execute_tool(tool_name: str, params: dict) -> str:
    """执行工具并返回结果"""
    logger.info("[Agent] 调用工具: %s(%s)", tool_name, json.dumps(params, ensure_ascii=False))

    tool = TOOL_MAP.get(tool_name)
    if not tool:
        available = ", ".join(TOOL_MAP.keys())
        return f"未知工具 '{tool_name}'。可用工具: {available}"

    try:
        handler = tool["handler"]
        if params:
            result = handler(**params)
        else:
            result = handler()
        logger.info("[Agent] 工具结果: %s...", str(result)[:120])
        return str(result)
    except Exception as e:
        logger.error("[Agent] 工具异常: %s: %s", type(e).__name__, e)
        return f"工具执行失败: {type(e).__name__}: {e}"


def agent_run(user_input: str, max_turns: int = 5) -> str:
    """执行一轮 agent 对话。

    Args:
        user_input: 用户的自然语言输入
        max_turns: 最大 LLM 交互轮数（防止无限循环）

    Returns:
        给用户的自然语言回复
    """
    config = _get_agent_config()
    system_prompt = _build_system_prompt()

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_input},
    ]

    for turn in range(max_turns):
        try:
            response = call_llm(messages, config, logger)
        except Exception as e:
            logger.error("[Agent] LLM 调用失败: %s", e)
            return f"抱歉，助手服务暂时不可用: {e}"

        action = _extract_json(response)
        if not action:
            logger.warning("[Agent] 无法解析 LLM 回复: %s", response[:200])
            # 宽容处理：如果解析失败，将回复作为最终消息
            return response.strip()

        action_type = action.get("action", "")

        if action_type == "done":
            return action.get("message", "操作完成")

        elif action_type == "clarify":
            return action.get("question", "需要更多信息，请重新描述你的需求。")

        elif action_type == "tool_call":
            tool_name = action.get("tool", "")
            params = action.get("params", {})

            print(f"\n  [Agent] 调用工具: {tool_name}")
            tool_result = _execute_tool(tool_name, params)

            # 将工具调用和结果加入对话历史
            messages.append({"role": "assistant", "content": response})
            messages.append({
                "role": "user",
                "content": f"工具 `{tool_name}` 的执行结果：\n\n{tool_result}\n\n请根据结果决定下一步。"
            })

        else:
            logger.warning("[Agent] 未知 action 类型: %s", action_type)
            return response.strip()

    return "操作已超过最大轮数，请重新描述需求或手动执行。"


# ============================================================
# 入口
# ============================================================

def _setup_logging():
    log_path = os.path.normpath(os.path.join(PROJECT_ROOT, "output", "pipeline.log"))
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)-5s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=[
            RotatingFileHandler(log_path, encoding="utf-8", maxBytes=10*1024*1024, backupCount=3),
            logging.StreamHandler(),
        ],
    )


def main():
    _setup_logging()

    # 单次模式：从命令行参数读取
    if len(sys.argv) > 1:
        user_input = " ".join(sys.argv[1:])
        print()
        result = agent_run(user_input)
        print(f"\n{result}\n")
        return

    # 交互模式
    print()
    print("=" * 55)
    print("  AI Agent GitHub 项目抓取系统 — Agent CLI")
    print("=" * 55)

    saved = WorkflowState.load(STATE_PATH)
    if saved and saved.completed_steps:
        print(f"  上次运行: {saved.timestamp}")
        done = ", ".join(saved.completed_steps)
        failed = [sid for sid, sr in saved.step_results.items() if sr.status == "failed"]
        print(f"  已完成: {done}")
        if failed:
            print(f"  失败: {', '.join(failed)}")
    else:
        print("  尚无运行记录。首次使用请说'跑完整流程'。")

    print()
    print("  输入自然语言指令，或输入 /help 查看示例")
    print("  输入 /quit 退出")
    print("=" * 55)
    print()

    while True:
        try:
            user_input = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n再见。")
            break

        if not user_input:
            continue

        if user_input.lower() in ("/quit", "/exit", "/q"):
            print("再见。")
            break

        if user_input.lower() in ("/help", "/h"):
            print("""
  示例指令：
    "跑完整流程"                    完整 7 步
    "从断点继续"                    接续上次中断
    "检查环境"                      前置检查
    "看看上次运行状态"               查看状态
    "analyze 那步重试"              重试失败步骤
    "用上次报告直接出推文"           复用模式
    "先检查环境，没问题就跑完整流程"  多步骤（agent 会分步执行）
""")
            continue

        print()
        result = agent_run(user_input)
        print(f"\n{result}\n")


if __name__ == "__main__":
    main()
