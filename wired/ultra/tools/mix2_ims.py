"""Diagnose the single-SIM IMS routing mismatch on a MIX 2. No root, calls or APN writes."""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from dataclasses import dataclass


# Filter on Android. Do not transfer subscriber IDs, phone numbers, call logs or cell identifiers.
READ = (
    "getprop gsm.sim.state; "
    "dumpsys telephony.registry | grep -E '^ *(Phone Id=[01]|mCallState=[0-9]+|"
    "mDataConnectionState=-?[0-9]+)$' | head -10; "
    "dumpsys activity service TelephonyDebugService | grep -E '^ *(mPreferredDataPhoneId=[01]|"
    "mPhoneId=[01]|mMmTelCapabilities=MmTel Capabilities - |mImsMmTelRegistrationState = [0-2]|"
    "mImsDataNetworkState=[A-Z_]+|mImsRegistered=(false|true))' | head -28"
)
REFRESH = ("am broadcast --user 0 --receiver-registered-only "
           "-a org.codeaurora.intent.action.ACTION_RADIO_CAPABILITY_UPDATED -p org.codeaurora.ims")


@dataclass(frozen=True)
class State:
    phone: int
    voice: tuple
    registered: tuple
    idle: bool
    aligned_data: bool

    def ready(self):
        return self.voice[self.phone] and self.registered[self.phone] == 2

    def mismatch(self):
        other = 1 - self.phone
        return (self.idle and self.aligned_data and self.voice[other] and not self.voice[self.phone]
                and self.registered[self.phone] == 0 and self.registered[other] == 2)


def parse(raw):
    text = "\n".join(line.strip() for line in raw.splitlines())
    sims = text.split("\n", 1)[0].split(",")
    if sorted(sims) != ["ABSENT", "LOADED"]:
        raise ValueError("需要恰好一张已就绪的 SIM 卡")
    phone = sims.index("LOADED")
    parts = re.split(r"(?m)^mPhoneId=([01])$", text)
    if parts[1::2] != ["0", "0", "1", "1"]:
        raise ValueError("无法确认逻辑电话编号")
    rows = [parts[2] + parts[4], parts[6] + parts[8]]

    def one(pattern, src):
        found = re.findall(pattern, src, re.M)
        if len(found) != 1:
            raise ValueError("缺少唯一的电话状态，未执行刷新")
        return found[0]

    calls = re.findall(r"(?m)^Phone Id=([01])\nmCallState=(\d+)\nmDataConnectionState=(-?\d+)$", parts[0])
    if [r[0] for r in calls] != ["0", "1"]:
        raise ValueError("无法确认通话状态")
    voice = tuple(one(r"^mMmTelCapabilities=.*?\[Voice: (true|false)\b", row) == "true" for row in rows)
    registered = tuple(int(one(r"^mImsMmTelRegistrationState = ([012])$", row)) for row in rows)
    data = (int(one(r"^mPreferredDataPhoneId=([01])$", parts[0])) == phone
            and calls[phone][2] == "2"
            and one(r"^mImsDataNetworkState=([A-Z_]+)$", rows[phone]) == "CONNECTED"
            and one(r"^mImsDataNetworkState=([A-Z_]+)$", rows[1 - phone]) == "DISCONNECTED"
            and "mImsRegistered=true" in rows[phone].splitlines())
    return State(phone, voice, registered, all(row[1] == "0" for row in calls), data)


def connected_phone():
    sdk = Path(os.environ.get("ANDROID_HOME", Path.home() / "AppData/Local/Android/Sdk"))
    adb = shutil.which("adb") or str(sdk / "platform-tools" / ("adb.exe" if os.name == "nt" else "adb"))
    devices = subprocess.check_output([adb, "devices", "-l"], text=True, timeout=10)
    ids = [m[1] for line in devices.splitlines() if re.search(r"\sdevice\s", line)
           and "model:Mi_MIX_2 " in line and "device:chiron " in line
           and (m := re.search(r"transport_id:(\d+)\b", line))]
    if len(ids) != 1:
        raise ValueError("需要连接一台已授权调试的 MIX 2")

    def run(cmd):
        result = subprocess.run([adb, "-t", ids[0], "shell", cmd], timeout=18,
                                capture_output=True, encoding="utf-8", errors="replace")
        if result.returncode:
            raise ValueError("设备命令失败")
        return result.stdout.strip()

    if run("getprop ro.product.device; getprop ro.build.version.sdk; am get-current-user").splitlines() != [
            "chiron", "33", "0"]:
        raise ValueError("仅支持 MIX 2 Android 13 主用户")
    return run


def check(run, repair=False, wait=time.sleep):
    state = parse(run(READ))
    print(f"单卡 · 逻辑电话 {state.phone} · IMS 注册状态 {state.registered} · 语音能力 {state.voice}")
    if state.ready():
        print("当前卡 VoLTE 已就绪，未刷新。接通情况以实际通话为准。")
        return True
    if not state.mismatch():
        print("不符合已验证的错位条件，未刷新。")
        return False
    if not repair:
        print("检测到数据和 VoLTE 对应的逻辑电话不同。只读模式，未刷新。")
        return False
    if run(f"cmd phone ims get-ims-service -s {state.phone} -d") != "org.codeaurora.ims":
        raise ValueError("IMS 服务不匹配")
    wait(3)
    if parse(run(READ)) != state:
        raise ValueError("状态已变化，取消刷新")
    if "Broadcast completed: result=0" not in run(REFRESH):
        raise ValueError("未确认刷新请求送达")
    for delay in (4, 6, 10):
        wait(delay)
        after = parse(run(READ))
        if after.phone != state.phone:
            break
        if after.ready() and not after.voice[1 - state.phone]:
            print("语音能力已回到当前卡。接通情况以实际通话为准。")
            return True
    print("未确认恢复，不自动重试。")
    return False


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--repair", action="store_true", help="只在两次确认语音错位且空闲时刷新一次")
    options = args.parse_args()
    try:
        raise SystemExit(0 if check(connected_phone(), options.repair) else 1)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        raise SystemExit(str(error) if isinstance(error, ValueError) else "无法完成 ADB 检查")
