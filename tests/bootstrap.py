"""Import the exact self-contained modules that ship with the skill."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "swarm-it" / "scripts"
sys.path.insert(0, str(SCRIPTS))


def check_output(*paths):
    """Refuse an existing report before starting work or writing sibling files."""
    for path in paths:
        if path.exists() or path.is_symlink():
            raise FileExistsError(f"Choose a fresh output path. Preserving {path.name}")


def save_evidence(outputs):
    """Preflight the set, then create each file exclusively, including under races."""
    check_output(*outputs)
    for path, data in outputs.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as target:
            target.write(data)
