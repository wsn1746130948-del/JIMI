"""Synthetic, offline IMS snapshots. Never invoke adb during tests."""
from contextlib import redirect_stdout
from io import StringIO
from unittest import TestCase
from unittest.mock import Mock

try:
    from . import mix2_ims as ims
except ImportError:
    import mix2_ims as ims


def snapshot(card=1, voice=0, busy=0):
    lines = ["ABSENT,LOADED" if card else "LOADED,ABSENT"]
    for n in (0, 1):
        lines.extend([f"Phone Id={n}", f"mCallState={busy if n == card else 0}",
                      f"mDataConnectionState={2 if n == card else -1}"])
    lines.append(f"mPreferredDataPhoneId={card}")
    for n in (0, 1):
        lines.extend([f"mPhoneId={n}", f"mPhoneId={n}", f"mImsRegistered={str(n == card).lower()}",
                      f"mMmTelCapabilities=MmTel Capabilities - [Voice: {str(n == voice).lower()} Video: false]",
                      f"mImsMmTelRegistrationState = {2 if n == voice else 0}",
                      f"mImsDataNetworkState={'CONNECTED' if n == card else 'DISCONNECTED'}"])
    return "\n".join(lines)


class Routing(TestCase):
    def check_case(self, replies, repair=True, expected_writes=0):
        run = Mock(side_effect=replies)
        try:
            with redirect_stdout(StringIO()):
                return ims.check(run, repair, lambda _: None)
        finally:
            writes = [call.args[0] for call in run.call_args_list
                      if call.args[0] != ims.READ and not call.args[0].startswith("cmd phone ims get-ims-service")]
            self.assertEqual(writes, [ims.REFRESH] * expected_writes)

    def test_read_only_and_already_ok(self):
        self.assertFalse(self.check_case([snapshot()], repair=False))
        for card in (0, 1):
            self.assertTrue(self.check_case([snapshot(card, card)]))

    def test_refuse_calls_absent_data_or_unregistered_voice(self):
        for s in [snapshot(busy=1), snapshot(busy=2), snapshot(voice=-1),
                  snapshot().replace("State=CONNECTED", "State=DISCONNECTED"),
                  snapshot().replace("mPreferredDataPhoneId=1", "mPreferredDataPhoneId=0")]:
            self.assertFalse(self.check_case([s]))

    def test_refuse_ambiguous_or_changing_conditions(self):
        for lines in [[snapshot().replace("ABSENT", "LOADED")],
                      [snapshot().replace("mCallState=0", "mCallState=?")],
                      [snapshot().replace("mPhoneId=0", "mPhoneId=1")],
                      [snapshot(), "other.service"],
                      [snapshot(), "org.codeaurora.ims", snapshot(busy=2)]]:
            with self.assertRaises(ValueError):
                self.check_case(lines)

    def test_require_readback_not_broadcast_result(self):
        for card in (0, 1):
            before = snapshot(card, 1 - card)
            attempt = [before, "org.codeaurora.ims", before, "Broadcast completed: result=0"]
            self.assertTrue(self.check_case(attempt + [snapshot(card, card)], expected_writes=1))
            self.assertFalse(self.check_case(attempt + [before] * 3, expected_writes=1))
