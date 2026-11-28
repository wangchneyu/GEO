/* ============================================================
   views-aiview.js — AI 视角透视（基于真实快照）
   1) 回答解剖：answer / recommendations / citations / trace
   2) 片段召回热力图：trace 按文档分组，cited / recalled 两色，
      不伪造页面全文（trace 不含未被召回的段落）。
   3) 竞品并排：同一问题下，本品片段 vs 排名最高竞品片段，
      片段只来自 citations.quote 或 trace.chunk_text。
   保留隔离提示：轨迹只供人工分析，不进入诊断/写作输入。
   ============================================================ */
(function () {
  var G = window.GEO, U = G.ui;

  var VIEW = { wbId: null, runId: null, sid: null };
  var MAX_COMPARE = 30;
  var CONCURRENCY = 4;

  function ensureWb(wb) {
    if (VIEW.wbId !== wb.workbench_id) {
      VIEW.wbId = wb.workbench_id;
      VIEW.runId = null;
      VIEW.sid = null;
    }
  }
  function shortId(id) { return id ? String(id).slice(0, 8) : '—'; }
  function enc(v) { return encodeURIComponent(String(v == null ? '' : v)); }

  function isolationBanner() {
    return '<div class="banner warn mb-5">' + U.icon('shield', 17) +
      '<div><b>隔离说明：</b>本页展示的检索轨迹（候选片段、各项得分、页面召回情况）只供人工分析，' +
      '<b>不进入诊断、建议与写作等优化模块</b>；优化模块只能读取回答正文、推荐列表与引用链接。' +
      '验证引擎 V 的结果只在实验结束后读取一次。</div></div>';
  }

  function sentimentTag(s) {
    var map = { positive: { label: '正向', cls: 'success' }, neutral: { label: '中性', cls: 'neutral' }, negative: { label: '负向', cls: 'danger' } };
    var m = map[s] || { label: s || '—', cls: 'neutral' };
    return U.tag(m.label, m.cls);
  }

  function engineTag(id) {
    return U.tag(G.meta.engineLabel(id), id === 'engine_v' ? 'primary' : 'neutral');
  }

  function recRows(d, selfBrand) {
    return (d.recommendations || []).map(function (r) {
      var self = selfBrand && r.brand === selfBrand;
      return [
        { html: r.rank <= 3 ? U.tag('NO.' + r.rank, r.rank === 1 ? 'grad' : 'primary') : '<b class="mono">' + r.rank + '</b>' },
        { html: self ? '<b style="color:var(--primary)">' + U.esc(r.brand) + '（本品）</b>' : U.esc(r.brand) },
        { html: r.cited ? U.tag('带引用', 'success') : U.tag('无引用', 'neutral') },
        { html: sentimentTag(r.sentiment) }
      ];
    });
  }

  /* ---------- 片段召回热力图 ---------- */
  function heatmapCard(d) {
    var groups = [];
    var byKey = {};
    (d.trace || []).forEach(function (t) {
      var key = (t.document_title || '') + '|' + (t.document_url || '');
      if (!byKey[key]) {
        byKey[key] = { title: t.document_title || '未命名文档', url: t.document_url || '', chunks: [] };
        groups.push(byKey[key]);
      }
      byKey[key].chunks.push(t);
    });

    var body;
    if (!groups.length) {
      body = U.empty({
        icon: 'heatMap',
        title: '该快照没有 trace',
        desc: 'trace 为空时无法绘制片段召回热力图，也不会用 mock 页面内容替代。'
      });
    } else {
      body = groups.map(function (g) {
        var cited = g.chunks.filter(function (c) { return c.cited; }).length;
        var recalled = g.chunks.filter(function (c) { return c.selected && !c.cited; }).length;
        var none = g.chunks.filter(function (c) { return !c.selected; }).length;
        return '<div class="heat-doc">' +
          '<div class="hd-head">' + U.icoBox('doc', 'var(--primary)', 'var(--primary-soft)') +
          '<div class="grow"><div class="hd-title">' + U.esc(g.title) + '</div>' +
          (g.url ? '<div class="hd-url">' + U.esc(g.url) + '</div>' : '') + '</div>' +
          U.tag('引用 ' + cited, 'success') + U.tag('召回未引用 ' + recalled, 'warning') +
          (none ? U.tag('未召回 ' + none, 'neutral') : '') +
          '</div>' +
          '<div class="hd-body">' + g.chunks.map(function (c) {
            var cls = c.cited ? 'cited' : (c.selected ? 'recalled' : 'none');
            return '<div class="hp-chunk ' + cls + '">' + U.esc(c.chunk_text || '（trace 未返回 chunk_text）') +
              '<div class="hc-meta">' +
              '<span>chunk ' + U.esc(c.chunk_id) + '</span>' +
              '<span>相关度 ' + U.fmtNum(c.relevance, 3) + '</span>' +
              '<span>权威度 ' + U.fmtNum(c.authority, 2) + '</span>' +
              '<span>新鲜度 ' + U.fmtNum(c.freshness, 2) + '</span>' +
              '<span>结构 ' + U.fmtNum(c.structure, 2) + '</span>' +
              '<span>' + (c.selected ? '已召回' : '未召回') + '</span>' +
              '<span>' + (c.cited ? '最终引用' : '未引用') + '</span>' +
              '</div></div>';
          }).join('') + '</div></div>';
      }).join('');
    }

    var legend = '<div class="heat-legend">' +
      '<span class="lg"><i style="background:rgba(0,184,122,.22);box-shadow:inset 0 -2px 0 var(--success)"></i>最终引用（trace.cited=true）</span>' +
      '<span class="lg"><i style="background:rgba(255,159,10,.2);box-shadow:inset 0 -2px 0 var(--warning)"></i>召回未引用（selected=true 且 cited=false）</span>' +
      '<span class="lg"><i style="background:#F3F4F8;box-shadow:inset 0 -2px 0 #C3C9D8"></i>未召回（trace.selected=false）</span></div>';

    return U.card({
      title: '片段召回热力图',
      sub: '按文档分组渲染 trace[].chunk_text（真实片段），不伪造页面全文',
      className: 'mb-5',
      body: body + legend +
        '<div class="heat-note">' + U.icon('info', 14) +
        '<div>颜色语义：绿色=最终引用，橙色=召回但未引用，灰色=未召回（trace.selected=false）。片段文本只取 trace.chunk_text；接口不提供页面全文，本页不补写任何页面段落。</div></div>'
    });
  }

  /* ---------- 竞品并排对比 ---------- */
  function brandFragments(details, brand) {
    var out = [];
    var seen = {};
    details.forEach(function (d) {
      var rank = null;
      (d.recommendations || []).forEach(function (r) { if (r.brand === brand) rank = r.rank; });
      (d.citations || []).forEach(function (c) {
        var hay = (c.quote || '') + ' ' + (c.document_title || '');
        if (hay.indexOf(brand) < 0) return;
        var key = c.chunk_id || (c.document_id + ':' + c.quote.slice(0, 24));
        if (seen[key]) return;
        seen[key] = true;
        out.push({
          source: 'citation', text: c.quote, title: c.document_title, url: c.document_url,
          cited: true, selected: true, chunkId: c.chunk_id, sid: d.snapshot_id,
          engine: d.engine, terminal: d.terminal, rank: rank
        });
      });
      (d.trace || []).forEach(function (t) {
        var hay = (t.chunk_text || '') + ' ' + (t.document_title || '');
        if (hay.indexOf(brand) < 0) return;
        if (t.chunk_id && seen[t.chunk_id]) return;
        if (t.chunk_id) seen[t.chunk_id] = true;
        out.push({
          source: 'trace', text: t.chunk_text || '', title: t.document_title, url: t.document_url,
          cited: !!t.cited, selected: !!t.selected, chunkId: t.chunk_id, sid: d.snapshot_id,
          engine: d.engine, terminal: d.terminal, rank: rank
        });
      });
    });
    out.sort(function (a, b) {
      if (a.cited !== b.cited) return a.cited ? -1 : 1;
      if (a.selected !== b.selected) return a.selected ? -1 : 1;
      if (a.source !== b.source) return a.source === 'citation' ? -1 : 1;
      return 0;
    });
    return out;
  }

  function pane(cls, side) {
    if (!side) {
      return '<div class="pane"><div class="pane-head ' + cls + '">' + (cls === 'self' ? '本品' : '竞品') + '</div>' +
        '<div class="pane-body"><div class="empty-state" style="padding:18px 6px">' +
        '<div class="es-desc">暂无引用片段</div></div></div></div>';
    }
    var meta = (side.title || '未命名文档') + (side.url ? ' · ' + side.url : '');
    return '<div class="pane"><div class="pane-head ' + cls + '">' +
      '<span>' + U.esc(side.brand || (cls === 'self' ? '本品' : '竞品')) + '</span>' +
      (cls === 'self' ? U.tag('本品', 'primary') : U.tag('竞品', 'danger')) + '</div>' +
      '<div class="pane-body">' +
      '<div class="quote">' + U.esc(side.text || '（无片段文本）') + '</div>' +
      '<div class="sub">来源：' + (side.source === 'citation' ? 'citations.quote' : 'trace.chunk_text') +
      ' · ' + U.esc(meta) + '</div>' +
      '<div class="sub mt-1">快照 ' + U.esc(shortId(side.sid)) + ' · ' + U.esc(G.meta.engineLabel(side.engine)) +
      ' · ' + U.esc(G.meta.terminalLabel(side.terminal)) +
      (side.rank ? ' · 该品牌排名第 ' + side.rank + ' 位' : '') +
      (side.cited ? ' · 最终引用' : '') + '</div>' +
      '</div></div>';
  }

  function compareCard(d, sameDetails) {
    var selfBrand = G.state.selfBrand();
    var recs = d.recommendations || [];
    var rivals = recs.filter(function (r) { return !selfBrand || r.brand !== selfBrand; })
      .sort(function (a, b) { return a.rank - b.rank; });
    var rivalBrand = rivals.length ? rivals[0].brand : null;

    var selfFrags = selfBrand ? brandFragments(sameDetails, selfBrand) : [];
    var rivalFrags = rivalBrand ? brandFragments(sameDetails, rivalBrand) : [];
    var selfBest = selfFrags[0] || null;
    var rivalBest = rivalFrags[0] || null;
    if (selfBest) selfBest.brand = selfBrand;
    if (rivalBest) rivalBest.brand = rivalBrand;

    var note = '<div class="banner info mb-4">' + U.icon('info', 17) +
      '<div>同一问题：<b>' + U.esc(d.question) + '</b>。对比范围：本 run 同题快照 ' + sameDetails.length +
      ' 条（最多 ' + MAX_COMPARE + '）。片段只取 citations.quote 或 trace.chunk_text，找不到就显示空状态。</div></div>';

    var body;
    if (!selfBest && !rivalBest) {
      body = U.empty({
        icon: 'target',
        title: '暂无引用片段',
        desc: '这些快照的 citations 与 trace.chunk_text 中都没有出现本品或竞品名称的可对比片段。'
      });
    } else {
      body = '<div class="side-by-side">' + pane('self', selfBest) + pane('rival', rivalBest) + '</div>';
    }

    return U.card({
      title: '竞品并排对比',
      sub: '本品（' + (selfBrand || '未配置') + '） vs 排名最高竞品（' + (rivalBrand || '无竞品推荐') + '）',
      className: 'mb-5',
      body: note + body
    });
  }

  /* ---------- 回答解剖 ---------- */
  function anatomyCard(d, selfBrand) {
    var rows = recRows(d, selfBrand);
    var cites = (d.citations || []).map(function (c) {
      return '<div class="doc-row">' + U.icoBox('link', 'var(--primary)', 'var(--primary-soft)') +
        '<div class="grow"><div class="dr-title">' + U.esc(c.document_title || c.document_id) + '</div>' +
        (c.document_url ? '<div class="dr-url">' + U.esc(c.document_url) + '</div>' : '') +
        '<div class="quote-block mt-2">' + U.esc(c.quote) + '</div></div></div>';
    }).join('');
    return U.card({
      title: '回答解剖',
      sub: '这一次回答的 answer / recommendations / citations（来自真实快照）',
      className: 'mb-5',
      tools: '<span class="row gap-2">' + engineTag(d.engine) + U.tag(G.meta.terminalLabel(d.terminal), 'info') +
        '<span class="sub">' + U.esc(d.engine_model) + ' · ' + U.esc(U.fmtTime(d.created_at)) + '</span></span>',
      body: '<div class="kv"><span class="k">被解剖问题</span><span class="v"><b>' + U.esc(d.question) + '</b></span></div>' +
        '<div class="kv"><span class="k">snapshot_id</span><span class="v mono-id">' + U.esc(d.snapshot_id) + '</span></div>' +
        '<div class="snap-answer pre-wrap mt-4">' + U.esc(d.answer) + '</div>' +
        '<div class="sec-title mt-5">结构化推荐列表</div>' +
        (rows.length ? U.table(['名次', '品牌', '引用', '情感'], rows) : U.empty({ icon: 'target', title: 'recommendations 为空' })) +
        '<div class="sec-title mt-5">引用片段（citations）</div>' +
        (cites || U.empty({ icon: 'link', title: '该快照没有 citations' }))
    });
  }

  function traceCard(d) {
    var rows = (d.trace || []).map(function (t) {
      return [
        { html: '<span class="mono-id">' + U.esc(t.chunk_id) + '</span>' },
        { html: '<div class="strong">' + U.esc(t.document_title || '—') + '</div><div class="sub" style="word-break:break-all">' + U.esc(t.document_url || '') + '</div>' },
        { html: U.fmtNum(t.relevance, 3), cls: 'num' },
        { html: U.fmtNum(t.authority, 2), cls: 'num' },
        { html: U.fmtNum(t.freshness, 2), cls: 'num' },
        { html: U.fmtNum(t.structure, 2), cls: 'num' },
        { html: t.selected ? U.tag('召回', 'warning') : U.tag('未召回', 'neutral') },
        { html: t.cited ? U.tag('引用', 'success') : U.tag('未引用', 'neutral') },
        { html: '<details><summary class="sub">查看片段</summary><div class="quote-block mt-2">' + U.esc(t.chunk_text || '（无 chunk_text）') + '</div></details>' }
      ];
    });
    return U.card({
      title: '检索轨迹明细（trace）',
      sub: '仅用于人工分析，按契约隔离于诊断/写作链路',
      body: rows.length
        ? U.table(['chunk_id', '文档', { t: '相关度', cls: 'num' }, { t: '权威度', cls: 'num' }, { t: '新鲜度', cls: 'num' }, { t: '结构', cls: 'num' }, '召回', '引用', '片段'], rows, { scroll: true })
        : U.empty({ icon: 'search', title: '该快照没有 trace', desc: '验证引擎 V 或历史快照可能不产出检索轨迹。' })
    });
  }

  async function fetchSameQuestionDetails(items, current) {
    var out = [];
    var errors = 0;
    var idx = 0;
    async function worker() {
      while (idx < items.length) {
        var my = idx++;
        try { out.push(await G.api.snapshot(items[my].snapshot_id)); }
        catch (e) { errors++; }
      }
    }
    var ws = [];
    for (var i = 0; i < Math.min(CONCURRENCY, items.length); i++) ws.push(worker());
    await Promise.all(ws);
    /* 保证当前快照一定在对比集合中 */
    var hasCurrent = out.some(function (d) { return d.snapshot_id === current.snapshot_id; });
    if (!hasCurrent) out.push(current);
    return { details: out, errors: errors };
  }

  G.views = G.views || {};
  G.views.aiview = async function (ctx) {
    ensureWb(ctx.workbench);
    var wb = ctx.workbench;
    var runsRes = await G.api.runs({ workbench_id: wb.workbench_id, limit: 50 });
    var runs = runsRes.items || [];
    if (!runs.length) {
      return U.card({
        body: U.empty({
          icon: 'heatMap',
          title: '还没有 AI 视角数据',
          desc: 'AI 视角基于真实快照。请先发起一次监测，再选择快照查看回答解剖与片段热力图。',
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
              action: '<a class="btn btn-primary" href="#/aiview">返回最新 run</a>'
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
            action: '<a class="btn btn-primary" href="#/aiview">返回当前工作台最新 run</a>'
          })
        });
      }
      selectedRun = runs[0];
    }
    VIEW.runId = selectedRun.run_id;

    var snapshots = await G.api.runSnapshots(selectedRun.run_id, {
      engine: G.state.engineParam(),
      terminal: G.state.terminalParam(),
      limit: 100
    });
    var items = snapshots.items || [];
    if (!items.length) {
      return U.card({
        body: U.empty({
          icon: 'heatMap',
          title: '该 run 暂无快照',
          desc: '当前筛选（引擎/终端）下没有快照，或 run 尚未产生结果。',
          action: '<a class="btn btn-primary" href="#/snapshot?run=' + enc(selectedRun.run_id) + '">打开快照中心</a>'
        })
      });
    }

    var sid = ctx.params.sid || VIEW.sid;
    var listItem = items.filter(function (s) { return s.snapshot_id === sid; })[0];
    if (!listItem) listItem = items[0];
    sid = listItem.snapshot_id;
    VIEW.sid = sid;

    var detail = await G.api.snapshot(sid).then(function (d) { return d; }, function (e) { return { error: e }; });
    if (detail.error) {
      return U.card({
        body: detail.error.status === 404
          ? U.empty({
            icon: 'warn',
            title: '快照不存在（404）',
            desc: 'snapshot_id ' + sid + ' 在 API 中不存在，无法渲染 AI 视角。',
            action: '<a class="btn btn-primary" href="#/snapshot?run=' + enc(selectedRun.run_id) + '">返回快照中心</a>'
          })
          : U.errorBar(detail.error)
      });
    }

    /* 同一问题下的快照详情，用于竞品并排对比（最多 30 条） */
    var sameList = await G.api.runSnapshots(selectedRun.run_id, {
      question_id: listItem.question_id,
      limit: MAX_COMPARE
    }).then(function (d) { return d; }, function () { return { items: [listItem] }; });
    var compare = await fetchSameQuestionDetails((sameList.items || []).slice(0, MAX_COMPARE), detail);

    var runSel = '<select class="select" id="aiRun" style="min-width:230px">' + runs.map(function (r) {
      return '<option value="' + U.esc(r.run_id) + '"' + (r.run_id === selectedRun.run_id ? ' selected' : '') + '>' +
        shortId(r.run_id) + ' · ' + U.esc(r.status) + ' · ' + U.esc(U.fmtTime(r.created_at)) + '</option>';
    }).join('') + '</select>';
    var snapSel = '<select class="select" id="aiSnap" style="min-width:330px">' + items.map(function (s) {
      return '<option value="' + U.esc(s.snapshot_id) + '"' + (s.snapshot_id === sid ? ' selected' : '') + '>' +
        shortId(s.snapshot_id) + ' · ' + U.esc(G.meta.engineLabel(s.engine)) + ' · ' + U.esc(G.meta.terminalLabel(s.terminal)) +
        ' · 本品' + (s.self_brand_rank == null ? '未提及' : '第' + s.self_brand_rank) + '</option>';
    }).join('') + '</select>';

    return '<div class="banner info mb-5">' + U.icon('info', 17) +
      '<div>工作台：<b>' + U.esc(wb.name) + '</b> · 本品：<b>' + U.esc(wb.self_brand_name || '未配置') +
      '</b> · run <b>' + U.esc(selectedRun.run_id) + '</b> · 快照 <b>' + U.esc(sid) + '</b></div></div>' +
      U.card({
        title: '选择快照',
        sub: 'GET /runs/{id}/snapshots → GET /snapshots/{id}；全部字段为 API 真实返回',
        className: 'mb-5',
        body: '<div class="list-toolbar"><span class="sub">Run</span>' + runSel +
          '<span class="sub">快照</span>' + snapSel +
          U.btn('刷新', { size: 'sm', icon: 'refresh', attrs: 'data-ai-refresh' }) +
          '<a class="btn btn-sm btn-ghost" href="#/snapshot?run=' + enc(selectedRun.run_id) + '&sid=' + enc(sid) + '">在快照中心打开</a>' +
          '</div>'
      }) +
      isolationBanner() +
      anatomyCard(detail, wb.self_brand_name) +
      heatmapCard(detail) +
      compareCard(detail, compare.details) +
      (compare.errors ? '<div class="banner warn mb-5">' + U.icon('warn', 17) + '<div>同题快照中有 ' + compare.errors + ' 条详情加载失败，已从并排对比中剔除。</div></div>' : '') +
      traceCard(detail);
  };

  G.views.aiview.mount = function (ctx) {
    var runSel = document.getElementById('aiRun');
    var snapSel = document.getElementById('aiSnap');
    if (runSel) {
      runSel.addEventListener('change', function () {
        location.hash = '#/aiview?run=' + enc(runSel.value);
      });
    }
    if (snapSel) {
      snapSel.addEventListener('change', function () {
        location.hash = '#/aiview?run=' + enc(VIEW.runId) + '&sid=' + enc(snapSel.value);
      });
    }
    var refresh = document.querySelector('[data-ai-refresh]');
    if (refresh) refresh.addEventListener('click', function () { G.app.render(); });
  };
})();