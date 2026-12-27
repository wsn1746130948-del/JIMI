// Offline, synthetic DOM regression fixtures: these are not captured Baidu pages.
// Run with Playwright on NODE_PATH; optionally set PLAYWRIGHT_EXECUTABLE_PATH.
// 离线 DOM 回归：从 Kotlin 抽取实际脚本，校验只隐藏已知搜索外壳，结果正文和播放器仍可见。
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('playwright');

const source = fs.readFileSync(path.join(__dirname,
  '../android/src/androidMain/kotlin/com/jimi/liquidglass/BaiduSearchChrome.kt'), 'utf8');
const raw = source.match(/val script = """([\s\S]*?)"""\.trimIndent\(\)/);
// 按 trimIndent 的共同缩进还原脚本，防止测试维护一份与产品实现逐渐漂移的副本。
assert.ok(raw, 'Extract the actual production JavaScript, not a copied implementation');
const lines = raw[1].replace(/^\s*\n/, '').replace(/\n\s*$/, '').split('\n');
const indent = Math.min(...lines.filter(line => line.trim()).map(line => line.match(/^\s*/)[0].length));
const script = lines.map(line => line.slice(indent)).join('\n');
assert.doesNotMatch(script, /\b(?:setTimeout|setInterval|fetch|XMLHttpRequest|MutationObserver)\s*\(/);
assert.doesNotMatch(script, /(?:location\s*\.[\s\w]*reload|\.contentDocument|\.contentWindow|\.src\s*=|addJavascriptInterface)/);

const STYLE = '__jimi_baidu_search_chrome_style';
const ATTRIBUTE = 'data-jimi-baidu-search-chrome';
const base = '<!doctype html><html><head><meta charset="utf-8"></head><body>';
const end = '</body></html>';
const result = '<main id="results"><article class="result"><a class="c-source" data-source="baidu">来源：百度</a>' +
  '<p id="result-text">搜索结果内容</p><span class="logo" id="result-logo">结果原有图标</span>' +
  '<button id="player-control">播放</button><video id="player"></video></article></main>';
const desktop = base + '<div id="head"><div class="head_wrapper"><a id="result_logo">百度</a>' +
  '<div class="s_form"><div class="s_form_wrapper"><form id="form">' +
  '<input name="wd" value="测试"><button>搜索</button></form></div></div></div>' +
  '<nav id="categories">网页 图片 视频</nav><a class="c-source" id="header-source">来源</a></div>' + result + end;
const mobile = base + '<header id="header"><div class="se-head"><a class="se-head-logo">百度</a>' +
  '<form id="se-form" class="se-form"><input name="word" value="测试"><button>搜索</button></form></div>' +
  '<nav id="categories" class="se-tab">网页 图片 视频</nav><a class="c-source" id="header-source">来源</a></header>' + result +
  '<iframe id="child" srcdoc="&lt;header id=header&gt;&lt;span class=se-head-logo&gt;嵌套标识&lt;/span&gt;' +
  '&lt;form id=se-form&gt;&lt;input name=word&gt;&lt;/form&gt;&lt;/header&gt;"></iframe>' + end;

(async () => {
  const edge = 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe';
  const executablePath = process.env.PLAYWRIGHT_EXECUTABLE_PATH || (fs.existsSync(edge) ? edge : undefined);
  const browser = await chromium.launch({ headless: true, ...(executablePath ? { executablePath } : {}) });
  let assertions = 2;
  try {
    const context = await browser.newContext({ viewport: { width: 412, height: 880 } });
    let fixture = desktop;
    let documentRequests = 0;
    let otherRequests = 0;
    await context.route('**/*', route => {
      // 所有页面请求都由内存夹具响应，其余请求一律阻止；测试中的站点 URL 不会访问公网。
      if (route.request().isNavigationRequest() && route.request().frame().parentFrame() === null) {
        documentRequests++;
        return route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: fixture });
      }
      otherRequests++;
      return route.abort();
    });
    const page = await context.newPage();
    async function load(url, html) {
      fixture = html;
      await page.goto(url, { waitUntil: 'load' });
    }
    async function visible(selector, expected = true) {
      assert.equal(await page.locator(selector).isVisible(), expected, `${selector}: visible=${expected}`);
      assertions++;
    }
    async function styleCount(expected) {
      assert.equal(await page.locator(`#${STYLE}`).count(), expected, 'Only one owned stylesheet');
      assertions++;
    }
    async function retainedContent() {
      for (const selector of ['#categories', '#header-source', '#result-text', '#result-logo', '#player-control', '.c-source[data-source]']) {
        await visible(selector);
      }
    }

    await load('https://www.baidu.com/s?wd=test', desktop);
    const beforePatch = documentRequests;
    await page.evaluate(script);
    await visible('#form', false);
    await visible('#result_logo', false);
    await visible('#head');
    await retainedContent();
    await styleCount(1);
    await page.evaluate(script);
    await styleCount(1);
    assert.equal(documentRequests, beforePatch, 'Applying/reapplying cosmetics never reloads'); assertions++;

    await load('https://m.baidu.com/s?word=test', mobile);
    await page.evaluate(script);
    await visible('#se-form', false);
    await visible('.se-head-logo', false);
    await visible('#header');
    await retainedContent();
    assert.equal(await page.frameLocator('#child').locator('.se-head-logo').isVisible(), true,
      'Do not rewrite an iframe document'); assertions++;
    assert.equal(await page.frameLocator('#child').locator('#se-form').isVisible(), true,
      'Do not hide an iframe search form'); assertions++;
    await styleCount(1);

    // The same document moves into/out of a player route: remove and restore cosmetics only.
    const beforeHistory = documentRequests;
    // 同一文档切换 SPA 地址时只添加/撤销本脚本的样式，不能重载、隐藏播放器或改 iframe。
    await page.evaluate(() => history.replaceState({}, '', '/video/page?pd=video_page&nid=123456789'));
    await page.evaluate(script);
    await styleCount(0);
    assert.equal(await page.locator('html').getAttribute(ATTRIBUTE), null); assertions++;
    await visible('#se-form');
    await visible('.se-head-logo');
    await visible('#player-control');
    await page.evaluate(() => history.replaceState({}, '', '/s?word=again'));
    await page.evaluate(script);
    await visible('#se-form', false);
    await styleCount(1);
    assert.equal(documentRequests, beforeHistory, 'SPA cosmetics never navigate'); assertions++;

    await load('https://m.baidu.com/s?word=late', base + result + end);
    await page.evaluate(script);
    await page.evaluate(() => {
      const header = document.createElement('header');
      header.id = 'page-hd';
      header.innerHTML = '<a class="se-head-logo">百度</a><form id="se-form"><input name="word"></form>';
      document.body.prepend(header);
    });
    await visible('#se-form', false);
    await visible('.se-head-logo', false);
    await visible('#page-hd', false);
    await visible('#result-text');
    await styleCount(1);

    // Unknown header content is preserved even without a known source/tab class.
    await load('https://m.baidu.com/s?word=unknown', base +
      '<header id="header"><form id="se-form"><input name="word"></form>' +
      '<a class="se-head-logo">百度</a><a id="unknown-link">来源入口</a>' +
      '<button id="unknown-control">播放器操作</button>' +
      '<div class="se-form" id="not-a-search-form">非搜索内容</div></header>' +
      '<a class="se-head-logo" id="outside-banner-logo">页面来源标识</a>' + result + end);
    await page.evaluate(script);
    await visible('#se-form', false);
    await visible('#header .se-head-logo', false);
    await visible('#header');
    await visible('#unknown-link');
    await visible('#unknown-control');
    await visible('#not-a-search-form');
    await visible('#outside-banner-logo');

    await load('https://www.baidu.com/s?wd=plain', base +
      '<div id="head"><a id="result_logo">百度</a>' +
      '<form id="form"><input name="wd"><button>搜索</button></form></div>' + result + end);
    await page.evaluate(script);
    await visible('#head', false);
    await visible('#form', false);
    await visible('#result_logo', false);
    await visible('#result-text');

    // Safe leaf rules still work on pre-:has WebViews without collapsing wrappers.
    await load('https://www.baidu.com/s?wd=compat', desktop);
    await page.evaluate(() => { CSS.supports = () => false; });
    await page.evaluate(script);
    await visible('#form', false);
    await visible('#result_logo', false);
    await retainedContent();

    for (const url of [
      'https://example.com/s?wd=baidu',
      'https://www.baidu.com.evil.invalid/s?wd=test',
      'https://video.baidu.com/s?wd=test',
      'https://m.baidu.com/video/page?pd=video_page&nid=123456789',
      'https://haokan.baidu.com/v?vid=123456789',
      'https://m.baidu.com/sf/vsearch?pd=videoPage&nid=123456789',
      'https://www.baidu.com/link?url=example',
    ]) {
      await load(url, mobile);
      await page.evaluate(script);
      await styleCount(0);
      await visible('#se-form');
      await visible('.se-head-logo');
      await retainedContent();
    }
    assert.equal(otherRequests, 0, 'Fixtures require no subresource or network calls'); assertions++;
    await context.close();
    console.log(`PASS: ${assertions} offline Baidu-search chrome assertions (synthetic DOM fixtures).`);
  } finally {
    // 无论断言是否通过都关闭浏览器进程，不留下本地测试后台实例。
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
