"""前置检查：运行 pipeline 前验证环境是否就绪。

用法：
    python preflight.py           # 独立运行
    from preflight import check    # 在 main.py 中调用
"""

from __future__ import annotations

import json
import os
import sys
import logging
from dataclasses import dataclass, field

import yaml

logger = logging.getLogger("preflight")

PAPERFLOW_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(PAPERFLOW_DIR)
PIPELINE_PATH = os.path.join(PROJECT_ROOT, "pipeline.yaml")


@dataclass
class CheckResult:
    passed: bool
    name: str
    detail: str = ""
    fix: str = ""


@dataclass
class PreflightReport:
    results: list[CheckResult] = field(default_factory=list)

    @property
    def all_ok(self) -> bool:
        return all(r.passed for r in self.results)

    @property
    def failures(self) -> list[CheckResult]:
        return [r for r in self.results if not r.passed]

    def add(self, name: str, passed: bool, detail: str = "", fix: str = ""):
        self.results.append(CheckResult(name=name, passed=passed, detail=detail, fix=fix))


def _check_env_key(report: PreflightReport):
    key = os.getenv("OPENAI_API_KEY") or os.getenv("TRANSLATE_API_KEY")
    if key:
        mask = key[:8] + "..." if len(key) > 8 else "***"
        report.add("OPENAI_API_KEY", True, f"已配置 ({mask})")
    else:
        report.add("OPENAI_API_KEY", False,
                   "未找到 OPENAI_API_KEY",
                   "在 .env 文件中添加: OPENAI_API_KEY=你的Key")


def _check_pipeline(report: PreflightReport):
    if not os.path.exists(PIPELINE_PATH):
        report.add("pipeline.yaml", False, "文件不存在", "请确保 pipeline.yaml 在项目根目录")
        return
    try:
        with open(PIPELINE_PATH, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
        steps = data.get("pipeline", {}).get("steps", [])
        if not steps:
            report.add("pipeline.yaml", False, "未定义任何步骤")
            return
        report.add("pipeline.yaml", True, f"格式正确，{len(steps)} 个步骤")
    except yaml.YAMLError as e:
        report.add("pipeline.yaml", False, f"YAML 解析错误: {e}")


def _check_output_dir(report: PreflightReport):
    output = os.path.join(PROJECT_ROOT, "output")
    try:
        os.makedirs(output, exist_ok=True)
        test_file = os.path.join(output, ".write_test")
        with open(test_file, "w") as f:
            f.write("test")
        os.remove(test_file)
        report.add("output/ 目录可写", True)
    except Exception as e:
        report.add("output/ 目录可写", False, str(e))


def _check_playwright(report: PreflightReport):
    try:
        from playwright.sync_api import sync_playwright
        report.add("Playwright Chromium", True, "已安装")
    except ImportError:
        report.add("Playwright Chromium", False,
                   "未安装 playwright",
                   "pip install playwright && playwright install chromium")


def _check_agent_configs(report: PreflightReport):
    agents_dir = os.path.join(PAPERFLOW_DIR, "agents")
    agent_names = ["github_scraper", "translator", "analyzer", "wechat_rewriter", "cover_generator"]
    all_ok = True
    for name in agent_names:
        config_path = os.path.join(agents_dir, name, "config.json")
        if not os.path.exists(config_path):
            report.add(f"config: {name}", False, "config.json 不存在")
            all_ok = False
            continue
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                json.load(f)
        except json.JSONDecodeError as e:
            report.add(f"config: {name}", False, f"JSON 解析错误: {e}")
            all_ok = False
    if all_ok:
        report.add("所有 Agent config.json", True, "全部存在且格式正确")


def check() -> PreflightReport:
    report = PreflightReport()
    _check_env_key(report)
    _check_pipeline(report)
    _check_output_dir(report)
    _check_playwright(report)
    _check_agent_configs(report)
    return report


def print_report(report: PreflightReport):
    print()
    print("=" * 55)
    print("  前置检查报告")
    print("=" * 55)
    for r in report.results:
        icon = "[OK]" if r.passed else "[FAIL]"
        print(f"  {icon}  {r.name}")
        if r.detail:
            print(f"       {r.detail}")
        if r.fix:
            print(f"       修复: {r.fix}")
    print("-" * 55)
    if report.all_ok:
        print("  结果: 全部通过，可以运行 main.py")
    else:
        print(f"  结果: {len(report.failures)} 项未通过，请先修复再运行")
    print("=" * 55)
    print()


if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    print_report(check())
