"""Resolve the registered execution installation."""

from pathlib import Path


def validate_installation(installation: Path) -> Path:
    root = installation.expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Execution installation must be a directory")
    return root
