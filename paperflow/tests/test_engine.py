"""WorkflowEngine 单元测试"""
import os
import sys
import tempfile
import yaml
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from paperflow.engine import WorkflowEngine, CyclicDependencyError
from paperflow.state import WorkflowState, StepResult


def _make_engine(steps: list[dict]) -> WorkflowEngine:
    """创建临时 pipeline.yaml 用于测试"""
    fd, path = tempfile.mkstemp(suffix=".yaml")
    os.close(fd)
    with open(path, "w", encoding="utf-8") as f:
        yaml.dump({"pipeline": {"name": "test", "steps": steps}}, f)
    engine = WorkflowEngine(path)
    return engine, path


def test_topological_sort():
    steps = [
        {"id": "a", "depends": []},
        {"id": "b", "depends": ["a"]},
        {"id": "c", "depends": ["a"]},
        {"id": "d", "depends": ["b", "c"]},
    ]
    engine, path = _make_engine(steps)
    ordered = engine.topological_sort(steps)
    ids = [s["id"] for s in ordered]
    assert ids.index("a") < ids.index("b")
    assert ids.index("a") < ids.index("c")
    assert ids.index("b") < ids.index("d")
    assert ids.index("c") < ids.index("d")
    os.remove(path)


def test_group_into_layers():
    steps = [
        {"id": "a", "depends": []},
        {"id": "b", "depends": ["a"]},
        {"id": "c", "depends": ["a"]},
        {"id": "d", "depends": ["b", "c"]},
    ]
    engine, path = _make_engine(steps)
    layers = engine._group_into_layers(steps)
    assert len(layers) == 3
    assert [s["id"] for s in layers[0]] == ["a"]
    assert [s["id"] for s in layers[1]] == ["b", "c"]
    assert [s["id"] for s in layers[2]] == ["d"]
    os.remove(path)


def test_fork_layers():
    steps = [
        {"id": "x", "depends": []},
        {"id": "y", "depends": ["x"]},
        {"id": "z", "depends": ["x"]},
    ]
    engine, path = _make_engine(steps)
    layers = engine._group_into_layers(steps)
    assert len(layers) == 2
    assert [s["id"] for s in layers[0]] == ["x"]
    assert [s["id"] for s in layers[1]] == ["y", "z"]
    os.remove(path)


def test_cyclic_detection():
    steps = [
        {"id": "a", "depends": ["b"]},
        {"id": "b", "depends": ["a"]},
    ]
    engine, path = _make_engine(steps)
    try:
        engine.topological_sort(steps)
        assert False, "应该抛出循环依赖异常"
    except CyclicDependencyError:
        pass
    os.remove(path)


def test_engine_run():
    steps = [
        {"id": "a", "depends": []},
        {"id": "b", "depends": ["a"]},
        {"id": "c", "depends": ["a"]},
        {"id": "d", "depends": ["b", "c"]},
    ]
    engine, path = _make_engine(steps)
    state = WorkflowState(timestamp="2026-05-11", mode="full")

    def make_handler(sid):
        def handler(s):
            s.metadata.setdefault("executed", []).append(sid)
            return s
        return handler

    handlers = {s["id"]: make_handler(s["id"]) for s in steps}
    state = engine.run(handlers, state)

    for s in steps:
        assert state.is_step_done(s["id"]), f"{s['id']} 应该已完成"
    executed = state.metadata.get("executed", [])
    assert executed.index("a") < executed.index("b")
    assert executed.index("a") < executed.index("c")
    assert executed.index("b") < executed.index("d")
    assert executed.index("c") < executed.index("d")
    os.remove(path)


def test_resume_skips_completed():
    steps = [
        {"id": "a", "depends": []},
        {"id": "b", "depends": ["a"]},
        {"id": "c", "depends": ["a"]},
        {"id": "d", "depends": ["b", "c"]},
    ]
    engine, path = _make_engine(steps)
    state = WorkflowState(timestamp="2026-05-11", mode="full")
    state.set_step_result("a", StepResult(step_id="a", status="success", started_at="", finished_at=""))
    state.set_step_result("b", StepResult(step_id="b", status="success", started_at="", finished_at=""))

    executed = []
    handlers = {}
    for s in steps:
        sid = s["id"]
        handlers[sid] = (lambda i: lambda s: s.metadata.setdefault("e", []).append(i) or s)(sid)

    state = engine.run(handlers, state)
    run_ids = state.metadata.get("e", [])

    assert "a" not in run_ids, "a 已完成，不应重新执行"
    assert "b" not in run_ids, "b 已完成，不应重新执行"
    assert "c" in run_ids
    assert "d" in run_ids
    os.remove(path)


def test_failed_step_logged():
    steps = [
        {"id": "a", "depends": []},
    ]
    engine, path = _make_engine(steps)
    state = WorkflowState(timestamp="2026-05-11", mode="full")

    def fail_handler(s):
        raise RuntimeError("test failure")

    handlers = {"a": fail_handler}
    state = engine.run(handlers, state)

    assert not state.is_step_done("a")
    assert len(state.errors) > 0
    assert state.errors[0]["step_id"] == "a"
    os.remove(path)


def test_get_graph():
    engine = WorkflowEngine("pipeline.yaml")
    graph = engine.get_graph()
    assert "scrape" in graph