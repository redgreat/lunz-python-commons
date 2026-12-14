"""包可导入冒烟。"""

from __future__ import annotations

import importlib


def test_import() -> None:
    importlib.import_module("lunz.signing")
