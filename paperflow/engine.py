"""WorkflowEngine — 声明式工作流执行引擎。

负责：加载 YAML 定义 → 拓扑排序 → 分层并行执行 → 断点续跑。
同层级、互不依赖的步骤自动并发执行。
"""

from __future__ import annotations

import copy
import logging
import datetime
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import yaml

from paperflow.state import WorkflowState, StepResult

logger = logging.getLogger("engine")


class CyclicDependencyError(Exception):
    """检测到循环依赖时抛出"""
    pass


class WorkflowEngine:
    def __init__(self, pipeline_path: str | Path):
        self.pipeline_path = Path(pipeline_path)
        self.definition = self._load_definition()

    # --- 定义加载 ---

    def _load_definition(self) -> dict:
        with open(self.pipeline_path, "r", encoding="utf-8") as f:
            return yaml.safe_load(f)

    @property
    def pipeline_name(self) -> str:
        return self.definition.get("pipeline", {}).get("name", "unknown")

    @property
    def steps(self) -> list[dict]:
        return self.definition.get("pipeline", {}).get("steps", [])

    # --- 拓扑排序（Kahn 算法） ---

    def topological_sort(self, steps: list[dict]) -> list[dict]:
        """按依赖关系排序"""
        step_map = {s["id"]: s for s in steps}

        in_degree: dict[str, int] = {}
        downstream: dict[str, list[str]] = {}

        for s in steps:
            sid = s["id"]
            in_degree.setdefault(sid, 0)
            downstream.setdefault(sid, [])
            for dep in s.get("depends", []):
                in_degree[sid] += 1
                downstream.setdefault(dep, [])
                downstream[dep].append(sid)

        queue = deque([sid for sid, deg in in_degree.items() if deg == 0])
        sorted_steps = []

        while queue:
            sid = queue.popleft()
            sorted_steps.append(step_map[sid])
            for downstream_sid in downstream.get(sid, []):
                in_degree[downstream_sid] -= 1
                if in_degree[downstream_sid] == 0:
                    queue.append(downstream_sid)

        if len(sorted_steps) != len(steps):
            missing = set(step_map.keys()) - {s["id"] for s in sorted_steps}
            raise CyclicDependencyError(
                f"检测到循环依赖，无法排序的步骤: {missing}"
            )

        return sorted_steps

    # --- 分层分组（并行执行用） ---

    def _group_into_layers(self, steps: list[dict]) -> list[list[dict]]:
        """将拓扑排序后的步骤按"同一层级、互不依赖"分组。

        同一层内的所有步骤可以安全地并行执行，
        因为它们的所有依赖都在之前层中完成。
        """
        step_map = {s["id"]: s for s in steps}

        in_degree: dict[str, int] = {}
        downstream: dict[str, list[str]] = {}

        for s in steps:
            sid = s["id"]
            in_degree.setdefault(sid, 0)
            downstream.setdefault(sid, [])
            for dep in s.get("depends", []):
                in_degree[sid] += 1
                downstream.setdefault(dep, [])
                downstream[dep].append(sid)

        layers = []
        queue = deque([sid for sid, deg in in_degree.items() if deg == 0])

        while queue:
            # 当前队列中的所有步骤都在同一层，可以并行
            layer = [step_map[sid] for sid in queue]
            layers.append(layer)

            next_queue = deque()
            for sid in queue:
                for downstream_sid in downstream.get(sid, []):
                    in_degree[downstream_sid] -= 1
                    if in_degree[downstream_sid] == 0:
                        next_queue.append(downstream_sid)
            queue = next_queue

        return layers

    # --- DAG 可视化 ---

    def get_graph(self) -> str:
        """返回分层 ASCII 流程图"""
        layers = self._group_into_layers(self.steps)
        lines = []
        for i, layer in enumerate(layers):
            if len(layer) == 1:
                s = layer[0]
                lines.append(f"  [{s['id']}]  {s.get('description', '')}")
            else:
                ids = [s["id"] for s in layer]
                lines.append(f"  [{' | '.join(ids)}]  (并行)")
            if i < len(layers) - 1:
                lines.append("    │")
                lines.append("    ▼")
        return "\n".join(lines)

    # --- 依赖检查 ---

    def _all_deps_done(self, step: dict, state: WorkflowState) -> bool:
        return all(state.is_step_done(dep) for dep in step.get("depends", []))

    # --- 单步执行 ---

    def _execute_one(
        self, step: dict, handler: callable, state: WorkflowState
    ) -> WorkflowState:
        """执行单个步骤，返回更新后的状态。

        支持 step.timeout（秒），超时后抛出 TimeoutError。
        """
        sid = step["id"]
        desc = step.get("description", sid)
        timeout = step.get("timeout", None)
        started_at = datetime.datetime.now().isoformat()

        logger.info("[执行] %s", desc)

        def _run():
            return handler(state)

        try:
            if timeout:
                with ThreadPoolExecutor(max_workers=1) as pool:
                    future = pool.submit(_run)
                    new_state = future.result(timeout=timeout)
            else:
                new_state = handler(state)

            result = StepResult(
                step_id=sid,
                status="success",
                started_at=started_at,
                finished_at=datetime.datetime.now().isoformat(),
            )
            new_state.set_step_result(sid, result)
            return new_state
        except TimeoutError:
            logger.error("[超时] %s (超过 %s 秒)", desc, timeout)
            result = StepResult(
                step_id=sid,
                status="failed",
                started_at=started_at,
                finished_at=datetime.datetime.now().isoformat(),
                error=f"超时 ({timeout}s)",
            )
            state.add_error(sid, f"超时 ({timeout}s)")
            state.set_step_result(sid, result)
            return state
        except Exception as e:
            logger.error("[失败] %s: %s: %s", desc, type(e).__name__, e)
            result = StepResult(
                step_id=sid,
                status="failed",
                started_at=started_at,
                finished_at=datetime.datetime.now().isoformat(),
                error=f"{type(e).__name__}: {e}",
            )
            state.add_error(sid, str(e))
            state.set_step_result(sid, result)
            return state

    # --- 主执行入口 ---

    def run(self, handlers: dict[str, callable], state: WorkflowState) -> WorkflowState:
        """执行工作流。

        步骤按层级分组：同层无依赖的步骤并发执行。

        Args:
            handlers: {step_id: handler_fn} 映射
            state: 初始状态

        Returns:
            执行完毕后的 WorkflowState
        """
        layers = self._group_into_layers(self.steps)
        total_steps = sum(len(l) for l in layers)

        logger.info("Pipeline: %s (%s 个步骤, %s 个并行层)",
                    self.pipeline_name, total_steps, len(layers))

        layer_names = []
        for i, layer in enumerate(layers):
            ids = [s["id"] for s in layer]
            layer_names.append(f"Layer{i + 1}[{' || '.join(ids)}]" if len(ids) > 1 else ids[0])
        logger.info("执行计划: %s", " → ".join(layer_names))

        logger.info("运行ID: %s | 模式: %s", state.run_id, state.mode)

        completed_ids = state.completed_steps
        if completed_ids:
            logger.info("已完成步骤: %s", ", ".join(completed_ids))

        for layer in layers:
            # 过滤：跳过已完成或无 handler 的步骤
            ready = []
            for step in layer:
                sid = step["id"]
                desc = step.get("description", sid)

                if state.is_step_done(sid):
                    logger.info("[跳过] %s — 已完成", desc)
                    continue

                if not self._all_deps_done(step, state):
                    logger.warning("[阻塞] %s — 依赖未完成，跳过", desc)
                    continue

                handler = handlers.get(sid)
                if not handler:
                    logger.error("未找到步骤处理器: %s", sid)
                    state.add_error(sid, f"未找到处理器: {sid}")
                    continue

                ready.append((step, handler))

            if not ready:
                continue

            if len(ready) == 1:
                # 单步骤：直接执行
                step, handler = ready[0]
                state = self._execute_one(step, handler, state)
            else:
                # 多步骤同层：并行执行
                step_ids = [s["id"] for s, _ in ready]
                logger.info("[并行] 同时执行: %s", " | ".join(step_ids))

                with ThreadPoolExecutor(max_workers=len(ready)) as pool:
                    futures = {}
                    for step, handler in ready:
                        state_copy = copy.deepcopy(state)
                        f = pool.submit(self._execute_one, step, handler, state_copy)
                        futures[f] = step["id"]

                    results = []
                    for future in as_completed(futures):
                        sid = futures[future]
                        try:
                            results.append(future.result())
                        except Exception as e:
                            logger.error("并行步骤 %s 异常: %s: %s", sid, type(e).__name__, e)
                            state.add_error(sid, str(e))

                # 合并并行结果
                for sub_state in results:
                    # step_results 直接覆盖
                    for sid, sr in sub_state.step_results.items():
                        state.step_results[sid] = sr
                    # metadata：list 类型 extend，其他类型只设置不存在的 key
                    for key, val in sub_state.metadata.items():
                        if key not in state.metadata:
                            state.metadata[key] = val
                        elif isinstance(val, list) and isinstance(state.metadata.get(key), list):
                            for item in val:
                                if item not in state.metadata[key]:
                                    state.metadata[key].append(item)

        completed = state.completed_steps
        failed = [e["step_id"] for e in state.errors]
        logger.info("执行完成: %s/%s 成功, %s 失败", len(completed), total_steps, len(failed))
        if failed:
            logger.warning("失败步骤: %s", ", ".join(failed))

        return state
