"""Preflight 单元测试"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from dotenv import load_dotenv
load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), ".env"))

from paperflow.preflight import check, CheckResult, PreflightReport


def test_check_returns_report():
    report = check()
    assert isinstance(report, PreflightReport)
    assert len(report.results) >= 4


def test_all_checks_pass():
    report = check()
    assert report.all_ok, f"前置检查未通过: {[r.name for r in report.failures]}"


def test_env_key_present():
    report = check()
    env_result = [r for r in report.results if "API_KEY" in r.name]
    assert len(env_result) == 1
    assert env_result[0].passed


def test_pipeline_exists():
    report = check()
    pipeline_result = [r for r in report.results if "pipeline" in r.name]
    assert len(pipeline_result) == 1
    assert pipeline_result[0].passed