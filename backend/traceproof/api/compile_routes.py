"""编译 / dry-run / 入库 / 回滚 路由（T3-8 实现）。

端点、请求/响应模型见 `docs/ms3-api-contract.md` §6；本文件由 T3-8 独占编辑。
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(prefix="/api", tags=["compile"])
