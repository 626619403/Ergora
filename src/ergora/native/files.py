"""Bounded Windows contract reads for dedicated native processes."""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

from ergora.storage.assets import WindowsReparsePointError, is_link, open_windows_nofollow_fd


def read_windows_contract(path, limit=1_048_576):
    """Keep the frozen compiler's bounded, no-follow read boundary on Windows."""
    if sys.platform != "win32":
        raise OSError("Windows contract reads require Windows")

    from dev_platform.contracts import ContractError, need  # pyright: ignore[reportMissingImports]

    path = Path(path).absolute()
    link_error = "Symlinked or reparsed contract path is forbidden"
    need(not any(is_link(p) for p in (path, *path.parents)), link_error)
    try:
        fd = open_windows_nofollow_fd(path, share_write=False)
    except WindowsReparsePointError as error:
        raise ContractError(link_error) from error
    with os.fdopen(fd, "rb") as stream:
        need(stat.S_ISREG(os.fstat(stream.fileno()).st_mode), "Contract must be a regular file")
        raw = stream.read(limit + 1)
    need(len(raw) <= limit, "Contract exceeds size limit")
    return raw
