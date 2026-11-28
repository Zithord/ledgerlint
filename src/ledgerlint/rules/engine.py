"""Load validated rule packs and run advisory checks against vouchers."""

import hashlib
import json
from collections.abc import Iterable
from contextlib import ExitStack
from importlib.resources import files
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Self

import yaml  # type: ignore[import-untyped]
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PositiveInt,
    field_validator,
    model_validator,
)

from ledgerlint.models import Finding, Severity, Voucher
from ledgerlint.rules.builtin import BUILTIN_RULES, RuleParams, _HistoryRule
from ledgerlint.rules.history import _posting_history

_BALANCE_RULE = "UNBALANCED_ENTRY"


class RuleConfig(BaseModel):
    """An immutable configuration for one registered rule."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    id: str
    error_code: str
    enabled: bool
    severity: Severity
    params: RuleParams

    @model_validator(mode="after")
    def _validate_builtin(self) -> Self:
        builtin = BUILTIN_RULES.get(self.id)
        if builtin is None:
            raise ValueError(f"unknown rule id: {self.id!r}")
        if self.error_code != builtin.error_code:
            raise ValueError(f"{self.id} requires error_code {builtin.error_code}")
        if type(self.params) is not builtin.params_type:
            raise ValueError(f"invalid params for {self.id}")
        if self.id == _BALANCE_RULE and not self.enabled:
            raise ValueError("E01 (UNBALANCED_ENTRY) cannot be disabled")
        return self


class RulePack(BaseModel):
    """An immutable, versioned rule pack in execution order."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    version: PositiveInt
    rules: tuple[RuleConfig, ...]

    @field_validator("rules", mode="before")
    @classmethod
    def _freeze_list(cls, value: object) -> object:
        return tuple(value) if isinstance(value, list) else value

    @model_validator(mode="after")
    def _validate_rules(self) -> Self:
        ids = {rule.id for rule in self.rules}
        if len(ids) != len(self.rules):
            raise ValueError("duplicate rule id in rule pack")
        if _BALANCE_RULE not in ids:
            raise ValueError("E01 (UNBALANCED_ENTRY) is required")
        return self


class _RuleOverride(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    id: str
    enabled: bool = True
    severity: Severity = "error"
    params: dict[str, object] = Field(default_factory=dict)


class _OverridePack(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    rules: list[_RuleOverride]


def _read_yaml(path: Traversable) -> object:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ValueError(f"Invalid rule pack YAML in {path}: {exc}") from exc


def _apply_overrides(pack: RulePack, overrides: _OverridePack) -> RulePack:
    by_id = {rule.id: rule for rule in pack.rules}
    seen: set[str] = set()
    for override in overrides.rules:
        rule_id = override.id
        if rule_id not in by_id:
            raise ValueError(f"unknown rule id in overrides: {rule_id!r}")
        if rule_id in seen:
            raise ValueError(f"duplicate rule id in overrides: {rule_id!r}")
        seen.add(rule_id)
        original = by_id[rule_id]
        changes = override.model_dump(exclude_unset=True)
        changes["params"] = {**original.params.model_dump(), **override.params}
        by_id[rule_id] = RuleConfig.model_validate({**original.model_dump(), **changes})
    return RulePack(version=pack.version, rules=tuple(by_id.values()))


def load_rule_pack(
    pack_path: str | Path | None = None, override_path: str | Path | None = None
) -> tuple[RulePack, str]:
    """Load the default or named YAML pack and return the effective pack and SHA-256."""
    source = (
        files("ledgerlint").joinpath("rulepacks", "default.yaml")
        if pack_path is None
        else Path(pack_path)
    )
    pack = RulePack.model_validate(_read_yaml(source))
    if override_path is not None:
        overrides = _OverridePack.model_validate(_read_yaml(Path(override_path)))
        pack = _apply_overrides(pack, overrides)
    canonical = json.dumps(
        pack.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
    )
    return pack, hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def run_rules(vouchers: Iterable[Voucher], pack: RulePack) -> list[Finding]:
    """Run enabled rules in pack order, without changing the supplied vouchers."""
    batch = tuple(vouchers)
    findings: list[Finding] = []
    with ExitStack() as stack:
        history = None
        for rule in pack.rules:
            if not rule.enabled:
                continue
            builtin = BUILTIN_RULES[rule.id]
            if isinstance(builtin, _HistoryRule):
                if history is None:
                    history = stack.enter_context(_posting_history(batch))
                hits = builtin.check(history, rule.params)
            else:
                hits = builtin.check(batch, rule.params)
            findings.extend(
                Finding(
                    voucher_id=hit.voucher_id,
                    rule_id=rule.id,
                    error_code=rule.error_code,
                    severity=rule.severity,
                    message=hit.message,
                    evidence=hit.evidence,
                )
                for hit in hits
            )
    return findings
