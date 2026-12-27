"""`/api/internal/model` 的 `schema_name` 白名单与 schema 登记表（T3-1）。

契约 §6.3 只要求白名单至少包含 `DecomposeOutput`、`SpecDraftOutput`，但这两个 schema 的
字段尚未在任何已冻结契约中定义（`core/contracts/ms3.py` 没有，`docs/contracts/ms3-api-contract.md`
里也只出现在 §6.3 的白名单中）。因此这里登记“透传占位”模型：任意 JSON 对象均可通过、
多余字段原样保留。T3-6（Decompose）/ T3-7（Spec 草稿）落地真实契约后，由所有权模块调用
`register_schema(Model, name="DecomposeOutput", override=True)` 覆盖，无需改路由。
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, create_model

PLACEHOLDER_SCHEMA_NAMES: tuple[str, ...] = ("DecomposeOutput", "SpecDraftOutput")

_REGISTRY: dict[str, type[BaseModel]] = {}


def _passthrough(name: str) -> type[BaseModel]:
    return create_model(
        name,
        __config__=ConfigDict(extra="allow", frozen=True, str_strip_whitespace=True),
        __doc__=f"透传占位 schema（待真实契约覆盖）：{name}",
    )


def register_schema(model: type[BaseModel], *, name: str | None = None, override: bool = False) -> None:
    """登记一个可用 schema；默认用 `model.__name__` 作为白名单名。"""
    key = name or model.__name__
    if key in _REGISTRY and not override:
        raise ValueError(f"schema 已登记：{key}")
    _REGISTRY[key] = model


def get_schema(name: str) -> type[BaseModel] | None:
    """按白名单名取 schema；未知返回 `None`（路由转 422 `invalid_input`）。"""
    return _REGISTRY.get(name)


def schema_whitelist() -> tuple[str, ...]:
    return tuple(_REGISTRY)


for _name in PLACEHOLDER_SCHEMA_NAMES:
    register_schema(_passthrough(_name))


__all__ = [
    "PLACEHOLDER_SCHEMA_NAMES",
    "get_schema",
    "register_schema",
    "schema_whitelist",
]
