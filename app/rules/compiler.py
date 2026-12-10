"""English ruleset -> CompiledRuleset (RL §1.1, §1.7, §1.8, §2). Owner: Person A."""
from __future__ import annotations

from app.types import CompiledRule, CompiledRuleset


class CompileError(Exception):
    """Raised when any rule of a ruleset cannot be compiled -> 422 COMPILATION_FAILED."""


def parse_outcome(text: str) -> tuple[str, str, bool, bool]:
    """(decision, reason, freeze, stop) by regex over the fixed outcome words (RL §1.7, §2)."""
    raise NotImplementedError


async def compile_rule(rule: dict) -> CompiledRule:
    """One rule: outcome by regex, condition by LLM (cached by exact text), then validate."""
    raise NotImplementedError


async def compile_ruleset(ruleset_json: dict) -> CompiledRuleset:
    """Compile all rules in parallel (one retry each, LLM timeout ~5 s, whole call well under 8 s).
    Raises CompileError on failure."""
    raise NotImplementedError
