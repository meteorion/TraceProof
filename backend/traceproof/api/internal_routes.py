"""进程内模型调用路由 `/api/internal/model*`（T3-1 实现）。

仅本机进程内使用，端点和 token 校验见 `docs/ms3-api-contract.md` §7。
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(prefix="/api", tags=["internal"])
