"""拆解 / 候选池 / 确认动作 路由（T3-6 实现）。

端点、请求/响应模型见 `docs/ms3-api-contract.md` §4；本文件由 T3-6 独占编辑。
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(prefix="/api", tags=["decompose"])
