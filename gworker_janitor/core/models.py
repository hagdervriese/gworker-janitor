"""Structured health report data models and serialization helpers."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Severity(str, Enum):
    """Traffic-light severity levels for checks, categories, and overall health."""

    GREEN = "green"
    YELLOW = "yellow"
    RED = "red"

    @property
    def rank(self) -> int:
        return _SEVERITY_RANK[self]

    @property
    def label(self) -> str:
        return _SEVERITY_LABEL[self]

    @classmethod
    def worst(cls, severities: list[Severity]) -> Severity:
        if not severities:
            return cls.GREEN
        return max(severities, key=lambda s: s.rank)


_SEVERITY_RANK = {
    Severity.GREEN: 0,
    Severity.YELLOW: 1,
    Severity.RED: 2,
}

_SEVERITY_LABEL = {
    Severity.GREEN: "OK",
    Severity.YELLOW: "WARN",
    Severity.RED: "CRIT",
}


@dataclass(slots=True)
class RemediationAction:
    """An explicit, user-reviewable fix proposal. Never auto-executed silently."""

    id: str
    title: str
    description: str
    commands: list[str]
    requires_root: bool = False
    requires_snapper_checkpoint: bool = False
    interactive_only: bool = False
    category: str = ""
    source: str = "deterministic"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "commands": list(self.commands),
            "requires_root": self.requires_root,
            "requires_snapper_checkpoint": self.requires_snapper_checkpoint,
            "interactive_only": self.interactive_only,
            "category": self.category,
            "source": self.source,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RemediationAction:
        return cls(
            id=str(data["id"]),
            title=str(data["title"]),
            description=str(data.get("description", "")),
            commands=[str(c) for c in data.get("commands", [])],
            requires_root=bool(data.get("requires_root", False)),
            requires_snapper_checkpoint=bool(data.get("requires_snapper_checkpoint", False)),
            interactive_only=bool(data.get("interactive_only", False)),
            category=str(data.get("category", "")),
            source=str(data.get("source", "deterministic")),
        )


@dataclass(slots=True)
class CheckResult:
    """Result of a single deterministic Layer 1 health check."""

    id: str
    category: str
    title: str
    severity: Severity
    summary: str
    details: dict[str, Any] = field(default_factory=dict)
    remediations: list[RemediationAction] = field(default_factory=list)
    duration_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "category": self.category,
            "title": self.title,
            "severity": self.severity.value,
            "summary": self.summary,
            "details": self.details,
            "remediations": [r.to_dict() for r in self.remediations],
            "duration_ms": self.duration_ms,
        }

    def to_compact_dict(self) -> dict[str, Any]:
        """Compact representation for Layer 2 AI triage (minimizes token usage)."""
        payload: dict[str, Any] = {
            "id": self.id,
            "title": self.title,
            "severity": self.severity.value,
            "summary": self.summary,
        }
        if self.severity != Severity.GREEN and self.details:
            payload["details"] = self.details
        if self.remediations:
            payload["proposed_commands"] = [
                {
                    "id": r.id,
                    "title": r.title,
                    "commands": r.commands,
                    "requires_root": r.requires_root,
                    "requires_snapper_checkpoint": r.requires_snapper_checkpoint,
                }
                for r in self.remediations
            ]
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CheckResult:
        return cls(
            id=str(data["id"]),
            category=str(data["category"]),
            title=str(data["title"]),
            severity=Severity(data["severity"]),
            summary=str(data["summary"]),
            details=dict(data.get("details", {})),
            remediations=[
                RemediationAction.from_dict(r) for r in data.get("remediations", [])
            ],
            duration_ms=int(data.get("duration_ms", 0)),
        )


@dataclass(slots=True)
class CategorySummary:
    """Grouped health checks for one Health Card."""

    id: str
    title: str
    severity: Severity
    checks: list[CheckResult] = field(default_factory=list)

    @classmethod
    def from_checks(cls, category_id: str, title: str, checks: list[CheckResult]) -> CategorySummary:
        return cls(
            id=category_id,
            title=title,
            severity=Severity.worst([c.severity for c in checks]),
            checks=checks,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "severity": self.severity.value,
            "checks": [c.to_dict() for c in self.checks],
        }

    def to_compact_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "severity": self.severity.value,
            "checks": [c.to_compact_dict() for c in self.checks],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CategorySummary:
        return cls(
            id=str(data["id"]),
            title=str(data["title"]),
            severity=Severity(data["severity"]),
            checks=[CheckResult.from_dict(c) for c in data.get("checks", [])],
        )


@dataclass(slots=True)
class HealthReport:
    """Top-level JSON health report produced by Layer 1."""

    schema_version: str
    app_version: str
    timestamp: str
    hostname: str
    kernel: str
    offline: bool
    scan_duration_ms: int
    overall_severity: Severity
    categories: list[CategorySummary] = field(default_factory=list)

    def all_checks(self) -> list[CheckResult]:
        return [check for cat in self.categories for check in cat.checks]

    def issues(self) -> list[CheckResult]:
        return [c for c in self.all_checks() if c.severity != Severity.GREEN]

    def all_remediations(self) -> list[RemediationAction]:
        seen: set[str] = set()
        actions: list[RemediationAction] = []
        for check in self.all_checks():
            for action in check.remediations:
                if action.id not in seen:
                    seen.add(action.id)
                    actions.append(action)
        return actions

    def counts(self) -> dict[str, int]:
        counts = {"green": 0, "yellow": 0, "red": 0}
        for check in self.all_checks():
            counts[check.severity.value] += 1
        return counts

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "app_version": self.app_version,
            "timestamp": self.timestamp,
            "hostname": self.hostname,
            "kernel": self.kernel,
            "offline": self.offline,
            "scan_duration_ms": self.scan_duration_ms,
            "overall_severity": self.overall_severity.value,
            "counts": self.counts(),
            "categories": [c.to_dict() for c in self.categories],
        }

    def to_compact_dict(self) -> dict[str, Any]:
        """Compact JSON payload suitable for Layer 2 `agy` triage."""
        return {
            "timestamp": self.timestamp,
            "hostname": self.hostname,
            "kernel": self.kernel,
            "overall_severity": self.overall_severity.value,
            "counts": self.counts(),
            "categories": [c.to_compact_dict() for c in self.categories],
        }

    def to_json(self, indent: int | None = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=False)

    def to_compact_json(self) -> str:
        return json.dumps(self.to_compact_dict(), separators=(",", ":"), ensure_ascii=False)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HealthReport:
        return cls(
            schema_version=str(data.get("schema_version", "1.0")),
            app_version=str(data.get("app_version", "0.0.0")),
            timestamp=str(data["timestamp"]),
            hostname=str(data["hostname"]),
            kernel=str(data["kernel"]),
            offline=bool(data.get("offline", False)),
            scan_duration_ms=int(data.get("scan_duration_ms", 0)),
            overall_severity=Severity(data["overall_severity"]),
            categories=[CategorySummary.from_dict(c) for c in data.get("categories", [])],
        )
