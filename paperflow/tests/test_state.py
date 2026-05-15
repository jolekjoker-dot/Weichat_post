"""WorkflowState 单元测试"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from paperflow.state import WorkflowState, StepResult


def test_create_state():
    state = WorkflowState(timestamp="2026-05-11", mode="full")
    assert state.run_id
    assert state.timestamp == "2026-05-11"
    assert state.mode == "full"
    assert state.step_results == {}
    assert state.errors == []


def test_set_step_result():
    state = WorkflowState()
    result = StepResult(step_id="scrape", status="success",
                        started_at="2026-01-01T00:00:00",
                        finished_at="2026-01-01T00:01:00")
    state.set_step_result("scrape", result)
    assert state.is_step_done("scrape")
    assert not state.is_step_done("translate")
    assert state.completed_steps == ["scrape"]


def test_add_error():
    state = WorkflowState()
    state.add_error("analyze", "LLM 超时")
    assert len(state.errors) == 1
    assert state.errors[0]["step_id"] == "analyze"


def test_save_load_roundtrip():
    state = WorkflowState(timestamp="2026-05-11", mode="full")
    state.set_step_result("scrape", StepResult(
        step_id="scrape", status="success",
        started_at="2026-01-01T00:00:00",
        finished_at="2026-01-01T00:01:00",
        output={"count": 100},
    ))
    state.add_error("analyze", "test error")
    state.metadata["db_path"] = "output/test.json"

    path = "output/_test_state.json"
    state.save(path)
    loaded = WorkflowState.load(path)

    assert loaded is not None
    assert loaded.run_id == state.run_id
    assert loaded.mode == "full"
    assert loaded.is_step_done("scrape")
    assert loaded.errors[0]["step_id"] == "analyze"
    assert loaded.metadata["db_path"] == "output/test.json"

    os.remove(path)


def test_get_step_output():
    state = WorkflowState()
    state.set_step_result("scrape", StepResult(
        step_id="scrape", status="success",
        started_at="", finished_at="",
        output={"count": 100},
    ))
    assert state.get_step_output("scrape") == {"count": 100}
    assert state.get_step_output("nonexistent") is None


def test_failed_not_in_completed():
    state = WorkflowState()
    state.set_step_result("scrape", StepResult(
        step_id="scrape", status="failed",
        started_at="", finished_at="", error="boom",
    ))
    assert not state.is_step_done("scrape")
    assert state.completed_steps == []