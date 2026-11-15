import Cocoa
import FlutterMacOS

// See main.swift for the entry point.

// 最后一个窗口关闭即退出；恢复状态能力由系统询问，业务登录状态仍由 Flutter/Python 管理。
class AppDelegate: FlutterAppDelegate {
  override func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
    return true
  }

  override func applicationSupportsSecureRestorableState(_ app: NSApplication) -> Bool {
    return true
  }
}
