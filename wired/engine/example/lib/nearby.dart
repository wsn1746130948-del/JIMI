import 'dart:math' as math;

import 'package:engine_interop/engine_interop.dart';
import 'package:engine_interop/nearby_friends.dart';
import 'package:engine_motion/engine_motion.dart';
import 'package:flutter/material.dart';

import 'glass_chrome.dart';

const bluetooth = 'bluetooth';
const practice = 'practice';

/// Show clearly if this is only the radio-free rehearsal.
class NearbyButton extends StatelessWidget {
  const NearbyButton({super.key, required this.link, required this.onPressed});
  final Interconnection link;
  final VoidCallback onPressed;
  @override
  Widget build(BuildContext context) => StreamBuilder<LinkState>(
    stream: link.changes,
    builder: (context, _) {
      final state = link.state;
      final label = switch (state.status) {
        LinkStatus.starting => '准备',
        LinkStatus.active => state.transport == practice ? '演练' : '可见',
        _ => '附近',
      };
      return GlassControl(
        key: const ValueKey('open-nearby'),
        radius: 24,
        semanticLabel: state.running ? '附近互联，$label' : '附近互联',
        onPressed: onPressed,
        tint: state.running ? const Color(0x8853d7b2) : const Color(0x56f6fbff),
        foregroundColor: chromeInk,
        padding: const EdgeInsets.symmetric(horizontal: 9),
        child: FittedBox(
          fit: BoxFit.scaleDown,
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              const Icon(Icons.sensors_rounded, size: 18),
              const SizedBox(width: 4),
              Text(
                label,
                style: const TextStyle(
                  fontWeight: FontWeight.w600,
                  fontSize: 14,
                ),
              ),
            ],
          ),
        ),
      );
    },
  );
}

/// Visual consumer only. No platform calls, distance estimation, or timers.
class NearbyScreen extends StatelessWidget {
  const NearbyScreen({super.key, required this.friends, required this.onBack});
  final NearbyFriends friends;
  final VoidCallback onBack;

  static String _status(LinkState state) => switch (state.status) {
    LinkStatus.idle => '默认关闭',
    LinkStatus.starting => '正在准备互联…',
    LinkStatus.active =>
      state.transport == practice ? '正在演练 · 模拟设备' : '附近可见 · 正在发现',
    LinkStatus.denied => '未获附近设备权限。可在系统应用设置中允许，或先用单机演练。',
    LinkStatus.unsupported => '蓝牙互联需要 Android 12 以上和兼容的蓝牙硬件，可用单机演练。',
    LinkStatus.bluetoothOff => '蓝牙已关闭。请打开蓝牙后重试。',
    LinkStatus.busy => '设备正忙，请稍后重试。',
    LinkStatus.expired => '时间到，已停止并清空。',
    LinkStatus.stopped => '已停止，临时会话已清空。',
    LinkStatus.failed => '互联启动失败。请检查蓝牙与附近设备权限后重试。',
  };

  @override
  Widget build(BuildContext context) {
    final link = friends.link;
    return TideScene(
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
                        key: const ValueKey('nearby-back'),
                        icon: Icons.arrow_back_rounded,
                        hint: '返回首页',
                        onPressed: onBack,
                      ),
                      const SizedBox(width: 10),
                      const Expanded(
                        child: Text(
                          '附近互联',
                          style: TextStyle(
                            fontSize: 22,
                            fontWeight: FontWeight.w700,
                            color: chromeInk,
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
                Expanded(
                  child: StreamBuilder<LinkState>(
                    stream: link.changes,
                    builder: (context, _) {
                      final state = link.state;
                      final live = state.status == LinkStatus.active;
                      final simulated = state.transport == practice;
                      return ListView(
                        padding: const EdgeInsets.fromLTRB(16, 6, 16, 24),
                        children: [
                          PaperGroup(
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.stretch,
                              children: [
                                Row(
                                  children: [
                                    DecoratedBox(
                                      decoration: BoxDecoration(
                                        color:
                                            live
                                                ? const Color(0xffd3f6e7)
                                                : const Color(0xffe2edff),
                                        shape: BoxShape.circle,
                                      ),
                                      child: Padding(
                                        padding: const EdgeInsets.all(12),
                                        child: Icon(
                                          simulated && live
                                              ? Icons.devices_rounded
                                              : Icons.sensors_rounded,
                                          size: 30,
                                          color:
                                              live
                                                  ? const Color(0xff11634c)
                                                  : const Color(0xff3155a7),
                                        ),
                                      ),
                                    ),
                                    const SizedBox(width: 14),
                                    Expanded(
                                      child: Semantics(
                                        liveRegion: true,
                                        child: Text(
                                          _status(state),
                                          key: const ValueKey('nearby-status'),
                                          style: const TextStyle(
                                            fontWeight: FontWeight.w700,
                                            fontSize: 18,
                                            color: chromeInk,
                                          ),
                                        ),
                                      ),
                                    ),
                                  ],
                                ),
                                const SizedBox(height: 14),
                                if (live) ...[
                                  Text(
                                    '本机临时代号  ${state.code}',
                                    style: const TextStyle(
                                      fontSize: 21,
                                      fontWeight: FontWeight.w700,
                                      color: chromeInk,
                                      letterSpacing: 1,
                                    ),
                                  ),
                                  const SizedBox(height: 8),
                                  Text(
                                    simulated
                                        ? '不调用蓝牙。几秒后会出现一台模拟设备，发送申请可模拟对方同意。'
                                        : '请让另一台手机也打开附近互联。发现后核对双方代号，再决定是否发送或同意。',
                                    style: _body,
                                  ),
                                  const SizedBox(height: 8),
                                  StreamBuilder<List<Invite>>(
                                    stream: friends.changes,
                                    builder: (context, _) {
                                      final entries = friends.entries;
                                      return Text(
                                        entries.isEmpty
                                            ? '等待可配对的设备…'
                                            : entries
                                                .map(
                                                  (e) =>
                                                      '${e.peer.code}  ·  ${_progress(e.step)}',
                                                )
                                                .join('\n'),
                                        style: _body,
                                      );
                                    },
                                  ),
                                ] else ...[
                                  const Text(
                                    '两台手机都开启后，靠近几秒会自动弹出好友邀请卡。需要允许「附近设备」来扫描、广播和连接蓝牙。',
                                    style: _body,
                                  ),
                                ],
                                const SizedBox(height: 16),
                                if (!state.running)
                                  GlassAction(
                                    key: const ValueKey('nearby-start'),
                                    icon: Icons.bluetooth_rounded,
                                    label: '开启 10 分钟',
                                    prominent: true,
                                    onPressed:
                                        () => link.open(bluetooth, {
                                          NearbyFriends.channel,
                                        }),
                                  ),
                                if (state.running)
                                  GlassAction(
                                    key: const ValueKey('nearby-stop'),
                                    icon: Icons.stop_circle_outlined,
                                    label: '停止并清空',
                                    prominent: true,
                                    onPressed: link.close,
                                  ),
                                if (!state.running) ...[
                                  const SizedBox(height: 10),
                                  GlassAction(
                                    key: const ValueKey('nearby-demo'),
                                    icon: Icons.devices_rounded,
                                    label: '单机演练 · 不用蓝牙',
                                    onPressed:
                                        () => link.open(practice, {
                                          NearbyFriends.channel,
                                        }),
                                  ),
                                ],
                              ],
                            ),
                          ),
                          const SizedBox(height: 14),
                          const PaperGroup(
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Text(
                                  '仅本次互联',
                                  style: TextStyle(
                                    fontSize: 18,
                                    fontWeight: FontWeight.w700,
                                    color: chromeInk,
                                  ),
                                ),
                                SizedBox(height: 8),
                                Text(
                                  '这是独立测试版，按临时代号模拟好友关系，不关联正式账号。不会自动发送申请，双方确认后仅本次有效。',
                                  style: _body,
                                ),
                                SizedBox(height: 10),
                                Text(
                                  '返回首页仍会提醒。切到后台或满 10 分钟自动停止并清空。只广播随机代号和功能标记，不读定位、不上传。',
                                  style: _body,
                                ),
                                SizedBox(height: 10),
                                Text(
                                  '蓝牙可能穿墙，代号也可能被仿冒。请当面确认，勿用来核验身份。',
                                  style: _body,
                                ),
                              ],
                            ),
                          ),
                          if (live) const SizedBox(height: 220),
                        ],
                      );
                    },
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

const _body = TextStyle(color: chromeMuted, fontSize: 15, height: 1.5);
String _progress(InviteStep step) => switch (step) {
  InviteStep.available => '发现新设备',
  InviteStep.sending => '正在发送申请',
  InviteStep.waiting => '申请已发出，等待对方同意',
  InviteStep.incoming => '收到好友申请',
  InviteStep.accepting => '正在确认',
  InviteStep.linked || InviteStep.acknowledged => '已互相确认，仅本次有效',
  InviteStep.sendFailed || InviteStep.acceptFailed => '未能送达，可重试',
};

/// A non-modal prompt across the app's own pages. Notifications and overlays
/// outside this Activity are deliberately absent.
class NearbyPrompt extends StatelessWidget {
  const NearbyPrompt({super.key, required this.friends});
  final NearbyFriends friends;
  @override
  Widget build(BuildContext context) => StreamBuilder<List<Invite>>(
    stream: friends.changes,
    builder: (context, _) {
      final entries = friends.entries;
      final entry =
          entries.where((e) => e.step == InviteStep.incoming).firstOrNull ??
          entries
              .where(
                (e) =>
                    e.step != InviteStep.waiting &&
                    e.step != InviteStep.acknowledged,
              )
              .firstOrNull;
      final state = friends.link.state;
      return SafeArea(
        minimum: const EdgeInsets.fromLTRB(12, 12, 12, 16),
        child: Align(
          alignment: Alignment.bottomCenter,
          child: MotionPrompt(
            child:
                entry == null || state.status != LinkStatus.active
                    ? null
                    : _Notice(
                      key: ValueKey((
                        entry.peer,
                        entry.step == InviteStep.incoming,
                      )),
                      friends: friends,
                      entry: entry,
                      simulated: state.transport == practice,
                    ),
          ),
        ),
      );
    },
  );
}

class _Notice extends StatelessWidget {
  const _Notice({
    super.key,
    required this.friends,
    required this.entry,
    required this.simulated,
  });
  final NearbyFriends friends;
  final Invite entry;
  final bool simulated;
  @override
  Widget build(BuildContext context) {
    final peer = entry.peer;
    final step = entry.step;
    final linked = step == InviteStep.linked;
    final busy = step == InviteStep.sending || step == InviteStep.accepting;
    final confirm =
        step == InviteStep.incoming || step == InviteStep.acceptFailed;
    final retry =
        step == InviteStep.sendFailed || step == InviteStep.acceptFailed;
    return ConstrainedBox(
      constraints: BoxConstraints(
        maxWidth: 440,
        maxHeight: math.max(100, MediaQuery.sizeOf(context).height * .64),
      ),
      child: DecoratedBox(
        decoration: BoxDecoration(
          borderRadius: BorderRadius.circular(28),
          boxShadow: const [
            BoxShadow(
              color: Color(0x30132049),
              blurRadius: 22,
              offset: Offset(0, 8),
            ),
          ],
        ),
        child: ClipRRect(
          borderRadius: BorderRadius.circular(28),
          child: GlassScene(
            sizeToChild: true,
            theme: lightGlass,
            backdrop: const DecoratedBox(
              decoration: BoxDecoration(
                gradient: LinearGradient(
                  begin: Alignment.topLeft,
                  end: Alignment.bottomRight,
                  colors: [
                    Color(0xffe2f6ff),
                    Color(0xfff0f3ff),
                    Color(0xffd1e3ff),
                  ],
                ),
              ),
            ),
            child: SingleChildScrollView(
              primary: false,
              padding: const EdgeInsets.all(18),
              child: Semantics(
                liveRegion: true,
                child: Column(
                  key: const ValueKey('nearby-prompt'),
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Row(
                      children: [
                        Icon(
                          linked
                              ? Icons.check_circle_outline_rounded
                              : Icons.person_add_alt_1_rounded,
                          color: chromeInk,
                        ),
                        const SizedBox(width: 10),
                        Expanded(
                          child: Text(
                            '${simulated ? "模拟设备" : "附近设备"}  ${peer.code}',
                            style: const TextStyle(
                              color: chromeInk,
                              fontSize: 19,
                              fontWeight: FontWeight.bold,
                            ),
                          ),
                        ),
                      ],
                    ),
                    const SizedBox(height: 8),
                    Text(
                      step == InviteStep.available
                          ? '核对代号后，要发送临时好友申请吗？'
                          : step == InviteStep.incoming
                          ? '对方发来了好友申请。同意后仅本次有效。'
                          : _progress(step),
                      style: _body,
                    ),
                    const SizedBox(height: 14),
                    Wrap(
                      alignment: WrapAlignment.end,
                      spacing: 8,
                      runSpacing: 8,
                      children: [
                        if (!busy)
                          GlassAction(
                            key: const ValueKey('nearby-skip'),
                            label: linked ? '知道了' : '忽略',
                            icon:
                                linked
                                    ? Icons.done_rounded
                                    : Icons.close_rounded,
                            onPressed: () => friends.dismiss(peer),
                          ),
                        if (!linked)
                          GlassAction(
                            key: const ValueKey('nearby-confirm'),
                            prominent: true,
                            icon:
                                confirm
                                    ? Icons.check_rounded
                                    : Icons.north_east_rounded,
                            label:
                                busy
                                    ? '请稍候'
                                    : retry
                                    ? '重试'
                                    : confirm
                                    ? '同意申请'
                                    : '发送申请',
                            onPressed:
                                busy
                                    ? null
                                    : () =>
                                        confirm
                                            ? friends.accept(peer)
                                            : friends.request(peer),
                          ),
                      ],
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}
