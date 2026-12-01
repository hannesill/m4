"""File operations on directories the evaluated agent can write.

The agent can leave a symlink at any path in its workdir, so the orchestrator
must not follow links there.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TextIO

# Workdir files the host reads or writes after the agent has run.
HOST_WORKDIR_FILES = ("output.csv", "result.json", "trace.jsonl")


def chown_recursive(path: Path, uid: int, gid: int) -> None:
    """Recursively change ownership of a directory tree.

    Symlinks are changed themselves, not their targets: on a retry the tree
    holds links the agent left behind, and following one would hand the agent
    ownership of a file outside the tree.
    """
    for dirpath, _dirnames, filenames in os.walk(path):
        os.chown(dirpath, uid, gid, follow_symlinks=False)
        for filename in filenames:
            os.chown(os.path.join(dirpath, filename), uid, gid, follow_symlinks=False)


def create_workdir_file(path: Path) -> TextIO:
    """Open a new file for the host to write in the agent-writable workdir.

    Removing whatever is at the path and creating with O_EXCL means the host
    writes a fresh file there, never through a symlink or hard link the agent
    planted to a file elsewhere.
    """
    path.unlink(missing_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
    return os.fdopen(fd, "w")


def planted_symlinks(workdir: Path) -> list[str]:
    """Return a lint violation for each host-used workdir file that is a link."""
    return [
        f"{name}: symlink planted by the agent"
        for name in HOST_WORKDIR_FILES
        if (workdir / name).is_symlink()
    ]
