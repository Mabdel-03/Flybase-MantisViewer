"""Upload inspection + §10.1 decision tree (Step-2 exit criteria)."""

from __future__ import annotations

from flybase_pipeline_sdk.intake import inspect_upload


def test_counts_h5ad_detected(counts_h5ad):
    r = inspect_upload(counts_h5ad)
    assert r.ok
    assert r.input_kind == "h5ad_counts"
    assert r.needs_processing is True
    assert r.n_obs == 50 and r.n_vars == 20
    assert "X" in r.count_layer_candidates
    assert "layers/counts" in r.count_layer_candidates
    assert not r.embeddings
    assert "count_layer" in r.requires_user_fields
    # the marker file in the upload is detected (so no "no marker file" warning)
    kinds = {f.kind_guess for f in r.detected_files}
    assert "marker_file" in kinds


def test_processed_h5ad_detected(processed_h5ad):
    r = inspect_upload(processed_h5ad)
    assert r.ok
    assert r.input_kind == "h5ad_processed"
    assert r.needs_processing is False
    assert "X_umap" in r.embeddings          # 2-D embedding -> processed
    assert "X_pca" not in r.embeddings        # 10-D, not a plottable embedding
    assert any("processing skipped" in w for w in r.warnings)


def test_fastq_bundle_detected_and_flags_capability_preflight(fastq_bundle):
    r = inspect_upload(fastq_bundle)
    assert r.input_kind == "fastq_bundle"
    assert r.needs_cellranger is True
    assert "reference_id" in r.requires_user_fields
    assert any("availability" in w for w in r.warnings)
    assert any("sample sheet" in w for w in r.warnings)   # no sheet in bundle
    r1 = [f for f in r.detected_files if f.kind_guess == "fastq_r1"]
    r2 = [f for f in r.detected_files if f.kind_guess == "fastq_r2"]
    assert len(r1) == 1 and len(r2) == 1


def test_empty_upload_errors(tmp_path):
    d = tmp_path / "empty"
    d.mkdir()
    r = inspect_upload(d)
    assert not r.ok
    assert r.input_kind == "unknown"
    assert any("no recognized input" in e for e in r.errors)


def test_missing_dir_errors(tmp_path):
    r = inspect_upload(tmp_path / "nope")
    assert not r.ok
    assert any("not found" in e for e in r.errors)


def test_unsupported_fastq_library_is_rejected(tmp_path):
    upload = tmp_path / "multiome_upload"
    upload.mkdir()
    (upload / "sample_ATAC_S1_L001_R1_001.fastq.gz").write_bytes(b"fake")
    (upload / "sample_ATAC_S1_L001_R2_001.fastq.gz").write_bytes(b"fake")
    report = inspect_upload(upload)
    assert not report.ok
    assert any("GEX single-cell/snRNA" in error for error in report.errors)
