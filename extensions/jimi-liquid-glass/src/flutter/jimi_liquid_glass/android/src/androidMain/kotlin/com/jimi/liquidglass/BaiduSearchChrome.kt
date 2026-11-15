// 维护说明（职责与约束）
// 百度页面上层控件的识别与隐藏规则，供内嵌浏览器协调 JIMI 搜索框和视频沉浸模式。
// 页面脚本可能随百度布局变化而失效；修改选择规则时同时验证普通结果页、竖屏视频和退出播放。

package com.jimi.liquidglass

import android.net.Uri
import java.util.Locale

/** Cosmetic rules for the duplicate search header, not a result scraper or
 * player modifier. Unknown hosts/layouts deliberately retain the original UI.
 */
internal object BaiduSearchChrome {
    // 先使用浏览器 URL 策略，再收窄到明确百度主机与路径；未知结果布局保持原网页。
    fun appliesTo(url: String): Boolean {
        if (!BrowserUrlPolicy.allowed(url)) return false
        return try {
            val uri = Uri.parse(url)
            val host = uri.host.orEmpty().lowercase(Locale.ROOT)
            if (host !in listOf("baidu.com", "www.baidu.com", "m.baidu.com")) return false
            when (uri.path.orEmpty().trimEnd('/')) {
                "", "/s", "/index.php" -> true
                "/sf/vsearch" -> uri.getQueryParameter("pd")?.lowercase(Locale.ROOT) in
                    listOf("video", "image", "realtime", "wenda")
                else -> false
            }
        } catch (_: RuntimeException) { false }
    }

    // A stylesheet automatically covers lazily inserted matching headers.
    // No DOM polling, mutation observer, history hooks, reloads or native bridge.
    // 仅插入一次带作用域的样式表，不增加桥接、定时抓取或页面内容读取；脚本会再次核对当前 URL。
    val script = """
        (() => {
          const root = document.documentElement;
          if (!root) return;
          const id = '__jimi_baidu_search_chrome_style';
          const attribute = 'data-jimi-baidu-search-chrome';
          let style = document.getElementById(id);
          let enabled = false;
          try {
            const url = new URL(location.href);
            const path = url.pathname.replace(/\/+$/, '');
            enabled = ['http:', 'https:'].includes(url.protocol) &&
              !url.username && !url.password &&
              ['baidu.com', 'www.baidu.com', 'm.baidu.com'].includes(url.hostname.toLowerCase()) &&
              (['', '/s', '/index.php'].includes(path) ||
                (path === '/sf/vsearch' && ['video', 'image', 'realtime', 'wenda']
                  .includes((url.searchParams.get('pd') || '').toLowerCase())));
          } catch (_) {}
          if (!enabled) {
            root.removeAttribute(attribute);
            if (style && style.tagName === 'STYLE') style.remove();
            return;
          }
          if (style && style.tagName !== 'STYLE') return;
          if (!style) {
            const scope = 'html[' + attribute + '="search"] ';
            // Exact, header-local IDs/classes only. Never hide generic logos,
            // images, links, source labels, tabs or arbitrary <header> elements.
            const parts = [
              '#head form#form',
              '#head #result_logo', '#head #lg', '#head .s_logo',
              '#header form#se-form', '#header form.se-form', '#header .se-head-logo',
              '#page-hd form#se-form', '#page-hd form.se-form', '#page-hd .se-head-logo'
            ];
            const hidden = '{display:none!important;}';
            let css = parts.map(selector => scope + selector).join(',') + hidden;
            // Collapse an empty search-only header, but not a wrapper that also
            // contains result cards, category tabs, attribution or a player.
            // Older WebViews keep the safe leaf rules if :has is unavailable.
            if (typeof CSS !== 'undefined' && CSS.supports('selector(:has(*))')) {
              const protectedContent = '#content_left,#results,.result,.c-result,' +
                '.c-source,.c-showurl,[data-source],main,article,nav,[role="tablist"],' +
                '.se-tab,.se-tabs,.c-tabs,video,audio,iframe,' +
                'a:not(#result_logo):not(#result_logo a):not(#lg a):not(.s_logo)' +
                  ':not(.s_logo a):not(.se-head-logo):not(.se-head-logo a)' +
                  ':not(#form a):not(#se-form a),' +
                'button:not(#form button):not(#se-form button),' +
                'input:not(#form input):not(#se-form input)';
              const headers = [
                '#head:has(#form input[name="wd"])',
                '#head:has(#form input[name="word"])',
                '#header:has(#se-form input[name="word"])',
                '#header:has(#se-form input[name="wd"])',
                '#page-hd:has(#se-form input[name="word"])',
                '#page-hd:has(#se-form input[name="wd"])'
              ];
              css += headers.map(selector => scope + selector +
                ':not(:has(' + protectedContent + '))').join(',') + hidden;
            }
            style = document.createElement('style');
            style.id = id;
            style.textContent = css;
            (document.head || root).appendChild(style);
          }
          root.setAttribute(attribute, 'search');
        })();
    """.trimIndent()
}
