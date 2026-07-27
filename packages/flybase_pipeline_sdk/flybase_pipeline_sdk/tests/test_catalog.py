from __future__ import annotations

from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

from flybase_pipeline_sdk.catalog import (
    MAX_SWEEP_CANDIDATES,
    MODULES,
    MODULE_BY_ID,
    candidate_count,
    default_sections,
    validate_sections,
)
from flybase_pipeline_sdk.external import (
    cellbender_expected_outputs,
    cellranger_expected_outputs,
    render_cellbender,
    render_cellranger_count,
)
from flybase_pipeline_sdk.selectors import (
    DeterministicRuleSelector,
    catalog_default_option,
)


def test_catalog_is_ordered_unique_and_defaults_validate():
    assert len({module.module_id for module in MODULES}) == len(MODULES)
    assert [module.order for module in MODULES] == sorted(module.order for module in MODULES)
    for mode in ("automatic", "guided", "manual"):
        sections = default_sections(mode=mode, input_kind="h5ad_counts")
        assert validate_sections(sections, input_kind="h5ad_counts") == []
        assert sections[0].module_id == "input_validation"
        assert sections[-1].module_id == "finalization"
    assert [section.module_id for section in default_sections(mode="manual", input_kind="h5ad_counts")] == [
        "input_validation", "finalization"
    ]
    for module in MODULES:
        assert module.runner and module.output_validator and module.artifact_collector
        assert module.recommendation_rule == "flybase_rules_v1"
        assert len({diagnostic.key for diagnostic in module.diagnostics}) == len(module.diagnostics)
        for method in module.methods:
            assert len({parameter.key for parameter in method.parameters}) == len(method.parameters)
            assert all(parameter.default in parameter.options for parameter in method.parameters)


def test_bounded_sweep_is_rejected():
    sections = default_sections(mode="guided", input_kind="h5ad_counts")
    qc = next(section for section in sections if section.module_id == "quality_control")
    definitions = {item.key: item for item in MODULE_BY_ID["quality_control"].methods[0].parameters}
    for key in ("counts_low_pct", "counts_high_pct", "genes_low_pct"):
        qc.parameters[key].mode = "sweep"
        qc.parameters[key].value = None
        qc.parameters[key].values = definitions[key].options[:3]
    assert candidate_count(qc) > MAX_SWEEP_CANDIDATES
    assert any("maximum" in error for error in validate_sections(sections, input_kind="h5ad_counts"))


def test_external_commands_are_argv_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    cellranger = tmp_path / "cellranger"
    cellranger.write_text("""#!/usr/bin/env python3
import sys
from pathlib import Path
root = Path(next(item.split('=', 1)[1] for item in sys.argv if item.startswith('--output-dir='))) / 'outs'
root.mkdir(parents=True, exist_ok=True)
for name in ['raw_feature_bc_matrix.h5', 'filtered_feature_bc_matrix.h5', 'web_summary.html', 'metrics_summary.csv']:
    (root / name).write_text('fake')
""")
    cellbender = tmp_path / "cellbender"
    cellbender.write_text("""#!/usr/bin/env python3
import sys
from pathlib import Path
output = Path(sys.argv[sys.argv.index('--output') + 1]); output.parent.mkdir(parents=True, exist_ok=True)
output.write_text('fake'); base = output.with_suffix('')
for path in [Path(f'{base}_filtered.h5'), Path(f'{base}_report.html'), Path(f'{base}.pdf'), Path(f'{base}_metrics.csv'), Path(f'{base}.log'), output.parent / 'ckpt.tar.gz']:
    path.write_text('fake')
""")
    cellranger.chmod(0o755); cellbender.chmod(0o755)
    monkeypatch.setenv("FLYBASE_CELLRANGER_BIN", str(cellranger))
    monkeypatch.setenv("FLYBASE_CELLBENDER_BIN", str(cellbender))
    command = render_cellranger_count(
        run_id="sample_1", fastq_dir=str(tmp_path), reference_dir=str(tmp_path),
        output_root=str(tmp_path / "out"), params={"expect_cells": 3000}, cpus=4, mem_gb=16,
    )
    assert command[0] == str(cellranger.resolve())
    assert "--expect-cells=3000" in command
    assert subprocess.run(command).returncode == 0
    assert all(Path(path).exists() for path in cellranger_expected_outputs(str(tmp_path / "out")).values())
    cb = render_cellbender(
        input_h5=str(tmp_path / "raw.h5"), output_h5=str(tmp_path / "clean.h5"),
        params={"fpr": 0.05, "epochs": 150},
    )
    assert cb[:2] == [str(cellbender.resolve()), "remove-background"]
    assert cb[cb.index("--fpr") + 1] == "0.05"
    assert subprocess.run(cb).returncode == 0
    assert all(Path(path).exists() for path in cellbender_expected_outputs(str(tmp_path / "clean.h5")).values())


def test_required_sections_and_unsafe_values_are_rejected():
    sections = default_sections(mode="guided", input_kind="h5ad_counts")
    sections[0].enabled = False
    qc = next(section for section in sections if section.module_id == "quality_control")
    qc.parameters["min_genes_floor"].value = "; rm -rf /"
    errors = validate_sections(sections, input_kind="h5ad_counts")
    assert any("required" in error for error in errors)
    assert any("invalid value" in error for error in errors)


def test_manual_fastq_draft_can_be_incomplete_but_finalization_cannot():
    sections = default_sections(mode="manual", input_kind="fastq_bundle")
    assert validate_sections(
        sections, input_kind="fastq_bundle", require_dependencies=False
    ) == []
    assert "quantification" in " ".join(
        validate_sections(sections, input_kind="fastq_bundle")
    )


def test_rules_are_deterministic_and_catalog_default_is_stable():
    payloads = [
        {"candidate_id": "cand_b", "status": "succeeded", "score": .8},
        {"candidate_id": "cand_a", "status": "succeeded", "score": .8},
    ]
    recommendation = DeterministicRuleSelector().select("quality_control", payloads)
    assert recommendation.option_id == "cand_a"
    assert recommendation.confidence == 0
    section = next(section for section in default_sections(
        mode="automatic", input_kind="h5ad_counts"
    ) if section.module_id == "quality_control")
    candidates = [
        SimpleNamespace(processing_sweep_candidate_id="cand_b", parameters={"min_genes_floor": 500}),
        SimpleNamespace(processing_sweep_candidate_id="cand_a", parameters={"min_genes_floor": 200}),
    ]
    assert catalog_default_option(section, candidates).processing_sweep_candidate_id == "cand_a"
