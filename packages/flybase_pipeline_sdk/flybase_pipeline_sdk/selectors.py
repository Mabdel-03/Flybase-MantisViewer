"""Provider-neutral parameter selection with a deterministic built-in rule set."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from flybase_shared.schemas import ProcessingSection

from .catalog import method_for


@dataclass(frozen=True)
class Recommendation:
    option_id: str
    score: float
    confidence: float
    reason: str
    score_breakdown: dict[str, Any]
    selector: str = "flybase_rules_v1"


class ParameterSelector(Protocol):
    def select(self, section_id: str, candidates: list[dict[str, Any]]) -> Recommendation: ...


class DeterministicRuleSelector:
    """Select the highest validated score; ties remain stable by candidate id."""

    version = "flybase_rules_v1"

    def select(self, section_id: str, candidates: list[dict[str, Any]]) -> Recommendation:
        valid = [c for c in candidates if c.get("status") == "succeeded"]
        if not valid:
            raise ValueError(f"no successful candidates for {section_id}")
        ranked = sorted(valid, key=lambda c: (-float(c.get("score") or 0), str(c["candidate_id"])))
        best = ranked[0]
        second = float(ranked[1].get("score") or 0) if len(ranked) > 1 else float(best.get("score") or 0)
        score = float(best.get("score") or 0)
        confidence = 1.0 if len(ranked) == 1 else max(0.0, min(1.0, score - second))
        return Recommendation(
            option_id=str(best["candidate_id"]), score=score, confidence=confidence,
            reason=str(best.get("reason") or "Highest deterministic diagnostic score"),
            score_breakdown=dict(best.get("score_breakdown") or {}), selector=self.version,
        )


def catalog_default_option(section: ProcessingSection, candidates: list[Any]) -> Any:
    """Choose the candidate matching catalog defaults, then a stable first option."""
    defaults = {definition.key: definition.default for definition in method_for(section).parameters}
    ordered = sorted(candidates, key=lambda item: str(item.processing_sweep_candidate_id))
    for candidate in ordered:
        if all(candidate.parameters.get(key) == value for key, value in defaults.items()
               if key in candidate.parameters):
            return candidate
    if not ordered:
        raise ValueError(f"no candidates for {section.section_id}")
    return ordered[0]


def score_candidate(section_id: str, metrics: dict[str, Any], index: int = 0) -> tuple[float, dict[str, Any], str]:
    """Small transparent rules; never claim a biological optimum without evidence."""
    warnings = len(metrics.get("warnings", []))
    contract_ok = 1.0 if metrics.get("contract_ok", True) else 0.0
    retained = float(metrics.get("retained_fraction", 1.0))
    quality = float(metrics.get("quality_score", 0.75))
    stability = float(metrics.get("stability_score", 0.75))
    score = max(0.0, min(1.0, 0.35 * contract_ok + 0.25 * retained + 0.25 * quality + 0.15 * stability - 0.1 * warnings))
    breakdown = {"contract": contract_ok, "retention": retained, "quality": quality,
                 "stability": stability, "warnings": warnings}
    reason = "Balances contract validity, retained cells, diagnostic quality and stability"
    return round(score, 4), breakdown, reason
