/* ============================================================
   ui.js — 共享 HTML 构建器（卡片 / KPI / 表格 / 标签 / 按钮 等）
   供各视图复用，避免重复的 HTML 拼装逻辑。
   ============================================================ */
(function () {
  var G = window.GEO = window.GEO || {};
  var I = G.icons;

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function icon(name, size) { return I.svg(name, size); }
  function clamp(v, a, b) { return Math.max(a, Math.min(b, v)); }

  function card(o) {
    o = o || {};
    var head = (o.title || o.tools) ? '<div class="card-head"><div><div class="card-title">' + esc(o.title || '') + '</div>' +
      (o.sub ? '<div class="card-sub">' + esc(o.sub) + '</div>' : '') + '</div>' +
      (o.tools ? '<div class="row gap-2">' + o.tools + '</div>' : '') + '</div>' : '';
    var body = o.body != null ? '<div class="card-body' + (o.pad ? ' ' + o.pad : '') + '">' + o.body + '</div>' : '';
    return '<section class="card' + (o.className ? ' ' + o.className : '') + '"' + (o.id ? ' id="' + o.id + '"' : '') + '>' + head + body + '</section>';
  }

  function delta(v, unit) {
    unit = unit == null ? '' : unit;
    var cls = v > 0 ? 'up' : v < 0 ? 'down' : 'flat';
    var ic = v > 0 ? icon('arrowUp', 11) : v < 0 ? icon('arrowDown', 11) : '';
    return '<span class="delta ' + cls + '">' + ic + (v > 0 ? '+' : '') + v + unit + '</span>';
  }

  function kpiCard(o) {
    var ci = o.est ? '<div class="kpi-ci" title="点估计与95%重抽样区间">' + o.est.value + (o.unit || '') +
      '<span class="ci-band">[' + o.est.lo + '~' + o.est.hi + ']</span></div>' : '';
    var sig = o.sig ? '<div class="mt-1">' + sigTag(o.sig) + '</div>' : '';
    return '<div class="kpi"><div class="kpi-name">' + esc(o.name) + (o.tip ? infoTip(o.tip) : '') + '</div>' +
      '<div class="kpi-val">' + o.value + (o.unit ? '<span class="unit">' + esc(o.unit) + '</span>' : '') + '</div>' + ci +
      '<div class="kpi-foot"><div>' + delta(o.delta) + sig + (o.hint ? '<div class="sub mt-1">' + esc(o.hint) + '</div>' : '') + '</div>' +
      (o.spark ? '<div class="kpi-spark">' + o.spark + '</div>' : '') + '</div></div>';
  }

  /* ---------- 评分 / 区间 / 显著性（统一口径，供各页复用） ---------- */
  var SIG = {
    up: { label: '显著提升', type: 'success', icon: 'arrowUp' },
    down: { label: '显著下降', type: 'danger', icon: 'arrowDown' },
    flat: { label: '无明显变化', type: 'neutral', icon: 'minus', tip: '可能为随机波动' }
  };
  function sigTag(level) {
    var m = SIG[level] || SIG.flat;
    return '<span class="tag tag-' + m.type + ' sig-tag" title="' + esc(m.tip || m.label) + '">' +
      icon(m.icon, 12) + m.label + '</span>';
  }
  function interval(est, unit) {
    unit = unit || '';
    return '<span class="ci mono" title="点估计 ' + est.value + unit + '，95% 重抽样区间 ' + est.lo + '~' + est.hi + unit + '">' +
      est.value + unit + '<span class="ci-band">[' + est.lo + '~' + est.hi + ']</span></span>';
  }
  function infoTip(text) {
    return '<span class="tip" title="' + esc(text) + '">' + icon('info', 13) + '</span>';
  }

  function tag(text, type) {
    return '<span class="tag' + (type ? ' tag-' + type : '') + '">' + esc(text) + '</span>';
  }

  function btn(text, opt) {
    opt = opt || {};
    var cls = 'btn' + (opt.variant ? ' btn-' + opt.variant : '') + (opt.size ? ' btn-' + opt.size : '') + (opt.iconOnly ? ' btn-icon' : '');
    var ic = opt.icon ? icon(opt.icon, opt.size === 'sm' ? 13 : 15) : '';
    return '<button class="' + cls + '" type="button"' + (opt.attrs ? ' ' + opt.attrs : '') +
      (opt.title ? ' title="' + esc(opt.title) + '"' : '') + (opt.disabled ? ' disabled' : '') + '>' + ic + (opt.iconOnly ? '' : esc(text)) + '</button>';
  }

  function sectionTitle(text) { return '<div class="sec-title">' + esc(text) + '</div>'; }

  function kv(k, v) { return '<div class="kv"><span class="k">' + esc(k) + '</span><span class="v">' + v + '</span></div>'; }

  function progress(v, cls) { return '<div class="progress' + (cls ? ' ' + cls : '') + '"><i style="width:' + clamp(v, 0, 100) + '%"></i></div>'; }
  function progressRow(v, cls) { return '<div class="progress-row">' + progress(v, cls) + '<span class="pv">' + v + '%</span></div>'; }

  function stars(n) {
    var s = '';
    for (var i = 1; i <= 5; i++) { s += '<span style="color:' + (i <= n ? 'var(--warning)' : 'var(--border-strong)') + '">' + icon('star', 13) + '</span>'; }
    return '<span class="stars">' + s + '</span>';
  }

  function seg(items, active, attr) {
    return '<div class="seg">' + items.map(function (it) {
      var v = typeof it === 'string' ? it : it.value, l = typeof it === 'string' ? it : it.label;
      return '<button type="button" data-' + attr + '="' + esc(v) + '" class="' + (v === active ? 'active' : '') + '">' + esc(l) + '</button>';
    }).join('') + '</div>';
  }

  function tabs(items, active, attr) {
    return '<div class="tabs">' + items.map(function (it) {
      return '<button type="button" class="tab' + (it.key === active ? ' active' : '') + '" data-' + attr + '="' + it.key + '">' +
        esc(it.label) + (it.count != null ? '<span class="tc">' + it.count + '</span>' : '') + '</button>';
    }).join('') + '</div>';
  }

  function table(headers, rows, opt) {
    opt = opt || {};
    var head = headers.map(function (c) {
      var o = typeof c === 'string' ? { t: c } : c;
      return '<th' + (o.cls ? ' class="' + o.cls + '"' : '') + '>' + o.t + '</th>';
    }).join('');
    var body = rows.length ? rows.map(function (r, ri) {
      var rowAttr = typeof opt.rowAttrs === 'function' ? (opt.rowAttrs(ri) || '') : '';
      return '<tr' + rowAttr + '>' + r.map(function (c) {
        var o = (c && typeof c === 'object' && !Array.isArray(c)) ? c : { html: c };
        return '<td' + (o.cls ? ' class="' + o.cls + '"' : '') + '>' + (o.html == null ? '' : o.html) + '</td>';
      }).join('') + '</tr>';
    }).join('') : '<tr><td colspan="' + headers.length + '" class="empty-cell">暂无数据</td></tr>';
    var wrap = '<div class="table-wrap">' + (opt.scroll ? '<div class="table-scroll">' : '<div>') +
      '<table class="tbl"><thead><tr>' + head + '</tr></thead><tbody>' + body + '</tbody></table></div></div>';
    return wrap;
  }

  function barList(items, opt) {
    opt = opt || {};
    var mx = opt.max || Math.max.apply(null, items.map(function (i) { return i.value; })) || 1;
    return '<div class="barlist">' + items.map(function (it) {
      return '<div class="bar-item"><div class="bar-top"><span class="bl">' + esc(it.label) + '</span><span class="bv">' + it.value + (opt.unit || '') + '</span></div>' +
        '<div class="bar-track"><div class="bar-fill" style="width:' + clamp(it.value / mx * 100, 2, 100) + '%;background:' + (it.color || 'var(--primary-grad)') + '"></div></div></div>';
    }).join('') + '</div>';
  }

  function stack(segs) {
    return '<div class="stack">' + segs.map(function (s) {
      return '<i style="width:' + s.value + '%;background:' + s.color + '" title="' + esc(s.label) + ' ' + s.value + '%"></i>';
    }).join('') + '</div>';
  }
  function stackLegend(segs) {
    return '<div class="stack-legend">' + segs.map(function (s) {
      return '<span><i style="background:' + s.color + '"></i>' + esc(s.label) + ' ' + s.value + '%</span>';
    }).join('') + '</div>';
  }

  function icoBox(name, color, soft) {
    return '<span class="ico-box" style="background:' + soft + ';color:' + color + '">' + icon(name, 18) + '</span>';
  }

  /* ============================================================
     A3：真实 API 页面共用组件（空状态 / 加载 / 错误 / 状态 / 时间）
     ============================================================ */
  function fmtNum(v, digits) {
    if (v == null || isNaN(+v)) return '—';
    var d = digits == null ? 1 : digits;
    return (+v).toFixed(d);
  }

  function fmtTime(s) {
    if (!s) return '—';
    var d = new Date(s);
    if (isNaN(d.getTime())) return String(s);
    function p(n) { return (n < 10 ? '0' : '') + n; }
    return p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds());
  }

  function fmtDate(s) {
    if (!s) return '—';
    var d = new Date(s);
    if (isNaN(d.getTime())) return String(s);
    function p(n) { return (n < 10 ? '0' : '') + n; }
    return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate());
  }

  var STATUS = {
    pending: { label: '等待中', cls: 'warning' },
    running: { label: '执行中', cls: 'primary' },
    succeeded: { label: '已完成', cls: 'success' },
    failed: { label: '失败', cls: 'danger' },
    cancelled: { label: '已取消', cls: 'neutral' }
  };
  function statusTag(status) {
    var m = STATUS[status] || { label: status || '—', cls: 'neutral' };
    return '<span class="tag tag-' + m.cls + '">' + esc(m.label) + '</span>';
  }

  function empty(o) {
    o = o || {};
    return '<div class="empty-state">' +
      '<span class="es-ico">' + icon(o.icon || 'info', 26) + '</span>' +
      '<div class="es-title">' + esc(o.title || '暂无数据') + '</div>' +
      (o.desc ? '<div class="es-desc">' + esc(o.desc) + '</div>' : '') +
      (o.action || '') + '</div>';
  }

  function skeleton(lines) {
    var n = lines || 4, out = '';
    for (var i = 0; i < n; i++) {
      out += '<div class="sk-line' + (i === 0 ? ' sk-title' : '') + '" style="width:' + (i === 0 ? 38 : 72 + (i % 3) * 9) + '%"></div>';
    }
    return '<div class="skeleton" aria-busy="true">' + out + '</div>';
  }

  function loadingCard(text) {
    return '<div class="card"><div class="card-body">' + skeleton(5) +
      '<div class="sub mt-4">' + esc(text || '正在从 API 加载…') + '</div></div></div>';
  }

  function errorBar(err, opt) {
    opt = opt || {};
    var msg = err && err.message ? err.message : String(err || '未知错误');
    var status = err && err.status ? '（HTTP ' + err.status + '）' : '';
    return '<div class="error-bar" role="alert">' + icon('warn', 17) +
      '<div class="grow"><b>请求失败' + esc(status) + '</b><div class="eb-msg">' + esc(msg) + '</div></div>' +
      (opt.retryAttr ? '<button class="btn btn-sm" ' + opt.retryAttr + '>重试</button>' : '') + '</div>';
  }

  function metricCard(o) {
    o = o || {};
    var m = o.metric;
    var body = m
      ? '<div class="kpi-val">' + fmtNum(m.value) + (o.unit ? '<span class="unit">' + esc(o.unit) + '</span>' : '') + '</div>' +
        '<div class="kpi-ci">95% CI [' + fmtNum(m.ci_low) + ' ~ ' + fmtNum(m.ci_high) + ']</div>' +
        '<div class="kpi-foot"><div class="sub">样本 n=' + esc(m.sample_count) + '</div>' +
        '<span class="sub mono">' + esc(o.runShort || '') + '</span></div>'
      : '<div class="kpi-val kpi-na">无数据</div><div class="kpi-ci">该维度暂无成功快照</div>' +
        '<div class="kpi-foot"><div class="sub">sample_count = 0</div></div>';
    var inner = '<div class="kpi-name">' + esc(o.name) + '</div>' + body;
    if (o.href) {
      return '<a class="kpi kpi-link" href="' + esc(o.href) + '">' + inner + '</a>';
    }
    return '<div class="kpi">' + inner + '</div>';
  }

  /* ---------- 对话框（统一 mount 到 #dialogRoot） ---------- */
  function modal(o) {
    o = o || {};
    var root = document.getElementById('dialogRoot');
    if (!root) return null;
    root.innerHTML = '<div class="mask" data-modal-mask><div class="dialog' + (o.wide ? ' wide' : '') + '">' +
      '<div class="dialog-head"><span>' + esc(o.title || '') + '</span>' +
      '<button class="btn btn-icon btn-ghost" type="button" data-close>' + icon('close', 16) + '</button></div>' +
      '<div class="dialog-body">' + (o.body || '') + '</div>' +
      (o.foot ? '<div class="dialog-foot">' + o.foot + '</div>' : '') + '</div></div>';
    var dialog = root.querySelector('.dialog');
    var mask = root.querySelector('[data-modal-mask]');
    if (mask) {
      mask.addEventListener('click', function (e) { if (e.target === mask) closeModal(); });
    }
    root.querySelectorAll('[data-close]').forEach(function (b) {
      b.addEventListener('click', closeModal);
    });
    if (typeof o.onMount === 'function') o.onMount(dialog);
    var first = dialog.querySelector('input,select,textarea,button.btn-primary');
    if (first && first.focus) { try { first.focus(); } catch (e) { /* ignore */ } }
    return dialog;
  }
  function closeModal() {
    var root = document.getElementById('dialogRoot');
    if (root) root.innerHTML = '';
  }

  function downloadJson(filename, data) {
    var text = typeof data === 'string' ? data : JSON.stringify(data, null, 2);
    var blob = new Blob([text], { type: 'application/json;charset=utf-8' });
    var url = URL.createObjectURL(blob);
    var a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 2000);
  }

  function truncate(s, n) {
    s = String(s == null ? '' : s);
    return s.length > n ? s.slice(0, n) + '…' : s;
  }

  G.ui = {
    esc: esc, icon: icon, card: card, kpiCard: kpiCard, delta: delta, tag: tag, btn: btn,
    sectionTitle: sectionTitle, kv: kv, progress: progress, progressRow: progressRow, stars: stars,
    seg: seg, tabs: tabs, table: table, barList: barList, stack: stack, stackLegend: stackLegend, icoBox: icoBox,
    sigTag: sigTag, interval: interval, infoTip: infoTip, SIG: SIG,
    /* A3 */
    fmtNum: fmtNum, fmtTime: fmtTime, fmtDate: fmtDate, statusTag: statusTag,
    empty: empty, skeleton: skeleton, loadingCard: loadingCard, errorBar: errorBar,
    metricCard: metricCard, modal: modal, closeModal: closeModal,
    downloadJson: downloadJson, truncate: truncate
  };
})();
