"""Copy the shared Python packages into each Azure Functions app folder.

Azure Functions packages one folder, so the code shared with the rest of the
repository has to be inside it at deploy time. The copies are ignored by git;
the originals at the repository root stay the only source.

    python scripts/vendor_shared.py            # both apps
    python scripts/vendor_shared.py api        # just the Static Web Apps API
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGETS = {
    "function_app": ("metrics", "pa_azure"),
    "api": ("metrics",),
}


def vendor(target: str) -> list[Path]:
    copied = []
    for package in TARGETS[target]:
        source = ROOT / package
        destination = ROOT / target / package
        if destination.exists():
            shutil.rmtree(destination)
        shutil.copytree(source, destination, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        copied.append(destination)
    return copied


def main(argv: list[str]) -> int:
    targets = argv or list(TARGETS)
    unknown = [t for t in targets if t not in TARGETS]
    if unknown:
        print(f"unknown target(s): {', '.join(unknown)}; choose from {', '.join(TARGETS)}", file=sys.stderr)
        return 2
    for target in targets:
        for path in vendor(target):
            print(f"copied {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
