"""Tools 单元测试"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from dotenv import load_dotenv
load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), ".env"))

from paperflow.tools import TOOLS, TOOL_MAP, build_tools_prompt
from paperflow.tools import _show_status, _show_graph, _check_env, _dry_run


def test_tool_registry():
    assert len(TOOLS) == 8
    tool_names = [t["name"] for t in TOOLS]
    assert "run_full_pipeline" in tool_names
    assert "resume_pipeline" in tool_names
    assert "retry_step" in tool_names
    assert "run_reuse_mode" in tool_names
    assert "check_environment" in tool_names
    assert "show_status" in tool_names
    assert "show_graph" in tool_names
    assert "dry_run" in tool_names

    # 所有工具都有 handler
    for t in TOOLS:
        assert callable(t["handler"]), f"{t['name']} 的 handler 不可调用"


def test_tool_map():
    assert len(TOOL_MAP) == 8
    for name, tool in TOOL_MAP.items():
        assert tool["name"] == name


def test_build_tools_prompt():
    prompt = build_tools_prompt()
    assert "可用工具" in prompt
    for t in TOOLS:
        assert t["name"] in prompt


def test_show_status():
    result = _show_status()
    assert isinstance(result, str)
    assert len(result) > 0


def test_show_graph():
    result = _show_graph()
    assert "scrape" in result


def test_check_env():
    result = _check_env()
    assert "前置检查" in result or "+" in result or "!" in result


def test_dry_run():
    result = _dry_run()
    assert "Pipeline" in result


def test_non_destructive_handlers():
    """非破坏性工具（不触发实际 pipeline 执行）"""
    safe_tools = ["show_status", "show_graph", "check_environment", "dry_run"]
    for name in safe_tools:
        tool = TOOL_MAP[name]
        result = tool["handler"]()
        assert isinstance(result, str)
        assert len(result) > 0