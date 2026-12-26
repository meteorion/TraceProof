"""项目 / 应用 / 环境 / 健康检查 / 密钥引用 / 来源 路由（T3-2 实现）。

端点、请求/响应模型见 `docs/ms3-api-contract.md` §1–§3；本文件由 T3-2 独占编辑。
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(prefix="/api", tags=["projects"])
