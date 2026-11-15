# 测试阅读说明：本文件覆盖“管理员设备公钥及撤销”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline tests for administrator device ownership, enrollment and revocation."""
import base64
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from jimi_remote_accounts import AccountError, AdminAccounts, PAIR_SECONDS, PROOF_PREFIX


def new_device():
    key = ec.generate_private_key(ec.SECP256R1())
    public = key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return key, base64.b64encode(public).decode()


def sign(key, challenge):
    return base64.b64encode(key.sign(PROOF_PREFIX + challenge.encode(), ec.ECDSA(hashes.SHA256()))).decode()


class DeviceAccountsTests(unittest.TestCase):
    def setUp(self):
        folder = Path('D:/JIMI测试输出')
        folder.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=folder, prefix='device-accounts-')
        self.addCleanup(self.temp.cleanup)
        self.store = AdminAccounts(self.temp.name)
        self.admin = self.store.create_device_account('小林')['username']
        self.key, self.public = new_device()
        self.channel = 'a' * 64

    def claim(self, username=None, public=None):
        code = self.store.issue_device_code(username or self.admin)['code']
        return self.store.claim_device(code, public or self.public, '测试手机')

    def bind(self):
        claim = self.claim()
        self.store.approve_device(claim['request_id'])
        return claim

    def challenge(self):
        return self.store.device_challenge(self.public, self.channel)['challenge']

    def login(self):
        challenge = self.challenge()
        return self.store.device_login(self.public, challenge, sign(self.key, challenge), self.channel)

    def test_public_key_cannot_login_until_comparison_and_local_approval(self):
        claim = self.claim()
        local = self.store.pending_devices()[0]
        self.assertEqual(local['comparison_code'], claim['comparison_code'])
        self.assertNotIn('poll_token', local)
        self.assertEqual(self.store.device_pair_status(claim['request_id'], '1' * 64, cancel=True)['state'], 'expired')
        with self.assertRaises(AccountError) as exc:
            self.challenge()
        self.assertEqual(exc.exception.code, 'DEVICE_NOT_ENROLLED')
        self.store.approve_device(claim['request_id'])
        with self.assertRaises(AccountError):
            self.store.issue_device_code(self.admin)
        self.assertEqual(self.store.device_pair_status(claim['request_id'], claim['poll_token'])['state'], 'approved')
        self.assertEqual(self.store.audit_page()['items'], [])
        token = self.login()['token']
        self.assertEqual(self.store.authenticate(token)['nickname'], '小林')
        self.assertEqual([i['message'] for i in self.store.audit_page()['items']], ['小林 登录了远程管理'])

    def test_replay_wrong_key_channel_or_expired_proof_cannot_login(self):
        self.bind()
        challenge = self.challenge()
        proof = sign(self.key, challenge)
        with self.assertRaises(AccountError):
            self.store.device_login(self.public, challenge, proof, 'b' * 64)
        self.store.device_login(self.public, challenge, proof, self.channel)
        with self.assertRaises(AccountError):
            self.store.device_login(self.public, challenge, proof, self.channel)
        challenge = self.challenge()
        wrong_key, _ = new_device()
        for private in (wrong_key, self.key):
            with self.assertRaises(AccountError):
                self.store.device_login(self.public, challenge, sign(private, challenge), self.channel)
        challenge = self.challenge()
        with patch('jimi_remote_accounts.time.time', return_value=time.time() + 61), self.assertRaises(AccountError):
            self.store.device_login(self.public, challenge, sign(self.key, challenge), self.channel)
        self.assertEqual(len(self.store.audit_page()['items']), 1)

    def test_only_one_concurrent_claim_and_approval_can_win(self):
        code = self.store.issue_device_code(self.admin)['code']
        def try_once(action):
            try:
                return action()
            except AccountError:
                return 'denied'
        def claim(_):
            return try_once(lambda: self.store.claim_device(code, self.public, '手机'))
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(claim, range(4)))
        self.assertEqual(results.count('denied'), 3)
        claim = next(item for item in results if item != 'denied')
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: try_once(lambda: self.store.approve_device(claim['request_id'])), range(2)))
        self.assertCountEqual(results, [None, 'denied'])

    def test_conflicting_approval_across_accounts_cannot_steal_first_binding(self):
        another = self.store.create_device_account('管理员乙')['username']
        first, second = self.claim(), self.claim(another)
        self.store.approve_device(first['request_id'])
        with self.assertRaises(AccountError):
            self.store.approve_device(second['request_id'])
        self.assertEqual([r['username'] for r in self.store.list_accounts() if r['paired']], [self.admin])

    def test_approver_sees_bounded_device_name_and_unambiguous_nicknames(self):
        self.store.create_device_account('Observer')
        with self.assertRaises(AccountError):
            self.store.create_device_account('OBSERVER')
        with self.assertRaises(AccountError):
            self.store.rename_nickname(self.admin, 'observer')
        code = self.store.issue_device_code(self.admin)['code']
        self.store.claim_device(code, self.public, '手机\u202e\r\n\u2028' + 'x' * 300)
        name = self.store.pending_devices()[0]['device_name']
        self.assertEqual(len(name), 64)
        self.assertRegex(name, r'^手机 x+$')

    def test_reissue_cancel_expiry_and_disable_make_tickets_unusable(self):
        first = self.claim()
        next_code = self.store.issue_device_code(self.admin)['code']
        with self.assertRaises(AccountError):
            self.store.approve_device(first['request_id'])
        second = self.store.claim_device(next_code, self.public, '手机')
        self.assertEqual(self.store.device_pair_status(second['request_id'], second['poll_token'], cancel=True)['state'], 'rejected')
        with self.assertRaises(AccountError):
            self.store.approve_device(second['request_id'])
        third = self.claim()
        self.store.set_enabled(self.admin, False)
        self.store.set_enabled(self.admin, True)
        with self.assertRaises(AccountError):
            self.store.approve_device(third['request_id'])
        fourth = self.claim()
        with patch('jimi_remote_accounts.time.time', return_value=time.time() + PAIR_SECONDS + 1):
            self.assertEqual(self.store.device_pair_status(fourth['request_id'], fourth['poll_token'])['state'], 'expired')
            self.assertEqual(self.store.pending_devices(), [])

    def test_throttling_limits_both_single_peer_and_distributed_code_guesses(self):
        def guess(peer):
            with self.assertRaises(AccountError) as exc:
                self.store.claim_device('000000', self.public, '手机', peer)
            return exc.exception.status
        self.assertEqual([guess('same') for _ in range(7)], [403] * 6 + [429])
        self.assertEqual([guess(str(n)) for n in range(19)], [403] * 18 + [429])

    def test_unbind_survives_restart_revokes_sessions_and_preserves_audit_names(self):
        self.bind()
        logged = self.login()
        token = logged['token']
        self.store.rename_nickname(self.admin, '新昵称')
        actor = self.store.authenticate(token)
        self.assertEqual(actor['username'], self.admin)
        self.assertEqual(actor['nickname'], '新昵称')
        proof = self.challenge()
        self.store.revoke_device(self.admin, actor=actor)
        self.assertIsNone(self.store.authenticate(token))
        with self.assertRaises(AccountError):
            self.store.device_login(self.public, proof, sign(self.key, proof), self.channel)
        self.store = AdminAccounts(self.temp.name)
        row = self.store.list_accounts()[0]
        self.assertTrue(row['ever_bound'])
        self.assertFalse(row['paired'])
        self.assertEqual([(i['actor'], i['action']) for i in self.store.audit_page()['items']], [('新昵称', 'device.unbind'), ('小林', 'login')])
        self.bind()
        self.store.set_enabled(self.admin, False)
        with self.assertRaises(AccountError) as exc:
            self.challenge()
        self.assertEqual(exc.exception.code, 'ADMIN_DISABLED')

    def test_old_desktop_unbind_confirmation_cannot_remove_a_new_phone(self):
        self.bind()
        previous = self.store.list_accounts()[0]['generation']
        self.store.revoke_device(self.admin)
        new_key, new_public = new_device()
        request = self.claim(public=new_public)
        self.store.approve_device(request['request_id'])
        with self.assertRaises(AccountError) as error:
            self.store.revoke_device(self.admin, expected_generation=previous)
        self.assertEqual(error.exception.status, 409)
        challenge = self.store.device_challenge(new_public, self.channel)['challenge']
        self.assertTrue(self.store.device_login(new_public, challenge, sign(new_key, challenge), self.channel)['token'])

    def test_legacy_migration_is_portable_and_removes_old_verifier_after_binding(self):
        folder = Path(self.temp.name) / 'legacy'
        folder.mkdir()
        with sqlite3.connect(folder / 'remote_admin_accounts.sqlite3') as db:
            db.executescript("CREATE TABLE accounts (id TEXT PRIMARY KEY,username TEXT NOT NULL,lookup TEXT UNIQUE NOT NULL,"
                             "salt BLOB NOT NULL,verifier BLOB NOT NULL,enabled INTEGER NOT NULL,generation INTEGER NOT NULL,created_at REAL NOT NULL);"
                             "INSERT INTO accounts VALUES ('old','管理员','管理员',X'12',X'34',1,1,0);PRAGMA user_version=1;")
        db.close()
        self.store = AdminAccounts(folder)
        self.admin = '管理员'
        self.assertEqual(self.store.list_accounts()[0]['nickname'], self.admin)
        self.bind()
        self.store = AdminAccounts(folder)
        self.assertEqual(self.login()['principal']['id'], 'old')
        with sqlite3.connect(self.store.path) as db:
            self.assertEqual(db.execute('SELECT verifier,salt FROM accounts').fetchone(), (b'', b''))
        db.close()
