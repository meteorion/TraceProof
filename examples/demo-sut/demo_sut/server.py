"""demo SUT HTTP 服务：标准库 ThreadingHTTPServer，无第三方依赖。

启动：python examples/demo-sut/server.py --port 8790
控制面（仅 demo）：/__demo/defects、/__demo/faults、/__demo/reset、/__demo/state
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from collections.abc import Sequence
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

from . import views
from .defects import DEFECT_IDS
from .pricing import QuoteError
from .store import Store, StoreError

COOKIE_NAME = "tp_demo_session"
STATIC_DIR = Path(__file__).resolve().parent / "static"
CONTENT_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
}


def _safe_next(value: object) -> str:
    if isinstance(value, str):
        candidate = value.strip()
        if candidate.startswith("/") and not candidate.startswith(("//", "/api", "/__demo", "/login")):
            return candidate
    return "/cart"


def _str_or_none(value: object) -> str | None:
    return None if value is None else str(value)


class DemoServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], store: Store, verbose: bool = False) -> None:
        super().__init__(address, DemoHandler)
        self.store = store
        self.verbose = verbose


class DemoHandler(BaseHTTPRequestHandler):
    server: DemoServer
    server_version = "DemoSUT/0.1"

    # ------------------------------------------------------------------ 基础响应
    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        if getattr(self.server, "verbose", False):
            message = format % args
            sys.stderr.write(f"{self.address_string()} - {message}\n")

    def _send(
        self,
        status: int,
        body: bytes,
        content_type: str,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, payload: object, headers: dict[str, str] | None = None) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8", headers)

    def _html(self, status: int, text: str) -> None:
        self._send(status, text.encode("utf-8"), "text/html; charset=utf-8")

    def _redirect(self, location: str) -> None:
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _error(self, status: int, code: str, message: str, **extra: object) -> None:
        payload: dict[str, object] = {"error": {"code": code, "message": message}}
        payload.update(extra)
        self._json(status, payload)

    # ------------------------------------------------------------------ 请求辅助
    def _token(self) -> str | None:
        raw = self.headers.get("Cookie")
        if not raw:
            return None
        cookie = SimpleCookie()
        try:
            cookie.load(raw)
        except Exception:  # noqa: BLE001
            return None
        morsel = cookie.get(COOKIE_NAME)
        return morsel.value if morsel else None

    def _email(self) -> str | None:
        return self.server.store.email_for_token(self._token())

    def _require_email_api(self) -> str | None:
        email = self._email()
        if email is None:
            self._error(401, "unauthorized", "请先登录")
            return None
        return email

    def _require_email_page(self, next_path: str) -> str | None:
        email = self._email()
        if email is None:
            self._redirect("/login?next=" + quote(next_path, safe="/"))
            return None
        return email

    def _read_json(self) -> dict[str, object]:
        length_raw = self.headers.get("Content-Length")
        if not length_raw:
            return {}
        try:
            length = int(length_raw)
        except ValueError:
            raise StoreError("bad_request", "Content-Length 非法") from None
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        if not raw.strip():
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise StoreError("bad_request", "请求体不是合法 JSON") from None
        if not isinstance(data, dict):
            raise StoreError("bad_request", "请求体必须是 JSON 对象")
        return data

    def _static(self, name: str) -> None:
        if not name or "/" in name or "\\" in name or name.startswith("."):
            return self._error(404, "not_found", "静态文件不存在")
        base = STATIC_DIR.resolve()
        file_path = (STATIC_DIR / name).resolve()
        if file_path.parent != base or not file_path.is_file():
            return self._error(404, "not_found", "静态文件不存在")
        content_type = CONTENT_TYPES.get(file_path.suffix, "application/octet-stream")
        self._send(200, file_path.read_bytes(), content_type)

    # ------------------------------------------------------------------ 分发
    def _handle(self, method: str) -> None:
        try:
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            query = parse_qs(parsed.query)
            self._route(method, path, query)
        except StoreError as exc:
            payload: dict[str, object] = {"error": {"code": exc.code, "message": exc.message}}
            payload.update(exc.extra)
            self._json(exc.status, payload)
        except QuoteError as exc:
            self._json(400, {"error": {"code": exc.code, "message": exc.message}})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            try:
                self._json(500, {"error": {"code": "internal_error", "message": f"服务内部错误: {exc}"}})
            except OSError:
                pass

    def _route(self, method: str, path: str, query: dict[str, list[str]]) -> None:
        store = self.server.store

        # ---------------- GET ----------------
        if method == "GET":
            # 页面
            if path == "/":
                return self._redirect("/cart")
            if path == "/login":
                next_path = _safe_next((query.get("next") or ["/cart"])[0])
                if self._email() is not None:
                    return self._redirect(next_path)
                return self._html(200, views.login_page(next_path))
            if path == "/cart":
                email = self._require_email_page("/cart")
                if email is None:
                    return
                session = store.get_session(email)
                cart = store.get_cart(email)
                defects = frozenset(str(item) for item in session["defects"])  # type: ignore[attr-defined]
                user = session["user"]
                assert isinstance(user, dict)
                return self._html(
                    200,
                    views.cart_page(cart=cart, user_name=str(user["name"]), defects=defects),
                )
            if path == "/checkout":
                email = self._require_email_page("/checkout")
                if email is None:
                    return
                cart = store.get_cart(email)
                if not cart["items"]:
                    return self._redirect("/cart")
                session = store.get_session(email)
                initial_quote = store.quote(email, None, False)
                defects = frozenset(str(item) for item in session["defects"])  # type: ignore[attr-defined]
                return self._html(
                    200,
                    views.checkout_page(
                        session=session,
                        cart=cart,
                        initial_quote=initial_quote,
                        defects=defects,
                    ),
                )
            if path.startswith("/orders/"):
                order_id = unquote(path[len("/orders/") :])
                email = self._require_email_page(path)
                if email is None:
                    return
                try:
                    order = store.get_order(email, order_id)
                except StoreError as exc:
                    return self._html(404, views.not_found_page(exc.message))
                session = store.get_session(email)
                user = session["user"]
                assert isinstance(user, dict)
                return self._html(
                    200,
                    views.order_page(
                        order,
                        user_name=str(user["name"]),
                        cart_count=int(session["cart_count"]),  # type: ignore[arg-type]
                    ),
                )
            if path.startswith("/static/"):
                return self._static(path[len("/static/") :])

            # API
            if path == "/api/health":
                enabled = store.get_defects()["enabled"]
                return self._json(
                    200,
                    {
                        "status": "ok",
                        "service": "demo-sut",
                        "version": "0.1.0",
                        "defects": enabled,
                    },
                )
            if path == "/api/session":
                email = self._require_email_api()
                if email is None:
                    return
                return self._json(200, store.get_session(email))
            if path == "/api/cart":
                email = self._require_email_api()
                if email is None:
                    return
                return self._json(200, store.get_cart(email))
            if path == "/api/coupons":
                email = self._require_email_api()
                if email is None:
                    return
                return self._json(200, {"coupons": store.get_coupons(email)})
            if path == "/api/orders":
                email = self._require_email_api()
                if email is None:
                    return
                return self._json(200, {"orders": store.list_orders(email)})
            if path.startswith("/api/orders/"):
                order_id = unquote(path[len("/api/orders/") :])
                email = self._require_email_api()
                if email is None:
                    return
                return self._json(200, {"order": store.get_order(email, order_id)})

            # demo 控制面
            if path == "/__demo/defects":
                return self._json(200, store.get_defects())
            if path == "/__demo/faults":
                return self._json(200, store.get_faults())
            if path == "/__demo/state":
                return self._json(200, store.debug_state())
            if path == "/__demo/reset":
                # 供无状态浏览器用例在每次尝试前重置演示数据（幂等，返回当前缺陷集合）。
                store.reset()
                return self._json(200, {"ok": True, "reset": True})

            if path.startswith(("/api/", "/__demo/")):
                return self._error(404, "not_found", "接口不存在")
            return self._html(404, views.not_found_page("页面不存在"))

        # ---------------- POST ----------------
        if method == "POST":
            if path == "/api/login":
                body = self._read_json()
                next_path = _safe_next(body.get("next"))
                token, email = store.login(body.get("email"))
                session = store.get_session(email)
                user = session["user"]
                assert isinstance(user, dict)
                headers = {"Set-Cookie": f"{COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Lax"}
                return self._json(
                    200,
                    {
                        "ok": True,
                        "next": next_path,
                        "email": email,
                        "member": bool(user["member"]),
                    },
                    headers,
                )
            if path == "/api/logout":
                store.logout(self._token())
                return self._json(
                    200,
                    {"ok": True},
                    {"Set-Cookie": f"{COOKIE_NAME}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"},
                )
            if path == "/__demo/reset":
                body = self._read_json()
                defects = body.get("defects")
                if defects is not None and not isinstance(defects, list):
                    raise StoreError("bad_request", "defects 必须是字符串数组")
                enabled = store.reset(defects)
                return self._json(200, {"ok": True, "enabled": enabled})
            if path == "/__demo/faults":
                body = self._read_json()
                return self._json(200, {"ok": True, **store.set_faults(body)})
            if path == "/__demo/defects":
                raise StoreError("method_not_allowed", "请使用 PUT /__demo/defects", status=405)

            if path == "/api/cart/items":
                email = self._require_email_api()
                if email is None:
                    return
                body = self._read_json()
                cart = store.set_cart_item(email, body.get("sku"), body.get("qty"))
                return self._json(200, {"ok": True, "cart": cart})
            if path == "/api/quote":
                email = self._require_email_api()
                if email is None:
                    return
                body = self._read_json()
                result = store.quote(
                    email,
                    _str_or_none(body.get("coupon")),
                    bool(body.get("member_discount")),
                )
                return self._json(200, result)
            if path == "/api/orders":
                email = self._require_email_api()
                if email is None:
                    return
                body = self._read_json()
                order, replayed = store.create_order(
                    email,
                    _str_or_none(body.get("coupon")),
                    bool(body.get("member_discount")),
                    self.headers.get("Idempotency-Key"),
                )
                return self._json(200 if replayed else 201, {"order": order, "replayed": replayed})
            if path.startswith("/api/orders/") and path.endswith("/pay"):
                order_id = unquote(path[len("/api/orders/") : -len("/pay")])
                email = self._require_email_api()
                if email is None:
                    return
                self._read_json()
                result = store.pay_order(email, order_id)
                return self._json(200, result)

            if path.startswith(("/api/", "/__demo/")):
                return self._error(404, "not_found", "接口不存在")
            return self._error(405, "method_not_allowed", "不支持的请求方法")

        # ---------------- PUT ----------------
        if method == "PUT":
            if path == "/__demo/defects":
                body = self._read_json()
                enabled = body.get("enabled")
                if not isinstance(enabled, list) or not all(isinstance(x, str) for x in enabled):
                    raise StoreError("bad_request", "enabled 必须是字符串数组")
                result = store.set_defects(enabled)
                return self._json(200, {"ok": True, **result})
            if path.startswith(("/api/", "/__demo/")):
                return self._error(404, "not_found", "接口不存在")
            return self._error(405, "method_not_allowed", "不支持的请求方法")

        return self._error(405, "method_not_allowed", "不支持的请求方法")

    def do_GET(self) -> None:  # noqa: N802
        self._handle("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._handle("POST")

    def do_PUT(self) -> None:  # noqa: N802
        self._handle("PUT")


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="TraceProof demo SUT（结算应用，8 个缺陷注入开关）")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1）")
    parser.add_argument("--port", type=int, default=8790, help="监听端口（默认 8790；0 表示随机端口）")
    parser.add_argument(
        "--defects",
        default=os.environ.get("DEMO_SUT_DEFECTS", ""),
        help="启动时开启的缺陷开关，逗号分隔（也可用环境变量 DEMO_SUT_DEFECTS）",
    )
    parser.add_argument("--verbose", action="store_true", help="输出访问日志到 stderr")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    ids = [item.strip() for item in args.defects.replace(";", ",").split(",") if item.strip()]
    unknown = sorted(set(ids) - DEFECT_IDS)
    if unknown:
        print(
            f"未知缺陷开关: {', '.join(unknown)}（可选: {', '.join(sorted(DEFECT_IDS))}）",
            file=sys.stderr,
        )
        return 2
    store = Store(initial_defects=ids)
    server = DemoServer((args.host, args.port), store, verbose=args.verbose)
    host, port = server.server_address[:2]
    enabled = store.get_defects()["enabled"]
    print(
        f"demo-sut listening on http://{host}:{port}  defects={','.join(enabled) if enabled else '-'}",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
