import asyncio
import hashlib
import json
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import MagicMock, patch
from urllib.error import URLError

import jimitalk_phone as mobile
from jimi_remote_transport import SecureAdminTransport, TransportError
from jimi_server_connection import DIRECT_ROUTE_LOST, DIRECT_SERVER_URL, LEGACY_SERVER_URL, ServerRoute


class ServerRouteTests(IsolatedAsyncioTestCase):
    async def test_concurrent_probe_cancellation_and_late_timeout_keep_a_working_direct_route(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def delayed(_):
            entered.set()
            await release.wait()
            return False

        route = ServerRoute(LEGACY_SERVER_URL)
        with patch("jimi_server_connection.asyncio.to_thread", side_effect=delayed) as probe:
            first = route.start_probe()
            self.assertIs(route.refresh_in_background(), first)
            self.assertEqual(route.url, DIRECT_SERVER_URL)
            waiter = asyncio.create_task(route.prepare())
            await entered.wait()
            waiter.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await waiter
            route.reached(DIRECT_SERVER_URL)
            release.set()
            await first
            self.assertEqual(route.url, DIRECT_SERVER_URL)
            probe.assert_awaited_once()

    async def test_backup_stays_live_until_a_later_probe_succeeds(self):
        route = ServerRoute(LEGACY_SERVER_URL)
        with patch("jimi_server_connection._probe_direct", side_effect=[False, True]) as probe:
            await route.prepare()
            self.assertIsNone(route.refresh_in_background())
            route._retry_at = 0
            recovery = route.refresh_in_background()
            self.assertEqual(route.url, LEGACY_SERVER_URL)
            self.assertIs(route.refresh_in_background(), recovery)
            await recovery
            self.assertEqual(route.url, DIRECT_SERVER_URL)
            self.assertEqual(probe.call_count, 2)

    async def test_select_direct_or_legacy_at_startup(self):
        for reachable, expected in ((True, DIRECT_SERVER_URL), (False, LEGACY_SERVER_URL)):
            with self.subTest(reachable=reachable), patch("jimi_server_connection._probe_direct", return_value=reachable) as probe:
                route = ServerRoute(LEGACY_SERVER_URL)
                await route.prepare()
                await route.prepare()
                probe.assert_called_once()
                self.assertEqual(route.url, expected)

    async def test_explicit_server_does_not_probe_public_routes(self):
        route = ServerRoute("https://fixture.invalid")
        with patch("jimi_server_connection._probe_direct") as probe:
            await route.prepare()
            probe.assert_not_called()
        self.assertEqual(route.url, "https://fixture.invalid")


class RequestFailoverTests(TestCase):
    def test_phone_retries_get_on_legacy_and_preserves_account_scope(self):
        api = mobile.ApiClient(DIRECT_SERVER_URL)
        worker = mobile.ApiClient(api.route)
        ui = SimpleNamespace(api=api, phone="fixture")
        original_scope = hashlib.sha256(f"{LEGACY_SERVER_URL}\nfixture".encode()).hexdigest()
        self.assertEqual(mobile.MobileUI._cache_scope(ui), original_scope)
        response = MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps({"status": "ok"}).encode()
        with patch("jimitalk_phone.urllib.request.urlopen", side_effect=[URLError("offline"), response]) as send:
            self.assertEqual(worker.ping(), {"status": "ok"})
        self.assertEqual([call.args[0].full_url for call in send.call_args_list],
                         [DIRECT_SERVER_URL + "/api/ping", LEGACY_SERVER_URL + "/api/ping"])
        self.assertEqual(api.base_url, LEGACY_SERVER_URL)
        self.assertEqual(mobile.MobileUI._cache_scope(ui), original_scope)

    def test_phone_post_switches_future_requests_without_replay(self):
        api = mobile.ApiClient(DIRECT_SERVER_URL)
        with patch("jimitalk_phone.urllib.request.urlopen", side_effect=TimeoutError) as send:
            with self.assertRaises(mobile.ApiError):
                api.post("/api/send_msg", {"content": "fixture"})
        send.assert_called_once()
        self.assertEqual(api.base_url, LEGACY_SERVER_URL)

    def test_admin_connection_failure_closes_channel_and_selects_legacy(self):
        route = ServerRoute(DIRECT_SERVER_URL)
        wire = SecureAdminTransport(DIRECT_SERVER_URL, "fixture-certificate", route=route)
        wire._tls = MagicMock()
        wire._tls.outgoing.read.return_value = b"fixture"
        with patch("jimi_remote_transport._http",
                   side_effect=TransportError("offline", code="CONNECTION_ERROR")) as send:
            with self.assertRaises(TransportError) as error:
                wire.request("POST", "actions/announcement.save", values={"name": "fixture"})
        send.assert_called_once()
        self.assertEqual(error.exception.code, DIRECT_ROUTE_LOST)
        self.assertEqual(route.url, LEGACY_SERVER_URL)
        self.assertIsNone(wire._tls)
