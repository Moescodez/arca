"""Atomic JSON file writes — readers never see partial files."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Union


def atomic_write_json(
    path: Union[str, Path],
    data: Any,
    *,
    indent: int = 2,
    trailing_newline: bool = False,
    **dump_kwargs: Any,
) -> None:
    """Write JSON atomically via temp file + os.replace."""
    path_str = os.path.abspath(str(path))
    dir_name = os.path.dirname(path_str)
    os.makedirs(dir_name, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", dir=dir_name, delete=False, suffix=".tmp", encoding="utf-8"
    ) as tf:
        json.dump(data, tf, indent=indent, **dump_kwargs)
        if trailing_newline:
            tf.write("\n")
        temp_name = tf.name
    os.replace(temp_name, path_str)
