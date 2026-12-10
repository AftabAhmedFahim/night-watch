"""Rule evaluation (RL §1.2-1.4, PS §10.2 step 4). Owner: Person B."""
from __future__ import annotations

from typing import Any

from app.types import CompiledRuleset, Event, RuleResult, Session


def eval_condition(cond: dict, get_fact) -> bool:
    """RL §1.3-1.4. Strict types (`type(x) is bool`), missing -> False for every op except
    is_missing (incl. neq/not_in), `not` flips, empty all = True, empty any = False,
    contains_any = NFC + lower on both sides."""
    raise NotImplementedError


def evaluate(compiled: CompiledRuleset, event: Event, session: Session) -> RuleResult:
    """Run the live ruleset on a money-out event.

    Order by (priority, id by codepoint); skip disabled; a matched stop rule ends evaluation.
    No match -> default. Combining several matches: see PRD.md "Open questions".
    facts = every non-event.* fact read by ANY enabled rule (None when missing).
    """
    raise NotImplementedError


def facts_read(compiled: CompiledRuleset) -> list[str]:
    """Fact names read by enabled rules, excluding event.*, in first-seen order."""
    raise NotImplementedError
