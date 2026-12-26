"""CaseSpec 草稿 / 版本 / 评审 / Diff 路由（T3-7 实现）。

端点、请求/响应模型见 `docs/ms3-api-contract.md` §5；本文件由 T3-7 独占编辑。
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(prefix="/api", tags=["spec"])
