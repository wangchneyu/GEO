/* ============================================================
   views-intelligence.js — V2 智能优化视图（100% 真实 API，无 mock）
   1. monitor-sources：平台认知镜像 & 引用源分析
   2. sourcepref：引用链剥离 & 竞品信源缺口分析
   3. monitor-sentiment：Ground Truth vs AI 幻觉告警 & 一键纠偏
   4. effectlib：建议效果库 & 算法漂移自动化监测预警
   ============================================================ */
(function () {
  var G = window.GEO, U = G.ui;

  function shortId(id) { return id ? String(id).slice(0, 8) : '—'; }
  function enc(v) { return encodeURIComponent(String(v == null ? '' : v)); }

  var STATE = {
    wbId: null,
    sourceRunId: null,
    gapReport: null,
    halluStatus: ''
  };

  function ensureWb(wb) {
    if (STATE.wbId !== wb.workbench_id) {
      STATE.wbId = wb.workbench_id;
      STATE.sourceRunId = null;
      STATE.gapReport = null;
      STATE.halluStatus = '';
    }
  }

  function alertTypeTag(t) {
    var map = {
      contradicted: { label: '事实/数值冲突', cls: 'danger' },
      outdated: { label: '过时历史信息', cls: 'warning' },
      negative_claim: { label: '负面风评风险', cls: 'warning' }
    };
    var m = map[t] || { label: t, cls: 'neutral' };
    return U.tag(m.label, m.cls);
  }

  function halluStatusTag(s) {
    var map = {
      open: { label: '待纠偏', cls: 'danger' },
      drafting: { label: '已生成澄清草稿', cls: 'primary' },
      resolved: { label: '已解决', cls: 'success' },
      dismissed: { label: '已忽略', cls: 'neutral' }
    };
    var m = map[s] || { label: s, cls: 'neutral' };
    return U.tag(m.label, m.cls);
  }

  function driftSeverityTag(s) {
    var map = {
      normal: { label: '稳定', cls: 'success' },
      warning: { label: '中度波动预警', cls: 'warning' },
      critical: { label: '算法策略剧变告警', cls: 'danger' }
    };
    var m = map[s] || { label: s, cls: 'neutral' };
    return U.tag(m.label, m.cls);
  }

  /* ============================================================
     1. 平台认知镜像 & 引用源分析（monitor-sources）
     ============================================================ */
  G.views['monitor-sources'] = async function (ctx) {
    ensureWb(ctx.workbench);
    var wb = ctx.workbench;
    var runsRes = await G.api.runs({ workbench_id: wb.workbench_id, status: 'succeeded', limit: 20 });
    var runs = runsRes.items || [];
    if (!runs.length) {
      return U.card({
        body: U.empty({
          icon: 'link',
          title: '还没有可分析的成功监测 Run',
          desc: '平台认知镜像基于真实快照的 citations 统计，请先发起一次监测。',
          action: '<a class="btn btn-primary" href="#/monitor-rank">发起监测</a>'
        })
      });
    }

    var runId = ctx.params.run || STATE.sourceRunId || runs[0].run_id;
    STATE.sourceRunId = runId;
    var prof = await G.api.sourceProfile(wb.workbench_id, runId);

    var picker = '<select class="select" id="spRunPicker" style="width:auto;min-width:250px">' +
      runs.map(function (r) {
        return '<option value="' + U.esc(r.run_id) + '"' + (r.run_id === prof.run_id ? ' selected' : '') + '>' +
          shortId(r.run_id) + ' · ' + U.esc(U.fmtTime(r.created_at)) + ' · ' + r.completed_samples + ' 样本</option>';
      }).join('') + '</select>';

    var engCards = (prof.engines || []).map(function (e) {
      var shares = (e.source_shares || []).map(function (s) {
        return U.tag(s.source_type + ' ' + U.fmtNum(s.share) + '%', s.source_type === 'owned' ? 'primary' : 'neutral');
      }).join(' ');
      var doms = (e.top_domains || []).map(function (d) {
        return '<span class="sub">' + U.esc(d.domain) + ' (' + d.count + ')</span>';
      }).join(' · ') || '暂无引用域名';
      return '<div class="a4-panel">' +
        '<div class="a4-sug-head">' +
        U.tag(G.meta.engineLabel(e.engine), 'primary') +
        U.tag(e.engine_role, 'neutral') +
        U.tag('推荐渠道: ' + e.recommended_channel, 'success') +
        '<span class="grow"></span>' +
        '<span class="sub">引用 ' + e.citation_count + ' 次 · 本品命中 ' + e.self_citation_count + ' 次</span>' +
        '</div>' +
        '<div class="grid-3 mt-4" style="gap:var(--sp-3)">' +
        U.kv('平均权威度', U.fmtNum(e.avg_authority, 2)) +
        U.kv('平均结构分', U.fmtNum(e.avg_structure, 2)) +
        U.kv('平均时效(天)', e.avg_freshness_days == null ? '—' : U.fmtNum(e.avg_freshness_days, 1) + ' 天') +
        '</div>' +
        '<div class="mt-3"><span class="sub">信源占比：</span>' + (shares || '<span class="sub">无</span>') + '</div>' +
        '<div class="mt-2"><span class="sub">偏好格式：</span><b>' + U.esc(e.preferred_format) + '</b></div>' +
        '<div class="mt-2"><span class="sub">Top 引用域名：</span>' + doms + '</div>' +
        '<div class="a4-sug-meta mt-3">' + U.esc(e.strategy_note) + '</div>' +
        '</div>';
    }).join('');

    var domRows = (prof.domains || []).map(function (d) {
      return [
        { html: '<span class="strong">' + U.esc(d.domain) + '</span>' },
        { html: U.tag(d.source_type, d.source_type === 'owned' ? 'primary' : 'neutral') },
        { html: '<b class="mono">' + d.citation_count + '</b>', cls: 'num' },
        { html: '<b class="mono">' + d.self_hit_count + '</b>', cls: 'num' },
        { html: U.fmtNum(d.avg_authority, 2), cls: 'num' },
        { html: d.engines.map(function (eg) { return U.tag(G.meta.engineLabel(eg), 'neutral'); }).join(' ') }
      ];
    });

    return '<div class="banner info mb-5">' + U.icon('info', 17) +
      '<div><b>平台认知镜像：</b>基于 run <span class="mono-id">' + U.esc(shortId(prof.run_id)) + '</span>（样本 ' + prof.sample_count + ' 条、真实引用 ' + prof.total_citations + ' 条）反推各 AI 引擎的信源权重偏好，用于指导“对不同引擎喂不同格式与渠道的语料”。严禁触碰内部 retrieval_traces。</div></div>' +
      U.card({
        title: '各引擎信源权重画像与渠道策略',
        sub: 'GET /api/v1/intelligence/source-profile',
        className: 'mb-5',
        tools: picker + U.btn('刷新画像', { size: 'sm', icon: 'refresh', attrs: 'data-sp-refresh' }),
        body: engCards || U.empty({ icon: 'link', title: '暂无引擎引用数据' })
      }) +
      U.card({
        title: 'Top 引用域名与来源分布',
        sub: '统计当前 run 下 citations 实际命中的域名、权威度与本品覆盖率',
        body: domRows.length
          ? U.table(['引用域名/站点', '信源类型', { t: '引用次数', cls: 'num' }, { t: '本品命中', cls: 'num' }, { t: '平均权威度', cls: 'num' }, '覆盖引擎'], domRows, { scroll: true })
          : U.empty({ icon: 'link', title: '该 run 暂无引用域名统计' })
      });
  };

  G.views['monitor-sources'].mount = function () {
    var picker = document.getElementById('spRunPicker');
    if (picker) {
      picker.addEventListener('change', function () {
        STATE.sourceRunId = picker.value;
        location.hash = '#/monitor-sources?run=' + enc(picker.value);
      });
    }
    var ref = document.querySelector('[data-sp-refresh]');
    if (ref) ref.addEventListener('click', function () { G.app.render(); });
  };

  /* ============================================================
     2. 引用链剥离 & 竞品信源缺口分析（sourcepref）
     ============================================================ */
  G.views.sourcepref = async function (ctx) {
    ensureWb(ctx.workbench);
    var wb = ctx.workbench;
    var runsRes = await G.api.runs({ workbench_id: wb.workbench_id, status: 'succeeded', limit: 20 });
    var runs = runsRes.items || [];
    if (!runs.length) {
      return U.card({
        body: U.empty({
          icon: 'layers',
          title: '还没有可剖析的成功监测 Run',
          desc: '引用链剥离基于真实监测快照中的竞品 citations，请先发起监测。',
          action: '<a class="btn btn-primary" href="#/monitor-rank">发起监测</a>'
        })
      });
    }

    var report = STATE.gapReport;
    if (!report) {
      report = await G.api.citationGaps({ workbench_id: wb.workbench_id, run_id: runs[0].run_id });
      STATE.gapReport = report;
    }

    var runPicker = '<select class="select" id="gapRunPicker" style="width:auto;min-width:250px">' +
      runs.map(function (r) {
        return '<option value="' + U.esc(r.run_id) + '"' + (r.run_id === report.run_id ? ' selected' : '') + '>' +
          shortId(r.run_id) + ' · ' + U.esc(U.fmtTime(r.created_at)) + '</option>';
      }).join('') + '</select>';

    var blocks = (report.items || []).map(function (item) {
      var citeRows = (item.competitor_citations || []).map(function (c) {
        return [
          { html: U.tag(G.meta.engineLabel(c.engine), 'neutral') },
          { html: '<span class="strong">' + U.esc(c.brand_name) + '</span>' + (c.rank ? ' #' + c.rank : '') },
          { html: U.tag(c.source_type, 'neutral') },
          { html: '<span class="strong">' + U.esc(c.document_title || '—') + '</span><div class="quote-block mt-1">' + U.esc(c.quote) + '</div>' }
        ];
      });

      var strengthsHtml = (item.competitor_strengths || []).map(function (s) {
        return '<div class="a4-panel">' +
          '<div class="a4-sug-head">' + U.tag(s.dimension, 'primary') + '<span class="sub">' + U.esc(s.why_ai_cited) + '</span></div>' +
          '<div class="quote-block mt-2">' + U.esc(s.evidence_quote) + '</div>' +
          '</div>';
      }).join('');

      var gapsHtml = (item.content_gaps || []).map(function (g) {
        var needFact = g.gap_category === 'need_brand_fact';
        return '<div class="a4-panel">' +
          '<div class="a4-sug-head">' +
          U.tag(g.gap_dimension, needFact ? 'danger' : 'success') +
          U.tag(needFact ? '需补充品牌事实 (need_brand_fact)' : '平台可直接生成 (actionable)', needFact ? 'warning' : 'primary') +
          U.tag('格式: ' + g.suggested_format, 'neutral') +
          U.tag('推荐渠道: ' + g.recommended_channel, 'info') +
          '</div>' +
          '<div class="a4-sug-action mt-2">' + U.esc(g.action_item) + '</div>' +
          '<div class="row gap-2 mt-3">' +
          (needFact
            ? '<a class="btn btn-sm" href="#/library">去品牌资料库补充</a>'
            : '<a class="btn btn-sm btn-primary" href="#/write?question_id=' + enc(item.question_id) + '">一键去循证写作</a>') +
          '</div></div>';
      }).join('');

      return U.card({
        title: '问题：' + item.question,
        sub: '本品最好排名：' + (item.self_best_rank == null ? '未提及' : '第 ' + item.self_best_rank + ' 位') +
          ' · 领先竞品：' + (item.top_competitor || '—') + ' · 模型：' + item.model,
        className: 'mb-5',
        body: '<div class="sec-title">1. 剥离竞品参考信源（Citations）</div>' +
          (citeRows.length ? U.table(['引擎', '领先品牌', '来源类型', '引用原文片段'], citeRows) : '<div class="sub mb-4">该题暂无外部引用记录</div>') +
          '<div class="sec-title mt-5">2. 竞品被 AI 采信的关键维度</div>' + strengthsHtml +
          '<div class="sec-title mt-5">3. 我方内容缺口清单（对照 Brand Facts）</div>' + gapsHtml
      });
    }).join('');

    return '<div class="banner info mb-5">' + U.icon('info', 17) +
      '<div><b>引用链剥离 + 竞品信源缺口分析：</b>严禁触碰引擎内部打分，仅剥离排名前三竞品的真实引用正文（Citations）并对照我方品牌事实库（Ground Truth），生成可直接指导补资料与写稿的缺口清单。</div></div>' +
      U.card({
        title: '缺口分析控制台',
        sub: 'POST /api/v1/intelligence/citation-gaps · 当前已分析 ' + report.analyzed_questions + ' 个高优先级问题',
        className: 'mb-5',
        tools: runPicker + U.btn('重新剥离分析', { size: 'sm', variant: 'primary', icon: 'layers', attrs: 'data-gap-run' }),
        body: '<div class="sub">切换监测 Run 并点击「重新剥离分析」，系统将实时对照当前最新品牌事实库拆解竞品引用优势与我方缺口。</div>'
      }) +
      (blocks || U.card({ body: U.empty({ icon: 'layers', title: '本品已全部排第 1 或暂无竞品引用', desc: '当前 run 未发现显著的竞品信源缺口。' }) }));
  };

  G.views.sourcepref.mount = function (ctx) {
    var wb = ctx.workbench;
    var btn = document.querySelector('[data-gap-run]');
    if (btn) {
      btn.addEventListener('click', async function () {
        var picker = document.getElementById('gapRunPicker');
        btn.disabled = true;
        btn.textContent = '分析中…';
        try {
          STATE.gapReport = await G.api.citationGaps({
            workbench_id: wb.workbench_id,
            run_id: picker ? picker.value : null
          });
          G.app.toast('已完成竞品信源缺口分析');
          G.app.render();
        } catch (e) {
          btn.disabled = false;
          G.app.toast(e.message, 'warn');
        }
      });
    }
  };

  /* ============================================================
     3. 口碑与 AI 幻觉纠偏监测（monitor-sentiment）
     ============================================================ */
  G.views['monitor-sentiment'] = async function (ctx) {
    ensureWb(ctx.workbench);
    var wb = ctx.workbench;
    var results = await Promise.all([
      G.api.runs({ workbench_id: wb.workbench_id, status: 'succeeded', limit: 20 }),
      G.api.hallucinations(wb.workbench_id, { status: STATE.halluStatus || null, limit: 50 })
    ]);
    var runs = results[0].items || [];
    var alertsRes = results[1];
    var alerts = alertsRes.items || [];

    var runPicker = runs.length
      ? '<select class="select" id="halluRunPicker" style="width:auto;min-width:250px">' +
        runs.map(function (r) {
          return '<option value="' + U.esc(r.run_id) + '">' + shortId(r.run_id) + ' · ' + U.esc(U.fmtTime(r.created_at)) + '</option>';
        }).join('') + '</select>'
      : '';

    var seg = U.seg(['全部', 'open', 'drafting', 'resolved', 'dismissed'], STATE.halluStatus || '全部', 'hstatus');

    var cards = alerts.map(function (a) {
      return '<div class="a4-panel">' +
        '<div class="a4-sug-head">' +
        alertTypeTag(a.alert_type) +
        halluStatusTag(a.status) +
        U.tag(G.meta.engineLabel(a.engine), 'neutral') +
        U.tag(G.meta.terminalLabel(a.terminal), 'info') +
        '<span class="grow"></span>' +
        '<span class="sub">快照 <a href="#/snapshot?run=' + enc(a.run_id) + '&sid=' + enc(a.snapshot_id) + '">' + U.esc(shortId(a.snapshot_id)) + '</a></span>' +
        '</div>' +
        '<div class="a4-sug-q mt-3">提问：' + U.esc(a.question) + '</div>' +
        '<div class="quote-block mt-2" style="border-left-color:var(--danger)"><b>AI 回答原文句：</b>' + U.esc(a.answer_sentence) + '</div>' +
        (a.expected_fact
          ? '<div class="quote-block mt-2" style="border-left-color:var(--success)"><b>Ground Truth（最新事实库）：</b>' + U.esc(a.expected_fact) + '</div>'
          : '') +
        '<div class="a4-sug-meta mt-2">告警原因：' + U.esc(a.reason) + '</div>' +
        '<div class="row-wrap gap-2 mt-3">' +
        (a.status !== 'resolved'
          ? U.btn('一键生成并分发至高权威 Top 3 渠道', { size: 'sm', variant: 'primary', icon: 'checkCircle', attrs: 'data-hallu-publish="' + U.esc(a.alert_id) + '"' })
          : '') +
        (a.correction_draft_id
          ? '<a class="btn btn-sm" href="#/write?draft_id=' + enc(a.correction_draft_id) + '">查看纠偏澄清草稿</a>'
          : U.btn('仅生成澄清草稿', { size: 'sm', icon: 'write', attrs: 'data-hallu-correct="' + U.esc(a.alert_id) + '"' })) +
        (a.status !== 'resolved' ? U.btn('标记已解决', { size: 'sm', attrs: 'data-hallu-set="' + U.esc(a.alert_id) + ':resolved"' }) : '') +
        (a.status !== 'dismissed' ? U.btn('忽略', { size: 'sm', attrs: 'data-hallu-set="' + U.esc(a.alert_id) + ':dismissed"' }) : '') +
        '</div></div>';
    }).join('');

    return '<div class="banner info mb-5">' + U.icon('shield', 17) +
      '<div><b>Ground Truth vs AI 幻觉自动比对告警器：</b>逐句扫描 AI 回答中的数字矛盾、否定反转、过时年份与负面风评，并与品牌最新事实库（Ground Truth）碰撞核对。发现冲突后可一键生成带权威出处的澄清稿件，覆盖旧认知。</div></div>' +
      U.card({
        title: 'AI 幻觉与过时事实扫描控制台',
        sub: 'POST /api/v1/intelligence/hallucinations/scan · 共 ' + alertsRes.total + ' 条告警',
        className: 'mb-5',
        tools: runPicker +
          (runs.length ? U.btn('扫描选定 Run 幻觉', { size: 'sm', variant: 'primary', icon: 'search', attrs: 'data-hallu-scan' }) : '') +
          seg,
        body: cards || U.empty({
          icon: 'checkCircle',
          title: '当前筛选下没有 AI 幻觉告警',
          desc: runs.length ? '点击右上角「扫描选定 Run 幻觉」，将自动对照品牌事实库逐句扫描最近回答（也可用真实/人工导入引擎注入过时或错误回答测试纠偏闭环）。' : '请先发起一次监测 Run。'
        })
      });
  };

  G.views['monitor-sentiment'].mount = function (ctx) {
    var wb = ctx.workbench;
    var scanBtn = document.querySelector('[data-hallu-scan]');
    if (scanBtn) {
      scanBtn.addEventListener('click', async function () {
        var picker = document.getElementById('halluRunPicker');
        scanBtn.disabled = true;
        try {
          var res = await G.api.scanHallucinations({
            workbench_id: wb.workbench_id,
            run_id: picker ? picker.value : null
          });
          G.app.toast('扫描完成：检查 ' + res.scanned_snapshots + ' 条快照，新增告警 ' + res.created + ' 条');
          G.app.render();
        } catch (e) {
          scanBtn.disabled = false;
          G.app.toast(e.message, 'warn');
        }
      });
    }
    document.querySelectorAll('[data-hstatus]').forEach(function (b) {
      b.addEventListener('click', function () {
        var v = b.getAttribute('data-hstatus');
        STATE.halluStatus = v === '全部' ? '' : v;
        G.app.render();
      });
    });
    document.querySelectorAll('[data-hallu-publish]').forEach(function (b) {
      b.addEventListener('click', async function () {
        var id = b.getAttribute('data-hallu-publish');
        b.disabled = true;
        try {
          var res = await G.api.publishHallucinationCorrection(id, { top_n: 3 });
          var chNames = (res.publications || []).map(function (p) { return p.channel; }).join('、');
          G.app.toast('已生成最新时间戳澄清稿并分发至：' + (chNames || '推荐高权威渠道'));
          G.app.render();
        } catch (e) {
          b.disabled = false;
          G.app.toast(e.message, 'warn');
        }
      });
    });
    document.querySelectorAll('[data-hallu-correct]').forEach(function (b) {
      b.addEventListener('click', async function () {
        var id = b.getAttribute('data-hallu-correct');
        b.disabled = true;
        try {
          var res = await G.api.correctHallucinationDraft(id, 'hosted_site');
          G.app.toast('已生成辟谣/更新澄清草稿');
          location.hash = '#/write?draft_id=' + enc(res.draft.draft_id);
        } catch (e) {
          b.disabled = false;
          G.app.toast(e.message, 'warn');
        }
      });
    });
    document.querySelectorAll('[data-hallu-set]').forEach(function (b) {
      b.addEventListener('click', async function () {
        var parts = b.getAttribute('data-hallu-set').split(':');
        b.disabled = true;
        try {
          await G.api.updateHallucination(parts[0], parts[1]);
          G.app.toast('告警状态已更新');
          G.app.render();
        } catch (e) {
          b.disabled = false;
          G.app.toast(e.message, 'warn');
        }
      });
    });
  };

  /* ============================================================
     4. 建议效果库 & 算法漂移自动化监测预警（effectlib）
     ============================================================ */
  G.views.effectlib = async function (ctx) {
    ensureWb(ctx.workbench);
    var wb = ctx.workbench;
    var results = await Promise.all([
      G.api.effectLibrary(wb.workbench_id),
      G.api.driftChecks(wb.workbench_id, { limit: 10 }),
      G.api.runs({ workbench_id: wb.workbench_id, status: 'succeeded', limit: 20 }),
      G.api.driftSchedule(wb.workbench_id),
      G.api.questions(wb.workbench_id, { limit: 100, offset: 0 })
    ]);
    var eff = results[0];
    var driftList = results[1];
    var runs = results[2].items || [];
    var sched = results[3];
    var allQs = results[4].items || [];
    STATE.schedEngines = (sched && Array.isArray(sched.engines) && sched.engines.length) ? sched.engines : ['engine_a', 'engine_b'];
    STATE.schedTerminals = (sched && Array.isArray(sched.terminals) && sched.terminals.length) ? sched.terminals : ['web'];
    var benchmarkCount = allQs.filter(function (q) { return Boolean(q.is_benchmark); }).length;

    var effRows = (eff.items || []).map(function (it) {
      var deltaStr = (it.visibility_delta >= 0 ? '+' : '') + U.fmtNum(it.visibility_delta);
      return [
        { html: U.tag(it.channel, 'primary') },
        { html: '<span class="strong">' + U.esc(it.question || '—') + '</span>' },
        { html: U.fmtNum(it.visibility_before) + ' → <b>' + U.fmtNum(it.visibility_after) + '</b>', cls: 'num' },
        { html: '<b class="mono" style="color:' + (it.visibility_delta > 0 ? 'var(--success)' : 'var(--text-2)') + '">' + deltaStr + '</b>', cls: 'num' },
        { html: it.significant ? U.tag('统计学显著', 'success') : U.tag('暂不显著', 'neutral') },
        { html: '<a class="btn btn-sm" href="#/orders?pub=' + enc(it.publication_id) + '">复测对比</a>' }
      ];
    });

    var driftCards = (driftList.items || []).map(function (c) {
      var deltas = (c.engine_deltas || []).map(function (d) {
        return U.tag(
          G.meta.engineLabel(d.engine) + ' Δ' + (d.visibility_delta == null ? '—' : d.visibility_delta) + ' / 域漂移 ' + d.domain_shift_pct + '%',
          d.status === 'critical' ? 'danger' : (d.status === 'warning' ? 'warning' : 'neutral')
        );
      }).join(' ');
      return '<div class="a4-panel">' +
        '<div class="a4-sug-head">' +
        driftSeverityTag(c.severity) +
        '<span class="sub">最大下跌 <b>' + U.fmtNum(c.max_visibility_drop) + '</b> 分 · 最大域名分布漂移 <b>' + U.fmtNum(c.citation_domain_shift) + '%</b></span>' +
        '<span class="grow"></span>' +
        '<span class="sub">' + U.esc(U.fmtTime(c.created_at)) + '</span>' +
        '</div>' +
        '<div class="a4-sug-action mt-2">' + U.esc(c.summary) + '</div>' +
        '<div class="row-wrap gap-2 mt-2">' + deltas + '</div>' +
        (c.alerts && c.alerts.length
          ? '<div class="mt-2">' + c.alerts.map(function (msg) { return '<div class="sub" style="color:var(--danger)">• ' + U.esc(msg) + '</div>'; }).join('') + '</div>'
          : '') +
        '</div>';
    }).join('');

    var schedStatusTag = sched.last_status === 'critical'
      ? U.tag('严重漂移', 'danger')
      : (sched.last_status === 'warning'
        ? U.tag('轻度漂移', 'warning')
        : (sched.last_status === 'ok'
          ? U.tag('最近正常', 'success')
          : (sched.last_status === 'error' ? U.tag('巡检异常', 'danger') : U.tag(sched.last_status || 'idle', 'neutral'))));

    var schedulePanel = '<div class="a4-panel mb-4">' +
      '<div class="a4-sug-head">' +
      '<span class="strong">核心 Benchmark 自动巡检调度（CI/CD）</span>' +
      schedStatusTag +
      '<span class="grow"></span>' +
      '<a class="btn btn-sm" href="#/questions">管理 Benchmark 题库（已勾选 ' + benchmarkCount + ' 题）</a>' +
      '</div>' +
      '<div class="row-wrap gap-3 mt-3" style="align-items:center">' +
      '<label class="row gap-2" style="cursor:pointer"><input type="checkbox" id="benchSchedEnabled"' + (sched.enabled ? ' checked' : '') + ' /><span>启用定时自动巡检</span></label>' +
      '<label class="row gap-2"><span>周期</span><select class="select" id="benchSchedHours">' +
      [
        { h: 6, l: '每 6 小时' },
        { h: 12, l: '每 12 小时' },
        { h: 24, l: '每日一次（24 小时）' },
        { h: 72, l: '每 3 天（72 小时）' },
        { h: 168, l: '每周一次（168 小时）' }
      ].map(function (o) {
        return '<option value="' + o.h + '"' + (Number(sched.interval_hours) === o.h ? ' selected' : '') + '>' + o.l + '</option>';
      }).join('') +
      '</select></label>' +
      '<label class="row gap-2"><span>模式</span><select class="select" id="benchSchedMode">' +
      '<option value="sandbox"' + ((sched.probe_mode || 'sandbox') === 'sandbox' ? ' selected' : '') + '>沙箱 RAG</option>' +
      '<option value="live_web"' + (sched.probe_mode === 'live_web' ? ' selected' : '') + '>DeepSeek 公网联网</option>' +
      '</select></label>' +
      '<span class="sub">引擎：' + U.esc((sched.engines || []).join(', ')) + ' · 每格 ' + U.esc(String(sched.samples || 2)) + ' 采样</span>' +
      U.btn('保存巡检计划', { size: 'sm', attrs: 'data-drift-schedule-save' }) +
      (allQs.length ? U.btn('立即扫描 Benchmark 题库并检测漂移', { size: 'sm', variant: 'primary', icon: 'monitor', attrs: 'data-benchmark-run-now' }) : '') +
      '</div>' +
      '<div class="sub mt-2">' +
      (benchmarkCount ? '当前将使用已标记的 ' + benchmarkCount + ' 道核心 Benchmark 问题；' : '尚未勾选 Benchmark 题，将自动抽样工作台前 ' + Math.min(10, allQs.length) + ' 题；') +
      '上次执行：' + (sched.last_run_at ? U.esc(U.fmtTime(sched.last_run_at)) : '尚未执行') +
      (sched.next_run_at ? ' · 下次计划：' + U.esc(U.fmtTime(sched.next_run_at)) : '') +
      '</div></div>';

    return '<div class="banner info mb-5">' + U.icon('trend', 17) +
      '<div><b>建议效果库 &amp; 算法漂移自动化监测：</b>上半区沉淀经过“发布 → 独立对照复测”检验的真实优化战果；下半区支持固定核心 Benchmark 题库定时自动巡检，持续比对各引擎可见度得分波动与引用域名分布 L1 漂移。</div></div>' +
      U.card({
        title: '建议效果库（真实复测对照沉淀）',
        sub: 'GET /api/v1/intelligence/effect-library · 共 ' + eff.total_records + ' 条对照，显著提升 ' + eff.significant_wins + ' 条，平均 Δ ' + (eff.avg_visibility_delta == null ? '—' : eff.avg_visibility_delta + ' 分'),
        className: 'mb-5',
        body: effRows.length
          ? U.table(['投放渠道', '对应问题', { t: '前后可见度', cls: 'num' }, { t: '提升 Δ', cls: 'num' }, '显著性', '操作'], effRows)
          : U.empty({ icon: 'trend', title: '暂无已完成的复测对照沉淀', desc: '当草稿发布并完成「发稿与复测」后，真实提升幅度会自动沉淀于此（不预填假效果）。' })
      }) +
      U.card({
        title: '算法漂移监测与 Benchmark 自动巡检',
        sub: 'PUT /api/v1/intelligence/drift/schedule · POST /api/v1/intelligence/drift/benchmark-run · 可用成功 run：' + runs.length + ' 次',
        tools: runs.length
          ? U.btn('对比最近两次 Run 漂移', { size: 'sm', icon: 'trend', attrs: 'data-drift-run' })
          : '',
        body: schedulePanel + (driftCards || U.empty({
          icon: 'shield',
          title: '尚未执行过算法漂移巡检',
          desc: allQs.length ? '点击上方「立即扫描 Benchmark 题库并检测漂移」，或启用定时计划自动对比算法波动。' : '请先在问题集中添加问题。'
        }))
      });
  };

  G.views.effectlib.mount = function (ctx) {
    var wb = ctx.workbench;
    var saveBtn = document.querySelector('[data-drift-schedule-save]');
    if (saveBtn) {
      saveBtn.addEventListener('click', async function () {
        var enabledEl = document.getElementById('benchSchedEnabled');
        var hoursEl = document.getElementById('benchSchedHours');
        var modeEl = document.getElementById('benchSchedMode');
        saveBtn.disabled = true;
        try {
          var activeEng = (G.state && G.state.engine && G.state.engine !== 'all')
            ? [G.state.engine]
            : (STATE.schedEngines || ['engine_a', 'engine_b']);
          var activeTerm = (G.state && G.state.terminal && G.state.terminal !== 'all')
            ? [G.state.terminal]
            : (STATE.schedTerminals || ['web']);
          var chosenMode = modeEl ? modeEl.value : 'sandbox';
          var res = await G.api.updateDriftSchedule({
            workbench_id: wb.workbench_id,
            enabled: Boolean(enabledEl && enabledEl.checked),
            interval_hours: Number(hoursEl ? hoursEl.value : 24),
            engines: activeEng,
            terminals: activeTerm,
            samples: chosenMode === 'live_web' ? 1 : 2,
            probe_mode: chosenMode
          });
          G.app.toast(res.enabled ? '已启用自动巡检（' + (res.probe_mode === 'live_web' ? 'DeepSeek 公网' : '沙箱 RAG') + '）：每 ' + res.interval_hours + ' 小时一次' : '已保存巡检计划（未启用定时触发）');
          G.app.render();
        } catch (e) {
          saveBtn.disabled = false;
          G.app.toast(e.message, 'warn');
        }
      });
    }
    var benchBtn = document.querySelector('[data-benchmark-run-now]');
    if (benchBtn) {
      benchBtn.addEventListener('click', async function () {
        benchBtn.disabled = true;
        try {
          var res = await G.api.runBenchmarkDrift({ workbench_id: wb.workbench_id });
          G.app.toast('Benchmark 巡检完成（' + res.question_count + ' 题）：漂移等级 ' + res.drift_check.severity);
          G.app.render();
        } catch (e) {
          benchBtn.disabled = false;
          G.app.toast(e.message, 'warn');
        }
      });
    }
    var btn = document.querySelector('[data-drift-run]');
    if (btn) {
      btn.addEventListener('click', async function () {
        btn.disabled = true;
        try {
          var res = await G.api.runDriftCheck({ workbench_id: wb.workbench_id });
          G.app.toast('漂移巡检完成：状态 ' + res.severity);
          G.app.render();
        } catch (e) {
          btn.disabled = false;
          G.app.toast(e.message, 'warn');
        }
      });
    }
  };
})();
