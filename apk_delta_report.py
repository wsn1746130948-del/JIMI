# 差分下载量诊断：对比两个已构建 APK，报告补丁大小与“真正要下载的成员”。
# 用于回答“更新为什么还要下这么多”，不参与构建、不改任何 APK，只读并写临时补丁。

"""Report where an APK delta spends its download bytes.

Usage:
    python apk_delta_report.py <old.apk> <new.apk>
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import zipfile
from pathlib import Path

from jimi_update_protocol import _raw_spans, create_apk_delta


def _member_at(spans, position: int) -> str:
    for offset, length, identity in spans:
        if offset <= position < offset + length:
            return identity[0]
    return "(zip 头部/中央目录)"


def _literals_by_member(new_path: Path, patch_path: Path) -> dict[str, int]:
    # 补丁中复用旧包的部分也占据新 APK 的逻辑位置，但不产生等量下载。
    # 先在新包坐标内定位成员，再累计新增字节，才能区分文件总大小与实际新增下载量。
    _, spans = _raw_spans(new_path)
    with zipfile.ZipFile(patch_path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
    totals: dict[str, int] = {}
    position = 0
    for command in manifest["commands"]:
        length = command["length"]
        if command["op"] != "copy":
            name = _member_at(spans, position)
            totals[name] = totals.get(name, 0) + length
        position += length
    return totals


def report(old_path: Path, new_path: Path, top: int = 8) -> int:
    if not old_path.is_file() or not new_path.is_file():
        print("两个 APK 路径都必须存在", file=sys.stderr)
        return 2
    new_size = new_path.stat().st_size
    print(f"新包完整大小: {new_size / 1048576:.1f} MiB")
    results = {}
    for residual in (False, True):
        with tempfile.TemporaryDirectory() as folder:
            patch = Path(folder) / "delta.patch"
            try:
                result = create_apk_delta(old_path, new_path, patch, residual=residual)
            except (ValueError, OSError) as error:
                print(f"{'残差' if residual else '兼容'}差分生成失败: {error}", file=sys.stderr)
                continue
            results[residual] = (result["size"], _literals_by_member(new_path, patch))
    if not results:
        return 1
    for residual, (size, _) in results.items():
        label = "二进制残差(schema 2)" if residual else "兼容差分(schema 1)"
        print(f"{label}: {size / 1048576:.2f} MiB  "
              f"（占完整包 {size / new_size * 100:.1f}%）")
    # 残差格式是手机最终会选择的更小一份；按它列出主要下载来源。
    _, literals = results[max(results)]
    print("\n主要下载来源（没能复用旧包的原始字节，补丁内还会再压缩）：")
    total = sum(literals.values())
    for name, size in sorted(literals.items(), key=lambda item: -item[1])[:top]:
        print(f"  {size / 1048576:8.2f} MiB  {name}")
    print(f"  {total / 1048576:8.2f} MiB  合计未匹配原始字节")
    print("\n说明：未列出的成员可以整段或逐段复用旧安装包，不产生下载；"
          "实际下载量以上面的补丁大小为准。")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("old", type=Path, help="手机上实际安装的旧 APK（差分的基准）")
    parser.add_argument("new", type=Path, help="刚构建的新 APK")
    parser.add_argument("--top", type=int, default=8, help="列出前 N 个最耗流量的成员")
    args = parser.parse_args(argv)
    return report(args.old, args.new, max(1, args.top))


if __name__ == "__main__":
    raise SystemExit(main())
