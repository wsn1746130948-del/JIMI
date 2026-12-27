"""Offline tests using signed requests, never contacting JIMI or using a real account."""
import base64
import hashlib
import json
from pathlib import Path
import secrets
import tempfile
import threading
import time
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from flask import Flask

from jimi_secure_groups_server import SecureGroups


def b64(value):
    return base64.b64encode(value).decode()


class Directory:
    def users(self):
        return {"A": "a", "B": "b"}

    def uids(self):
        return {"A": "uid-A", "B": "uid-B"}

    def allowed(self, phone):
        return True


class Device:
    def __init__(self, client, phone):
        self.client = client
        self.prv = ec.generate_private_key(ec.SECP256R1())
        raw = self.prv.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        self.key = b64(raw)
        self.grant = client.post("/api/secure-groups/verify-password", base_url="https://localhost",
                                 json={"phone": phone, "password": phone.lower(), "public_key": self.key}).json["grant"]
        self.seq = 0

    def call(self, op, **fields):
        self.seq += 1
        if "welcome" in fields and "welcome_signature" not in fields:
            fields["welcome_signature"] = b64(self.prv.sign(
                b"JIMI MLS welcome v1\0" + hashlib.sha256(base64.b64decode(fields["welcome"]) + base64.b64decode(self.key)).digest(), ec.ECDSA(hashes.SHA256())))
        raw = json.dumps({"seq": self.seq, **fields}).encode()
        msg = b"JIMI vault v1\0" + op.encode() + b"\0" + hashlib.sha256(self.grant.encode()).digest() + hashlib.sha256(raw).digest()
        return self.client.post("/api/secure-groups/" + op, base_url="https://localhost", data=raw, content_type="application/json",
                                headers={"X-Jimi-Vault-Grant": self.grant,
                                         "X-Jimi-Device-Signature": b64(self.prv.sign(msg, ec.ECDSA(hashes.SHA256())))})

    def sweep(self, timestamp, ack=()):
        nonce = secrets.token_hex(16)
        raw = json.dumps({"key": self.key, "time": timestamp, "nonce": nonce, "ack": list(ack)}).encode()
        signature = self.prv.sign(b"JIMI vault sweep v1\0" + hashlib.sha256(raw).digest(), ec.ECDSA(hashes.SHA256()))
        result = self.client.post("/api/secure-groups/sweep", base_url="https://localhost", data=raw,
                                  content_type="application/json", headers={"X-Jimi-Device-Signature": b64(signature)})
        if result.status_code == 200:
            assert result.json["nonce"] == nonce
        return result


def wire(gid, epoch, kind):
    # Synthetic ciphertext only; endpoint AEAD/signature verification belongs to MLS.
    return b64(bytes.fromhex("00010002") + bytes([16]) + bytes.fromhex(gid) + epoch.to_bytes(8, "big")
               + bytes([kind, 0, 28]) + secrets.token_bytes(28) + bytes([48]) + secrets.token_bytes(48))


class SecureGroupTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.app = Flask(__name__)
        self.directory = Directory()
        self.service = SecureGroups(Path(folder.name) / "db", self.directory, threading.RLock(), lambda _: True)
        self.service.install(self.app)
        self.client = self.app.test_client()

    def enrolled_room(self):
        owner, guest = Device(self.client, "A"), Device(self.client, "B")
        for device in (owner, guest):
            self.assertEqual(device.call("enroll").json, {"status": "success"})
        gid = secrets.token_hex(16)
        self.assertEqual(owner.call("create", group=gid).json, {"status": "success"})
        return owner, guest, gid

    def test_member_listing_and_decline_consume_only_matching_offer(self):
        owner, guest, gid = self.enrolled_room()
        self.assertEqual(owner.call("roster", group=gid).json, {
            "status": "success", "owner": owner.key,
            "members": [{"key": owner.key, "uid": "uid-A", "active": True}],
        })
        kid = secrets.token_hex(16)
        package = b64(bytes.fromhex("00010005") + secrets.token_bytes(48))
        guest.call("offer", kid=kid, group=gid, mls=package)
        for op in ("roster", "requests", "decide-no"):
            response = guest.call(op, group=gid, kid=kid)
            self.assertEqual((response.status_code, response.json["code"]), (403, "VAULT_DEVICE_DENIED"))
        for op in ("requests", "read", "notices"):
            self.assertEqual(owner.call(op, group=gid, after=True).status_code, 400)
        self.assertEqual(owner.call("requests", group=gid).json["requests"][0]["kid"], kid)
        self.assertEqual(owner.call("decide-no", group=gid, kid=kid).json, {"status": "success"})
        self.assertEqual(owner.call("decide-no", group=gid, kid=kid).json["code"], "VAULT_INVALID")
        self.assertEqual(owner.call("requests", group=gid).json["requests"], [])
        self.assertEqual(owner.call("lookup", kid=kid).status_code, 403)

    def test_notice_ack_is_device_scoped_and_dissolve_retry_needs_pending_notice(self):
        owner, guest, gid = self.enrolled_room()
        self.assertEqual(owner.call("dissolve", group=gid).status_code, 200)
        self.assertEqual(owner.call("dissolve", group=gid).status_code, 200)
        entries = owner.call("notices").json
        self.assertTrue(entries["complete"])
        self.assertEqual(len(entries["notices"]), 1)
        notice = entries["notices"][0]
        self.assertEqual(set(notice), {"id", "hash"})
        self.assertEqual(guest.call("ack", id=notice["id"]).status_code, 200)
        self.assertEqual(owner.call("notices").json, entries)
        self.assertEqual(owner.call("notices", after=notice["id"]).json["notices"], [])
        self.assertEqual(owner.call("ack", id=notice["id"]).status_code, 200)
        self.assertEqual(owner.call("notices").json["notices"], [])
        self.assertEqual(owner.call("dissolve", group=gid).status_code, 403)

    def test_rejected_or_failed_commit_rolls_back_seq_epoch_and_invitation(self):
        owner, guest, gid = self.enrolled_room()
        kid = secrets.token_hex(16)
        package = b64(bytes.fromhex("00010005") + secrets.token_bytes(48))
        guest.call("offer", kid=kid, group=gid, mls=package)
        fields = dict(group=gid, kid=kid, add=guest.key, mls=wire(gid, 0, 3),
                      welcome=b64(bytes.fromhex("00010003") + secrets.token_bytes(32)))
        seq = owner.seq + 1
        denied = owner.call("commit", **fields, welcome_signature=b64(b"invalid"))
        self.assertEqual((denied.status_code, denied.json["code"]), (403, "VAULT_DEVICE_DENIED"))
        # Fail the final insert, after advancing the epoch and consuming the offer.
        with closing(self.service.database()) as db:
            db.execute("CREATE TRIGGER offline_abort BEFORE INSERT ON frames "
                       "BEGIN SELECT RAISE(ABORT, 'fixture'); END")
            conflict = owner.call("commit", **fields, seq=seq)
            self.assertEqual((conflict.status_code, conflict.json["code"]), (409, "VAULT_CONFLICT"))
            self.assertEqual(db.execute("SELECT epoch FROM rooms").fetchone(), (0,))
            self.assertEqual(db.execute("SELECT count(*) FROM members").fetchone(), (1,))
            self.assertEqual(db.execute("SELECT kid FROM requests").fetchone(), (kid,))
            self.assertEqual(db.execute("SELECT seq FROM devices WHERE key=?", (owner.key,)).fetchone(), (seq - 1,))
            db.execute("DROP TRIGGER offline_abort")
        success = owner.call("commit", **fields, seq=seq)
        self.assertEqual(success.status_code, 200)
        self.assertEqual(owner.call("commit", **fields).json, success.json)
        self.assertEqual(guest.call("read", group=gid).json["frames"], [])
        self.assertEqual(guest.call("list").json["rooms"][0]["since"], 1)

    def test_send_switch_does_not_disable_existing_history(self):
        owner, guest, gid = self.enrolled_room()
        self.assertEqual(owner.call("commit", group=gid, mls=wire(gid, 0, 3)).status_code, 200)
        frame = wire(gid, 1, 1)
        sent = owner.call("send", group=gid, mls=frame)
        self.assertEqual(sent.status_code, 200)
        self.service.enabled = lambda flag: flag != "send_messages"
        for op in ("create", "commit", "send", "put-chunk"):
            response = owner.call(op, group=gid, mls=frame)
            self.assertEqual((response.status_code, response.json["code"]), (403, "VAULT_DEVICE_DENIED"))
        frames = owner.call("read", group=gid).json["frames"]
        self.assertEqual(frames[-1], {"id": sent.json["id"], "mls": frame})
        self.assertEqual(guest.call("read", group=gid).status_code, 403)

    def test_https_password_and_rate_limit(self):
        path = "/api/secure-groups/verify-password"
        self.assertEqual(self.client.post(path, json={}).json["code"], "VAULT_HTTPS_REQUIRED")
        self.assertEqual(self.client.post(path, headers={"X-Forwarded-Proto": "https"}, json={}).status_code, 403)
        opts = {"base_url": "https://localhost", "json": {"phone": "A", "password": "a"}}
        self.assertEqual(self.client.post(path, **opts).json, {"status": "success", "phone": "A", "uid": "uid-A"})
        with patch.object(self.directory, "allowed", return_value=False):
            self.assertEqual(self.client.post(path, **opts).status_code, 403)
        opts["json"]["password"] = "wrong"
        for _ in range(8):
            self.assertEqual(self.client.post(path, **opts).status_code, 401)
        self.assertEqual(self.client.post(path, **opts).status_code, 429)

    def test_archive_membership_rekey_and_device_replacement(self):
        a, b = Device(self.client, "A"), Device(self.client, "B")
        gid = secrets.token_hex(16)
        for d in (a, b):
            self.assertEqual(d.call("enroll").status_code, 200)
        self.assertEqual(a.call("create", group=gid).status_code, 200)
        self.assertEqual(b.call("read", group=gid).status_code, 403)
        self.assertEqual(a.call("send", group=gid, mls=b64(b"plaintext")).status_code, 400)
        self.assertEqual(a.call("send", group=gid, mls=wire(gid, 0, 1)).status_code, 409)
        kid = secrets.token_hex(16)
        package = b64(bytes.fromhex("00010005") + secrets.token_bytes(80))
        self.assertEqual(b.call("offer", kid=kid, mls=package).status_code, 200)
        self.assertEqual(b.call("offer", kid=kid, mls=package).status_code, 200)
        self.assertEqual(a.call("lookup", kid=kid).json["mls"], package)
        self.assertEqual(a.call("commit", group=gid, add=b.key, kid=kid, welcome=b64(bytes.fromhex("00010003") + secrets.token_bytes(30)),
                                mls=wire(gid, 0, 3)).status_code, 200)
        self.assertEqual(a.call("lookup", kid=kid).status_code, 403)
        self.assertEqual(b.call("welcome", group=gid).json["inviter"], a.key)
        self.assertEqual(b.call("read", group=gid).json["frames"], [])
        frame = wire(gid, 1, 1)
        self.assertEqual(a.call("send", group=gid, mls=frame).status_code, 200)
        self.assertEqual(a.call("send", group=gid, mls=frame).status_code, 200)
        self.assertEqual([r["mls"] for r in b.call("read", group=gid).json["frames"]], [frame])
        new = Device(self.client, "A")
        conflict = new.call("enroll")
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(new.call("replace", previous_key=b.key).status_code, 409)
        self.assertEqual(new.call("replace", previous_key=conflict.json["previous_key"]).status_code, 200)
        self.assertEqual(new.call("list").json["rooms"], [])
        self.assertEqual(new.call("read", group=gid).status_code, 403)
        self.assertEqual(a.call("status").status_code, 403)
        self.assertEqual(b.call("send", group=gid, mls=wire(gid, 1, 1)).status_code, 409)
        self.assertEqual(b.call("commit", group=gid, remove=a.key, mls=wire(gid, 1, 3)).status_code, 200)
        self.assertEqual(b.call("send", group=gid, mls=wire(gid, 2, 1)).status_code, 200)

    def test_password_grant_alone_and_repeat_signature_cannot_reopen(self):
        device = Device(self.client, "A")
        self.assertEqual(device.call("enroll").status_code, 200)
        self.assertEqual(device.call("status").status_code, 200)
        device.seq -= 1
        self.assertEqual(device.call("status").status_code, 403)
        stranger = Device(self.client, "A")
        stranger.grant = device.grant
        self.assertEqual(stranger.call("status").status_code, 403)
        self.assertEqual(device.call("retire").status_code, 200)
        self.assertEqual(device.call("enroll").status_code, 403)

    def test_queued_approval_and_bounded_attachment_history(self):
        a, b = Device(self.client, "A"), Device(self.client, "B")
        for device in (a, b):
            self.assertEqual(device.call("enroll").status_code, 200)
        group = secrets.token_hex(16)
        blob = secrets.token_hex(16)
        a.call("create", group=group)
        a.call("commit", group=group, mls=wire(group, 0, 3))
        cipher = b64(secrets.token_bytes(100))
        self.assertEqual(a.call("put-chunk", group=group, blob=blob, part=0, parts=2, cipher=cipher).status_code, 200)
        self.assertEqual(a.call("get-chunk", group=group, blob=blob, part=0).status_code, 403)
        msg = wire(group, 1, 1)
        self.assertEqual(a.call("send", group=group, mls=msg, blob=blob).status_code, 409)
        self.assertEqual(a.call("put-chunk", group=group, blob=blob, part=1, parts=2, cipher=cipher).status_code, 200)
        self.assertEqual(a.call("send", group=group, mls=msg, blob=blob).status_code, 200)
        self.assertEqual(a.call("get-chunk", group=group, blob=blob, part=0).json["cipher"], cipher)
        kid = secrets.token_hex(16)
        package = b64(bytes.fromhex("00010005") + secrets.token_bytes(50))
        self.assertEqual(b.call("offer", group=group, kid=kid, mls=package).status_code, 200)
        req = a.call("requests", group=group).json["requests"][0]
        self.assertEqual((req["kid"], req["uid"], req["old_key"]), (kid, "uid-B", ""))
        self.assertEqual(b.call("read", group=group).status_code, 403)
        commit = bytes.fromhex("0001000110" + group) + int(1).to_bytes(8, "big") + bytes.fromhex("01000000000003") + secrets.token_bytes(90)
        response = a.call("commit", group=group, mls=b64(commit), kid=kid, add=b.key,
                          welcome=b64(bytes.fromhex("00010003") + secrets.token_bytes(100)))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b.call("get-chunk", group=group, blob=blob, part=1).status_code, 403)
        self.assertEqual(a.call("send", group=group, mls=msg, blob=blob).status_code, 200)
        self.assertEqual(len(a.call("requests", group=group).json["requests"]), 0)
        self.assertEqual(b.call("retire").status_code, 200)
        new_b = Device(self.client, "B")
        self.assertEqual(new_b.call("enroll").status_code, 200)
        self.assertEqual(new_b.call("rejoin-list").json["rooms"], [{"group": group, "old_key": b.key}])
        self.assertEqual(new_b.call("list").json["rooms"], [])
        self.assertEqual(new_b.call("read", group=group).status_code, 403)

    def test_expired_upload_recovers_a_device_slot_with_older_unrelated_uploads(self):
        a, b = Device(self.client, "A"), Device(self.client, "B")
        groups = [secrets.token_hex(16), secrets.token_hex(16)]
        for device, group in zip((a, b), groups):
            device.call("enroll")
            device.call("create", group=group)
            device.call("commit", group=group, mls=wire(group, 0, 3))

        def start_upload(device, group):
            return device.call("put-chunk", group=group, blob=secrets.token_hex(16),
                               part=0, parts=2, cipher=b64(secrets.token_bytes(40)))

        self.assertEqual(start_upload(b, groups[1]).status_code, 200)
        for _ in range(4):
            self.assertEqual(start_upload(a, groups[0]).status_code, 200)
        self.assertEqual(start_upload(a, groups[0]).status_code, 429)
        with closing(self.service.database()) as db, db:
            db.execute("UPDATE blobs SET created=CASE WHEN key=? THEN 1 ELSE 2 END", (b.key,))
        self.assertEqual(start_upload(a, groups[0]).status_code, 200)
        with closing(self.service.database()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM blobs WHERE key=?", (a.key,)).fetchone()[0], 4)
            self.assertEqual(db.execute("SELECT count(*) FROM chunks").fetchone()[0], 5)

    def test_atomic_dissolve_racing_delivery_and_cleanup_receipts(self):
        a, b = Device(self.client, "A"), Device(self.client, "B")
        for d in (a, b):
            d.call("enroll")
        gid = secrets.token_hex(16)
        a.call("create", group=gid)
        def admit(epoch):
            kid = secrets.token_hex(16)
            b.call("offer", kid=kid, group=gid, mls=b64(bytes.fromhex("00010005") + secrets.token_bytes(30)))
            return a.call("commit", add=b.key, kid=kid, group=gid, mls=wire(gid, epoch, 3),
                          welcome=b64(bytes.fromhex("00010003") + secrets.token_bytes(100)))
        self.assertEqual(admit(0).status_code, 200)
        self.assertEqual(b.call("dissolve", group=gid).status_code, 403)
        self.assertEqual(a.call("commit", remove=b.key, group=gid, mls=wire(gid, 1, 3)).status_code, 200)
        now = int(time.time())
        old = b.sweep(now)
        self.assertEqual(old.json["rooms"], [])
        old_id = old.json["removed"][0]["id"]
        self.assertEqual(admit(2).status_code, 200)
        blob = secrets.token_hex(16)
        a.call("put-chunk", group=gid, blob=blob, part=0, parts=1, cipher=b64(secrets.token_bytes(50)))
        a.call("send", group=gid, mls=wire(gid, 3, 1), blob=blob)
        barrier = threading.Barrier(2)
        def dissolve():
            barrier.wait(3)
            return a.call("dissolve", group=gid).status_code
        def send():
            barrier.wait(3)
            return b.call("send", group=gid, mls=wire(gid, 3, 1)).status_code
        with ThreadPoolExecutor() as pool:
            first, second = pool.submit(dissolve), pool.submit(send)
            self.assertEqual(first.result(), 200)
            self.assertIn(second.result(), (200, 403))
        self.assertEqual(b.call("read", group=gid).status_code, 403)
        self.assertEqual(b.call("get-chunk", group=gid, blob=blob, part=0).status_code, 403)
        self.assertEqual(a.call("create", group=gid).status_code, 409)
        latest = b.sweep(now+1, [old_id]).json
        self.assertEqual(latest["rooms"], [])
        self.assertGreater(latest["removed"][0]["id"], old_id)
        self.assertEqual(b.sweep(now + 1).status_code, 409)
        self.assertEqual(b.sweep(now+2, [latest["removed"][0]["id"]]).json["removed"], [])
        unknown = Device(self.client, "B")
        self.assertEqual(unknown.sweep(now).status_code, 403)
        with closing(sqlite3.connect(self.service.path)) as db:
            for table in ("rooms", "members", "blobs", "chunks", "frames", "requests", "rejoin"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table} WHERE gid=?", (gid,)).fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
