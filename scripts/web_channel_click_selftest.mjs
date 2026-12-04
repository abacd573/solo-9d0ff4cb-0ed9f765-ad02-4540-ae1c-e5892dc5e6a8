#!/usr/bin/env node
/**
 * 换信道协调模式 · 真实 DOM 点击自测（jsdom + 运行中的 Flask 服务）。
 *
 * 用法：
 *   1) 启动服务：HOME=/tmp/home python3 app.py（或 docker compose up --build）
 *   2) 安装 jsdom（一次性）：npm install jsdom@24
 *      本环境装在 /tmp/jsdomtest 时脚本自动回退，也可用 JSDOM_PATH 指定。
 *   3) 运行：node scripts/web_channel_click_selftest.mjs --base http://127.0.0.1:5000
 *
 * 覆盖：首页扫码自动初排不受影响 → 切到「换信道协调」首次自动载入可行示例并求解 →
 * 校验监听时段/切换时刻/实际发射时段/核对清单/甘特/61 行协同表 →
 * 点击「用实际发射时段重跑扫码初排」→ 切回扫码页且 on_time=10、请求体携带多区间
 * windows、信息条出现 → 切回换信道页结果仍在 → 载入告警冲突示例出现无解原因且
 * 表单原配置保留 → 非法监听时长提交显示错误。最后检查无未捕获脚本异常。
 */
import { createRequire } from 'node:module';

const args = process.argv.slice(2);
const baseIdx = args.indexOf('--base');
const BASE = (baseIdx >= 0 ? args[baseIdx + 1] : 'http://127.0.0.1:5000').replace(/\/$/, '');

let JSDOM;
let VirtualConsole;
try {
  const jsdom = await import('jsdom');
  JSDOM = jsdom.JSDOM;
  VirtualConsole = jsdom.VirtualConsole;
} catch {
  const require = createRequire(import.meta.url);
  const jsdomPath = process.env.JSDOM_PATH || '/tmp/jsdomtest/node_modules/jsdom';
  const jsdom = require(jsdomPath);
  JSDOM = jsdom.JSDOM;
  VirtualConsole = jsdom.VirtualConsole;
}

const results = [];
function check(name, ok, detail = '') {
  results.push({ name, ok: !!ok, detail });
  console.log(`[${ok ? 'PASS' : 'FAIL'}] ${name}${detail ? ` —— ${detail}` : ''}`);
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function waitFor(predicate, timeoutMs = 25000, label = 'condition') {
  const start = Date.now();
  let lastErr = null;
  while (Date.now() - start < timeoutMs) {
    try {
      const v = predicate();
      if (v) return v;
    } catch (err) { lastErr = err; }
    await sleep(100);
  }
  throw new Error(`等待超时：${label}${lastErr ? `（${lastErr.message}）` : ''}`);
}

const fetchCalls = [];
const virtualErrors = [];
const virtualConsole = new VirtualConsole();
virtualConsole.on('jsdomError', (err) => {
  const msg = String(err?.message || err);
  if (!/favicon|Not implemented: window\.scrollTo/i.test(msg)) virtualErrors.push(msg);
});

const dom = await JSDOM.fromURL(`${BASE}/`, {
  runScripts: 'dangerously',
  resources: 'usable',
  pretendToBeVisual: true,
  virtualConsole,
  beforeParse(window) {
    window.HTMLElement.prototype.scrollIntoView = function () {};
    window.scrollTo = function () {};
    window.fetch = (input, init) => {
      const url = typeof input === 'string' ? new URL(input, window.location.href).href : input.href;
      fetchCalls.push({ url, method: init?.method || 'GET', body: init?.body || null });
      return globalThis.fetch(url, init);
    };
  },
});

const { window } = dom;
const doc = window.document;

try {
  // 0. 原扫码模式在加载后自动初排（回归保护）
  await waitFor(() => doc.getElementById('statOnTime')?.textContent === '9', 25000, '扫码自动初排 9 笔');
  check('页面加载后扫码模式自动初排（按时 9）', doc.getElementById('statOnTime').textContent === '9');
  check('默认停留在扫码模式：扫码结果可见、换信道结果隐藏',
    !doc.getElementById('scanResultPanel').hidden && doc.getElementById('channelResultPanel').hidden);

  // 1. 切换到换信道模式：首次进入自动载入可行示例并求解
  doc.getElementById('tabChannel').click();
  await waitFor(() => doc.getElementById('channelBadge')?.textContent.includes('合规安排'), 25000, '换信道可行安排渲染');
  check('切换页签后换信道面板可见、扫码面板隐藏',
    !doc.getElementById('channelConfigPanel').hidden && doc.getElementById('channelResultPanel') &&
    doc.getElementById('scanConfigPanel').hidden && doc.getElementById('scanResultPanel').hidden);
  check('页签 aria-selected 切换为 channel',
    doc.getElementById('tabChannel').getAttribute('aria-selected') === 'true' &&
    doc.getElementById('tabScan').getAttribute('aria-selected') === 'false');

  const badge = doc.getElementById('channelBadge').textContent;
  check('徽标显示合规安排与组合搜索数（132/72）',
    badge.includes('合规安排') && badge.includes('132') && badge.includes('72'), badge);

  // 2. 安排卡片：监听时段 / 切换时刻 / 信道流
  const apCards = doc.querySelectorAll('#channelResult .ch-ap-card');
  check('渲染 2 张 AP 安排卡片', apCards.length === 2, `count=${apCards.length}`);
  const card1 = apCards[0].textContent;
  const card2 = apCards[1].textContent;
  check('AP-A 卡片含 监听 4–6s 与切换时刻 7s、ch1→ch6',
    card1.includes('4–6s') && card1.includes('7s') && card1.includes('当前 ch1') && card1.includes('目标 ch6'),
    card1.replace(/\s+/g, ' ').slice(0, 220));
  check('AP-B 卡片含 监听 7–10s 与切换时刻 11s、ch11→ch36',
    card2.includes('7–10s') && card2.includes('11s') && card2.includes('当前 ch11') && card2.includes('目标 ch36'));

  // 实际发射时段表（每 AP 2 段，共 4 行）且内容正确
  const periodRows = doc.querySelectorAll('#channelResult .ch-ap-card .ch-periods-wrap tbody tr');
  check('实际发射时段表共 4 行（每台 AP 两段）', periodRows.length === 4, `count=${periodRows.length}`);
  const periodsText = doc.querySelector('#channelResult .ch-ap-grid').textContent;
  for (const token of ['ch1', '0–3s', 'ch6', '7–19s', 'ch11', '0–6s', 'ch36', '11–60s']) {
    check(`发射时段包含 ${token}`, periodsText.includes(token));
  }

  // 3. 五项核对清单全部通过
  const checks = doc.querySelectorAll('#channelResult .ch-checklist .chk');
  check('合规核对清单渲染 5 项且全部 ✓',
    checks.length === 5 && doc.querySelectorAll('#channelResult .ch-checklist .chk-ok').length === 5,
    `ok=${doc.querySelectorAll('#channelResult .chk-ok').length}`);
  check('清单含「一台停发监听时另一台全程发射」',
    doc.getElementById('channelResult').textContent.includes('另一台全程一直发射'));

  // 4. 甘特图结构
  check('换信道甘特含 2 个监听块、2 个切换标记、4 个发射块',
    doc.querySelectorAll('#chGantt .ch-listen-block').length === 2 &&
    doc.querySelectorAll('#chGantt .ch-switch-mark').length === 2 &&
    doc.querySelectorAll('#chGantt .ch-tx-block').length === 4,
    `listen=${doc.querySelectorAll('#chGantt .ch-listen-block').length} switch=${doc.querySelectorAll('#chGantt .ch-switch-mark').length} tx=${doc.querySelectorAll('#chGantt .ch-tx-block').length}`);
  check('甘特含雷达封禁底带（2 泳道）与雷达竖线',
    doc.querySelectorAll('#chGantt .ch-radar-zone').length === 2 &&
    !!doc.querySelector('#chGantt .ch-radar-line'));
  const listenA = doc.querySelector('#chGantt .ch-lane-1 .ch-listen-block');
  check('AP-A 监听块定位在 4s（left=6.6667%）',
    listenA?.style.left === `${(4 / 60) * 100}%`, listenA?.style.left);
  const switchA = doc.querySelector('#chGantt .ch-lane-1 .ch-switch-mark');
  check('AP-A 切换标记定位在 7s', switchA?.style.left === `${(7 / 60) * 100}%`, switchA?.style.left);

  // 5. 61 行逐秒协同表
  const tlRows = doc.querySelectorAll('#chTimelineBody tr');
  check('逐秒协同表 61 行', tlRows.length === 61, `count=${tlRows.length}`);
  const row7 = tlRows[7]?.textContent.replace(/\s+/g, ' ');
  check('t=7 行显示 AP-A 已在 ch6 发射、AP-B 正在监听 ch36',
    row7.includes('发射 ch6') && row7.includes('监听 ch36'), row7);

  const chPlanCalls = fetchCalls.filter((c) => c.url.endsWith('/api/channel-plan') && c.method === 'POST');
  check('首次进入自动发起 POST /api/channel-plan', chPlanCalls.length >= 1,
    JSON.stringify(fetchCalls.map((c) => c.url)));

  // 6. 用实际发射时段重跑扫码初排
  const applyBtn = doc.getElementById('applyTxBtn');
  check('结果区存在「用这套实际发射时段重跑扫码初排」按钮', !!applyBtn);
  applyBtn.click();

  await waitFor(() => doc.getElementById('statOnTime')?.textContent === '10', 25000, '回填后扫码初排 on_time=10');
  check('点击回填后切回扫码模式且扫码结果可见',
    !doc.getElementById('scanResultPanel').hidden && doc.getElementById('channelResultPanel').hidden);
  check('回填重跑后按时卡片=10、逾期=0',
    doc.getElementById('statOnTime').textContent === '10' &&
    doc.getElementById('statOverdue').textContent === '0');
  const info = doc.getElementById('applyInfoBanner');
  check('出现发射时段来源信息条且含段区间',
    !info.hidden && info.textContent.includes('实际发射时段') && info.textContent.includes('7-19'),
    info.textContent.slice(0, 160));

  const applyCall = fetchCalls.filter((c) => c.url.endsWith('/api/plan')).at(-1);
  const applyBody = JSON.parse(applyCall.body);
  check('回填请求的 AP windows 为实际发射多区间',
    JSON.stringify(applyBody.aps?.[0]?.windows) === JSON.stringify([[0, 3], [7, 19]]) &&
    JSON.stringify(applyBody.aps?.[1]?.windows) === JSON.stringify([[0, 6], [11, 60]]),
    JSON.stringify(applyBody.aps?.map((a) => a.windows)));
  check('回填请求仍携带扫码耗时与 10 笔记录',
    applyBody.scan_sec === 2 && applyBody.assoc_sec === 3 && applyBody.records?.length === 10);

  // 7. 切回换信道页：已渲染结果保留（不会因切换清空）
  doc.getElementById('tabChannel').click();
  await sleep(300);
  check('再次切到换信道页，原合规安排仍在（61 行表格）',
    doc.querySelectorAll('#chTimelineBody tr').length === 61 &&
    doc.getElementById('channelBadge').textContent.includes('合规安排'));

  // 8. 载入告警冲突示例 → 无解原因 + 配置保留
  doc.getElementById('chExampleConflictBtn').click();
  await waitFor(() => doc.querySelector('#channelResult .ch-nosolution') !== null, 20000, '无解卡片渲染');
  const ns = doc.querySelector('#channelResult .ch-nosolution');
  check('无解卡片标题提示排不出，并说明表单配置原样保留',
    ns.textContent.includes('排不出合规的换信道安排') && ns.textContent.includes('原样保留'),
    ns.textContent.replace(/\s+/g, ' ').slice(0, 200));
  check('无解原因点名雷达 ch6 与第 5s',
    ns.textContent.includes('雷达') && ns.textContent.includes('ch6') && ns.textContent.includes('第 5s'),
    ns.textContent.replace(/\s+/g, ' ').slice(0, 300));
  check('原因列表至少 2 条', doc.querySelectorAll('#channelResult .ch-reason-list li').length >= 2);
  check('徽标切换为无解样式文案', doc.getElementById('channelBadge').textContent.includes('无解'));
  // 表单原配置保留：冲突示例的监听时长 10、窗口 0–60、雷达 ch6@5 仍在输入框
  const listenAVal = doc.querySelector('.ap-card[data-ap="ap1"] .ch-listen').value;
  check('无解后表单配置保留（AP-A 监听时长仍为 10）', listenAVal === '10', `value=${listenAVal}`);
  check('无解后窗口与雷达输入保留（0/60，ch6@5）',
    doc.getElementById('chWinStart').value === '0' && doc.getElementById('chWinEnd').value === '60' &&
    doc.getElementById('chRadarChannel').value === '6' && doc.getElementById('chRadarAt').value === '5');
  const conflictCalls = fetchCalls.filter((c) => c.url.endsWith('/api/channel-plan'));
  check('冲突示例发起了第二次 channel-plan 请求', conflictCalls.length >= 2, `count=${conflictCalls.length}`);

  // 9. 表单校验：清空 AP-A 监听时长后提交 → 内联错误
  const listenInput = doc.querySelector('.ap-card[data-ap="ap1"] .ch-listen');
  listenInput.value = '';
  doc.getElementById('channelForm').dispatchEvent(new window.Event('submit', { cancelable: true, bubbles: true }));
  await sleep(300);
  check('非法换信道表单显示错误框并提示监听时长',
    !doc.getElementById('channelErrorBox').hidden &&
    doc.getElementById('channelErrorBox').textContent.includes('监听时长'),
    doc.getElementById('channelErrorBox').textContent);

  const serious = virtualErrors.filter((m) => /TypeError|ReferenceError|SyntaxError|is not defined|cannot read|undefined/i.test(m));
  check('页面脚本无未捕获异常', serious.length === 0, serious.join(' | ').slice(0, 400));
} catch (err) {
  check('DOM 自测执行异常', false, err?.stack || String(err));
} finally {
  try { window.close(); } catch (_) { /* noop */ }
}

const passed = results.filter((r) => r.ok).length;
console.log('='.repeat(72));
console.log(`换信道 DOM 点击自测结果：${passed}/${results.length} 项通过`);
if (passed !== results.length) {
  console.log('失败项：', results.filter((r) => !r.ok).map((r) => r.name + (r.detail ? `（${r.detail}）` : '')));
  process.exit(1);
}
console.log('全部通过 ✅');
