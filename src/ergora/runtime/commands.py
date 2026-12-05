"""Selected native executor and worker command assembly."""

from __future__ import annotations

import sys
import sysconfig
from pathlib import Path

from .._paths import IMPORT_ROOT


def registered_command(installation: Path, *, module: str, entrypoint: str = 'main',
                       argument: str | None = None, application_dependencies: bool = False) -> list[str]:
    """Load this application package while retaining the registered interpreter's dependencies."""
    arguments = repr(argument) if argument is not None else ''
    bootstrap = (f'import sys;sys.path.insert(0,{str(IMPORT_ROOT)!r});'
                 'import ergora;sys.path.pop(0);')
    if application_dependencies and (abi := sysconfig.get_config_var('SOABI')):
        # Some formal operations use application libraries. Use them last and only with the same ABI.
        bootstrap += (f'import sysconfig;\nif sysconfig.get_config_var("SOABI") == {abi!r}:\n'
                      f' sys.path.append({sysconfig.get_path("purelib")!r})\n')
    bootstrap += f'from ergora.{module} import {entrypoint};{entrypoint}({arguments})'
    return [str(installation / '.venv/bin/python'), '-P', '-c', bootstrap]


def worker_command(installation: Path, *, module: str, entrypoint: str = 'main') -> list[str]:
    """Run versioned workers with the selected native SDK and this package's code."""
    return registered_command(installation, module=module, entrypoint=entrypoint, argument=str(installation))


def training_budget_worker_command(installation: Path) -> list[str]:
    """Budget readers use this application's dependencies and optional Temporal SDK."""
    bootstrap = (f'import sys;sys.path.insert(0,{str(IMPORT_ROOT)!r});'
                 f'from ergora.experiments.worker import main;main({str(installation)!r})')
    return [sys.executable, '-P', '-c', bootstrap]
