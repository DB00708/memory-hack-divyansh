"""One JSON record on each line. The caller holds the lock."""
from __future__ import annotations

import json
import os
from pathlib import Path


def append(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False)
    with open(path, "a", encoding="utf-8", errors="replace", newline="\n") as f:
        f.write(line + "\n")


def read_lines(path: Path) -> list[str]:
    # Split on "\n" only: with ensure_ascii=False a record may hold other line separators.
    with open(path, encoding="utf-8", errors="replace", newline="") as f:
        return [line for line in f.read().split("\n") if line.strip()]


def rewrite(path: Path, lines: list[str]) -> None:
    """Replace the file in one step, so a deleted line is not left in the old file."""
    tmp = path.with_name(path.name + ".tmp")
    try:
        with open(tmp, "w", encoding="utf-8", errors="replace", newline="\n") as f:
            f.writelines(line + "\n" for line in lines)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()
