#!/usr/bin/env python3
"""
Generate a GitHub Actions CI workflow for a domain repo that depends on aios-core.

Produces: <output-dir>/ci.yml

The workflow:
  - Triggers on push/PR to main, develop, integration
  - Checks out both the domain repo and aios-core
  - Installs both packages in editable mode
  - Runs pytest -v
  - Runs a cloud-import gate (fails if anthropic/openai imported in src/)

Usage:
  python scripts/init_ci.py \\
    --repo-name   aios-domain-example \\
    --github-repo owner/aios-domain-example \\
    --aios-core-repo owner/aios-core \\
    --output-dir  /path/to/aios-domain-example/.github/workflows

Optional:
  --python-version  STR   Python version for CI (default: 3.11)
  --aios-core-repo  STR   GitHub repo for aios-core (required — no default)
  --extra-imports   STR   Comma-separated additional banned import patterns
"""

import argparse
import textwrap
from pathlib import Path


def ci_yml(cfg: dict) -> str:
    extra_patterns = ""
    if cfg.get("extra_imports"):
        for pattern in cfg["extra_imports"].split(","):
            extra_patterns += f"\\|import {pattern.strip()}\\|from {pattern.strip()}"

    return textwrap.dedent(f"""\
        name: CI

        on:
          push:
            branches: [main, develop, integration]
          pull_request:
            branches: [main, develop, integration]

        jobs:
          test:
            runs-on: ubuntu-latest

            steps:
              - name: Checkout {cfg['repo_name']}
                uses: actions/checkout@v4
                with:
                  path: {cfg['repo_name']}

              - name: Checkout aios-core
                uses: actions/checkout@v4
                with:
                  repository: {cfg['aios_core_repo']}
                  path: aios-core

              - name: Set up Python
                uses: actions/setup-python@v5
                with:
                  python-version: "{cfg['python_version']}"

              - name: Install dependencies
                run: |
                  pip install -e aios-core
                  pip install -e "{cfg['repo_name']}[dev]"

              - name: Run tests
                run: pytest -v
                working-directory: {cfg['repo_name']}

              - name: Cloud import gate
                working-directory: {cfg['repo_name']}
                run: |
                  if grep -rn "import anthropic\\|from anthropic\\|import openai\\|from openai{extra_patterns}" src/; then
                    echo "FAIL: cloud AI import found in src/"
                    exit 1
                  fi
                  echo "OK: no cloud AI imports"
    """)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo-name",       required=True)
    parser.add_argument("--github-repo",     required=True, help="owner/repo e.g. myorg/aios-domain-example")
    parser.add_argument("--aios-core-repo",  required=True, help="owner/repo for aios-core e.g. myorg/aios-core")
    parser.add_argument("--output-dir",      required=True)
    parser.add_argument("--python-version",  default="3.11")
    parser.add_argument("--extra-imports",   default="", help="Comma-separated extra banned import names")
    args = parser.parse_args()

    cfg = vars(args)
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)

    path = out / "ci.yml"
    path.write_text(ci_yml(cfg))
    print(f"  wrote {path}")
    print("\nCI workflow generated.")
    print("It will run on push/PR to main, develop, and integration.")
    print("Ensure aios-core repo is accessible from GitHub Actions (public or same org).")


if __name__ == "__main__":
    main()
