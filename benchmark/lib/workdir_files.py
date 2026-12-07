"""File operations on directories the evaluated agent can write.

The agent can leave a symlink at any path in its workdir or run home, so the
orchestrator must not follow links there.
"""

from __future__ import annotations

import contextlib
import os
import stat
from collections.abc import Iterator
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


@contextlib.contextmanager
def _open_parent(
    root: Path, relative_path: str, *, create: bool = False
) -> Iterator[tuple[int, str]]:
    """Yield a descriptor for a file's directory, and the file's name.

    Each directory below root is opened relative to the one above it without
    following links, so an agent that is still running cannot swap one for a
    link between a check and its use. A linked directory raises OSError.
    """
    *parents, name = Path(relative_path).parts
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in parents:
            if create:
                with contextlib.suppress(FileExistsError):
                    os.mkdir(part, dir_fd=fd)
            child = os.open(
                part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd
            )
            os.close(fd)
            fd = child
        yield fd, name
    finally:
        os.close(fd)


def create_agent_file(root: Path, relative_path: str, mode: int = 0o666) -> TextIO:
    """Open a new file for the host to write under an agent-writable root.

    Removing whatever is at the path and creating with O_EXCL means the host
    writes a fresh file there, never through a symlink or hard link the agent
    planted to a file elsewhere.
    """
    with _open_parent(root, relative_path, create=True) as (parent, name):
        with contextlib.suppress(FileNotFoundError):
            os.unlink(name, dir_fd=parent)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        fd = os.open(name, flags, mode, dir_fd=parent)
    return os.fdopen(fd, "w")


def read_agent_file(root: Path, relative_path: str) -> str | None:
    """Read a file under an agent-writable root, or return None if it is missing.

    Raises OSError for anything but a plain file with one name: a symlink or hard
    link would read a file from elsewhere, and a FIFO would block the host.
    """
    try:
        with _open_parent(root, relative_path) as (parent, name):
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            fd = os.open(name, flags, dir_fd=parent)
    except FileNotFoundError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise OSError(f"not a plain file: {root / relative_path}")
        with os.fdopen(fd, closefd=False) as file:
            return file.read()
    finally:
        os.close(fd)


def planted_symlinks(workdir: Path) -> list[str]:
    """Return a lint violation for each host-used workdir file that is a link."""
    return [
        f"{name}: symlink planted by the agent"
        for name in HOST_WORKDIR_FILES
        if (workdir / name).is_symlink()
    ]
