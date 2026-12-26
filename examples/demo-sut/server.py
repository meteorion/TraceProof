#!/usr/bin/env python3
"""启动 demo SUT（无第三方依赖）：

python examples/demo-sut/server.py --port 8790
python examples/demo-sut/server.py --port 8790 --defects coupon_stack
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from demo_sut.server import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
