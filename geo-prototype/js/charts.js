/* ============================================================
   charts.js — 手写 SVG 图表库（折线 / 柱状 / 环形 / 堆叠 / 气泡 / 热力 / 迷你趋势）
   全部基于内联 SVG 或纯 CSS 生成，无任何外部图表库。
   ============================================================ */
(function () {
  var G = window.GEO = window.GEO || {};

  function clamp(v, a, b) { return Math.max(a, Math.min(b, v)); }
  function fmt(v, mx) {
    if (mx >= 100) return String(Math.round(v));
    if (mx >= 10) return String(Math.round(v * 10) / 10);
    return String(Math.round(v * 100) / 100);
  }
  function grid(t, yy) { return '<line class="g-line' + (yy ? ' dash' : '') + '" x1="0" y1="' + t + '" x2="100" y2="' + t + '" vector-effect="non-scaling-stroke"/>'; }

  /* ---------- 折线 / 面积图 ---------- */
  function line(opt) {
    var series = opt.series || [], labels = opt.labels || [];
    var all = [];
    series.forEach(function (s) { all = all.concat(s.data); });
    if (!all.length) return '';
    var mn = opt.yMin != null ? opt.yMin : Math.min.apply(null, all);
    var mx = opt.yMax != null ? opt.yMax : Math.max.apply(null, all);
    var padv = opt.exactRange ? 0 : ((mx - mn) * 0.18 || 1);
    if (opt.yMin == null) mn = Math.max(0, mn - padv);
    mx = mx + padv;
    if (mx <= mn) mx = mn + 1;
    var ticks = opt.ticks || 4, n = series[0].data.length, i;
    function X(k) { return n <= 1 ? 0 : (k / (n - 1)) * 100; }
    function Y(v) { return 100 - ((v - mn) / (mx - mn)) * 100; }
    var svg = '', t;
    for (t = 0; t <= ticks; t++) { svg += grid(String((t / ticks) * 100), t !== ticks); }
    series.forEach(function (s, si) {
      var pts = s.data.map(function (v, k) { return X(k) + ',' + Y(v); }).join(' ');
      if (opt.area && si === 0) svg += '<polygon class="series-area" points="0,100 ' + pts + ' 100,100" style="fill:' + s.color + '"/>';
      svg += '<polyline class="series-line" points="' + pts + '" style="stroke:' + s.color + '" vector-effect="non-scaling-stroke"/>';
    });
    var ylab = '';
    for (t = 0; t <= ticks; t++) { ylab += '<span style="top:' + ((t / ticks) * 100) + '%">' + fmt(mx - (t / ticks) * (mx - mn), mx) + '</span>'; }
    var showAll = labels.length <= 10;
    var xlab = labels.map(function (l, k) { return '<span>' + (showAll || k % 2 === 0 ? l : '') + '</span>'; }).join('');
    var lg = opt.legend ? legend(series.map(function (s) { return { label: s.name, color: s.color }; }), 'line') : '';
    return '<div class="chart"><div class="chart-y">' + ylab + '</div><div class="chart-box' + (opt.size ? ' ' + opt.size : '') + '">' +
      '<svg class="chart-svg" viewBox="0 0 100 100" preserveAspectRatio="none">' + svg + '</svg></div></div>' +
      '<div class="chart-x">' + xlab + '</div>' + (lg ? '<div class="mt-4">' + lg + '</div>' : '');
  }

  /* ---------- 柱状图 ---------- */
  function bars(opt) {
    var items = opt.items || [], n = items.length, i;
    if (!n) return '';
    var mx = opt.max || Math.max.apply(null, items.map(function (x) { return x.value; })) || 1;
    var ticks = opt.ticks || 4, bw = (100 / n) * 0.54, svg = '', t;
    for (t = 0; t <= ticks; t++) { svg += grid(String((t / ticks) * 100), t !== ticks); }
    items.forEach(function (it, k) {
      var h = clamp(it.value / mx, 0, 1) * 100;
      var x = (k + 0.5) * (100 / n) - bw / 2;
      svg += '<rect x="' + x + '" y="' + (100 - h) + '" width="' + bw + '" height="' + h + '" rx="1.5" style="fill:' + it.color + '"/>';
    });
    var ylab = '';
    for (t = 0; t <= ticks; t++) { ylab += '<span style="top:' + ((t / ticks) * 100) + '%">' + fmt(mx - (t / ticks) * mx, mx) + '</span>'; }
    var xlab = items.map(function (it) { return '<span>' + it.label + '</span>'; }).join('');
    return '<div class="chart"><div class="chart-y">' + ylab + '</div><div class="chart-box' + (opt.size ? ' ' + opt.size : '') + '">' +
      '<svg class="chart-svg" viewBox="0 0 100 100" preserveAspectRatio="none">' + svg + '</svg></div></div>' +
      '<div class="chart-x center">' + xlab + '</div>';
  }

  /* ---------- 环形图 ---------- */
  function donut(items, opt) {
    opt = opt || {};
    var size = opt.size || 150, th = opt.thickness || 16, r = (120 - th) / 2 - 4;
    var C = 2 * Math.PI * r;
    var total = items.reduce(function (a, x) { return a + x.value; }, 0) || 1;
    var off = 0, svg = '';
    items.forEach(function (it) {
      var len = C * (it.value / total);
      svg += '<circle cx="60" cy="60" r="' + r + '" fill="none" style="stroke:' + it.color + '" stroke-width="' + th +
        '" stroke-dasharray="' + len.toFixed(2) + ' ' + (C - len).toFixed(2) + '" stroke-dashoffset="' + (-off).toFixed(2) +
        '" transform="rotate(-90 60 60)"><title>' + it.label + ' ' + it.value + (opt.unit || '') + '</title></circle>';
      off += len;
    });
    var center = opt.center ? '<div class="donut-center"><b>' + opt.center.value + '</b><span>' + opt.center.label + '</span></div>' : '';
    var d = '<div class="donut" style="width:' + size + 'px;height:' + size + 'px"><svg viewBox="0 0 120 120" width="' + size + '" height="' + size + '">' + svg + '</svg>' + center + '</div>';
    if (opt.legend === false) return d;
    var lg = '<div class="donut-legend">' + items.map(function (it) {
      return '<div class="dl"><i style="background:' + it.color + '"></i>' + it.label + '<b>' + it.value + (opt.unit || '') + '</b></div>';
    }).join('') + '</div>';
    return '<div class="donut-wrap">' + d + lg + '</div>';
  }

  /* ---------- 气泡图 ---------- */
  function bubble(opt) {
    var items = opt.items || [];
    if (!items.length) return '';
    var W = 340, H = 210, padL = 36, padB = 28, padT = 14, padR = 14;
    var xMax = opt.xMax || Math.max.apply(null, items.map(function (i) { return i.x; })) * 1.15;
    var yMax = opt.yMax || Math.max.apply(null, items.map(function (i) { return i.y; })) * 1.15;
    function X(v) { return padL + (v / xMax) * (W - padL - padR); }
    function Y(v) { return H - padB - (v / yMax) * (H - padB - padT); }
    var s = '', g;
    for (g = 0; g <= 4; g++) { var yy = padT + (g / 4) * (H - padB - padT); s += '<line class="g-line dash" x1="' + padL + '" y1="' + yy + '" x2="' + (W - padR) + '" y2="' + yy + '"/>'; }
    s += '<line class="g-line" x1="' + padL + '" y1="' + padT + '" x2="' + padL + '" y2="' + (H - padB) + '"/>';
    s += '<line class="g-line" x1="' + padL + '" y1="' + (H - padB) + '" x2="' + (W - padR) + '" y2="' + (H - padB) + '"/>';
    items.forEach(function (it) {
      s += '<circle class="bubble-dot" cx="' + X(it.x).toFixed(1) + '" cy="' + Y(it.y).toFixed(1) + '" r="' + it.r + '" style="fill:' + it.color + '"><title>' + it.label + '</title></circle>';
    });
    s += '<text class="svg-axis" x="' + padL + '" y="' + (H - 9) + '">' + (opt.xLabel || '') + '</text>';
    s += '<text class="svg-axis" x="4" y="' + (padT + 2) + '">' + (opt.yLabel || '') + '</text>';
    return '<div class="chart-box"><svg viewBox="0 0 ' + W + ' ' + H + '" preserveAspectRatio="xMidYMid meet" width="100%" height="100%">' + s + '</svg></div>';
  }

  /* ---------- 迷你趋势线 ---------- */
  function spark(data, color, opt) {
    opt = opt || {};
    var w = opt.w || 78, h = opt.h || 26;
    if (!data || !data.length) return '';
    var mn = Math.min.apply(null, data), mx = Math.max.apply(null, data);
    if (mx === mn) mx = mn + 1;
    var n = data.length;
    var pts = data.map(function (v, i) { return (n <= 1 ? 0 : (i / (n - 1)) * 100) + ',' + (28 - ((v - mn) / (mx - mn)) * 24); }).join(' ');
    return '<svg class="spark" viewBox="0 0 100 30" width="' + w + '" height="' + h + '" preserveAspectRatio="none">' +
      '<polygon class="series-area" points="0,30 ' + pts + ' 100,30" style="fill:' + color + '"/>' +
      '<polyline class="series-line" points="' + pts + '" style="stroke:' + color + '" vector-effect="non-scaling-stroke"/></svg>';
  }

  /* ---------- 热力格 ---------- */
  function heat(cols, rows) {
    var all = [];
    rows.forEach(function (r) { all = all.concat(r.values); });
    var mn = Math.min.apply(null, all), mx = Math.max.apply(null, all);
    var h = '<table class="heat"><thead><tr><th></th>' + cols.map(function (c) { return '<th>' + c + '</th>'; }).join('') + '</tr></thead><tbody>';
    rows.forEach(function (r) {
      h += '<tr><td class="rowh">' + r.label + '</td>' + r.values.map(function (v) {
        var t = clamp((v - mn) / ((mx - mn) || 1), 0, 1);
        return '<td style="background:rgba(59,91,255,' + (0.08 + 0.6 * t).toFixed(2) + ');color:' + (t > 0.55 ? '#fff' : 'var(--text-1)') + '" title="' + r.label + ' · ' + v + '">' + v + '</td>';
      }).join('') + '</tr>';
    });
    return h + '</tbody></table>';
  }

  /* ---------- 漏斗图（纯 CSS：抓取→收录→检索→引用） ---------- */
  function funnel(items, opt) {
    opt = opt || {};
    var max = Math.max.apply(null, items.map(function (i) { return i.value; })) || 1;
    return '<div class="funnel">' + items.map(function (it, i) {
      var w = clamp(it.value / max * 100, 14, 100);
      var prev = i > 0 ? items[i - 1].value : null;
      var tone = i === items.length - 1 ? ' warn' : '';
      var drop = prev != null ? '<span class="fn-drop">转化 ' + (it.value / prev * 100).toFixed(1) + '%</span>' : '';
      return '<div class="fn-row">' +
        '<div class="fn-bar' + tone + '" style="width:' + w.toFixed(1) + '%">' +
        '<span class="fn-name">' + it.name + '</span>' +
        '<span class="fn-val">' + it.value + (opt.unit || '%') + '</span></div>' + drop + '</div>';
    }).join('') + '</div>';
  }

  /* ---------- 贡献拆解图（每项动作一根柱，含区间须线，显著/不显著异色） ---------- */
  function contribBars(items, opt) {
    opt = opt || {};
    var n = items.length;
    if (!n) return '';
    var vals = items.map(function (i) { return i.value; });
    var mx = Math.max.apply(null, vals.concat([opt.min || 0.2])) * 1.3;
    var mn = Math.min.apply(null, vals.concat([0]));
    var span = (mx - mn) || 1;
    function Y(v) { return clamp(100 - ((v - mn) / span) * 100, 0, 100); }
    var bw = (100 / n) * 0.46, svg = '';
    svg += '<line class="g-line" x1="0" y1="' + Y(0).toFixed(1) + '" x2="100" y2="' + Y(0).toFixed(1) + '"/>';
    items.forEach(function (it, k) {
      var x = (k + 0.5) * (100 / n) - bw / 2, cx = x + bw / 2;
      var y0 = Y(Math.max(it.value, 0)), y1 = Y(Math.min(it.value, 0));
      var color = it.level === 'down' ? 'var(--danger)' : it.level === 'flat' ? 'var(--c8)' : 'var(--success)';
      svg += '<rect x="' + x.toFixed(1) + '" y="' + y0.toFixed(1) + '" width="' + bw.toFixed(1) +
        '" height="' + Math.max(y1 - y0, 0.6).toFixed(1) + '" rx="1.2" style="fill:' + color + '" opacity="' + (it.level === 'flat' ? '.55' : '.92') + '"/>';
      if (it.half) {
        var hi = Y(it.value + it.half), lo = Y(it.value - it.half), cap = bw * 0.72, st = 'stroke:var(--text-2);stroke-width:.6';
        svg += '<line x1="' + cx.toFixed(1) + '" y1="' + hi.toFixed(1) + '" x2="' + cx.toFixed(1) + '" y2="' + lo.toFixed(1) + '" style="' + st + '"/>';
        svg += '<line x1="' + (cx - cap / 2).toFixed(1) + '" y1="' + hi.toFixed(1) + '" x2="' + (cx + cap / 2).toFixed(1) + '" y2="' + hi.toFixed(1) + '" style="' + st + '"/>';
        svg += '<line x1="' + (cx - cap / 2).toFixed(1) + '" y1="' + lo.toFixed(1) + '" x2="' + (cx + cap / 2).toFixed(1) + '" y2="' + lo.toFixed(1) + '" style="' + st + '"/>';
      }
      if (it.level === 'up') svg += '<circle cx="' + cx.toFixed(1) + '" cy="' + Y(it.value + it.half || it.value).toFixed(1) + '" r="1.3" style="fill:var(--success)"/>';
    });
    var xlab = items.map(function (it) { return '<span>' + it.label + '</span>'; }).join('');
    return '<div class="chart"><div class="chart-box' + (opt.size ? ' ' + opt.size : '') + '">' +
      '<svg class="chart-svg" viewBox="0 0 100 100" preserveAspectRatio="none">' + svg + '</svg></div></div>' +
      '<div class="chart-x center">' + xlab + '</div>';
  }

  /* ---------- 图例 ---------- */
  function legend(items, type) {
    return '<div class="legend">' + items.map(function (it) {
      var dot = type === 'line' ? '<i class="ln" style="background:' + it.color + '"></i>' : '<i style="background:' + it.color + '"></i>';
      return '<span>' + dot + it.label + '</span>';
    }).join('') + '</div>';
  }

  G.charts = { line: line, bars: bars, donut: donut, bubble: bubble, spark: spark, heat: heat, legend: legend, funnel: funnel, contribBars: contribBars, clamp: clamp };
})();
