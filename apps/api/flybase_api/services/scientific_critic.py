"""Scientific critic — post-response hallucination checker.

Runs after the LLM produces its answer. Deterministically checks:
1. Are gene names mentioned in the answer present in tool results?
2. Are cell-type names mentioned in the answer present in the dataset?
3. Are numerical claims backed by tool output?
4. Are there claims without any supporting tool call?

No LLM involved. No API cost. Returns structured warnings.
"""

from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)


def review_response(
    answer: str,
    tool_results: list[dict[str, Any]],
    dataset_understanding: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Review the LLM's answer for potential hallucinations.

    Args:
        answer: The assistant's text response
        tool_results: List of tool call results from this turn
        dataset_understanding: Optional cached dataset understanding

    Returns:
        Dict with warnings list, confidence score, and status.
    """
    warnings: list[dict[str, Any]] = []

    # Collect all gene names mentioned in tool results
    tool_genes: set[str] = set()
    tool_cell_types: set[str] = set()
    tool_numbers: set[float] = set()
    has_any_tool_result = False

    for tr in tool_results:
        result = tr.get("result", {})
        if not isinstance(result, dict):
            continue
        has_any_tool_result = True

        # Extract genes from marker_genes results
        for m in result.get("markers", []) or []:
            if isinstance(m, dict) and m.get("gene"):
                tool_genes.add(str(m["gene"]))

        # Extract genes from gene_expression results
        if result.get("gene"):
            tool_genes.add(str(result["gene"]))

        # Extract genes from DEG results
        evidence = result.get("evidence", {})
        for key in ("top_genes", "genes"):
            for g in (evidence.get(key) or []):
                tool_genes.add(str(g))

        # Extract genes from plot results
        for g in (result.get("genes") or []):
            tool_genes.add(str(g))

        # Extract cell types
        for ct in result.get("cell_types", []) or []:
            if isinstance(ct, dict) and ct.get("cell_type"):
                tool_cell_types.add(str(ct["cell_type"]))
        if result.get("cell_type"):
            tool_cell_types.add(str(result["cell_type"]))
        if result.get("cell_type_key"):
            tool_cell_types.add(str(result["cell_type_key"]))

        # Extract numerical values
        for key in ("mean_expression", "median_expression", "pct_expressing", "n_cells", "total_cells", "cell_count"):
            val = result.get(key)
            if isinstance(val, (int, float)):
                tool_numbers.add(float(val))

    # Also collect cell types and genes from dataset understanding
    known_cell_types: set[str] = set()
    known_genes: set[str] = set()
    if dataset_understanding:
        for ct in dataset_understanding.get("cell_types", []) or []:
            known_cell_types.add(str(ct).lower().strip())
        for g in dataset_understanding.get("gene_examples", []) or []:
            known_genes.add(str(g))

    # Rule 1: Check for gene symbols in the answer that aren't in tool results
    potential_genes = _extract_potential_gene_symbols(answer)
    for gene in potential_genes:
        # Skip if it's a common English word or too short
        if len(gene) < 2 or gene.lower() in _COMMON_WORDS:
            continue
        if gene not in tool_genes and gene.lower() not in known_genes:
            # Avoid flagging genes that ARE in the dataset but not in this specific tool result
            if has_any_tool_result and gene.lower() not in {g.lower() for g in tool_genes}:
                warnings.append({
                    "type": "unverified_gene",
                    "gene": gene,
                    "message": f"Gene '{gene}' was mentioned in the answer but not found in the tool results from this turn. It may be from prior knowledge rather than the dataset.",
                    "severity": "low",
                })

    # Rule 2: Check for cell-type names not in tool results or dataset
    potential_cell_types = _extract_potential_cell_types(answer)
    for ct in potential_cell_types:
        if ct.lower() not in {t.lower() for t in tool_cell_types} and ct.lower() not in known_cell_types:
            if has_any_tool_result:
                warnings.append({
                    "type": "unverified_cell_type",
                    "cell_type": ct,
                    "message": f"Cell type '{ct}' was mentioned but was not found in tool results or the dataset's cell-type list.",
                    "severity": "medium",
                })

    # Rule 3: Check for numerical claims without tool support
    numbers_in_answer = re.findall(r"\b(\d+(?:\.\d+)?)\s*(?:%|cells|genes|fold)?", answer)
    if numbers_in_answer and not tool_numbers and has_any_tool_result:
        warnings.append({
            "type": "unverified_numbers",
            "numbers_found": len(numbers_in_answer),
            "message": f"Found {len(numbers_in_answer)} numerical reference(s) in the answer, but no numerical results were returned by the tools in this turn.",
            "severity": "low",
        })

    # Rule 4: Check if any tool was actually called
    if not has_any_tool_result and len(answer) > 200:
        warnings.append({
            "type": "no_tools_called",
            "message": "The assistant produced a substantial answer without calling any dataset query tools. The answer may be based on prior knowledge rather than the dataset.",
            "severity": "high",
        })

    # Compute confidence
    total_warnings = len(warnings)
    high_warnings = sum(1 for w in warnings if w.get("severity") == "high")
    medium_warnings = sum(1 for w in warnings if w.get("severity") == "medium")

    if total_warnings == 0:
        confidence = 1.0
        status = "clean"
    elif high_warnings > 0:
        confidence = max(0.3, 1.0 - (high_warnings * 0.3) - (medium_warnings * 0.15) - (total_warnings * 0.05))
        status = "concern"
    else:
        confidence = max(0.5, 1.0 - (medium_warnings * 0.15) - (total_warnings * 0.05))
        status = "minor_issues"

    return {
        "status": status,
        "confidence": round(confidence, 3),
        "warnings": warnings,
        "warning_count": total_warnings,
        "summary": f"Review complete: {total_warnings} warning(s) ({high_warnings} high, {medium_warnings} medium). Confidence: {confidence:.0%}",
    }


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

# Common English words that look like short gene symbols
_COMMON_WORDS: set[str] = {
    "the", "and", "for", "was", "not", "but", "are", "has", "had", "can",
    "all", "its", "one", "two", "new", "old", "big", "low", "high", "set",
    "get", "let", "put", "run", "use", "see", "may", "way", "day", "man",
    "in", "on", "at", "to", "of", "is", "it", "as", "be", "by", "or", "an",
    "we", "he", "no", "so", "if", "do", "go", "up", "my", "me", "us", "am",
    "cell", "gene", "data", "type", "from", "with", "that", "this", "have",
    "been", "were", "they", "each", "which", "their", "about", "more", "some",
    "also", "than", "other", "into", "these", "between",
}


def _extract_potential_gene_symbols(text: str) -> list[str]:
    """Extract candidate gene symbols from text.

    Looks for patterns like: standalone capitalized words, parenthetical genes
    like Su(H) or E(spl), and FlyBase-style IDs like FBgn0001234.
    """
    candidates: list[str] = []

    # FlyBase IDs
    for match in re.finditer(r"FBgn\d+", text, re.IGNORECASE):
        candidates.append(match.group())

    # Parenthetical gene names: Su(H), E(spl), Dsor1(MEK)
    for match in re.finditer(r"\b([A-Z][a-z]*)\(([A-Za-z0-9]+)\)", text):
        candidates.append(match.group())
        candidates.append(match.group(1))  # Also add the base name

    # Standalone capitalized words that look like gene symbols (2-8 chars)
    # Exclude words at the start of sentences or after periods
    for match in re.finditer(r"(?<![.?!]\s)(?<!\b[A-Z][a-z]{2,}\s)\b([A-Z][a-z]?[A-Za-z0-9-]{1,7})\b", text):
        word = match.group(1)
        # Exclude common English words and words that are all lowercase
        if word[0].isupper() and not word.isupper():
            candidates.append(word)

    return candidates


def _extract_potential_cell_types(text: str) -> list[str]:
    """Extract candidate cell-type names from text.

    Looks for patterns like: "enteroblast", "intestinal stem cell", "adult fat body".
    """
    candidates: list[str] = []

    # Multi-word cell types in quotes or after phrases like "cell type", "cluster", "annotation"
    for prefix in ["cell type", "cluster", "annotation", "population", "group"]:
        pattern = rf"{prefix}[s]?\s+(?:['\"]|named\s+)?([A-Za-z][A-Za-z\s-]+?)(?:['\"]|cell|population|cluster|\s*$)"
        for match in re.finditer(pattern, text, re.IGNORECASE):
            name = match.group(1).strip()
            if 3 <= len(name) <= 40 and not name.lower().startswith("the "):
                candidates.append(name)

    return candidates
