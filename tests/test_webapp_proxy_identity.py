"""Proxy identity of the Webapp listener when it is bound dual-stack (`::`).

An IPv4 client of a dual-stack socket arrives as the IPv4-mapped peer
``::ffff:a.b.c.d``. These tests pin that a trusted IPv4 proxy stays trusted
(X-Forwarded-Proto honoured, cookies Secure behind HTTPS) and that nothing
beyond the configured proxies becomes trusted.
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import socket
import unittest
from pathlib import Path
from unittest import mock

try:
    import httpx
    import uvicorn
    from starlette.applications import Starlette
    from starlette.requests import Request
    from starlette.responses import Response
    from starlette.routing import Route
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    HAVE_STACK = True
except ImportError:  # the add-on repository stays testable on its own
    HAVE_STACK = False

LAUNCHER = Path(__file__).resolve().parents[1] / "hermes_agent" / "gateway-launcher.py"


def load_launcher():
    spec = importlib.util.spec_from_file_location("ha_gateway_launcher_proxy", LAUNCHER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def dual_stack_available() -> bool:
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
            sock.bind(("::", 0))
        return True
    except OSError:
        return False


def ipv6_loopback_available() -> bool:
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as sock:
            sock.bind(("::1", 0))
        return True
    except OSError:
        return False


class WidenTests(unittest.TestCase):
    def setUp(self) -> None:
        self.launcher = load_launcher()

    def widen(self, value):
        env = {} if value is None else {"FORWARDED_ALLOW_IPS": value}
        with mock.patch.dict(os.environ, env, clear=True):
            self.launcher._widen_forwarded_allow_ips()
            return os.environ["FORWARDED_ALLOW_IPS"]

    def test_default_loopback_proxy_gains_its_mapped_form(self) -> None:
        self.assertEqual(self.widen(None), "127.0.0.1,::ffff:127.0.0.1")
        self.assertEqual(self.widen("  "), "127.0.0.1,::ffff:127.0.0.1")

    def test_ipv4_hosts_and_networks_gain_mapped_forms_only(self) -> None:
        self.assertEqual(
            self.widen("172.30.32.2, 192.168.0.0/16, ::1, proxy.local"),
            "172.30.32.2,192.168.0.0/16,::1,proxy.local,"
            "::ffff:172.30.32.2,::ffff:192.168.0.0/112",
        )

    def test_wildcard_is_untouched_and_widening_is_idempotent(self) -> None:
        self.assertEqual(self.widen("*"), "*")
        once = self.widen("10.0.0.1")
        self.assertEqual(self.widen(once), once)


@unittest.skipUnless(HAVE_STACK, "uvicorn/starlette/httpx not installed")
class ProxyIdentityTests(unittest.TestCase):
    """ASGI level: the exact mapped peer a dual-stack socket produces."""

    @staticmethod
    async def scheme_for(trusted: str, peer: str, proto: str | None) -> str:
        seen = {}

        async def app(scope, receive, send):
            seen["scheme"] = scope["scheme"]

        headers = [(b"x-forwarded-proto", proto.encode())] if proto else []
        scope = {"type": "http", "scheme": "http", "headers": headers, "client": (peer, 5)}
        await ProxyHeadersMiddleware(app, trusted_hosts=trusted)(scope, None, None)
        return seen["scheme"]

    def test_bug_reproduction_mapped_peer_misses_an_ipv4_entry(self) -> None:
        scheme = asyncio.run(self.scheme_for("10.0.0.5", "::ffff:10.0.0.5", "https"))
        self.assertEqual(scheme, "http")

    def test_widened_list_trusts_the_mapped_ipv4_proxy(self) -> None:
        launcher = load_launcher()
        trusted = launcher._with_mapped_ipv4("10.0.0.5")
        self.assertEqual(asyncio.run(self.scheme_for(trusted, "::ffff:10.0.0.5", "https")), "https")
        self.assertEqual(asyncio.run(self.scheme_for(trusted, "10.0.0.5", "https")), "https")

    def test_widening_does_not_trust_other_peers(self) -> None:
        trusted = load_launcher()._with_mapped_ipv4("10.0.0.5")
        for peer in ("::ffff:10.0.0.6", "10.0.0.6", "::ffff:192.0.2.1", "2001:db8::5"):
            with self.subTest(peer):
                self.assertEqual(asyncio.run(self.scheme_for(trusted, peer, "https")), "http")


@unittest.skipUnless(HAVE_STACK, "uvicorn/starlette/httpx not installed")
@unittest.skipUnless(dual_stack_available(), "no dual-stack IPv6 socket in this environment")
class DualStackSocketTests(unittest.IsolatedAsyncioTestCase):
    """Real sockets: a listener on `::` reached over IPv4 and IPv6."""

    async def serve(self, trusted: str):
        async def cookie(request: Request) -> Response:
            response = Response(request.url.scheme)
            response.set_cookie("sid", "x", secure=request.url.scheme == "https", httponly=True)
            return response

        app = Starlette(routes=[Route("/", cookie)])
        sock = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
        sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        sock.bind(("::", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(
            uvicorn.Config(app, log_level="error", proxy_headers=True, forwarded_allow_ips=trusted)
        )
        task = asyncio.create_task(server.serve(sockets=[sock]))
        while not server.started:
            await asyncio.sleep(0.01)
        self.addAsyncCleanup(self.stop, server, task)
        return port

    @staticmethod
    async def stop(server, task):
        server.should_exit = True
        await task

    async def get(self, host: str, port: int, proto: str | None):
        headers = {"X-Forwarded-Proto": proto} if proto else {}
        url = f"http://[{host}]:{port}/" if ":" in host else f"http://{host}:{port}/"
        async with httpx.AsyncClient(trust_env=False) as client:
            return await client.get(url, headers=headers)

    def secure(self, response) -> bool:
        return "secure" in response.headers["set-cookie"].lower()

    async def test_ipv4_clients(self) -> None:
        trusted = load_launcher()._with_mapped_ipv4("127.0.0.1")
        port = await self.serve(trusted)
        direct = await self.get("127.0.0.1", port, None)
        self.assertEqual(direct.text, "http")
        self.assertFalse(self.secure(direct))
        proxied = await self.get("127.0.0.1", port, "https")
        self.assertEqual(proxied.text, "https")
        self.assertTrue(self.secure(proxied))
        self.assertIn("httponly", proxied.headers["set-cookie"].lower())

    async def test_unwidened_list_is_the_reported_regression(self) -> None:
        port = await self.serve("127.0.0.1")
        proxied = await self.get("127.0.0.1", port, "https")
        self.assertEqual(proxied.text, "http")
        self.assertFalse(self.secure(proxied))

    async def test_untrusted_ipv4_proxy_is_still_ignored(self) -> None:
        port = await self.serve(load_launcher()._with_mapped_ipv4("10.9.9.9"))
        proxied = await self.get("127.0.0.1", port, "https")
        self.assertEqual(proxied.text, "http")
        self.assertFalse(self.secure(proxied))

    @unittest.skipUnless(ipv6_loopback_available(), "no IPv6 loopback in this environment")
    async def test_ipv6_clients(self) -> None:
        trusted = load_launcher()._with_mapped_ipv4("127.0.0.1,::1")
        port = await self.serve(trusted)
        direct = await self.get("::1", port, None)
        self.assertEqual(direct.text, "http")
        self.assertFalse(self.secure(direct))
        proxied = await self.get("::1", port, "https")
        self.assertEqual(proxied.text, "https")
        self.assertTrue(self.secure(proxied))


if __name__ == "__main__":
    unittest.main()
