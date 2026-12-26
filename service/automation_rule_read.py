from __future__ import annotations

from sqlalchemy import select

from db.models import AutomationRule
from jsonsafe import load_dict


async def rules_of_kind(s, account_id: str, kind: str) -> list[AutomationRule]:
    # Exact `kind` only, no legacy aliases: for kinds that were never renamed.
    return list((await s.execute(
        select(AutomationRule).where(
            AutomationRule.account_id == account_id,
            AutomationRule.kind == kind).order_by(AutomationRule.id)
    )).scalars())


def primary_rule(rules: list[AutomationRule]) -> AutomationRule | None:
    return next((r for r in rules if r.is_enabled), rules[0] if rules else None)


def rule_steps(rule: AutomationRule | None) -> dict:
    return load_dict(rule.steps_json if rule is not None else None)
