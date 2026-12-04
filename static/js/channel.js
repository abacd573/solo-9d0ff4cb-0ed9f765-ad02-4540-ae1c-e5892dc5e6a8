/* 冷库两台 AP 换信道协调演练 —— 前端逻辑（原生 JS，无构建步骤）
 *
 * 依赖 app.js 提供的全局能力：postJSON / collectConfig / runPlanWithConfig /
 * showError / escapeHtml（均为经典脚本中的函数声明或全局词法绑定，
 * 本脚本在 app.js 之后加载，可直接使用）。
 */
'use strict';

const CH_HORIZON = 60;

const CH_DEFAULT = JSON.parse(document.getElementById('channel-default-config').textContent);
const CH_CONFLICT = JSON.parse(document.getElementById('channel-conflict-config').textContent);

const ch$ = (id) => document.getElementById(id);
const chEsc = (value) => escapeHtml(value);

let channelLastResp = null;
let channelBusy = false;
let channelAutoLoaded = false;

/* ------------------------------------------------------------------ */
/* 工具                                                                */
/* ------------------------------------------------------------------ */

function chPct(t) {
  return `${(Number(t) / CH_HORIZON) * 100}%`;
}

function chParseInt(raw, label, min, max, errors, inputEl) {
  const text = String(raw ?? '').trim();
  if (text === '') {
    errors.push(`${label}不能为空`);
    inputEl?.classList.add('invalid');
    return null;
  }
  const n = Number(text);
  if (!Number.isInteger(n) || n < min || n > max) {
    errors.push(`${label}必须是 ${min}..${max} 之间的整数（当前：${text}）`);
    inputEl?.classList.add('invalid');
    return null;
  }
  return n;
}

function showChannelError(message) {
  const box = ch$('channelErrorBox');
  box.textContent = message;
  box.hidden = false;
  box.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}

function hideChannelError() {
  const box = ch$('channelErrorBox');
  box.hidden = true;
  box.textContent = '';
}

function setChannelBusy(on, label) {
  channelBusy = on;
  const btn = ch$('channelPlanBtn');
  btn.disabled = on;
  btn.textContent = on ? (label || '计算中…') : '生成合规安排';
  document.body.style.cursor = on ? 'progress' : '';
}

/* ------------------------------------------------------------------ */
/* 模式切换                                                            */
/* ------------------------------------------------------------------ */

function switchMode(mode) {
  document.querySelectorAll('.mode-tab').forEach((btn) => {
    const active = btn.dataset.mode === mode;
    btn.classList.toggle('active', active);
    btn.setAttribute('aria-selected', active ? 'true' : 'false');
  });
  document.querySelectorAll('.scan-only').forEach((el) => { el.hidden = mode !== 'scan'; });
  document.querySelectorAll('.channel-only').forEach((el) => { el.hidden = mode !== 'channel'; });
  if (mode === 'channel' && !channelAutoLoaded) {
    // 首次进入换信道模式：载入内置可行示例（同时把共享 AP 时段切到重叠全天）并计算
    channelAutoLoaded = true;
    populateChannelForm(CH_DEFAULT);
    runChannelPlan();
  }
  try { window.scrollTo({ top: 0, behavior: 'smooth' }); } catch (_) { window.scrollTo(0, 0); }
}

/* ------------------------------------------------------------------ */
/* 表单                                                                */
/* ------------------------------------------------------------------ */

function populateChannelForm(cfg) {
  ch$('chWinStart').value = cfg.window?.start ?? 4;
  ch$('chWinEnd').value = cfg.window?.end ?? 18;
  const radar = cfg.radar || null;
  ch$('chRadarOn').checked = !!radar;
  ch$('chRadarChannel').value = radar ? radar.channel : '';
  ch$('chRadarAt').value = radar ? radar.at : '';
  ch$('chRadarChannel').disabled = !radar;
  ch$('chRadarAt').disabled = !radar;

  document.querySelectorAll('.ap-card').forEach((card) => {
    const ap = (cfg.aps || []).find((a) => a.id === card.dataset.ap);
    if (!ap) return;
    card.querySelector('.ap-name').value = ap.name || ap.id;
    const win = (ap.windows && ap.windows[0]) || [ap.start ?? 0, ap.end ?? CH_HORIZON];
    card.querySelector('.ap-start').value = win[0];
    card.querySelector('.ap-end').value = win[1];
    card.querySelector('.ch-cur').value = ap.current_channel ?? ap.cur_channel ?? 1;
    card.querySelector('.ch-tgt').value = ap.target_channel ?? ap.tgt_channel ?? 1;
    card.querySelector('.ch-listen').value = ap.listen_sec ?? ap.listen_duration ?? 1;
  });
  document.querySelectorAll('#channelForm .invalid, .ap-card .invalid').forEach((el) => el.classList.remove('invalid'));
  hideChannelError();
}

function collectChannelConfig() {
  const errors = [];
  document.querySelectorAll('#channelForm .invalid, .ap-card .invalid').forEach((el) => el.classList.remove('invalid'));

  const aps = Array.from(document.querySelectorAll('.ap-card')).map((card) => {
    const id = card.dataset.ap;
    const name = card.querySelector('.ap-name').value.trim() || id;
    const startEl = card.querySelector('.ap-start');
    const endEl = card.querySelector('.ap-end');
    const curEl = card.querySelector('.ch-cur');
    const tgtEl = card.querySelector('.ch-tgt');
    const listenEl = card.querySelector('.ch-listen');
    const start = chParseInt(startEl.value, `AP ${name} 可用开始`, 0, CH_HORIZON, errors, startEl);
    const end = chParseInt(endEl.value, `AP ${name} 可用结束`, 0, CH_HORIZON, errors, endEl);
    const cur = chParseInt(curEl.value, `AP ${name} 当前信道`, 1, 200, errors, curEl);
    const tgt = chParseInt(tgtEl.value, `AP ${name} 目标信道`, 1, 200, errors, tgtEl);
    const listen = chParseInt(listenEl.value, `AP ${name} 监听时长`, 1, 60, errors, listenEl);
    if (start !== null && end !== null && start > end) {
      errors.push(`AP ${name} 的可用开始 ${start}s 晚于结束 ${end}s`);
      startEl.classList.add('invalid');
      endEl.classList.add('invalid');
    }
    return {
      id, name,
      start: start ?? 0, end: end ?? CH_HORIZON,
      current_channel: cur ?? 1,
      target_channel: tgt ?? 1,
      listen_sec: listen ?? 1,
    };
  });

  const w0El = ch$('chWinStart');
  const w1El = ch$('chWinEnd');
  const w0 = chParseInt(w0El.value, '共同窗口开始', 0, CH_HORIZON, errors, w0El);
  const w1 = chParseInt(w1El.value, '共同窗口结束', 0, CH_HORIZON, errors, w1El);
  if (w0 !== null && w1 !== null && w0 > w1) {
    errors.push(`共同变更窗口开始 ${w0}s 晚于结束 ${w1}s`);
    w0El.classList.add('invalid');
    w1El.classList.add('invalid');
  }
  if (w0 !== null && w1 !== null) {
    for (const ap of aps) {
      if (ap.listen_sec > w1 - w0) {
        errors.push(`AP ${ap.name} 监听时长 ${ap.listen_sec}s 超过窗口长度 ${w1 - w0}s（监听与切换无法全部放入窗口）`);
      }
    }
  }

  let radar = null;
  if (ch$('chRadarOn').checked) {
    const chEl = ch$('chRadarChannel');
    const atEl = ch$('chRadarAt');
    const rch = chParseInt(chEl.value, '雷达告警信道', 1, 200, errors, chEl);
    const rat = chParseInt(atEl.value, '雷达告警发生秒', 0, CH_HORIZON, errors, atEl);
    if (rch !== null && rat !== null) radar = { channel: rch, at: rat };
  }

  if (errors.length) return { ok: false, errors };
  return { ok: true, config: { window: { start: w0, end: w1 }, radar, aps } };
}

/* ------------------------------------------------------------------ */
/* 求解                                                                */
/* ------------------------------------------------------------------ */

async function runChannelPlan() {
  if (channelBusy) return;
  const collected = collectChannelConfig();
  if (!collected.ok) {
    showChannelError(collected.errors.join('\n'));
    ch$('channelResult').innerHTML = `
      <div class="ch-nosolution ch-form-error">
        <div class="ch-ns-title">⚠ 输入参数不合法，未进行求解</div>
        <p>请按左侧提示修正标红字段；已填写的配置保持不变。</p>
      </div>`;
    return;
  }
  hideChannelError();
  setChannelBusy(true, '正在穷举两台 AP 的监听时刻…');
  try {
    const data = await postJSON('/api/channel-plan', collected.config);
    channelLastResp = data;
    renderChannel(data);
  } catch (err) {
    showChannelError(err.message);
  } finally {
    setChannelBusy(false);
  }
}

/* ------------------------------------------------------------------ */
/* 渲染：无解                                                          */
/* ------------------------------------------------------------------ */

function renderNoSolution(data) {
  const badge = ch$('channelBadge');
  badge.textContent = '无解 · 原因已列出 · 原配置保留';
  badge.className = 'mode-badge mode-channel-bad';

  const reasons = (data.reasons || [data.reason || '未知原因']).map((r, i) => `
    <li><span class="ch-reason-no">${i + 1}</span><span>${chEsc(r)}</span></li>`).join('');

  ch$('channelResult').innerHTML = `
    <div class="ch-nosolution" role="alert">
      <div class="ch-ns-head">
        <span class="ch-ns-icon">⛔</span>
        <div>
          <div class="ch-ns-title">当前配置排不出合规的换信道安排</div>
          <div class="ch-ns-sub">求解器穷举了共同窗口内两台 AP 的全部监听开始组合（${data.search?.candidate_pairs ?? '?'} 组），没有一组同时满足全部硬约束。</div>
        </div>
      </div>
      <div class="ch-ns-primary"><b>首要原因：</b>${chEsc(data.reason || '未找到可行安排')}</div>
      <ol class="ch-reason-list">${reasons}</ol>
      <div class="ch-ns-hint">
        <b>可以这样调整后重试：</b>放宽共同窗口、缩短某台 AP 的监听时长、把监听移到 AP 可用时段内、
        让两台 AP 的可用时段在窗口末重叠，或调整/延后雷达告警相关信道与发生秒。
        左侧表单内容已原样保留，修改后再次点击「生成合规安排」即可。
      </div>
      <div class="ch-ns-actions">
        <button type="button" class="btn btn-ghost btn-sm" id="chLoadConflictAgain">↺ 重新载入告警冲突示例</button>
      </div>
    </div>`;
  const again = ch$('chLoadConflictAgain');
  if (again) again.addEventListener('click', () => { populateChannelForm(CH_CONFLICT); runChannelPlan(); });
  ch$('channelResult').scrollIntoView({ behavior: 'smooth', block: 'start' });
}

/* ------------------------------------------------------------------ */
/* 渲染：合规安排                                                      */
/* ------------------------------------------------------------------ */

function phaseLabel(phase) {
  return { current: '原信道发射', target: '目标信道发射', same: '同信道（当前=目标）', other: '发射' }[phase] || '发射';
}

function renderChecks(checks) {
  return `<ul class="ch-checklist">${(checks || []).map((c) => `
    <li class="chk ${c.ok ? 'chk-ok' : 'chk-bad'}">
      <span class="chk-icon" aria-hidden="true">${c.ok ? '✓' : '✕'}</span>
      <div class="chk-text"><b>${chEsc(c.label)}</b><p>${chEsc(c.detail || '')}</p></div>
    </li>`).join('')}</ul>`;
}

function renderApCard(ap, idx) {
  const periods = (ap.tx_periods || []).map((p) => `
    <tr>
      <td><span class="ch-channel-chip ch-chip-${p.phase}">ch${p.channel}</span></td>
      <td class="num">${p.start}–${p.end}s</td>
      <td class="num">${p.end - p.start + 1}s</td>
      <td>${chEsc(phaseLabel(p.phase))}</td>
    </tr>`).join('');
  return `
    <article class="card ch-ap-card ch-ap-${idx + 1}">
      <div class="ch-ap-head">
        <div class="ch-ap-name">${chEsc(ap.name)} <span class="record-id">${chEsc(ap.id)}</span></div>
        <div class="ch-channel-flow">
          <span class="ch-channel-chip ch-chip-current">当前 ch${ap.current_channel}</span>
          <span class="ch-flow-arrow" aria-hidden="true">─▶</span>
          <span class="ch-channel-chip ch-chip-target">目标 ch${ap.target_channel}</span>
        </div>
      </div>
      <dl class="ch-facts">
        <div class="ch-fact">
          <dt>监听时段（停发 · 连续监听目标信道）</dt>
          <dd><b class="ch-listen-time">${ap.listen_start}–${ap.listen_end}s</b>
            <span class="ch-fact-note">共 ${ap.listen_sec}s，监听 ch${ap.target_channel}</span></dd>
        </div>
        <div class="ch-fact">
          <dt>切换时刻（监听结束即切换）</dt>
          <dd><b class="ch-switch-time">${ap.switch_at}s</b>
            <span class="ch-fact-note">${ap.switch_at}s 起在目标信道 ch${ap.target_channel} 发射</span></dd>
        </div>
        <div class="ch-fact">
          <dt>设备可用时段（沿用表单）</dt>
          <dd>${(ap.available_windows || []).map((w) => `<span class="ch-win-chip">${w[0]}–${w[1]}s</span>`).join(' ')}</dd>
        </div>
      </dl>
      <h4 class="ch-periods-title">实际发射时段（逐秒合并，已扣除不可用 / 雷达封禁秒）</h4>
      <div class="table-wrap data-wrap ch-periods-wrap">
        <table class="data-table">
          <thead><tr><th>发射信道</th><th>时段（闭区间）</th><th>秒数</th><th>阶段</th></tr></thead>
          <tbody>${periods || '<tr><td colspan="4" class="empty-cell">无实际发射时段（异常安排）</td></tr>'}</tbody>
        </table>
      </div>
    </article>`;
}

function renderChannelGantt(plan) {
  const g = ch$('chGantt');
  const axis = ch$('chGanttAxis');
  g.innerHTML = '';
  axis.innerHTML = '';

  for (let t = 0; t <= CH_HORIZON; t += 5) {
    const tick = document.createElement('span');
    tick.className = 'g-tick';
    tick.style.left = chPct(t);
    tick.textContent = t;
    axis.appendChild(tick);
  }

  const w0 = plan.window.start;
  const w1 = plan.window.end;
  const radar = plan.radar;

  plan.aps.forEach((ap, idx) => {
    const lane = document.createElement('div');
    lane.className = `ch-lane ch-lane-${idx + 1}`;
    lane.style.top = `${6 + idx * 52}px`;

    // 共同窗口底带
    const winBand = document.createElement('div');
    winBand.className = 'ch-window-band';
    winBand.style.left = chPct(w0);
    winBand.style.width = `${((w1 - w0) / CH_HORIZON) * 100}%`;
    winBand.title = `共同变更窗口 ${w0}–${w1}s`;
    lane.appendChild(winBand);

    // 雷达封禁底带
    if (radar) {
      const rz = document.createElement('div');
      rz.className = 'ch-radar-zone';
      rz.style.left = chPct(radar.at);
      rz.style.width = `${((CH_HORIZON - radar.at) / CH_HORIZON) * 100}%`;
      rz.title = `雷达告警：ch${radar.channel} 自第 ${radar.at}s 起禁止监听/发射至 60s`;
      lane.appendChild(rz);
    }

    // AP 可用时段带（闭区间 → 几何到 end+1 边界）
    (ap.available_windows || []).forEach(([ws, we]) => {
      const band = document.createElement('div');
      band.className = 'ch-avail-band';
      band.style.left = chPct(ws);
      band.style.width = `max(6px, ${(((we + 1 - ws) / CH_HORIZON) * 100)}%)`;
      band.title = `${ap.name} 可用时段 ${ws}–${we}s（闭区间）`;
      lane.appendChild(band);
    });

    // 实际发射块
    (ap.tx_periods || []).forEach((p) => {
      const block = document.createElement('div');
      block.className = `ch-tx-block ch-tx-${p.phase}`;
      block.style.left = chPct(p.start);
      block.style.width = `max(10px, ${((p.end - p.start + 1) / CH_HORIZON) * 100}%)`;
      block.textContent = `ch${p.channel}`;
      block.title = `${ap.name} 实际发射 ch${p.channel}：${p.start}–${p.end}s（${phaseLabel(p.phase)}）`;
      lane.appendChild(block);
    });

    // 监听块
    const listen = document.createElement('div');
    listen.className = 'ch-listen-block';
    listen.style.left = chPct(ap.listen_start);
    listen.style.width = `max(10px, ${(ap.listen_sec / CH_HORIZON) * 100}%)`;
    listen.textContent = `监听 ch${ap.target_channel}`;
    listen.title = `${ap.name} 停发并连续监听目标 ch${ap.target_channel}：${ap.listen_start}–${ap.listen_end}s`;
    lane.appendChild(listen);

    // 切换时刻标记
    const mark = document.createElement('span');
    mark.className = 'ch-switch-mark';
    mark.style.left = chPct(ap.switch_at);
    mark.title = `${ap.name} 监听结束即切换：切换时刻 ${ap.switch_at}s`;
    lane.appendChild(mark);

    const label = document.createElement('span');
    label.className = 'ch-lane-label';
    label.textContent = `AP${idx + 1} · ${ap.id}`;
    lane.appendChild(label);

    g.appendChild(lane);
  });

  // 雷达发生秒竖线（跨两条泳道的容器级标记）
  if (radar) {
    const line = document.createElement('span');
    line.className = 'ch-radar-line';
    line.style.left = chPct(radar.at);
    line.title = `雷达告警发生于第 ${radar.at}s，信道 ch${radar.channel}`;
    g.appendChild(line);
  }
}

function stateCell(st) {
  if (!st) return '<td class="num">–</td>';
  if (st.state === 'listen') {
    return `<td><span class="ch-state-chip ch-state-listen">监听 ch${st.channel}</span></td>`;
  }
  if (st.tx) {
    return `<td><span class="ch-state-chip ch-state-tx">发射 ch${st.channel}</span></td>`;
  }
  const reason = st.radar_blocked ? `信道 ch${st.channel} 雷达封禁` : (st.available ? '未发射' : '设备不可用');
  return `<td><span class="ch-state-chip ch-state-off">${chEsc(reason)}</span></td>`;
}

function rowNote(row, plan) {
  const a = row.aps[plan.aps[0].id];
  const b = row.aps[plan.aps[1].id];
  const listening = [];
  const transmitting = [];
  [['AP-A', a], ['AP-B', b]].forEach(([label, st]) => {
    if (st.state === 'listen') listening.push(`${label} 监听 ch${st.channel}（停发）`);
    if (st.tx) transmitting.push(`${label} 发射 ch${st.channel}`);
  });
  if (listening.length === 1 && transmitting.length === 1) {
    return `${listening[0]}；${transmitting[0]} 全程兜底 ✓`;
  }
  if (listening.length === 2) return '两台同时监听（不应出现在合规安排中）';
  const blocked = [];
  [['AP-A', a], ['AP-B', b]].forEach(([label, st]) => {
    if (st.state === 'tx' && !st.tx) blocked.push(`${label} 拟发 ch${st.channel} 但${st.radar_blocked ? '被雷达封禁' : '设备不可用'}`);
  });
  if (blocked.length) return blocked.join('；');
  return '两台均按计划在各自信道发射';
}

function renderChannelTimeline(plan) {
  const body = ch$('chTimelineBody');
  body.innerHTML = (plan.timeline || []).map((row) => `
    <tr>
      <td class="num ch-t">${row.t}s</td>
      ${stateCell(row.aps[plan.aps[0].id])}
      ${stateCell(row.aps[plan.aps[1].id])}
      <td class="ch-note-cell">${chEsc(rowNote(row, plan))}</td>
    </tr>`).join('');
}

function renderChannel(data) {
  const badge = ch$('channelBadge');
  if (!data.feasible) {
    renderNoSolution(data);
    return;
  }

  const plan = data.plan;
  badge.textContent = `合规安排 · 穷举 ${data.search.candidate_pairs} 组合 / ${data.search.feasible_pairs} 套可行`;
  badge.className = 'mode-badge mode-channel-ok';

  const orderNames = plan.listen_order.map((id) => {
    const ap = plan.aps.find((a) => a.id === id);
    return ap ? ap.name : id;
  }).join(' → ');
  const radarText = plan.radar
    ? `ch${plan.radar.channel} @第 ${plan.radar.at}s 起封禁`
    : '无雷达告警';

  const txSummary = plan.aps.map((ap) => `${ap.name} ${(data.tx_windows[ap.id] || []).length} 段`).join('；');
  const switchText = plan.aps.map((ap) => `${ap.name}@${ap.switch_at}s`).join('、');

  ch$('channelResult').innerHTML = `
    <div class="ch-summary">
      <div class="ch-summary-item"><span>监听先后</span><b>${chEsc(orderNames)}</b></div>
      <div class="ch-summary-item"><span>共同变更窗口</span><b>${plan.window.start}–${plan.window.end}s</b></div>
      <div class="ch-summary-item"><span>雷达告警</span><b>${chEsc(radarText)}</b></div>
      <div class="ch-summary-item"><span>实际发射段数</span><b>${chEsc(txSummary)}</b></div>
    </div>

    ${renderChecks(data.checks)}

    <div class="card ch-gantt-card">
      <div class="card-title">
        <span>换信道 60 秒协同总览</span>
        <span class="card-hint">虚线浅带＝AP 可用时段；紫块＝监听；青/绿块＝实际发射（原信道/目标信道）；竖线＝切换时刻；红底＝雷达封禁区间；蓝框＝共同窗口</span>
      </div>
      <div id="chGantt" class="ch-gantt" aria-label="换信道协同甘特图"></div>
      <div id="chGanttAxis" class="gantt-axis"></div>
      <div class="legend ch-legend">
        <span><i class="lg lg-ch-avail"></i>AP 可用时段</span>
        <span><i class="lg lg-ch-listen"></i>停发监听目标信道</span>
        <span><i class="lg lg-ch-current"></i>原信道发射</span>
        <span><i class="lg lg-ch-target"></i>目标信道发射</span>
        <span><i class="lg lg-ch-switch"></i>切换时刻</span>
        <span><i class="lg lg-ch-radar"></i>雷达封禁区间</span>
        <span><i class="lg lg-ch-window"></i>共同窗口</span>
      </div>
    </div>

    <div class="ch-ap-grid">${plan.aps.map((ap, i) => renderApCard(ap, i)).join('')}</div>

    <div class="card">
      <div class="card-title">
        <span>逐秒协同状态（0–60s，共 61 行）</span>
        <span class="card-hint">逐秒核对「一台监听时另一台实际发射」；发射格已综合设备可用与雷达封禁</span>
      </div>
      <div class="table-wrap data-wrap ch-timeline-wrap">
        <table class="data-table ch-timeline-table">
          <thead><tr><th class="col-t">秒</th><th>AP-A（${chEsc(plan.aps[0].name)}）</th><th>AP-B（${chEsc(plan.aps[1].name)}）</th><th>协同说明</th></tr></thead>
          <tbody id="chTimelineBody"></tbody>
        </table>
      </div>
    </div>

    <div class="ch-apply-bar">
      <button type="button" class="btn btn-primary" id="applyTxBtn" data-apply-tx>
        ↩ 用这套实际发射时段重跑扫码初排
      </button>
      <p class="field-help">将把两台 AP 的实际发射区间（闭区间秒，可能各含多段）作为扫码初排的 AP 可用时段，
        携带左侧扫码耗时与扫码记录提交 <code>POST /api/plan</code>，并自动切到扫码结果页。
        本次切换时刻：${chEsc(switchText)}。</p>
    </div>`;

  renderChannelGantt(plan);
  renderChannelTimeline(plan);
  ch$('channelResult').scrollIntoView({ behavior: 'smooth', block: 'start' });
}

/* ------------------------------------------------------------------ */
/* 用发射时段重跑扫码初排                                              */
/* ------------------------------------------------------------------ */

function applyTxToScan() {
  if (!channelLastResp || !channelLastResp.feasible) return;
  const collected = collectConfig();  // app.js：读取扫码耗时、记录与共享 AP 卡片
  if (!collected.ok) {
    switchMode('scan');
    showError(collected.errors.join('\n'));
    return;
  }
  const cfg = collected.config;
  cfg.aps = cfg.aps.map((a) => ({
    id: a.id,
    name: a.name,
    windows: (channelLastResp.tx_windows[a.id] || []).map((w) => [Number(w[0]), Number(w[1])]),
  }));
  const plan = channelLastResp.plan;
  const segText = plan.aps.map((ap) => {
    const n = (channelLastResp.tx_windows[ap.id] || []).length;
    return `${ap.name} ${n} 段（${(channelLastResp.tx_windows[ap.id] || []).map((w) => `${w[0]}-${w[1]}`).join('、')}s）`;
  }).join('；');
  const switchText = plan.aps.map((ap) => `${ap.name} 第 ${ap.switch_at}s 切换`).join('，');
  switchMode('scan');
  runPlanWithConfig(
    cfg,
    `换信道合规安排（监听顺序 ${plan.listen_order.map((id) => {
      const ap = plan.aps.find((x) => x.id === id);
      return ap ? ap.name : id;
    }).join(' → ')}；${switchText}）产出的实际发射时段：${segText}，已作为两台 AP 的可用时段重跑扫码初排。`,
  );
}

/* ------------------------------------------------------------------ */
/* 事件绑定与初始化                                                    */
/* ------------------------------------------------------------------ */

document.querySelectorAll('.mode-tab').forEach((btn) => {
  btn.addEventListener('click', () => switchMode(btn.dataset.mode));
});

ch$('channelForm').addEventListener('submit', (e) => {
  e.preventDefault();
  runChannelPlan();
});

ch$('chExampleFeasibleBtn').addEventListener('click', () => {
  populateChannelForm(CH_DEFAULT);
  runChannelPlan();
});

ch$('chExampleConflictBtn').addEventListener('click', () => {
  populateChannelForm(CH_CONFLICT);
  runChannelPlan();
});

ch$('chRadarOn').addEventListener('change', () => {
  const on = ch$('chRadarOn').checked;
  ch$('chRadarChannel').disabled = !on;
  ch$('chRadarAt').disabled = !on;
});

// 结果区按钮（动态渲染）事件委托
ch$('channelResult').addEventListener('click', (e) => {
  if (e.target.closest('[data-apply-tx]')) applyTxToScan();
});

// 直达入口：GET /channel 或 /?mode=channel（/?tab=channel）打开即进入换信道模式
try {
  const params = new URLSearchParams(window.location.search);
  if (
    window.location.pathname.replace(/\/+$/, '').endsWith('/channel') ||
    params.get('mode') === 'channel' ||
    params.get('tab') === 'channel'
  ) {
    switchMode('channel');
  }
} catch (_) { /* 无 URLSearchParams 等极端环境下保持默认扫码页 */ }
