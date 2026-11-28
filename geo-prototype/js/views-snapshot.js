/* ============================================================
   views-snapshot.js — 快照中心（真实快照列表 + 完整快照详情）
   - 列表：GET /runs/{id}/snapshots?engine=&terminal=&question_id=&limit=&offset=
   - 详情：GET /snapshots/{id}（回答 / 推荐 / 引用 / trace 原文）
   - 导出的 JSON 就是当前接口响应原文；404 / 加载中不残留旧数据。
   ============================================================ */
(function () {
  var G = window.GEO, U = G.ui;

  var VIEW = { wbId: null, runId: null, sid: null, qid: '', page: 0, pageSize: 10, initialSid: null };
  var PAGE_SIZE = 10;

  function ensureWb(wb) {
    if (VIEW.wbId !== wb.workbench_id) {
      VIEW.wbId = wb.workbench_id;
      VIEW.runId = null;
      VIEW.sid = null;
      VIEW.qid = '';
      VIEW.page = 0;
    }
  }
  function shortId(id) { return id ? String(id).slice(0, 8) : '—'; }
  function enc(v) { return encodeURIComponent(String(v == null ? '' : v)); }

  function sentimentTag(s) {
    var map = { positive: { label: '正向', cls: 'success' }, neutral: { label: '中性', cls: 'neutral' }, negative: { label: '负向', cls: 'danger' } };
    var m = map[s] || { label: s || '—', cls: 'neutral' };
    return U.tag(m.label, m.cls);
  }

  function detailHtml(d, selfBrand) {
    var recRows = (d.recommendations || []).map(function (r) {
      var self = selfBrand && r.brand === selfBrand;
      return [
        { html: r.rank <= 3 ? U.tag('NO.' + r.rank, r.rank === 1 ? 'grad' : 'primary') : '<b class="mono">' + r.rank + '</b>' },
        { html: self ? '<b style="color:var(--primary)">' + U.esc(r.brand) + '（本品）</b>' : U.esc(r.brand) },
        { html: r.cited ? U.tag('带引用', 'success') : U.tag('无引用', 'neutral') },
        { html: sentimentTag(r.sentiment) }
      ];
    });
    var citeRows = (d.citations || []).map(function (c) {
      var title = c.document_title || c.document_id;
      var url = c.document_url || '';
      return '<div class="doc-row">' +
        U.icoBox('link', 'var(--primary)', 'var(--primary-soft)') +
        '<div class="grow"><div class="dr-title">' + U.esc(title) + '</div>' +
        (url ? '<div class="dr-url">' + U.esc(url) + '</div>' : '<div class="dr-url">document_id: ' + U.esc(c.document_id) + '</div>') +
        '<div class="quote-block mt-2">' + U.esc(c.quote) + '</div>' +
        '<div class="sub mt-1">document_id：' + U.esc(c.document_id) + ' · chunk_id：' + U.esc(c.chunk_id) + '</div>' +
        '</div></div>';
    }).join('');
    var traceRows = (d.trace || []).map(function (t) {
      return [
        { html: '<span class="mono-id">' + U.esc(t.chunk_id) + '</span>' },
        { html: '<div class="strong">' + U.esc(t.document_title || '—') + '</div><div class="sub" style="word-break:break-all">' + U.esc(t.document_url || '') + '</div>' },
        { html: U.fmtNum(t.relevance, 3), cls: 'num' },
        { html: U.fmtNum(t.authority, 2), cls: 'num' },
        { html: U.fmtNum(t.freshness, 2), cls: 'num' },
        { html: U.fmtNum(t.structure, 2), cls: 'num' },
        { html: t.selected ? U.tag('召回', 'warning') : U.tag('未召回', 'neutral') },
        { html: t.cited ? U.tag('引用', 'success') : U.tag('未引用', 'neutral') },
        { html: '<details><summary class="sub">查看片段</summary><div class="quote-block mt-2">' + U.esc(t.chunk_text || '（该条 trace 无片段文本）') + '</div></details>' }
      ];
    });
    var aiHref = '#/aiview?run=' + enc(d.run_id) + '&sid=' + enc(d.snapshot_id);

    return U.card({
      title: '快照详情',
      sub: 'snapshot_id ' + d.snapshot_id,
      className: 'snap-detail',
      tools: U.btn('导出 JSON（API 原文）', { size: 'sm', icon: 'download', attrs: 'data-export-snap' }) +
        '<a class="btn btn-sm btn-ghost" href="' + aiHref + '">在 AI 视角打开 ' + U.icon('right', 13) + '</a>',
      body: '<div class="snap-frame"><div class="row gap-3 mb-3">' +
        U.tag(G.meta.engineLabel(d.engine), d.engine === 'engine_v' ? 'primary' : 'neutral') +
        U.tag(G.meta.terminalLabel(d.terminal), 'info') +
        U.tag('采样 #' + d.sample_index, 'neutral') +
        '<span class="sub">' + U.esc(d.engine_model) + '</span></div>' +
        '<div class="grid-2" style="gap:var(--sp-4)">' +
        '<div>' + U.kv('快照编号', '<span class="mono-id">' + U.esc(d.snapshot_id) + '</span>') +
        U.kv('run_id', '<span class="mono-id">' + U.esc(d.run_id) + '</span>') +
        U.kv('问题', U.esc(d.question)) + '</div>' +
        '<div>' + U.kv('引擎 / 终端', U.esc(d.engine) + ' · ' + U.esc(d.terminal)) +
        U.kv('采样序号', String(d.sample_index)) +
        U.kv('采集时间', U.fmtTime(d.created_at)) + '</div>' +
        '</div></div>' +

        '<div class="snap-frame mt-4"><div class="sec-title">回答正文（完整 answer 字段）</div>' +
        '<div class="snap-answer pre-wrap">' + U.esc(d.answer) + '</div></div>' +

        '<div class="snap-frame mt-4"><div class="sec-title">结构化推荐列表（recommendations）</div>' +
        U.table(['名次', '品牌', '引用', '情感'], recRows) + '</div>' +

        '<div class="snap-frame mt-4"><div class="sec-title">引用链接（citations）</div>' +
        (citeRows || U.empty({ icon: 'link', title: '该快照没有 citations', desc: '回答未引用任何语料片段。' })) + '</div>' +

        '<div class="snap-frame mt-4"><div class="sec-title">检索轨迹（trace）</div>' +
        (traceRows.length
          ? U.table(['chunk_id', '文档', { t: '相关度', cls: 'num' }, { t: '权威度', cls: 'num' }, { t: '新鲜度', cls: 'num' }, { t: '结构', cls: 'num' }, '召回', '引用', '片段'], traceRows, { scroll: true })
          : U.empty({ icon: 'search', title: '该快照没有 trace', desc: '验证引擎 V 或历史快照可能不产出检索轨迹。' })) +
        '</div>' +
        '<div class="sub mt-3">以上字段均来自 GET /snapshots/' + U.esc(shortId(d.snapshot_id)) + '… 的原始响应。</div>'
    });
  }

  G.views = G.views || {};
  G.views.snapshot = async function (ctx) {
    ensureWb(ctx.workbench);
    var wb = ctx.workbench;
    var runsRes = await G.api.runs({ workbench_id: wb.workbench_id, limit: 50 });
    var runs = runsRes.items || [];
    if (!runs.length) {
      return U.card({
        body: U.empty({
          icon: 'clock',
          title: '还没有快照',
          desc: '快照来自真实监测 run。请先发起一次监测，完成后即可逐条回放。',
          action: '<a class="btn btn-primary" href="#/monitor-rank">发起监测</a>'
        })
      });
    }
    var runId = ctx.params.run || VIEW.runId || runs[0].run_id;
    var selectedRun = runs.filter(function (r) { return r.run_id === runId; })[0];
    if (!selectedRun && ctx.params.run) {
      try {
        var one = await G.api.run(ctx.params.run);
        if (one.workbench_id === wb.workbench_id) {
          selectedRun = one;
          runs = [one].concat(runs);
        }
      } catch (e) {
        if (e.status === 404) {
          return U.card({
            body: U.empty({
              icon: 'warn',
              title: 'Run 不存在（404）',
              desc: 'run_id ' + ctx.params.run + ' 在 API 中不存在。本页不会自动切换到其他 run。',
              action: '<a class="btn btn-primary" href="#/snapshot">返回最新 run</a>'
            })
          });
        }
        return U.card({ body: U.errorBar(e, { retryAttr: 'data-retry-page' }) });
      }
    }
    if (!selectedRun) {
      if (ctx.params.run) {
        return U.card({
          body: U.empty({
            icon: 'warn',
            title: 'Run 不属于当前工作台',
            desc: 'run_id ' + ctx.params.run + ' 不存在于「' + wb.name + '」。已停止加载，避免展示其他工作台的数据。',
            action: '<a class="btn btn-primary" href="#/snapshot">返回当前工作台最新 run</a>'
          })
        });
      }
      selectedRun = runs[0];
    }
    VIEW.runId = selectedRun.run_id;

    var qid = ctx.params.qid != null ? ctx.params.qid : (VIEW.qid || '');
    VIEW.qid = qid;
    var page = ctx.params.page != null ? Math.max(0, parseInt(ctx.params.page, 10) || 0) : VIEW.page;
    VIEW.page = page;

    var questions = await G.api.questions(wb.workbench_id, { limit: 100, offset: 0 });
    var qItems = questions.items || [];

    var snapshots = await G.api.runSnapshots(selectedRun.run_id, {
      engine: G.state.engineParam(),
      terminal: G.state.terminalParam(),
      question_id: qid || null,
      limit: PAGE_SIZE,
      offset: page * PAGE_SIZE
    }).then(function (d) { return d; }, function (e) { return { error: e }; });

    if (snapshots.error) {
      return U.card({
        title: '快照列表读取失败',
        body: snapshots.error.status === 404
          ? U.empty({ icon: 'warn', title: 'Run 不存在（404）', desc: 'run_id ' + selectedRun.run_id + ' 已不存在，请选择其他 run。', action: '<a class="btn" href="#/snapshot">返回最新 run</a>' })
          : U.errorBar(snapshots.error)
      });
    }

    var items = snapshots.items || [];
    var pageCount = Math.max(1, Math.ceil((snapshots.total || 0) / PAGE_SIZE));
    if (page > 0 && !items.length) {
      VIEW.page = 0;
      var retry = await G.api.runSnapshots(selectedRun.run_id, {
        engine: G.state.engineParam(), terminal: G.state.terminalParam(), question_id: qid || null, limit: PAGE_SIZE, offset: 0
      });
      snapshots = retry;
      items = retry.items || [];
      pageCount = Math.max(1, Math.ceil((retry.total || 0) / PAGE_SIZE));
      page = 0;
    }

    var sid = ctx.params.sid || VIEW.sid;
    if (!sid && items.length) sid = items[0].snapshot_id;
    if (sid) VIEW.sid = sid;
    VIEW.initialSid = sid || null;

    var runSelect = '<select class="select" id="snapRun" style="min-width:230px">' + runs.map(function (r) {
      return '<option value="' + U.esc(r.run_id) + '"' + (r.run_id === selectedRun.run_id ? ' selected' : '') + '>' +
        shortId(r.run_id) + ' · ' + U.esc(r.status) + ' · ' + U.esc(U.fmtTime(r.created_at)) + '</option>';
    }).join('') + '</select>';
    var qSelect = '<select class="select" id="snapQ" style="min-width:260px">' +
      '<option value="">全部问题</option>' +
      qItems.map(function (q) {
        return '<option value="' + U.esc(q.question_id) + '"' + (q.question_id === qid ? ' selected' : '') + '>' +
          U.esc(U.truncate(q.text, 40)) + '</option>';
      }).join('') + '</select>';

    var filterBits = [];
    if (G.state.engine !== 'all') filterBits.push('引擎 ' + G.meta.engineLabel(G.state.engine));
    if (G.state.terminal !== 'all') filterBits.push('终端 ' + G.meta.terminalLabel(G.state.terminal));
    if (qid) {
      var qo = qItems.filter(function (q) { return q.question_id === qid; })[0];
      filterBits.push('问题 ' + (qo ? qo.text : qid));
    }

    var rows = items.map(function (s) {
      var selected = s.snapshot_id === sid;
      return [
        { html: '<span class="mono-id">' + U.esc(s.snapshot_id) + '</span>' },
        { html: '<span class="strong">' + U.esc(s.question) + '</span>' },
        { html: U.tag(G.meta.engineLabel(s.engine), s.engine === 'engine_v' ? 'primary' : 'neutral') },
        { html: U.tag(G.meta.terminalLabel(s.terminal), 'info') },
        { html: '#' + s.sample_index, cls: 'num' },
        { html: s.self_brand_rank == null ? U.tag('未提及', 'neutral') : '<b class="mono">第 ' + s.self_brand_rank + ' 位</b>' },
        { html: s.self_brand_cited ? U.tag('带引用', 'success') : U.tag('无引用', 'neutral') },
        { html: U.esc(U.fmtTime(s.created_at)) }
      ];
    });

    var listCard = U.card({
      title: '快照列表',
      sub: 'run ' + shortId(selectedRun.run_id) + ' · ' + (filterBits.length ? '筛选：' + filterBits.join(' / ') : '全部引擎 × 终端') +
        ' · 共 ' + snapshots.total + ' 条 · 第 ' + (page + 1) + ' / ' + pageCount + ' 页',
      tools: runSelect + qSelect + U.btn('刷新', { size: 'sm', icon: 'refresh', attrs: 'data-snap-refresh' }),
      body: (items.length
        ? U.table(['snapshot_id', '问题', '引擎', '终端', { t: '采样', cls: 'num' }, '本品排名', '引用', '时间'], rows, {
          scroll: true,
          rowAttrs: function (i) {
            var s = items[i];
            return ' class="clickable' + (s.snapshot_id === sid ? ' selected' : '') + '" data-snap-row="' + U.esc(s.snapshot_id) + '"';
          }
        })
        : U.empty({
          icon: 'clock',
          title: '当前筛选下没有快照',
          desc: '该 run 可能尚未完成，或顶栏引擎/终端/问题筛选过窄。',
          action: '<a class="btn btn-sm" href="#/monitor-rank">查看 run 状态</a>'
        })) +
        '<div class="pager"><span class="pg-info">每页 ' + PAGE_SIZE + ' 条 · 引擎/终端筛选在顶栏</span>' +
        U.btn('上一页', { size: 'sm', attrs: 'data-snap-page="prev"' + (page <= 0 ? ' disabled' : '') }) +
        U.btn('下一页', { size: 'sm', attrs: 'data-snap-page="next"' + (page >= pageCount - 1 ? ' disabled' : '') }) +
        '</div>' +
        '<div class="sub mt-2">点击行可加载该快照的完整回答、推荐、引用与检索轨迹。数据源：GET /runs/{id}/snapshots。</div>'
    });

    return '<div class="banner info mb-5">' + U.icon('info', 17) +
      '<div>工作台：<b>' + U.esc(wb.name) + '</b> · 本品：<b>' + U.esc(wb.self_brand_name || '未配置') +
      '</b>。快照与 AI 视角只读取 A2 落库的真实数据。</div></div>' +
      listCard +
      '<div class="mt-5" id="snapDetail">' +
      U.card({ title: '快照详情', body: U.skeleton(6) + '<div class="sub mt-4">正在加载 GET /snapshots/{id} …</div>' }) +
      '</div>';
  };

  G.views.snapshot.mount = function (ctx) {
    var detailHost = document.getElementById('snapDetail');
    if (!detailHost) return;
    var seq = 0;
    var currentRaw = null;

    function updateHash(sid) {
      var h = '#/snapshot?run=' + enc(VIEW.runId);
      if (VIEW.qid) h += '&qid=' + enc(VIEW.qid);
      if (VIEW.page) h += '&page=' + enc(VIEW.page);
      if (sid) h += '&sid=' + enc(sid);
      try { history.replaceState(null, '', h); } catch (e) { /* ignore */ }
    }

    function markRow(sid) {
      document.querySelectorAll('[data-snap-row]').forEach(function (tr) {
        tr.classList.toggle('selected', tr.getAttribute('data-snap-row') === sid);
      });
    }

    async function loadDetail(sid) {
      var my = ++seq;
      VIEW.sid = sid;
      markRow(sid);
      updateHash(sid);
      detailHost.innerHTML = U.card({ title: '快照详情', sub: sid, body: U.skeleton(6) + '<div class="sub mt-4">正在加载 GET /snapshots/' + U.esc(shortId(sid)) + '… …</div>' });
      try {
        var d = await G.api.snapshot(sid);
        if (my !== seq || !document.body.contains(detailHost)) return;
        currentRaw = d;
        detailHost.innerHTML = detailHtml(d, G.state.selfBrand());
        G.app.fillIcons(detailHost);
      } catch (e) {
        if (my !== seq || !document.body.contains(detailHost)) return;
        currentRaw = null;
        if (e.status === 404) {
          detailHost.innerHTML = U.card({
            title: '快照详情',
            sub: sid,
            body: U.empty({
              icon: 'warn',
              title: '快照不存在（404）',
              desc: '该 snapshot_id 在 API 中不存在，已清空上一条快照内容。请从左侧列表选择其他快照。'
            })
          });
        } else {
          detailHost.innerHTML = U.card({
            title: '快照详情',
            body: U.errorBar(e, { retryAttr: 'data-snap-retry' })
          });
          var r = detailHost.querySelector('[data-snap-retry]');
          if (r) r.addEventListener('click', function () { loadDetail(sid); });
        }
        G.app.fillIcons(detailHost);
      }
    }

    document.querySelectorAll('[data-snap-row]').forEach(function (tr) {
      tr.addEventListener('click', function () {
        var sid = tr.getAttribute('data-snap-row');
        if (sid && sid !== VIEW.sid) loadDetail(sid);
        else if (sid) loadDetail(sid);
      });
    });

    detailHost.addEventListener('click', function (e) {
      if (e.target.closest('[data-export-snap]')) {
        if (!currentRaw) { G.app.toast('当前没有可导出的快照', 'warn'); return; }
        U.downloadJson('snapshot-' + currentRaw.snapshot_id + '.json', currentRaw);
        G.app.toast('已按 API 原文导出快照 JSON');
      }
    });

    var runSel = document.getElementById('snapRun');
    if (runSel) {
      runSel.addEventListener('change', function () {
        location.hash = '#/snapshot?run=' + enc(runSel.value);
      });
    }
    var qSel = document.getElementById('snapQ');
    if (qSel) {
      qSel.addEventListener('change', function () {
        var h = '#/snapshot?run=' + enc(VIEW.runId);
        if (qSel.value) h += '&qid=' + enc(qSel.value);
        location.hash = h;
      });
    }
    document.querySelectorAll('[data-snap-page]').forEach(function (b) {
      b.addEventListener('click', function () {
        if (b.disabled) return;
        var next = VIEW.page + (b.getAttribute('data-snap-page') === 'next' ? 1 : -1);
        if (next < 0) next = 0;
        var h = '#/snapshot?run=' + enc(VIEW.runId) + '&page=' + enc(next);
        if (VIEW.qid) h += '&qid=' + enc(VIEW.qid);
        location.hash = h;
      });
    });
    var refresh = document.querySelector('[data-snap-refresh]');
    if (refresh) refresh.addEventListener('click', function () { G.app.render(); });

    if (VIEW.initialSid) loadDetail(VIEW.initialSid);
    else {
      detailHost.innerHTML = U.card({
        title: '快照详情',
        body: U.empty({ icon: 'clock', title: '请选择一条快照', desc: '点击上方列表中的任意一行加载完整快照。' })
      });
    }
  };
})();