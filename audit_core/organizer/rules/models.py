"""Internal rule catalog and ledger contracts."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class RuleApplicability:
    statement: str
    scope_policy: str = "same"
    period_policy: str = "same"
    currency_policy: str = "same"
    unit_policy: str = "same"


@dataclass(frozen=True)
class RuleRole:
    role: str
    concepts: tuple[str, ...]
    required: bool = True


@dataclass(frozen=True)
class RuleDefinition:
    reference_id: str
    category: str
    title: str
    applicability: RuleApplicability
    roles: tuple[RuleRole, ...] = ()
    implementation_status: str = "planned"
    implementation_family: str = "reference_template"
    legacy_rule_ids: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "reference_id": self.reference_id,
            "category": self.category,
            "title": self.title,
            "applicability": {
                "statement": self.applicability.statement,
                "scope_policy": self.applicability.scope_policy,
                "period_policy": self.applicability.period_policy,
                "currency_policy": self.applicability.currency_policy,
                "unit_policy": self.applicability.unit_policy,
            },
            "roles": [
                {
                    "role": role.role,
                    "concepts": list(role.concepts),
                    "required": role.required,
                }
                for role in self.roles
            ],
            "implementation": {
                "status": self.implementation_status,
                "family": self.implementation_family,
                "legacy_rule_ids": list(self.legacy_rule_ids),
            },
        }


@dataclass
class RuleLedgerEntry:
    reference_id: str
    category: str
    implementation_status: str
    applicability_status: str
    execution_status: str
    evidence_status: str
    roles: list[dict[str, Any]] = field(default_factory=list)
    missing_reasons: list[str] = field(default_factory=list)
    check_keys: list[str] = field(default_factory=list)
    legacy_rule_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "reference_id": self.reference_id,
            "category": self.category,
            "implementation_status": self.implementation_status,
            "applicability_status": self.applicability_status,
            "execution_status": self.execution_status,
            "evidence_status": self.evidence_status,
            "roles": list(self.roles),
            "missing_reasons": list(self.missing_reasons),
            "check_keys": list(self.check_keys),
            "legacy_rule_ids": list(self.legacy_rule_ids),
        }
