"""WorkflowState — 工作流状态容器。

Phase 1: 统一存储运行 ID、时间戳、模式、各步骤结果和错误。
Phase 2: 增加 JSON 序列化/反序列化，支持断点续跑。
"""

from __future__ import annotations

import datetime
import json
import os
import uuid
from dataclasses import dataclass, field
from typing import Any


@dataclass
class StepResult:
    step_id: str
    status: str  # "success" | "failed" | "skipped"
    started_at: str
    finished_at: str
    output: Any = None
    error: str | None = None

    def to_dict(self) -> dict:
        return {
            "step_id": self.step_id,
            "status": self.status,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "output": self.output,
            "error": self.error,
        }

    @staticmethod
    def from_dict(d: dict) -> StepResult:
        return StepResult(
            step_id=d["step_id"],
            status=d["status"],
            started_at=d.get("started_at", ""),
            finished_at=d.get("finished_at", ""),
            output=d.get("output"),
            error=d.get("error"),
        )


@dataclass
class WorkflowState:
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    timestamp: str = field(
        default_factory=lambda: datetime.datetime.now().strftime("%Y-%m-%d")
    )
    mode: str = "full"  # "full" | "reuse"

    step_results: dict[str, StepResult] = field(default_factory=dict)
    errors: list[dict[str, str]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    started_at: str = field(
        default_factory=lambda: datetime.datetime.now().isoformat()
    )

    def set_step_result(self, step_id: str, result: StepResult) -> WorkflowState:
        self.step_results[step_id] = result
        return self

    def add_error(self, step_id: str, message: str) -> WorkflowState:
        self.errors.append(
            {"step_id": step_id, "message": message, "time": datetime.datetime.now().isoformat()}
        )
        return self

    def is_step_done(self, step_id: str) -> bool:
        return step_id in self.step_results and self.step_results[step_id].status == "success"

    def get_step_output(self, step_id: str) -> Any:
        result = self.step_results.get(step_id)
        return result.output if result else None

    @property
    def completed_steps(self) -> list[str]:
        return [k for k, v in self.step_results.items() if v.status == "success"]

    # --- 持久化（断点续跑） ---

    def to_dict(self) -> dict:
        return {
            "run_id": self.run_id,
            "timestamp": self.timestamp,
            "mode": self.mode,
            "step_results": {k: v.to_dict() for k, v in self.step_results.items()},
            "errors": self.errors,
            "metadata": self.metadata,
            "started_at": self.started_at,
        }

    @staticmethod
    def from_dict(d: dict) -> WorkflowState:
        step_results = {}
        for k, v in d.get("step_results", {}).items():
            step_results[k] = StepResult.from_dict(v)
        return WorkflowState(
            run_id=d.get("run_id", ""),
            timestamp=d.get("timestamp", ""),
            mode=d.get("mode", "full"),
            step_results=step_results,
            errors=d.get("errors", []),
            metadata=d.get("metadata", {}),
            started_at=d.get("started_at", ""),
        )

    def save(self, filepath: str):
        os.makedirs(os.path.dirname(filepath), exist_ok=True)
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, ensure_ascii=False, indent=2)

    @staticmethod
    def load(filepath: str) -> WorkflowState | None:
        if not os.path.exists(filepath):
            return None
        with open(filepath, "r", encoding="utf-8") as f:
            return WorkflowState.from_dict(json.load(f))
