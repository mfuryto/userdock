from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path


class Status(str, Enum):
    READY = "READY"
    WARNING = "WARNING"
    FAILED = "FAILED"


@dataclass
class Check:
    name: str
    status: Status
    detail: str


@dataclass
class ValidationReport:
    checks: list[Check] = field(default_factory=list)

    @property
    def status(self) -> Status:
        if any(c.status == Status.FAILED for c in self.checks):
            return Status.FAILED
        if any(c.status == Status.WARNING for c in self.checks):
            return Status.WARNING
        return Status.READY

    @property
    def ok(self) -> bool:
        return self.status != Status.FAILED


@dataclass
class OperationResult:
    ok: bool
    message: str
    report: ValidationReport | None = None


@dataclass(frozen=True)
class ShareFilesystemPlan:
    path: Path
    owner: str
    group: str
    mode: int
