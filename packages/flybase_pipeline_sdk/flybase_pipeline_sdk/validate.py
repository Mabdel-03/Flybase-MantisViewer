"""Repository + config contract validation.

Two lifts from rosmap_tx.validate@0fe39f7: the tracked-generated-data guard
(``FORBIDDEN_TRACKED_PATTERNS`` + ``git ls-files``) and the ``_print_result``/CLI
shape. The new, load-bearing check is ``check_no_core_leakage`` — it enforces
Build_Plan §1.1/§9.4: the ROSMAP/human-specific identifiers may appear ONLY in
preset files under ``configs/presets/rosmap_*``, fixtures, and docs — never in
core SDK code. This is the guardrail that keeps the platform species-agnostic.
"""

from __future__ import annotations

import argparse
import fnmatch
import io
import re
import subprocess
import sys
import tokenize
from pathlib import Path

from .presets import BASE_PRESET, available_presets, resolve_preset

# The forbidden identifiers (Build_Plan §9.4). Word-boundary matched so e.g.
# "pfc" inside another token doesn't false-positive, and case-insensitive.
FORBIDDEN_CORE_TERMS = [
    "tsai",
    "dejager",
    "rosmap",
    "mohammadi",
    "derived_batch",
    "library_id",
]
# "PFC" only as a standalone token (avoid matching inside words).
_FORBIDDEN_RE = re.compile(
    r"(?<![A-Za-z0-9_])(" + "|".join([*FORBIDDEN_CORE_TERMS, "pfc"]) + r")(?![A-Za-z0-9_])",
    re.IGNORECASE,
)

# Paths (glob, repo-relative) where the forbidden terms ARE allowed to appear.
CORE_LEAKAGE_ALLOWLIST = [
    "configs/presets/rosmap_*.yaml",
    "tests/*",
    "*/tests/*",
    "**/tests/**",
    "documentation/*",
    "*.md",
    "**/*.md",
    "Serving/*",  # legacy viewer stack, untouched by this rule
    "**/validate.py",  # this file names the terms it forbids
]

FORBIDDEN_TRACKED_PATTERNS = [
    "*.log",
    "*.out",
    "*.err",
    "*.pyc",
    "*.h5",
    "*.h5ad",
    "*.h5seurat",
    "*.bam",
    "*.fastq",
    "*.fastq.gz",
    "*.zarr",
    "serve/*",
    "serve/**",
    "**/__pycache__/*",
]


def _print_result(ok: bool, label: str, detail: str = "") -> int:
    print(f"[{'PASS' if ok else 'FAIL'}] {label}")
    if detail:
        print(detail)
    return 0 if ok else 1


def repo_root() -> Path:
    # packages/flybase_pipeline_sdk/flybase_pipeline_sdk/validate.py -> up 3.
    return Path(__file__).resolve().parents[3]


def _core_source_files(root: Path) -> list[Path]:
    """Core SDK/API Python we lint for leakage (packages/ + apps/api)."""
    files: list[Path] = []
    for base in ["packages", "apps/api", "configs", "schemas"]:
        d = root / base
        if d.exists():
            files.extend(p for p in d.rglob("*.py") if p.is_file())
            files.extend(p for p in d.rglob("*.yaml") if p.is_file())
            files.extend(p for p in d.rglob("*.json") if p.is_file())
    return files


def _allowed(rel: str) -> bool:
    return any(fnmatch.fnmatch(rel, pat) for pat in CORE_LEAKAGE_ALLOWLIST)


def _py_code_hits(text: str) -> list[tuple[int, str]]:
    """Forbidden-term hits in Python *code* — identifiers and short string
    literals — ignoring comments and triple-quoted docstrings/prose.

    §9.4 forbids hardcoded biological identifiers/values in core logic
    (``batch_key = "derived_batch"``, ``if dataset == "tsai"``, a ``derived_batch``
    variable), not prose that explains the rebuild. Triple-quoted strings
    (docstrings) and ``#`` comments are prose and are exempt; NAME tokens and
    single/double-quoted STRING literals are code and are checked.
    """
    hits: list[tuple[int, str]] = []
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        # Fall back to a plain scan of non-comment lines.
        for lineno, line in enumerate(text.splitlines(), start=1):
            code = line.split("#", 1)[0]
            m = _FORBIDDEN_RE.search(code)
            if m:
                hits.append((lineno, m.group(0)))
        return hits
    for tok in tokens:
        if tok.type == tokenize.NAME:
            m = _FORBIDDEN_RE.search(tok.string)
            if m:
                hits.append((tok.start[0], m.group(0)))
        elif tok.type == tokenize.STRING:
            raw = tok.string.lstrip("rbfuRBFU")
            if raw.startswith(('"""', "'''")):
                continue  # docstring / prose block
            m = _FORBIDDEN_RE.search(tok.string)
            if m:
                hits.append((tok.start[0], m.group(0)))
    return hits


def _text_code_hits(text: str, comment_prefix: str | None) -> list[tuple[int, str]]:
    """Hits in YAML/JSON, stripping ``comment_prefix`` (e.g. ``#``) lines."""
    hits: list[tuple[int, str]] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        code = line.split(comment_prefix, 1)[0] if comment_prefix else line
        m = _FORBIDDEN_RE.search(code)
        if m:
            hits.append((lineno, m.group(0)))
    return hits


def check_no_core_leakage(root: Path | None = None) -> int:
    """Fail if a forbidden ROSMAP/human term appears in non-allowlisted core code."""
    root = root or repo_root()
    offenders: list[str] = []
    for path in _core_source_files(root):
        rel = str(path.relative_to(root))
        if _allowed(rel):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if path.suffix == ".py":
            hits = _py_code_hits(text)
        elif path.suffix in (".yaml", ".yml"):
            hits = _text_code_hits(text, "#")
        else:  # .json — no comments
            hits = _text_code_hits(text, None)
        for lineno, term in hits:
            offenders.append(f"{rel}:{lineno}: {term!r}")
    return _print_result(
        not offenders,
        "no ROSMAP/human leakage in core SDK",
        "\n".join(offenders[:100]),
    )


def _tracked_files(root: Path) -> list[str]:
    try:
        completed = subprocess.run(
            ["git", "ls-files", "-z"],
            cwd=root,
            check=True,
            stdout=subprocess.PIPE,
        )
    except (subprocess.CalledProcessError, FileNotFoundError):
        return []
    return [item.decode() for item in completed.stdout.split(b"\0") if item]


def check_tracked_files(root: Path | None = None) -> int:
    """Fail if generated data (h5ad, logs, serve/ blobs) is tracked in git."""
    root = root or repo_root()
    offenders = [
        p
        for p in _tracked_files(root)
        if any(fnmatch.fnmatch(p, pat) for pat in FORBIDDEN_TRACKED_PATTERNS)
    ]
    return _print_result(not offenders, "tracked generated-data boundary", "\n".join(offenders[:100]))


def check_presets(root: Path | None = None) -> int:
    """Every preset must deep-merge over _base and declare organism (unless custom)."""
    errors: list[str] = []
    try:
        resolve_preset("custom", root=(root or repo_root()) / "configs" if root else None)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"custom/_base: {exc}")
    cfg_root = (root or repo_root()) / "configs"
    for preset_id in available_presets(cfg_root):
        try:
            merged = resolve_preset(preset_id, root=cfg_root)
            if preset_id != BASE_PRESET and not merged.get("organism"):
                errors.append(f"{preset_id}: does not declare organism")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{preset_id}: {exc}")
    return _print_result(not errors, "presets resolve", "\n".join(errors))


CHECKS = {
    "no-core-leakage": check_no_core_leakage,
    "tracked-files": check_tracked_files,
    "presets": check_presets,
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate Flybase platform contracts.")
    parser.add_argument(
        "checks",
        nargs="*",
        metavar="CHECK",
        help=f"Checks to run (default: all). Available: {', '.join(sorted(CHECKS))}.",
    )
    args = parser.parse_args(argv)
    checks = args.checks or sorted(CHECKS)
    unknown = [c for c in checks if c not in CHECKS]
    if unknown:
        parser.error(f"unknown check(s): {', '.join(unknown)}. Available: {', '.join(sorted(CHECKS))}")
    status = 0
    for check in checks:
        status |= CHECKS[check]()
    return status


if __name__ == "__main__":
    raise SystemExit(main())
