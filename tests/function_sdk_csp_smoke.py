"""Local Chromium security smoke test; no server accounts or external network.

The Android main-frame WebMessage API itself remains a device-test boundary;
this checks the actual browser CSP, SDK loading and storage restrictions.
"""
import contextlib
import http.server
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading


ROOT = Path(__file__).resolve().parents[1]
KOTLIN = ROOT / "extensions/jimi-liquid-glass/src/flutter/jimi_liquid_glass/android/src/androidMain/kotlin/com/jimi/liquidglass"
sdk = re.search(r'"""(.*?)"""', (KOTLIN / "NativeFunctionSdk.kt").read_text(encoding="utf-8"), re.S).group(1)
sdk = sdk.replace("__NONCE__", json.dumps("smoke-nonce"))
activity = (KOTLIN / "NativeFunctionActivity.kt").read_text(encoding="utf-8")
csp_source = activity.split('"Content-Security-Policy" to ', 1)[1].split("\n        )", 1)[0]
csp = "".join(re.findall(r'"([^"]*)"', csp_source))
page = b'''<!doctype html><html><head><script src="/__jimi__/sdk.js"></script><script src="/app.js"></script></head><body>pending</body></html>'''
app = r'''
window.addEventListener('DOMContentLoaded', async () => {
  const results = {sdk: !!window.JIMI, opaque: self.origin === 'null'};
  try { document.cookie = 'blocked=yes'; results.cookie = false; } catch (e) { results.cookie = e.name === 'SecurityError'; }
  try { indexedDB.open('blocked'); results.indexedDB = false; } catch (e) { results.indexedDB = e.name === 'SecurityError'; }
  try { await caches.open('blocked'); results.cache = false; } catch (e) { results.cache = e.name === 'SecurityError'; }
  try { localStorage.setItem('blocked','yes'); results.localStorage = false; } catch (e) { results.localStorage = e.name === 'SecurityError'; }
  let frameRan = false;
  window.addEventListener('message', e => { if(e.data === 'iframe-ran') frameRan = true; });
  const frame = document.createElement('iframe');
  frame.src = '/frame.html'; document.body.appendChild(frame);
  const channel = new MessageChannel();
  channel.port1.onmessage = event => {
    const request = JSON.parse(event.data);
    channel.port1.postMessage(JSON.stringify({id: request.id, result: 'permitted-host-response'}));
  };
  window.postMessage('jimi-port:smoke-nonce','*',[channel.port2]);
  results.bridge = window.JIMI && await window.JIMI.request('capabilities', {}) === 'permitted-host-response';
  setTimeout(() => {results.iframeBlocked = !frameRan; document.body.textContent = JSON.stringify(results);}, 200);
});
'''


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        resources = {"/": ("text/html", page), "/__jimi__/sdk.js": ("text/javascript", sdk.encode()),
                     "/app.js": ("text/javascript", app.encode()),
                     "/frame.html": ("text/html", b"<script>parent.postMessage('iframe-ran','*')</script>")}
        mime, body = resources.get(self.path, ("text/plain", b"blocked"))
        self.send_response(200 if self.path in resources else 404)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Security-Policy", csp)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


def main():
    chrome = Path("C:/Program Files/Google/Chrome/Application/chrome.exe")
    assert chrome.is_file(), "Local Chrome is required for this optional browser smoke test"
    scratch = (ROOT / "build/function-sdk").resolve()
    scratch.mkdir(parents=True, exist_ok=True)
    profile = Path(tempfile.mkdtemp(prefix="csp-", dir=scratch)).resolve()
    assert profile.is_relative_to(scratch)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        process = subprocess.run([str(chrome), "--headless=new", "--disable-gpu", "--no-first-run",
            "--disable-background-networking", "--disable-component-update", "--disable-sync",
            "--disable-extensions", "--disable-default-apps", "--no-proxy-server",
            "--user-data-dir=" + str(profile), "--dump-dom", "--virtual-time-budget=2000",
            f"http://127.0.0.1:{server.server_port}/"], capture_output=True, text=True, encoding="utf-8", timeout=30)
        assert process.returncode == 0, process.stderr[-2000:]
        body = re.search(r"<body>(.*?)</body>", process.stdout, re.S)
        assert body, process.stdout
        results = json.loads(body.group(1))
        assert all(results.values()) and len(results) == 8, results
        print("Chromium opaque CSP checks passed:", results)
    finally:
        server.shutdown(); server.server_close(); worker.join(timeout=3)
        assert profile.is_relative_to(scratch) and profile != scratch
        with contextlib.suppress(OSError):
            shutil.rmtree(profile)


if __name__ == "__main__":
    main()
