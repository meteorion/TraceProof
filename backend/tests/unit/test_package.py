"""G0-1 骨架单元测试：版本号与分层包可导入。"""

from __future__ import annotations

import importlib

import pytest

import traceproof

LAYERS = [
    "traceproof.api",
    "traceproof.core",
    "traceproof.orchestrator",
    "traceproof.runners",
    "traceproof.evidence",
    "traceproof.generation",
    "traceproof.assets",
    "traceproof.gateway",
    "traceproof.db",
]


@pytest.mark.parametrize("name", LAYERS)
def test_layer_importable(name: str) -> None:
    assert importlib.import_module(name) is not None


def test_version_format() -> None:
    parts = traceproof.__version__.split(".")
    assert len(parts) == 3 and all(p.isdigit() for p in parts)
