import 'dart:math';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:engine_motion/glass.dart';
import 'package:engine_vault/engine_vault.dart';
import 'package:flutter/foundation.dart' show listEquals;
import 'package:flutter/material.dart';

import 'glass_chrome.dart';

enum DemoAuth {
  waiting('等待设备解锁'),
  checking('正在检查模拟账号…'),
  none('未登录'),
  saved('已登录 · 密码已自动加密保存'),
  restored('本次启动已自动登录'),
  unavailable('暂时无法验证，请解锁后重试'),
  failed('加密区不可用，无法确认登录状态');

  const DemoAuth(this.message);
  final String message;
}

/// Offline acceptance only. A high-entropy random sample and its encrypted
/// verifier replace a remote auth service. Never accepts a user's password.
class DemoLogin extends ValueNotifier<DemoAuth> {
  DemoLogin(SecureVault vault)
    : account = vault.account('wired-demo-restart'),
      super(DemoAuth.waiting);
  final VaultAccount account;
  bool _closed = false;
  bool get busy => value == DemoAuth.checking;
  bool get signedIn => value == DemoAuth.restored || value == DemoAuth.saved;

  void _set(DemoAuth next) {
    if (!_closed) value = next;
  }

  Future<void> restore() async {
    if (_closed || busy || signedIn) return;
    _set(DemoAuth.checking);
    try {
      final result = await account.autoLogin((bytes) async {
        final proof = await account.read(VaultKind.credential, 'demo-verifier');
        if (proof == null) return LoginResult.rejected;
        try {
          return listEquals<int>(proof, sha256.convert(bytes).bytes)
              ? LoginResult.success
              : LoginResult.rejected;
        } finally {
          proof.fillRange(0, proof.length, 0);
        }
      });
      _set(switch (result) {
        LoginResult.success => DemoAuth.restored,
        LoginResult.unavailable => DemoAuth.unavailable,
        _ => DemoAuth.none,
      });
    } on VaultException catch (e) {
      _set(
        e.code == 'locked' || e.code == 'not_foreground'
            ? DemoAuth.unavailable
            : DemoAuth.failed,
      );
    } catch (_) {
      _set(DemoAuth.failed);
    }
  }

  Future<void> simulate() async {
    if (_closed || busy || value != DemoAuth.none) return;
    _set(DemoAuth.checking);
    final password = Uint8List(32);
    Uint8List? proof;
    try {
      final random = Random.secure();
      for (var i = 0; i < password.length; i++) {
        password[i] = random.nextInt(256);
      }
      proof = Uint8List.fromList(sha256.convert(password).bytes);
      final result = await account.signIn(
        password,
        (bytes) async =>
            listEquals<int>(proof, sha256.convert(bytes).bytes)
                ? LoginResult.success
                : LoginResult.rejected,
      );
      if (result != LoginResult.success) {
        _set(DemoAuth.failed);
        return;
      }
      await account.write(VaultKind.credential, 'demo-verifier', proof);
      _set(DemoAuth.saved);
    } catch (_) {
      _set(DemoAuth.failed);
    } finally {
      password.fillRange(0, password.length, 0);
      if (proof != null) proof.fillRange(0, proof.length, 0);
    }
  }

  Future<void> logout() async {
    if (_closed || busy) return;
    _set(DemoAuth.checking);
    try {
      await account.clearCredentials();
      _set(DemoAuth.none);
    } catch (_) {
      _set(DemoAuth.failed);
    }
  }

  @override
  void dispose() {
    _closed = true;
    super.dispose();
  }
}

class DemoLoginCard extends StatelessWidget {
  const DemoLoginCard({super.key, required this.login});
  final DemoLogin login;
  @override
  Widget build(BuildContext context) => PaperGroup(
    child: ValueListenableBuilder<DemoAuth>(
      valueListenable: login,
      builder:
          (_, status, __) => Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              const Text(
                '重启自动登录',
                style: TextStyle(
                  color: chromeInk,
                  fontSize: 17,
                  fontWeight: FontWeight.w700,
                ),
              ),
              const SizedBox(height: 6),
              Text(
                status.message,
                key: const ValueKey('login-status'),
                style: TextStyle(
                  color: login.signedIn ? const Color(0xff07654f) : chromeMuted,
                  fontSize: 15,
                  fontWeight: FontWeight.w600,
                ),
              ),
              const SizedBox(height: 6),
              const Text(
                '使用独立的本机模拟账号。登录成功后自动保存随机口令，重启应用可验证。退出时清除，不连接 Jimi。',
                style: TextStyle(
                  color: chromeMuted,
                  fontSize: 14,
                  height: 1.45,
                ),
              ),
              const SizedBox(height: 10),
              SizedBox(
                width: double.infinity,
                child: GlassButton(
                  key: const ValueKey('login-action'),
                  foregroundColor: chromeInk,
                  tint: const Color(0x66a9d4f9),
                  label:
                      login.signedIn
                          ? '退出模拟账号'
                          : status == DemoAuth.none
                          ? '模拟登录'
                          : '重新检查',
                  onPressed:
                      login.busy
                          ? null
                          : login.signedIn
                          ? login.logout
                          : status == DemoAuth.none
                          ? login.simulate
                          : login.restore,
                ),
              ),
              if (status == DemoAuth.failed || status == DemoAuth.unavailable)
                GlassButton(
                  label: '清除模拟登录凭证',
                  onPressed: login.logout,
                  foregroundColor: chromeInk,
                ),
            ],
          ),
    ),
  );
}
