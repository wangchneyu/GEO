/* ============================================================
   views-dashboard.js — 首页看板（高密度实战视图：控制条 + 四项 KPI + 历史/漏斗同屏）
   ============================================================ */
(function () {
  var G = window.GEO, U = G.ui, C = G.charts;

  var METRIC_ORDER = ['visibility_score', 'mention_rate', 'top1_rate', 'top3_rate'];
  var localRunId = null;

  function shortId(id) { return id ? String(id).slice(0, 8) : '—'; }

  function setRun(id) {
    localRunId = id;
    var target = '#/dashboard?run=' + encodeURIComponent(id);
    if (location.hash === target) G.app.render();
    else location.hash = target;
  }

  async function load(ctx) {
    var wb = ctx.workbench;
    var runsRes = await G.api.runs({ workbench_id: wb.workbench_id, limit: 10 });
    var runs = runsRes.items || [];
    var total = runsRes.total || runs.length;
    var wanted = ctx.params.run || localRunId;
    var invalidRunId = null;
    if (wanted && !runs.some(function (r) { return r.run_id === wanted; })) {
      try {
        var one = await G.api.run(wanted);
        if (one.workbench_id === wb.workbench_id) {
          runs = [one].concat(runs);
          total += 1;
        } else if (ctx.params.run) {
          invalidRunId = ctx.params.run;
        }
      } catch (e) {
        if (ctx.params.run && e.status === 404) invalidRunId = ctx.params.run;
        else if (!ctx.params.run) { /* ignore expired local id */ }
        else throw e;
      }
    }
    if (invalidRunId) return { runs: runs, total: total, invalidRunId: invalidRunId };
    if (!runs.length) return { runs: runs, total: total, selected: null };

    var selected = runs.filter(function (r) { return r.run_id === wanted; })[0] || runs[0];
    localRunId = selected.run_id;

    var dim = G.state.metricDimension();
    var out = { runs: runs, total: total, selected: selected, dimension: dim };
    out.run = await G.api.run(selected.run_id);
    out.metrics = await G.api.runMetrics(selected.run_id, dim).then(
      function (d) { return { data: d }; },
      function (e) { return { error: e }; }
    );
    out.funnel = await G.api.runFunnel(selected.run_id).then(
      function (d) { return { data: d }; },
      function (e) { return { error: e }; }
    );
    out.trend = await G.api.runTrend(wb.workbench_id, {
      dimension: dim,
      days: 30,
      probe_mode: 'all',
      limit: 20
    }).catch(function () { return null; });
    return out;
  }

  function runSummaryBar(ctx, data) {
    var run = data.run;
    var isLive = run.status === 'pending' || run.status === 'running';
    var picker = '<select class="select" id="dashRunPicker" title="切换历史监测 Run">' +
      data.runs.map(function (r) {
        return '<option value="' + U.esc(r.run_id) + '"' + (r.run_id === data.selected.run_id ? ' selected' : '') + '>' +
          shortId(r.run_id) + ' · ' + U.esc(r.status) + ' · ' + r.progress + '%</option>';
      }).join('') + '</select>';

    var errBanner = (run.error_code || run.error_message)
      ? '<div class="banner warn mt-3">' + U.icon('warn', 16) +
        '<div>失败原因：<b>' + U.esc(run.error_code || 'error') + '</b> · ' + U.esc(run.error_message || '') + '</div></div>'
      : '';

    var chips = '<span class="dash-bar-chips">' +
      '<span class="dash-bar-chip">样本 <b id="dashCompleted" class="mono">' + run.completed_samples + '</b>/' + run.total_samples +
      (run.failed_samples ? '（失败 <b id="dashFailed">' + run.failed_samples + '</b>）' : '<span id="dashFailed" hidden>0</span>') + '</span>' +
      '<span class="dash-bar-chip">' + U.esc((run.engines || []).map(function (e) { return G.meta.engineLabel(e); }).join(' / ') || '—') + '</span>' +
      '<span class="dash-bar-chip">' + U.esc((run.terminals || []).map(function (t) { return G.meta.terminalLabel(t); }).join(' / ') || '—') + '</span>' +
      '<span class="dash-bar-chip">' + U.esc(U.fmtTime(run.finished_at || run.created_at)) + '</span>' +
      '</span>';

    var metaDrawer = '<div class="dash-meta-drawer" id="dashMetaDrawer" hidden>' +
      '<div class="grid-3" style="gap:10px">' +
      '<div>' + U.kv('工作台', U.esc(ctx.workbench.name)) + U.kv('本品品牌', U.esc(ctx.workbench.self_brand_name || '未配置')) + '</div>' +
      '<div>' + U.kv('run_id', '<span class="mono-id">' + U.esc(run.run_id) + '</span>') + U.kv('语料版本', '<span class="mono-id">' + U.esc(run.corpus_version_id) + '</span>') + '</div>' +
      '<div>' + U.kv('进度', '<span id="dashPv">' + run.progress + '%</span> · 采样 ' + (run.samples || '—')) + U.kv('创建时间', U.fmtTime(run.created_at)) + '</div>' +
      '</div></div>';

    var progressStrip = '<div class="dash-progress" id="dashBarWrap"' + (isLive ? '' : ' hidden') + '>' +
      U.progressRow(run.progress) + '</div>';

    return '<div id="dashRunCard" class="card dash-run-bar mb-4">' +
      '<div class="dash-bar-row">' +
        '<div class="dash-bar-left">' +
          '<span class="dash-bar-title">当前监测</span>' +
          '<span id="dashStatus">' + U.statusTag(run.status) + '</span>' +
          chips +
        '</div>' +
        '<div class="dash-bar-actions">' +
          picker +
          U.btn('详情', { size: 'sm', variant: 'ghost', attrs: 'type="button" data-dash-meta aria-expanded="false"' }) +
          U.btn('刷新', { size: 'sm', icon: 'refresh', attrs: 'type="button" data-dash-refresh' }) +
          (isLive ? U.btn('取消 Run', { size: 'sm', attrs: 'type="button" data-dash-cancel="' + U.esc(run.run_id) + '"' }) : '') +
          '<a class="btn btn-sm btn-primary" href="#/monitor-rank">' + U.icon('monitor', 14) + '发起监测</a>' +
        '</div>' +
      '</div>' +
      progressStrip +
      errBanner +
      metaDrawer +
    '</div>';
  }

  function metricsSection(data) {
    if (data.metrics.error) {
      return U.card({
        className: 'mb-4',
        title: '本品四项指标',
        sub: '维度 ' + data.dimension,
        body: U.errorBar(data.metrics.error)
      });
    }
    var metrics = (data.metrics.data && data.metrics.data.metrics) || {};
    var brand = data.metrics.data ? data.metrics.data.brand_name : '';
    var cards = METRIC_ORDER.map(function (key) {
      var meta = G.meta.metricLabel(key);
      return U.metricCard({
        name: meta.name,
        unit: meta.unit,
        metric: metrics[key],
        runShort: 'run ' + shortId(data.selected.run_id),
        href: '#/snapshot?run=' + encodeURIComponent(data.selected.run_id)
      });
    }).join('');
    return '<div class="sec-title">本品核心指标（' + U.esc(brand || data.workbench.self_brand_name || '本品') + '）' +
      '<span class="sub" style="font-weight:400;margin-left:6px">维度：' + U.esc(data.dimension === 'all' ? '全部引擎 × 终端' : data.dimension) + ' · 点击指标卡可下钻快照</span></div>' +
      '<div class="kpi-grid mb-4">' + cards + '</div>';
  }

  function funnelSection(data) {
    if (data.funnel.error) {
      return U.card({
        title: '召回与引用转化',
        body: U.errorBar(data.funnel.error)
      });
    }
    var f = data.funnel.data;
    if (!f || !f.sample_count) {
      return U.card({
        title: '召回与引用转化',
        body: U.empty({ icon: 'funnel', title: '暂无有效快照', desc: '完成首轮监测后将展示召回与引用转化漏斗。' })
      });
    }
    var items = [
      { name: '成功快照', value: f.sample_count },
      { name: '召回候选', value: f.candidate_samples },
      { name: '召回且引用', value: f.cited_candidate_samples }
    ];
    var recall = (f.metrics || {}).recall_rate;
    var conv = (f.metrics || {}).citation_conversion_rate;
    function metricLine(name, m) {
      if (!m) return U.kv(name, '无数据');
      return U.kv(name, '<span class="ci">' + U.fmtNum(m.value) + '%<span class="ci-band">[' +
        U.fmtNum(m.ci_low) + '~' + U.fmtNum(m.ci_high) + '] n=' + m.sample_count + '</span></span>');
    }
    return U.card({
      title: '召回与引用转化',
      sub: '成功快照 → 召回候选 → 召回且引用',
      body: C.funnel(items, { unit: ' 条' }) +
        '<div class="mt-3">' +
        metricLine('召回率', recall) +
        metricLine('引用转化率', conv) +
        '</div>'
    });
  }

  function recentRunsSection(data) {
    var rows = data.runs.map(function (r) {
      var selected = data.selected && r.run_id === data.selected.run_id;
      return [
        { html: '<span class="mono-id">' + U.esc(shortId(r.run_id)) + '</span>' },
        { html: U.statusTag(r.status) },
        { html: '<b class="mono">' + r.progress + '%</b>', cls: 'num' },
        { html: r.completed_samples + ' / ' + r.total_samples, cls: 'num' },
        { html: U.esc(U.fmtTime(r.created_at)) },
        { html: U.btn(selected ? '当前' : '查看', { size: 'sm', attrs: (selected ? 'disabled' : 'data-dash-run="' + U.esc(r.run_id) + '"') }) }
      ];
    });
    return U.card({
      title: '最近监测记录',
      sub: '共 ' + data.total + ' 次监测（默认展示最近 10 条）',
      body: U.table(['Run', '状态', { t: '进度', cls: 'num' }, { t: '样本', cls: 'num' }, '创建时间', '操作'], rows, { scroll: true })
    });
  }

  G.views = G.views || {};
  G.views.dashboard = async function (ctx) {
    var data = await load(ctx);
    data.workbench = ctx.workbench;

    if (data.invalidRunId) {
      return U.card({
        body: U.empty({
          icon: 'warn',
          title: 'Run 不存在（404）',
          desc: 'run_id ' + data.invalidRunId + ' 不存在或不属于「' + ctx.workbench.name + '」。',
          action: '<a class="btn btn-primary" href="#/dashboard">返回最新监测</a>'
        })
      });
    }

    if (!data.runs.length) {
      return U.card({
        body: U.empty({
          icon: 'monitor',
          title: '「' + ctx.workbench.name + '」尚未发起监测',
          desc: '配置问题集后发起首次监测，即可在此查看可见度指标、品牌提及率、引用转化漏斗与历史记录。',
          action: '<a class="btn btn-primary" href="#/monitor-rank">发起首次监测</a>'
        })
      });
    }

    var points = (data.trend && data.trend.points) || [];
    var trendCard = points.length >= 2
      ? U.card({
          className: 'mt-4',
          title: '可见度与提及率长期趋势（近 30 天）',
          sub: U.esc(data.trend.brand_name) + ' · 共 ' + points.length + ' 次采样 · 最新可见度 ' +
            (data.trend.latest_visibility != null ? U.fmtNum(data.trend.latest_visibility, 1) + ' 分' : '—') +
            (data.trend.visibility_delta != null
              ? '（较前次 ' + (data.trend.visibility_delta >= 0 ? '+' : '') + U.fmtNum(data.trend.visibility_delta, 1) + ' 分）'
              : ''),
          tools: '<a class="btn btn-sm btn-ghost" href="#/monitor-rank">查看完整排名趋势</a>',
          body: C.line({
            size: 'sm',
            area: true,
            exactRange: true,
            yMin: 0,
            yMax: 100,
            labels: points.map(function (p) { return p.label + (p.probe_mode === 'live_web' ? '·公网' : ''); }),
            legend: true,
            series: [
              { name: 'AI 可见度得分', color: 'var(--primary)', data: points.map(function (p) { return p.visibility_score != null ? p.visibility_score : 0; }) },
              { name: '品牌提及率(%)', color: 'var(--success)', data: points.map(function (p) { return p.mention_rate != null ? p.mention_rate : 0; }) }
            ]
          })
        })
      : '';

    return runSummaryBar(ctx, data) +
      metricsSection(data) +
      '<div class="dash-grid-split">' +
        recentRunsSection(data) +
        funnelSection(data) +
      '</div>' +
      trendCard;
  };

  G.views.dashboard.mount = function (ctx) {
    var picker = document.getElementById('dashRunPicker');
    if (picker) {
      picker.addEventListener('change', function () { setRun(picker.value); });
    }
    var metaBtn = document.querySelector('[data-dash-meta]');
    var metaDrawer = document.getElementById('dashMetaDrawer');
    if (metaBtn && metaDrawer) {
      metaBtn.addEventListener('click', function () {
        var nextHidden = !metaDrawer.hidden;
        metaDrawer.hidden = nextHidden;
        metaBtn.setAttribute('aria-expanded', String(!nextHidden));
      });
    }
    var refresh = document.querySelector('[data-dash-refresh]');
    if (refresh) refresh.addEventListener('click', function () { G.app.render(); });

    var cancel = document.querySelector('[data-dash-cancel]');
    if (cancel) {
      cancel.addEventListener('click', async function () {
        var id = cancel.getAttribute('data-dash-cancel');
        cancel.disabled = true;
        try {
          await G.api.cancelRun(id);
          G.app.toast('已请求取消 run（不再新增快照）');
          G.app.render();
        } catch (e) {
          cancel.disabled = false;
          G.app.toast(e.message, 'warn');
        }
      });
    }

    document.querySelectorAll('[data-dash-run]').forEach(function (btn) {
      btn.addEventListener('click', function () { setRun(btn.getAttribute('data-dash-run')); });
    });

    var el = document.getElementById('dashStatus');
    if (!el) return;
    var status = el.querySelector('.tag');
    if (!status) return;
    var statusText = status.textContent;
    if (statusText !== '等待中' && statusText !== '执行中') return;

    var runId = (picker && picker.value) || ctx.params.run || (G.app.params || {}).run;
    if (!runId) return;

    G.poll.start('dashboard:' + runId, async function () {
      var host = document.getElementById('dashStatus');
      if (!host) return;
      try {
        var r = await G.api.run(runId);
        if (!document.getElementById('dashStatus')) return;
        host.innerHTML = U.statusTag(r.status);
        var pv = document.getElementById('dashPv');
        if (pv) pv.textContent = r.progress + '%';
        var barWrap = document.getElementById('dashBarWrap');
        if (barWrap) barWrap.hidden = false;
        var bar = document.querySelector('#dashBarWrap .progress > i');
        if (bar) bar.style.width = r.progress + '%';
        var barPv = document.querySelector('#dashBarWrap .pv');
        if (barPv) barPv.textContent = r.progress + '%';
        var comp = document.getElementById('dashCompleted');
        if (comp) comp.textContent = r.completed_samples;
        var fail = document.getElementById('dashFailed');
        if (fail) fail.textContent = r.failed_samples;
        if (r.status === 'succeeded' || r.status === 'failed' || r.status === 'cancelled') {
          G.poll.stop();
          G.app.toast('Run 已完成：' + r.status);
          G.app.render();
        }
      } catch (e) { /* retry next tick */ }
    }, 1000);
  };
})();
