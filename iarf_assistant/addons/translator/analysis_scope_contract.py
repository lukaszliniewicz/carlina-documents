"""Versioned identity for deterministic Translator analysis scope planning."""

from __future__ import annotations

from collections.abc import Mapping

# The book in one part, or else one part for each section; blocks are named by UUID.
SECTION_ANALYSIS_PLANNER_CONTRACT = "document-block-analysis-scope-planner-v2"
# As few parts as possible; blocks are named by number (numbered_analysis.py).
NUMBERED_ANALYSIS_PLANNER_CONTRACT = "document-block-analysis-scope-planner-v3"
# What new operations are frozen with.
ANALYSIS_SCOPE_PLANNER_CONTRACT_VERSION = NUMBERED_ANALYSIS_PLANNER_CONTRACT
SUPPORTED_ANALYSIS_SCOPE_PLANNER_CONTRACTS = frozenset(
    {SECTION_ANALYSIS_PLANNER_CONTRACT, NUMBERED_ANALYSIS_PLANNER_CONTRACT}
)



def numbered(phase: Mapping[str, object] | None) -> bool:
    """Say whether a frozen analysis phase asks for numbered packets."""

    contract = (phase or {}).get("scope_planner_contract")
    return contract == NUMBERED_ANALYSIS_PLANNER_CONTRACT


__all__ = [
    "ANALYSIS_SCOPE_PLANNER_CONTRACT_VERSION",
    "NUMBERED_ANALYSIS_PLANNER_CONTRACT",
    "SECTION_ANALYSIS_PLANNER_CONTRACT",
    "SUPPORTED_ANALYSIS_SCOPE_PLANNER_CONTRACTS",
    "numbered",
]
