"""Small, dependency-free helpers for bounded, no-follow evidence reads."""

from __future__ import annotations

import os
import stat
from pathlib import Path


def read_bounded_regular_file(
    path: Path | str,
    *,
    maximum_bytes: int,
    label: str,
    root: Path | str | None = None,
) -> bytes:
    """Read one regular file through directory descriptors with a hard byte cap.

    ``root`` is a containment boundary, not merely a string-prefix check.  Every
    component below it is opened with ``O_NOFOLLOW`` and the same final file
    descriptor is checked before and after the bounded read.
    """
    if (
        isinstance(maximum_bytes, bool)
        or not isinstance(maximum_bytes, int)
        or maximum_bytes < 0
    ):
        raise ValueError("maximum_bytes must be a non-negative integer")

    requested = Path(path).expanduser()
    if root is None:
        absolute = Path(os.path.abspath(requested))
        trusted_root = absolute.parent.resolve()
    else:
        trusted_root = Path(root).expanduser().resolve()
        absolute = Path(
            os.path.abspath(
                requested if requested.is_absolute() else trusted_root / requested
            )
        )
    if not absolute.is_relative_to(trusted_root):
        raise ValueError(f"{label} is outside the allowed root")

    relative = absolute.relative_to(trusted_root)
    if not relative.parts:
        raise ValueError(f"{label} is not a regular file")

    nofollow = getattr(os, "O_NOFOLLOW", 0)
    directory = getattr(os, "O_DIRECTORY", 0)
    cloexec = getattr(os, "O_CLOEXEC", 0)
    opened: list[int] = []
    try:
        current = os.open(
            trusted_root,
            os.O_RDONLY | directory | nofollow | cloexec,
        )
        opened.append(current)
        for part in relative.parts[:-1]:
            current = os.open(
                part,
                os.O_RDONLY | directory | nofollow | cloexec,
                dir_fd=current,
            )
            opened.append(current)
        descriptor = os.open(
            relative.parts[-1],
            os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | nofollow | cloexec,
            dir_fd=current,
        )
        opened.append(descriptor)
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode):
            raise ValueError(f"{label} is not a regular file")
        if before.st_size > maximum_bytes:
            raise ValueError(f"{label} exceeds the size budget")

        chunks: list[bytes] = []
        remaining = maximum_bytes + 1
        while remaining:
            chunk = os.read(descriptor, min(1024 * 1024, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        payload = b"".join(chunks)
        after = os.fstat(descriptor)
        if (
            len(payload) > maximum_bytes
            or len(payload) != before.st_size
            or before.st_dev != after.st_dev
            or before.st_ino != after.st_ino
            or before.st_size != after.st_size
            or before.st_mtime_ns != after.st_mtime_ns
            or before.st_ctime_ns != after.st_ctime_ns
        ):
            raise ValueError(f"{label} exceeds the size budget or changed during read")
        return payload
    except OSError as exc:
        raise ValueError(f"{label} is missing or unreadable") from exc
    finally:
        for descriptor in reversed(opened):
            try:
                os.close(descriptor)
            except OSError:
                pass


__all__ = ["read_bounded_regular_file"]
