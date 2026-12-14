import 'dart:math';
import 'dart:typed_data';

import 'package:engine_motion/engine_motion.dart';
import 'package:engine_vault/engine_vault.dart';
import 'package:flutter/foundation.dart' show listEquals;
import 'package:flutter/material.dart';

import 'glass_chrome.dart';

class VaultPanel extends StatefulWidget {
  const VaultPanel({
    super.key,
    required this.vault,
    required this.onBack,
    this.loginDemo,
  });
  final Widget? loginDemo;
  final SecureVault vault;
  final VoidCallback onBack;

  @override
  State<VaultPanel> createState() => _VaultPanelState();
}

enum _Result {
  ready('尚未运行'),
  busy('正在检查两个演示账号…'),
  passed('自检通过，两个演示账号已清理。'),
  failed('自检失败，请稍后重试。'),
  unavailable('本机加密服务暂不可用，无法完成自检。'),
  unavailableCleanup('本机加密服务暂不可用，未能确认清理。'),
  cleanup('无法确认演示数据已清理，请重试。');

  const _Result(this.label);
  final String label;
}

// These two IDs are reserved exclusively for this local acceptance host.
const _demoIds = ['wired-demo-a', 'wired-demo-b'];

const _kinds = [
  VaultKind.credential,
  VaultKind.privateMessage,
  VaultKind.groupMessage,
];
const _record = 'sample';

Future<void> _expectRecord(
  VaultAccount account,
  VaultKind kind,
  Uint8List? expected,
) async {
  final bytes = await account.read(kind, _record);
  try {
    if (!listEquals(bytes, expected)) throw StateError('Unexpected record');
  } finally {
    if (bytes != null) bytes.fillRange(0, bytes.length, 0);
  }
}

Future<_Result> _check(SecureVault vault) async {
  var result = _Result.failed;
  final samples = <(VaultAccount, VaultKind), Uint8List>{};
  final removed = <(VaultAccount, VaultKind)>{};
  final password = Uint8List(24);
  var attempts = 0;

  Future<LoginResult> authenticate(Uint8List supplied) async {
    attempts++;
    return listEquals(supplied, password)
        ? LoginResult.success
        : LoginResult.rejected;
  }

  Future<void> verify() async {
    for (final key in samples.keys) {
      await _expectRecord(
        key.$1,
        key.$2,
        removed.contains(key) ? null : samples[key],
      );
    }
  }

  try {
    final a = vault.account(_demoIds.first);
    final b = vault.account(_demoIds.last);
    final rng = Random.secure();
    // Reuse the same record ID to catch missing account or kind separation.
    for (final account in [a, b]) {
      for (final kind in _kinds) {
        final bytes = samples[(account, kind)] = Uint8List(32);
        for (var i = 0; i < bytes.length; i++) {
          bytes[i] = rng.nextInt(256);
        }
        await account.write(kind, _record, bytes);
      }
    }
    await verify();
    // This one-off verifier is local to the self-test. The engine handles
    // saving the password after sign-in and retrieving it for the next login.
    for (var i = 0; i < password.length; i++) {
      password[i] = rng.nextInt(256);
    }
    final input = Uint8List.fromList(password);
    try {
      if (await a.signIn(input, authenticate) != LoginResult.success ||
          attempts != 1) {
        throw StateError('Sign-in failed');
      }
    } finally {
      input.fillRange(0, input.length, 0);
    }
    if (await a.autoLogin(authenticate) != LoginResult.success ||
        attempts != 2) {
      throw StateError('Automatic sign-in failed');
    }
    await a.clearCredentials();
    if (await a.autoLogin(authenticate) != LoginResult.missing ||
        attempts != 2) {
      throw StateError('Automatic sign-in still available');
    }
    removed.add((a, VaultKind.credential));
    await verify();
    await b.remove(VaultKind.privateMessage, _record);
    removed.add((b, VaultKind.privateMessage));
    await verify();
    result = _Result.passed;
  } on VaultException catch (error) {
    if (error.code == 'unavailable') result = _Result.unavailable;
  } catch (_) {
    // Never publish platform exception details or payloads.
    result = _Result.failed;
  } finally {
    password.fillRange(0, password.length, 0);
    for (final bytes in samples.values) {
      bytes.fillRange(0, bytes.length, 0);
    }
    // Each erase must be attempted even if another operation failed.
    for (final id in _demoIds) {
      try {
        final account = vault.account(id);
        await account.erase();
        for (final kind in _kinds) {
          await _expectRecord(account, kind, null);
        }
      } catch (_) {
        result =
            result == _Result.unavailable ||
                    result == _Result.unavailableCleanup
                ? _Result.unavailableCleanup
                : _Result.cleanup;
      }
    }
  }
  return result;
}

class _VaultPanelState extends State<VaultPanel> {
  // Reopening this route while cleanup is pending must not race a second run.
  static final _inFlight = Expando<Future<_Result>>();
  _Result _status = _Result.ready;

  Future<void> _run() async {
    if (_status == _Result.busy) return;
    final vault = widget.vault;
    setState(() => _status = _Result.busy);
    final work =
        _inFlight[vault] ??= _check(vault).whenComplete(() {
          _inFlight[vault] = null;
        });
    final result = await work;
    if (mounted && identical(vault, widget.vault)) {
      setState(() => _status = result);
    }
  }

  @override
  void didUpdateWidget(VaultPanel oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (!identical(oldWidget.vault, widget.vault)) _status = _Result.ready;
  }

  @override
  Widget build(BuildContext context) {
    final (icon, color) = switch (_status) {
      _Result.ready => (Icons.lock_outline_rounded, chromeMuted),
      _Result.busy => (Icons.hourglass_top_rounded, chromeMuted),
      _Result.passed => (
        Icons.check_circle_outline_rounded,
        const Color(0xff07654f),
      ),
      _ => (Icons.error_outline_rounded, const Color(0xff982f30)),
    };
    return TideScene(
      key: const ValueKey('vault-panel'),
      gentle: true,
      child: SafeArea(
        child: Center(
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 600),
            child: Column(
              children: [
                Padding(
                  padding: const EdgeInsets.fromLTRB(12, 4, 16, 6),
                  child: Row(
                    children: [
                      GlassAction(
                        key: const ValueKey('vault-back'),
                        icon: Icons.arrow_back_rounded,
                        hint: '返回',
                        onPressed: widget.onBack,
                      ),
                      const SizedBox(width: 10),
                      const Expanded(
                        child: Text(
                          '本地加密区',
                          style: TextStyle(
                            color: chromeInk,
                            fontSize: 22,
                            fontWeight: FontWeight.w700,
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
                Expanded(
                  child: ListView(
                    padding: const EdgeInsets.fromLTRB(16, 8, 16, 24),
                    children: [
                      PaperGroup(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Semantics(
                              liveRegion: true,
                              child: Row(
                                children: [
                                  Icon(icon, color: color),
                                  const SizedBox(width: 10),
                                  Expanded(
                                    child: Text(
                                      _status.label,
                                      key: const ValueKey('vault-status'),
                                      style: TextStyle(
                                        color: color,
                                        fontSize: 17,
                                        fontWeight: FontWeight.w700,
                                      ),
                                    ),
                                  ),
                                ],
                              ),
                            ),
                            const SizedBox(height: 10),
                            const Text(
                              '本机模拟登录只用随机生成的测试密码和聊天样本。无需输入真实密码，不联网，也不申请权限。',
                              style: _body,
                            ),
                          ],
                        ),
                      ),
                      const SizedBox(height: 12),
                      GlassButton(
                        key: const ValueKey('vault-run'),
                        icon: Icons.play_arrow_rounded,
                        label: _status == _Result.busy ? '自检中…' : '运行本机自检',
                        foregroundColor: chromeInk,
                        tint: const Color(0x85a9d4f9),
                        onPressed: _status == _Result.busy ? null : _run,
                      ),
                      if (widget.loginDemo != null) ...[
                        const SizedBox(height: 16),
                        widget.loginDemo!,
                      ],
                      const SizedBox(height: 18),
                      const PaperGroup(
                        child: Column(
                          children: [
                            _Step(
                              Icons.login_rounded,
                              '自动登录',
                              '模拟登录成功后，引擎自动保存测试密码。下次登录时，引擎取出密码并交给本机模拟程序验证。',
                            ),
                            Divider(height: 26),
                            _Step(
                              Icons.swap_horiz_rounded,
                              '账号隔离',
                              '两个演示账号用相同编号分别写入并读回凭证、私聊和群聊样本。',
                            ),
                            Divider(height: 26),
                            _Step(
                              Icons.key_off_rounded,
                              '分开清除',
                              '清除一个账号的密码和登录凭证，确认无法再自动登录。聊天样本和另一个账号的凭证仍可读取。',
                            ),
                            Divider(height: 26),
                            _Step(
                              Icons.delete_outline_rounded,
                              '自动清理',
                              '自检结束时清除两个演示账号。即使检查失败，也会尝试清理。',
                            ),
                          ],
                        ),
                      ),
                      const Padding(
                        padding: EdgeInsets.fromLTRB(6, 16, 6, 4),
                        child: Text(
                          '自检只验证本机存取和模拟登录流程，不会登录真实账号，也不验证聊天传输加密。',
                          style: _body,
                        ),
                      ),
                    ],
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

const _body = TextStyle(color: chromeMuted, fontSize: 14, height: 1.5);

class _Step extends StatelessWidget {
  const _Step(this.icon, this.title, this.detail);
  final IconData icon;
  final String title;
  final String detail;

  @override
  Widget build(BuildContext context) => Row(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      Icon(icon, color: chromeMuted, size: 21),
      const SizedBox(width: 10),
      Expanded(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              title,
              style: const TextStyle(
                fontWeight: FontWeight.w700,
                fontSize: 16,
                color: chromeInk,
              ),
            ),
            const SizedBox(height: 4),
            Text(detail, style: _body),
          ],
        ),
      ),
    ],
  );
}
