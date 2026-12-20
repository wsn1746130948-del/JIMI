"""Permission SDK tests with fake accounts and private D: SQLite fixtures only."""
from pathlib import Path
from types import SimpleNamespace
import io
import json
import sqlite3
import tempfile
import time
import unittest
from urllib.parse import urlsplit
import zipfile

from jimi_function_access import FunctionAccess, FunctionAccessError, FunctionSession
from jimi_functions_protocol import FUNCTION_PERMISSIONS, validate_manifest


class PermissionManifestTests(unittest.TestCase):
    def manifest(self, **changes):
        return {"id": "example", "name": "测试", "version": "1.0.0", "entry": "index.html", **changes}

    def test_old_package_defaults_to_zero_permissions(self):
        value = validate_manifest(self.manifest())
        self.assertEqual(value["permissions"], [])
        self.assertEqual(value["sdk_version"], 1)

    def test_permissions_are_copied_and_validated(self):
        permissions = ["account.read", "chat.history.read"]
        result = validate_manifest(self.manifest(permissions=permissions))
        permissions.append("storage.write")
        self.assertEqual(result["permissions"], ["account.read", "chat.history.read"])
        for wrong in (["account.read", "account.read"], ["database.read"], "account.read", [True], [None]):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                validate_manifest(self.manifest(permissions=wrong))
        for wrong in (True, "1", 0, 2):
            with self.subTest(sdk=wrong), self.assertRaises(ValueError):
                validate_manifest(self.manifest(sdk_version=wrong))


class FunctionPermissionTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / "build")
        self.addCleanup(scratch.cleanup)
        self.path = Path(scratch.name) / "cache.sqlite3"
        self.scope = "a" * 64
        self.other_scope = "b" * 64
        def connect():
            db = sqlite3.connect(self.path)
            db.execute("CREATE TABLE IF NOT EXISTS cache(scope TEXT,name TEXT,payload TEXT,revision INTEGER)")
            return db
        self.store = SimpleNamespace(_cache_db=connect, _history_scope=self.scope, history=[])
        self.ui = SimpleNamespace(store=self.store, phone="fixture-user", api=SimpleNamespace(base_url="https://example.invalid"),
            session={"nickname": "测试账号", "uid": "001", "password": "never-return", "api_key": "never-return"},
            _stopped=False, _full_account_ban=False, _cache_scope=lambda:self.scope,
            _policy_pending=lambda:False, feature_enabled=lambda name:True, friends=[], groups=[],
            _plus_quota_state=lambda:{"used": 5, "remaining": 15, "total":20,"is_plus":True,
                "limited":True,"reset_at":1234,"expires_at":4567,"device_id":"private-device",
                "api_key":"private-key","window_id":"private-window"})
        self.session = FunctionSession(self.ui, function_id="example", package_digest="c"*64,
                                       permissions=list(FUNCTION_PERMISSIONS))
        self.addCleanup(self.session.close)

    def insert(self, name, messages, *, scope=None):
        db=self.store._cache_db()
        try:
            with db:
                db.execute("INSERT INTO cache VALUES(?,?,?,1)",
                           (scope or self.scope,name,json.dumps({"messages": messages})))
        finally:
            db.close()

    def call(self, method, params=None, permission=None):
        return self.session.dispatch(method, params, granted=[permission] if permission else list(FUNCTION_PERMISSIONS))

    def test_missing_grant_and_undeclared_permission_never_read(self):
        with self.assertRaises(FunctionAccessError) as found:
            self.session.dispatch("account.get", {}, granted=[])
        self.assertEqual(found.exception.code,"PERMISSION_DENIED")
        self.ui.session = object()  # Deliberately unreadable, check must fail first.
        with self.assertRaises(FunctionAccessError) as found:
            self.session.dispatch("account.get", {}, granted=[])
        self.assertEqual(found.exception.code,"SESSION_REVOKED")
        session=FunctionSession(self.ui,function_id="no-permissions",package_digest="d"*64,permissions=[])
        with self.assertRaises(FunctionAccessError) as found:
            session.dispatch("account.get", {}, granted=["account.read"])
        self.assertEqual(found.exception.code,"PERMISSION_DENIED")

    def test_each_method_checks_its_own_grant_and_rejects_unknown_methods(self):
        with self.assertRaises(FunctionAccessError) as found:
            self.call("search.history.list",permission="account.read")
        self.assertEqual(found.exception.code,"PERMISSION_DENIED")
        with self.assertRaises(FunctionAccessError) as found:
            self.call("sql.query",{"sql":"select * from cache"})
        self.assertEqual(found.exception.code,"METHOD_NOT_SUPPORTED")

    def test_account_only_returns_public_fields(self):
        self.assertEqual(self.call("account.get",permission="account.read"),
                         {"account":"fixture-user","nickname":"测试账号","uid":"001"})
        with self.assertRaises(FunctionAccessError):
            self.call("account.get", {"phone":"someone-else"})

    def test_personalization_projects_only_ranked_public_labels_for_current_account(self):
        import jimi_personalization as personalization
        from jimi_interest_catalog import public_interest_summary

        scope = personalization._settings_scope(self.ui)
        choice = {"enabled": True, "basic_enabled": False}
        self.store.settings = {personalization._SETTING: {scope: choice}}
        profile = personalization._Profile(scope, self.ui.session, loaded=True)
        self.ui._personal_interest = profile
        now = time.time()
        profile.shared = {"anime_scifi": (48, now), "app_weread": (100, now), "study": (0, now)}
        profile.shared_active = set(profile.shared)
        profile.entries = {"anime": (15, now, 3, now, 6), "music": (20, now, 1, now, 1)}
        profile.city = ("private-city", now)
        profile.titles["private-title"] = ("anime", 100, now)
        expected = {"interests": [{"category": "anime", "label": "科幻番剧"},
                                  {"category": "anime", "label": "动漫"}]}
        self.assertEqual(self.call("personalization.get", permission="personalization.read"), expected)
        with self.assertRaises(FunctionAccessError) as exc:
            self.call("personalization.get", permission="account.read")
        self.assertEqual(exc.exception.code, "PERMISSION_DENIED")
        with self.assertRaises(FunctionAccessError) as exc:
            self.call("personalization.get", {"uid": "other"})
        self.assertEqual(exc.exception.code, "INVALID_ARGUMENTS")
        undeclared = FunctionSession(self.ui, function_id="other", package_digest="e"*64, permissions=[])
        with self.assertRaises(FunctionAccessError):
            undeclared.dispatch("personalization.get", granted=["personalization.read"])
        choice["enabled"] = False
        self.assertEqual(self.call("personalization.get"), {"interests": []})
        choice.update(basic_enabled=True, basic_bookmarks={"1":["music"], "2":["music"]})
        self.assertEqual(self.call("personalization.get"), {"interests": [{"category": "music", "label": "音乐"}]})
        self.ui.session["uid"] = "002"
        with self.assertRaises(FunctionAccessError) as exc:
            self.call("personalization.get")
        self.assertEqual(exc.exception.code, "SESSION_REVOKED")
        self.assertEqual(personalization.function_recommendation_summary(self.ui), {"interests": []})
        keys = ["app_weread", [], "anime", "anime", *personalization.DETAIL_LABELS]
        rows = public_interest_summary(keys)["interests"]
        self.assertEqual(len(rows), 8)
        self.assertEqual(len({tuple(row.values()) for row in rows}), 8)

    def test_scope_server_logout_and_explicit_close_revoke(self):
        for mutate in (lambda:setattr(self,"scope",self.other_scope),
                       lambda:setattr(self.ui.api,"base_url","https://different.invalid"),
                       lambda:setattr(self.ui,"phone","another"),
                       lambda:setattr(self.ui,"session",dict(self.ui.session)), lambda:self.session.close()):
            with self.subTest(mutate=mutate):
                self.setUp()
                mutate()
                with self.assertRaises(FunctionAccessError) as found:
                    self.call("account.get")
                self.assertEqual(found.exception.code,"SESSION_REVOKED")

    def test_closing_or_switching_while_reading_discards_result(self):
        def changed():
            self.scope=self.other_scope
            return {"used":999,"is_plus":True}
        self.ui._plus_quota_state=changed
        with self.assertRaises(FunctionAccessError) as found:
            self.call("ai.usage.get")
        self.assertEqual(found.exception.code,"SESSION_REVOKED")

    def test_history_is_paginated_filtered_and_has_no_unrelated_metadata(self):
        self.store.history=[{"id":str(i),"type":"search","query":"q"+str(i),
                             "created_at":"2026-11-15","api_key":"never","results":["private"]}
                            for i in range(23)] + [{"id":"ai","type":"ai","query":"AI question",
                                                   "messages":[{"role":"assistant","content":"answer"}]}]
        first=self.call("search.history.list")
        self.assertEqual(len(first["items"]),10)
        self.assertEqual(first["next_offset"],10)
        self.assertEqual(set(first["items"][0]),{"id","query","created_at","type"})
        last=self.call("search.history.list",{"offset":20,"limit":10})
        self.assertEqual(len(last["items"]),3)
        self.assertIsNone(last["next_offset"])
        ai=self.call("ai.history.list")
        self.assertEqual(ai["items"][0]["message_count"],1)
        self.assertNotIn("messages",ai["items"][0])
        for params in ({"offset":True},{"limit":51},{"limit":0},{"offset":-1},{"path":"secret"}):
            with self.subTest(params=params), self.assertRaises(FunctionAccessError):
                self.call("search.history.list",params)
        self.store._history_scope=self.other_scope
        with self.assertRaises(FunctionAccessError):
            self.call("search.history.list")

    def test_room_listing_filters_other_accounts_and_private_chat(self):
        self.insert("chat:friend:peer",[{"id":"1","sender":"peer","msg":"hello","type":"text"}])
        self.insert("chat:private:secret",[{"msg":"secret chat"}])
        self.insert("chat:friend:other-account",[{"msg":"other"}],scope=self.other_scope)
        self.insert("settings",[])
        rows=self.call("chat.conversations.list")["items"]
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["kind"],"friend")
        self.assertNotIn("chat:friend",rows[0]["id"])
        result=self.call("chat.messages.list",{"conversation_id":rows[0]["id"]})
        self.assertEqual(result["items"][0]["text"],"hello")
        with self.assertRaises(FunctionAccessError):
            self.call("chat.messages.list",{"conversation_id":"chat:friend:peer"})

    def test_message_projection_and_pagination_do_not_return_hidden_fields(self):
        messages=[{"id":i,"msg":"message"+str(i),"sender":"peer","type":"text",
                   "token":"never","media_url":"file:///private","client_message_id":"private-index"}
                  for i in range(21)]
        messages.extend([{"id":21,"type":"recalled","msg":"withdrawn private text"},
                         {"id":22,"type":"image","msg":"/private/image","media_url":"https://private.invalid"}])
        self.insert("chat:group:1",messages)
        room=self.call("chat.conversations.list")["items"][0]["id"]
        page=self.call("chat.messages.list",{"conversation_id":room,"offset":20,"limit":10})
        self.assertEqual(len(page["items"]),3)
        self.assertIsNone(page["next_offset"])
        self.assertEqual(page["items"][1]["text"],"")
        self.assertEqual(page["items"][2]["text"],"")
        self.assertEqual(set(page["items"][0]),{"id","sender","sender_name","type","text","time","truncated"})

    def test_response_budget_returns_continuation_not_oversized_bridge_payload(self):
        self.insert("chat:friend:peer",[{"id":i,"type":"text","msg":"汉"*9000} for i in range(50)])
        room=self.call("chat.conversations.list")["items"][0]["id"]
        result=self.call("chat.messages.list",{"conversation_id":room,"limit":50})
        self.assertLess(len(json.dumps(result,ensure_ascii=False).encode("utf8")),192*1024)
        self.assertTrue(result["items"][0]["truncated"])
        self.assertEqual(result["next_offset"],len(result["items"]))

    def test_usage_projection_does_not_return_keys_device_ids_or_window_ids(self):
        result=self.call("ai.usage.get")
        self.assertEqual(result["used"],5)
        self.assertEqual(result["remaining"],15)
        self.assertNotIn("device_id",result)
        self.assertNotIn("api_key",result)
        self.assertNotIn("window_id",result)

    def test_new_launch_revokes_previous_and_host_can_revoke_all(self):
        access=FunctionAccess(self.ui)
        verified={"id":"example","sha256":"c"*64,"permissions":["account.read"]}
        a=access.begin(verified)
        b=access.begin(verified)
        self.assertTrue(a.closed)
        self.assertFalse(b.closed)
        access.close_all()
        self.assertTrue(b.closed)


class SignedPermissionPackageTests(unittest.TestCase):
    """Publish and open through in-process Flask only, with a disposable signer."""
    @classmethod
    def setUpClass(cls):
        import test_functions_publication as publication
        publication.FeaturePublicationTests.setUpClass.__func__(cls)

    def setUp(self):
        import test_functions_publication as publication
        publication.FeaturePublicationTests.setUp(self)
        archive=self.root / "permission-test.zip"
        with zipfile.ZipFile(archive,"w") as output:
            output.writestr("function.json",json.dumps({"id":"example","name":"Permission fixture",
                "version":"1.0.0","entry":"index.html","permissions":["account.read"]}))
            output.writestr("index.html","<html><body>fixture</body></html>")
        self.publisher.publish(archive)

    def phone(self):
        from jimi_functions_client import FunctionLibrary
        def fetch(request,**kwargs):
            with self.client.get(urlsplit(request.full_url).path) as response:
                self.assertEqual(response.status_code,200)
                return io.BytesIO(response.data)
        return FunctionLibrary(self.root / "phone","a"*64,"http://localhost",self.public,
                               opener=SimpleNamespace(open=fetch))

    def test_signed_permissions_roundtrip_and_offline_manifest_consistency(self):
        phone=self.phone()
        phone.apply_catalog(self.publisher.catalog())
        phone.install("example")
        opening=phone.opening("example")
        self.assertEqual(opening["permissions"],["account.read"])
        self.assertEqual(opening["sdk_version"],1)
        self.assertEqual(self.phone().opening("example"),opening)
        # Even a separately signed catalog cannot add permissions that the
        # exact package did not declare. Reopening must compare both sources.
        envelope=self.publisher.catalog()
        envelope["payload"]["items"][0]["permissions"].append("chat.history.read")
        forged=self.signer._sign(envelope["payload"],self.key)
        (Path(opening["root"]) / ".jimi-receipt").write_text(json.dumps(forged),encoding="utf8")
        with self.assertRaises(ValueError):
            self.phone().opening("example")

    def test_install_rejects_signed_manifest_permission_mismatch(self):
        envelope=self.publisher.catalog()
        envelope["payload"]["items"][0]["permissions"]=["storage.write"]
        mismatched=self.signer._sign(envelope["payload"],self.key)
        phone=self.phone()
        phone.apply_catalog(mismatched)
        with self.assertRaises(ValueError):
            phone.install("example")


if __name__ == "__main__":
    unittest.main()
