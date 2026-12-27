package com.jimi.liquidglass

import org.json.JSONObject

/** The host-owned SDK never contains user data; responses arrive only after native consent. */
internal object NativeFunctionSdk {
    fun script(nonce: String): String = """
    (function () {
      'use strict';
      if (window.JIMI) return;
      var port = null, serial = 0, stopped = false, pending = new Map();
      function fail(code, message) { var e = new Error(message); e.code = code; return e; }
      function closeAll() {
        stopped = true;
        pending.forEach(function (p) { clearTimeout(p.timer); p.reject(fail('closed', '功能已关闭')); });
        pending.clear(); if (port) port.close(); port = null;
      }
      window.addEventListener('pagehide', closeAll, {once: true});
      window.addEventListener('message', function (event) {
        if (event.data !== 'jimi-port:' + __NONCE__ || !event.ports || event.ports.length !== 1 || stopped) return;
        if (port) { event.ports[0].close(); return; }
        port = event.ports[0];
        port.onmessage = function (reply) {
          var value; try { value = JSON.parse(reply.data); } catch (_) { return; }
          var p = pending.get(value.id); if (!p) return;
          pending.delete(value.id); clearTimeout(p.timer);
          if (value.error) p.reject(fail(value.error.code || 'failed', value.error.message || '调用失败'));
          else p.resolve(value.result);
        };
        port.start();
        pending.forEach(function (p) { port.postMessage(p.message); });
        window.dispatchEvent(new Event('jimiready'));
      });
      window.JIMI = Object.freeze({version: 1, request: function (method, params) {
        return new Promise(function (resolve, reject) {
          if (stopped) { reject(fail('closed', '功能已关闭')); return; }
          if (pending.size >= 8) { reject(fail('busy', '同时调用过多，请稍后重试')); return; }
          if (typeof method !== 'string' || (params != null && (typeof params !== 'object' || Array.isArray(params)))) {
            reject(fail('invalid_arguments', '调用参数无效')); return;
          }
          var id = String(++serial), message;
          try { message = JSON.stringify({id:id, method:method, params:params == null ? {} : params}); }
          catch (_) { reject(fail('invalid_arguments', '参数必须可以转换为 JSON')); return; }
          if (new TextEncoder().encode(message).byteLength > 16384) { reject(fail('request_too_large', '请求过大')); return; }
          var timer = setTimeout(function () { pending.delete(id); reject(fail('timeout', '调用超时')); }, 95000);
          pending.set(id, {resolve:resolve, reject:reject, timer:timer, message:message});
          if (port) port.postMessage(message);
        });
      }});
    })();
    """.trimIndent().replace("__NONCE__", JSONObject.quote(nonce))
}
