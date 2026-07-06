"""``python -m flybase_pipeline_sdk`` -> the SDK CLI (Build_Plan §9.2)."""

from __future__ import annotations

import sys

# The full CLI (inspect-upload / validate-markers / plan / …) arrives with the
# planner in Step 3; until then, delegate to the contract validator so
# `python -m flybase_pipeline_sdk validate ...` works.
if __name__ == "__main__":
    from .validate import main as validate_main

    if len(sys.argv) > 1 and sys.argv[1] == "validate":
        raise SystemExit(validate_main(sys.argv[2:]))
    print("usage: python -m flybase_pipeline_sdk validate [CHECK ...]", file=sys.stderr)
    raise SystemExit(2)
