"""Writes the replay trace: one JSON line per tick with weather, every drone, deliveries and the A2A messages."""
from __future__ import annotations

import json
import os
from typing import Optional


class TraceWriter:
    def __init__(self, path: str):
        self.path = path
        self._fh = None
        if path:
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            self._fh = open(path, "w", encoding="utf-8")

    def write(self, record: dict) -> None:
        if self._fh:
            self._fh.write(json.dumps(record, separators=(",", ":")) + "\n")

    def close(self) -> None:
        if self._fh:
            self._fh.close()
            self._fh = None
