import Cocoa
import FlutterMacOS
import window_manager

class MainFlutterWindow: NSWindow {
  override func awakeFromNib() {
    // 从 Nib 的窗口尺寸接管 Flutter 内容；插件注册归当前控制器，不创建第二个 Flutter 引擎。
    let flutterViewController = FlutterViewController()
    let windowFrame = self.frame
    self.contentViewController = flutterViewController
    self.setFrame(windowFrame, display: true)

    RegisterGeneratedPlugins(registry: flutterViewController)

    super.awakeFromNib()
  }

  override public func order(_ place: NSWindow.OrderingMode, relativeTo otherWin: Int) {
    // 原生排序完成后应用 window_manager 的启动隐藏策略，实际显示时机仍由上层决定。
    super.order(place, relativeTo: otherWin)
    hiddenWindowAtLaunch()
  }
}
