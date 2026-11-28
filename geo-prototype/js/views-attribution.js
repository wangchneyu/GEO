/* ============================================================
   views-attribution.js — 引用归因（100% 真实 A4 API）
   - 运行选择：GET /runs?status=succeeded ∪ GET /publications 的 retest_run_id
   - GET /attribution?run_id= → total_citations / attributed_citations / items
   - 0 命中显示真实 0 与空态，不补任何演示数据
   ============================================================ */
(function () {
  var G = window.GEO, U = G.ui, A = G.a4;

  var VIEW = { wbId: null, runId: '' };

  function ensureWb(wb) {
    if (VIEW.wbId !== wb.workbench_id) {
      VIEW.wbId = wb.workbench_id;
      VIEW.runId = '';
    }
  }

  function go(hash) {
    if (location.hash === hash) G.app.render();
    else location.hash = hash;
  }

  G.views = G.views || {};
  G.views.track = async function (ctx) {
    ensureWb(ctx.workbench);
    var wb = ctx.workbench;

    var results = await Promise.all([
      G.api.runs({ workbench_id: wb.workbench_id, status: 'succeeded', limit: 50, offset: 0 }),
      G.api.publications(wb.workbench_id, { limit: 100, offset: 0 })
    ]);
    var runs = results[0].items || [];
    var pubs = results[1].items || [];
    var retestPub = {};
    pubs.forEach(function (p) { if (p.retest_run_id) retestPub[p.retest_run_id] = p; });

    var candidates = [], seen = {};
    pubs.forEach(function (p) {
      if (p.retest_run_id && !seen[p.retest_run_id]) {
        seen[p.retest_run_id] = 1;
        candidates.push({ run_id: p.retest_run_id, kind: '复测', created_at: p.published_at || p.created_at, channel: p.channel, publication_id: p.publication_id });
      }
    });
    runs.forEach(function (r) {
      if (!seen[r.run_id]) {
        seen[r.run_id] = 1;
        candidates.push({ run_id: r.run_id, kind: retestPub[r.run_id] ? '复测' : '普通运行', created_at: r.created_at, total_samples: r.total_samples });
      }
    });

    var wanted = ctx.params.run_id || VIEW.runId || (candidates[0] && candidates[0].run_id) || '';
    VIEW.runId = wanted;
    var selected = candidates.filter(function (c) { return c.run_id === wanted; })[0] || null;

    var attr = null, attrErr = null;
    if (wanted) {
      try { attr = await G.api.attribution(wanted); }
      catch (e) { attrErr = e; }
    }

    var options = candidates.map(function (c) {
      return '<option value="' + U.esc(c.run_id) + '"' + (c.run_id === wanted ? ' selected' : '') + '>' +
        U.esc(A.shortId(c.run_id)) + ' · ' + U.esc(c.kind) +
        (c.channel ? ' · ' + U.esc(A.channelLabel(c.channel)) : '') +
        (c.total_samples != null ? ' · 样本 ' + U.esc(c.total_samples) : '') +
        (c.created_at ? ' · ' + U.esc(U.fmtTime(c.created_at)) : '') + '</option>';
    }).join('');

    var picker = U.card({
      title: '选择运行',
      sub: '候选 = 成功运行（GET /runs?status=succeeded）∪ 发布记录的 retest_run_id',
      body: candidates.length
        ? '<div class="form-row"><div class="field" style="flex:2"><label class="label">run_id</label>' +
          '<select class="select" id="trackRunPicker">' + options + '</select></div>' +
          '<div class="field" style="max-width:220px"><label class="label">操作</label>' +
          U.btn('查询归因', { variant: 'primary', icon: 'insight', attrs: 'data-track-query' }) + '</div></div>' +
          (selected && selected.publication_id
            ? '<div class="sub mt-2">该运行来自发布记录 <a class="mono-id" href="#/orders?publication_id=' +
              encodeURIComponent(selected.publication_id) + '">' + U.esc(selected.publication_id) + '</a>；可直接在发布页复测并对比。</div>'
            : '') +
          '<div class="sub mt-2">支持直达链接：<span class="mono">#/track?run_id=…</span></div>'
        : U.empty({
          icon: 'insight',
          title: '没有可归因的运行',
          desc: '先完成一次监测运行或对已发布记录发起复测。',
          action: '<a class="btn" href="#/monitor">去监测</a>'
        })
    });

    var stats = '';
    if (attr) {
      var total = Number(attr.total_citations) || 0;
      var attributed = Number(attr.attributed_citations) || 0;
      var diff = total - attributed;
      stats = '<div class="a4-stat-row mb-4">' +
        statBox('总引用数', total, '后端返回 total_citations') +
        statBox('已归因引用', attributed, '匹配到沙箱发布记录') +
        statBox('未归因差值', diff, 'total − attributed（真实算术）') +
        statBox('归因条目', (attr.items || []).length, 'items.length') +
        '</div>';
    }

    var detailCard;
    if (!wanted) {
      detailCard = U.card({
        title: '引用归因',
        body: U.empty({ icon: 'insight', title: '尚未选择运行', desc: '从上方选择运行后查询归因。' })
      });
    } else if (attrErr) {
      detailCard = U.card({
        title: '引用归因',
        sub: 'GET /attribution?run_id=' + U.esc(A.shortId(wanted)) + '…',
        body: U.errorBar(attrErr) +
          '<div class="sub mt-3">该运行可能不属于当前工作台或尚未产生归因数据；此处显示真实错误，不做本地兜底。</div>'
      });
    } else {
      var items = attr.items || [];
      var rows = items.map(function (it) {
        return [
          { html: '<a class="mono-id" href="#/orders?publication_id=' + encodeURIComponent(it.publication_id) + '">' + U.esc(A.shortId(it.publication_id)) + '…</a>' +
            '<div class="sub mono-id">' + U.esc(A.shortId(it.draft_id)) + '…</div>' },
          { html: A.tag('channel', it.channel) },
          { html: U.esc(U.truncate(it.question, 52)) + '<div class="sub mono-id">' + U.esc(A.shortId(it.question_id)) + '…</div>' },
          { html: '<b class="mono">' + U.esc(it.citation_count) + '</b>', cls: 'num' },
          { html: U.esc(it.snapshot_count), cls: 'num' },
          { html: '<div class="quote-block">' + U.esc(it.quote || '') + '</div>' }
        ];
      });
      detailCard = U.card({
        title: '引用归因',
        sub: 'GET /attribution?run_id=' + U.esc(wanted) + ' · 只统计该运行快照中可匹配到沙箱发布记录的引用',
        body: stats +
          (items.length
            ? U.table(['发布记录 / 草稿', '渠道', '问题', { t: 'citation_count', cls: 'num' }, { t: 'snapshot_count', cls: 'num' }, 'quote'], rows, { scroll: true })
            : U.empty({
              icon: 'insight',
              title: '该运行没有可归因引用',
              desc: '后端返回 total_citations=' + (attr ? attr.total_citations : 0) +
                '、attributed_citations=' + (attr ? attr.attributed_citations : 0) + '、items 为空。0 命中即真实 0，本页不做任何填充。'
            })) +
          (attr ? A.rawJsonDetails(attr, '查看 attribution 原始响应') : '')
      });
    }

    return '<div class="banner info mb-5">' + U.icon('info', 17) +
      '<div>归因只使用真实运行快照与沙箱发布记录（document_id / corpus_version_id）匹配；0 引用会如实显示为 0。' +
      '不会跨工作台借用数据，也不会补演示引用。</div></div>' +
      picker + '<div class="mt-5">' + detailCard + '</div>';
  };

  function statBox(label, value, hint) {
    return '<div class="a4-stat"><div class="sub">' + U.esc(label) + '</div>' +
      '<div class="a4-stat-val mono">' + U.esc(String(value)) + '</div>' +
      '<div class="sub">' + U.esc(hint) + '</div></div>';
  }

  G.views.track.mount = function () {
    var picker = document.getElementById('trackRunPicker');
    if (picker) {
      picker.addEventListener('change', function () {
        VIEW.runId = picker.value;
        go('#/track?run_id=' + encodeURIComponent(picker.value));
      });
    }
    var query = document.querySelector('[data-track-query]');
    if (query) {
      query.addEventListener('click', function () {
        var p = document.getElementById('trackRunPicker');
        if (!p || !p.value) return;
        VIEW.runId = p.value;
        go('#/track?run_id=' + encodeURIComponent(p.value));
      });
    }
  };
})();