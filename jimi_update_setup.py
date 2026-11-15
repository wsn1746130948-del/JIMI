"""Explicit server signing-key setup. Private keys are never included in APKs."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path


def init_keys(private_path, public_path):
    # 显式初始化固定信任身份；排他创建防止误覆盖，私钥必须留在服务端且不能进入 APK/下载目录。
    # 两个文件顺序创建并非跨文件事务，第二步失败时应保留原私钥排查，不得直接重新生成替换。
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives import serialization
    private_path, public_path = Path(private_path), Path(public_path)
    if private_path.exists() or public_path.exists():
        raise ValueError("目标已经存在，拒绝覆盖或轮换更新签名密钥")
    if os.name == "nt" and private_path.resolve().drive.upper() == "C:":
        raise ValueError("本项目私钥与备份不要放在C盘")
    private_path.parent.mkdir(parents=True, exist_ok=True)
    public_path.parent.mkdir(parents=True, exist_ok=True)
    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    encoded = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption())
    # Exclusive creation prevents accidental key rotation on subsequent runs.
    with private_path.open("xb") as stream:
        stream.write(encoded)
    numbers = key.public_key().public_numbers()
    with public_path.open("x", encoding="utf-8") as stream:
        json.dump({"n": format(numbers.n, "x"), "e": numbers.e}, stream)
    with __import__("contextlib").suppress(OSError):
        os.chmod(private_path, 0o600)
    return public_path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="生成一次性固定更新签名密钥；不得随版本变化重新生成")
    parser.add_argument("--private-key", required=True)
    parser.add_argument("--public-key", required=True)
    args = parser.parse_args()
    print("公钥已保存：", init_keys(args.private_key, args.public_key))
