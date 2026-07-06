"""Reference registry + cross-namespace gene mapping (Build_Plan §7.3, §8).

References are deployment-level resources loaded from ``configs/references.yaml``
(falling back to the example). ``GeneMapper`` maps a marker file's genes onto a
dataset's gene universe across identifier namespaces (symbol / Ensembl / FBgn /
Entrez) — the cross-species safety valve: if too few markers map (e.g. human
symbols against fly FBgn ids), the planner blocks the run (§7.3, §10.11).

The mapper operates on plain lists/dicts (not AnnData) so it is unit-testable in
the light env and callable from both the API and stage bodies.
"""

from __future__ import annotations

from pathlib import Path

from flybase_shared.configio import load_yaml_path
from flybase_shared.schemas import ReferenceGenome

from .models import GeneMappingReport


def load_reference_registry(config_dir: Path | None = None) -> list[ReferenceGenome]:
    """Load the reference registry (``references.yaml`` or the example)."""
    from flybase_shared.configio import config_dir as default_config_dir

    base = Path(config_dir) if config_dir else default_config_dir()
    for name in ["references.yaml", "references.example.yaml"]:
        path = base / name
        if path.exists():
            raw = load_yaml_path(path).get("references", [])
            return [ReferenceGenome.model_validate(r) for r in raw]
    return []


def resolve_reference(
    organism: str,
    reference_id: str | None,
    registry: list[ReferenceGenome],
) -> ReferenceGenome:
    """Resolve an explicit reference or raise an actionable error (§9.1).

    Never infers a reference from gene names (§1.6) — selection is explicit. If
    ``reference_id`` is given it must exist, be active, and match ``organism``.
    """
    active = [r for r in registry if r.active]
    if reference_id:
        by_id = {r.reference_id: r for r in registry}
        if reference_id not in by_id:
            valid = ", ".join(r.reference_id for r in active) or "(none configured)"
            raise ValueError(f"unknown reference_id {reference_id!r}; active: {valid}")
        ref = by_id[reference_id]
        if not ref.active:
            raise ValueError(f"reference {reference_id!r} is not active")
        if organism and str(ref.organism) != organism:
            raise ValueError(
                f"reference {reference_id!r} is for organism {ref.organism!r}, not {organism!r}"
            )
        return ref
    candidates = [r for r in active if str(r.organism) == organism]
    if len(candidates) == 1:
        return candidates[0]
    if not candidates:
        raise ValueError(f"no active reference configured for organism {organism!r}; supply reference_id")
    raise ValueError(
        f"multiple references for organism {organism!r} "
        f"({', '.join(r.reference_id for r in candidates)}); supply reference_id explicitly"
    )


def _load_alias_table(path: str | None) -> dict[str, str]:
    """Load a 2-column alias TSV (alias<TAB>canonical) if present; else empty."""
    if not path or not Path(path).exists():
        return {}
    table: dict[str, str] = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        parts = line.rstrip("\n").split("\t")
        if len(parts) >= 2 and parts[0] and parts[1]:
            table[parts[0]] = parts[1]
    return table


class GeneMapper:
    """Map marker genes onto a dataset's gene universe across namespaces."""

    def map_markers_to_var(
        self,
        marker_genes: list[str],
        marker_namespace: str,
        var_names: list[str],
        *,
        var_symbol_map: dict[str, str] | None = None,
        var_id_map: dict[str, str] | None = None,
        reference: ReferenceGenome | None = None,
    ) -> GeneMappingReport:
        """Return a mapping report for ``marker_genes`` against ``var_names``.

        Strategy chain (first hit wins), matching Build_Plan §7.3:
          1. direct match on ``var_names``;
          2. match via a declared ``var`` symbol column (``var_symbol_map``:
             symbol -> var_name) or id column (``var_id_map``);
          3. alias-table lookup from the reference (alias -> canonical), then
             re-check (1)/(2).
        Ambiguous = a marker that maps to more than one var_name.
        """
        var_set = set(var_names)
        symbol_map = var_symbol_map or {}
        id_map = var_id_map or {}
        aliases = _load_alias_table(reference.alias_table_path if reference else None)

        strategies_used: set[str] = set()
        mapped: set[str] = set()
        unmapped: list[str] = []
        ambiguous: list[str] = []

        # Dedup marker genes but keep count of distinct markers.
        distinct = list(dict.fromkeys(g for g in marker_genes if g))

        for gene in distinct:
            hits = self._match(gene, var_set, symbol_map, id_map, aliases, strategies_used)
            if not hits:
                unmapped.append(gene)
            else:
                mapped.add(gene)
                if len(hits) > 1:
                    ambiguous.append(gene)

        report = GeneMappingReport(
            n_markers_total=len(distinct),
            n_markers_mapped=len(mapped),
            n_markers_unmapped=len(unmapped),
            unmapped_genes=unmapped[:500],
            ambiguous_genes=ambiguous[:500],
            mapping_strategy_used="+".join(sorted(strategies_used)) or "none",
        )
        return report

    @staticmethod
    def _match(gene, var_set, symbol_map, id_map, aliases, strategies_used) -> set[str]:
        hits: set[str] = set()
        if gene in var_set:
            hits.add(gene)
            strategies_used.add("direct")
        if gene in symbol_map:
            hits.add(symbol_map[gene])
            strategies_used.add("symbol_column")
        if gene in id_map:
            hits.add(id_map[gene])
            strategies_used.add("id_column")
        if not hits and gene in aliases:
            canon = aliases[gene]
            if canon in var_set:
                hits.add(canon)
                strategies_used.add("alias_table")
            elif canon in symbol_map:
                hits.add(symbol_map[canon])
                strategies_used.add("alias_table")
        return hits
