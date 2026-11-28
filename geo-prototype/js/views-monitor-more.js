/* ============================================================
   views-monitor-more.js — 竞品监测（真实快照聚合，无 mock）
   流程：选 run + 问题 → GET /runs/{id}/snapshots?question_id= 过滤
   （最多 100 条）→ 逐条 GET /snapshots/{id} → 从 recommendations
   聚合每个品牌的 mention / rank / cited。不造假数字。
   ============================================================ */
(function () {
  var G = window.GEO, U = G.ui;

  var VIEW = { wbId: null, runId: null, qid: null };
  var CONCURRENCY = 6;

  function ensureWb(wb) {
    if (VIEW.wbId !== wb.workbench_id) {
      VIEW.wbId = wb.workbench_id;
      VIEW.runId = null;
      VIEW.qid = null;
    }
  }
  function shortId(id) { return id ? String(id).slice(0, 8) : '—'; }

  function aggregate(details) {
    var map = {};
    details.forEach(function (snap) {
      (snap.recommendations || []).forEach(function (r) {
        var b = map[r.brand];
        if (!b) b = map[r.brand] = { name: r.brand, mentions: 0, rankSum: 0, bestRank: null, cited: 0, first: 0 };
        b.mentions += 1;
        b.rankSum += r.rank;
        b.bestRank = b.bestRank == null ? r.rank : Math.min(b.bestRank, r.rank);
        b.cited += r.cited ? 1 : 0;
        b.first += r.rank === 1 ? 1 : 0;
      });
    });
    return Object.keys(map).map(function (k) {
      var b = map[k];
      return {
        name: b.name,
        mentions: b.mentions,
        mentionRate: details.length ? b.mentions / details.length * 100 : 0,
        avgRank: b.mentions ? b.rankSum / b.mentions : null,
        bestRank: b.bestRank,
        first: b.first,
        cited: b.cited,
        citeRate: details.length ? b.cited / details.length * 100 : 0,
        self: !!G.state.selfBrand() && b.name === G.state.selfBrand()
      };
    }).sort(function (a, b) {
      if (b.mentions !== a.mentions) return b.mentions - a.mentions;
      if (a.avgRank == null) return 1;
      if (b.avgRank == null) return -1;
      return a.avgRank - b.avgRank;
    });
  }

  function resultHtml(info) {
    var snapshots = info.snapshots;
    var details = info.details;
    var errors = info.errors;
    var items = snapshots.items || [];

    if (!items.length) {
      return U.card({
        title: '竞品聚合',
        sub: 'run ' + shortId(info.runId) + ' · 问题过滤后 0 条快照',
        body: U.empty({
          icon: 'target',
          title: '该问题在当前 run 下没有快照',
          desc: '换一个 run 或问题，或先发起一次包含该问题的监测。'
        })
      });
    }
    if (!details.length) {
      return U.card({
        title: '竞品聚合',
        body: U.empty({ icon: 'warn', title: '快照详情加载失败', desc: '无法从 GET /snapshots/{id} 读取推荐列表。' })
      });
    }

    var rowsData = aggregate(details);
    var selfRow = rowsData.filter(function (r) { return r.self; })[0];
    var rows = rowsData.map(function (b) {
      return [
        { html: b.self
          ? '<b style="color:var(--primary)">' + U.esc(b.name) + '（本品）</b>'
          : '<span class="strong">' + U.esc(b.name) + '</span>' },
        { html: '<b class="mono">' + b.mentions + '</b>', cls: 'num' },
        { html: U.fmtNum(b.mentionRate) + '%', cls: 'num' },
        { html: b.avgRank == null ? '—' : U.fmtNum(b.avgRank, 2), cls: 'num' },
        { html: b.bestRank == null ? '—' : '第 ' + b.bestRank + ' 位', cls: 'num' },
        { html: '<b class="mono">' + b.first + '</b>', cls: 'num' },
        { html: '<b class="mono">' + b.cited + '</b>', cls: 'num' },
        { html: U.fmtNum(b.citeRate) + '%', cls: 'num' }
      ];
    });

    var truncNote = snapshots.total > items.length
      ? '<div class="banner warn mb-4">' + U.icon('warn', 17) +
        '<div>该问题共有 <b>' + snapshots.total + '</b> 条快照，接口单页上限 100，本次只聚合前 <b>' + items.length + '</b> 条。</div></div>'
      : '';
    var errNote = errors.length
      ? '<div class="banner warn mb-4">' + U.icon('warn', 17) +
        '<div>有 ' + errors.length + ' 条快照详情加载失败（已从聚合中剔除）：' + U.esc(errors[0]) + '</div></div>'
      : '';
    var selfNote = selfRow
      ? '<div class="banner ok mb-4">' + U.icon('checkCircle', 17) +
        '<div>本品「' + U.esc(selfRow.name) + '」在 ' + details.length + ' 条快照中被提及 <b>' + selfRow.mentions +
        '</b> 次（提及率 ' + U.fmtNum(selfRow.mentionRate) + '%），平均排名 <b>' +
        (selfRow.avgRank == null ? '—' : U.fmtNum(selfRow.avgRank, 2)) + '</b>，引用 <b>' + selfRow.cited + '</b> 次。</div></div>'
      : '<div class="banner warn mb-4">' + U.icon('warn', 17) +
        '<div>本品「' + U.esc(G.state.selfBrand() || '未配置') + '」在这 ' + details.length + ' 条快照的推荐列表中均未出现。</div></div>';

    return U.card({
      title: '竞品聚合（recommendations）',
      sub: '问题：' + U.esc(info.question) + ' · 成功读取 ' + details.length + ' / ' + snapshots.total + ' 条快照详情',
      tools: '<span class="sub">run ' + U.esc(info.runId) + '</span>',
      body: truncNote + errNote + selfNote +
        U.table(['品牌', { t: '提及快照', cls: 'num' }, { t: '提及率', cls: 'num' }, { t: '平均排名', cls: 'num' },
          { t: '最好排名', cls: 'num' }, { t: '首位次数', cls: 'num' }, { t: '引用快照', cls: 'num' }, { t: '引用率', cls: 'num' }], rows, { scroll: true }) +
        '<div class="sub mt-3">聚合口径：每条快照的 recommendations 逐条计数；提及率 = 提及快照数 / 成功读取快照数；平均排名取该品牌在快照中的 rank 均值；引用数取 recommendations.cited=true。' +
        ' 数据源：GET /runs/' + U.esc(shortId(info.runId)) + '…/snapshots?question_id=… 与 GET /snapshots/{id}。</div>'
    });
  }

  async function loadDetails(snapshots, container, seq) {
    var items = snapshots.items || [];
    var details = [];
    var errors = [];
    var done = 0;
    var idx = 0;

    container.innerHTML = U.card({
      body: U.skeleton(4) + '<div class="sub mt-4" id="rivalProgress">正在逐条读取快照详情 0 / ' + items.length + ' …</div>'
    });

    async function worker() {
      while (idx < items.length) {
        var my = idx++;
        try {
          var d = await G.api.snapshot(items[my].snapshot_id);
          details.push(d);
        } catch (e) {
          errors.push(items[my].snapshot_id + '：' + e.message);
        }
        done++;
        if (seq !== loadSeq || !document.body.contains(container)) return;
        var p = document.getElementById('rivalProgress');
        if (p) p.textContent = '正在逐条读取快照详情 ' + done + ' / ' + items.length + ' …';
      }
    }
    var workers = [];
    for (var i = 0; i < Math.min(CONCURRENCY, items.length); i++) workers.push(worker());
    await Promise.all(workers);
    if (seq !== loadSeq || !document.body.contains(container)) return;

    container.innerHTML = resultHtml({
      snapshots: snapshots,
      details: details,
      errors: errors,
      runId: VIEW.runId,
      question: items[0] ? items[0].question : ''
    });
    G.app.fillIcons(container);
  }

  var loadSeq = 0;

  G.views = G.views || {};
  G.views['monitor-rivals'] = async function (ctx) {
    ensureWb(ctx.workbench);
    var wb = ctx.workbench;
    var results = await Promise.all([
      G.api.runs({ workbench_id: wb.workbench_id, limit: 30 }),
      G.api.questions(wb.workbench_id, { limit: 100, offset: 0 })
    ]);
    var runs = results[0].items || [];
    var questions = results[1].items || [];

    if (!runs.length) {
      return U.card({
        body: U.empty({
          icon: 'target',
          title: '还没有可对比的 run',
          desc: '竞品监测从真实快照的 recommendations 聚合，需要先发起一次监测。',
          action: '<a class="btn btn-primary" href="#/monitor-rank">发起监测</a>'
        })
      });
    }
    if (!questions.length) {
      return U.card({
        body: U.empty({
          icon: 'search',
          title: '问题集为空',
          desc: '该工作台还没有问题，先在问题集管理创建或导入。',
          action: '<a class="btn btn-primary" href="#/questions">问题集管理</a>'
        })
      });
    }

    var runId = ctx.params.run || VIEW.runId || runs[0].run_id;
    var selectedRun = runs.filter(function (r) { return r.run_id === runId; })[0] || runs[0];
    VIEW.runId = selectedRun.run_id;

    var qid = ctx.params.qid || VIEW.qid;
    var selectedQ = questions.filter(function (q) { return q.question_id === qid; })[0] || questions[0];
    VIEW.qid = selectedQ.question_id;

    var runSelect = '<select class="select" id="rivalRun">' + runs.map(function (r) {
      return '<option value="' + U.esc(r.run_id) + '"' + (r.run_id === selectedRun.run_id ? ' selected' : '') + '>' +
        shortId(r.run_id) + ' · ' + U.esc(r.status) + ' · ' + r.progress + '%</option>';
    }).join('') + '</select>';
    var qSelect = '<select class="select" id="rivalQ" style="min-width:320px">' + questions.map(function (q) {
      return '<option value="' + U.esc(q.question_id) + '"' + (q.question_id === selectedQ.question_id ? ' selected' : '') + '>' +
        U.esc(U.truncate(q.text, 46)) + ' · ' + U.esc(q.intent) + '</option>';
    }).join('') + '</select>';

    return '<div class="banner info mb-5">' + U.icon('info', 17) +
      '<div>工作台：<b>' + U.esc(wb.name) + '</b> · 本品：<b>' + U.esc(wb.self_brand_name || '未配置') +
      '</b>。本页只聚合快照里的 recommendations（mention / rank / cited），没有真实数据时显示空状态。</div></div>' +
      U.card({
        title: '选择 run 与问题',
        sub: '过滤 GET /runs/{id}/snapshots?question_id=… 后逐条读取详情（最多 100 条）',
        className: 'mb-5',
        body: '<div class="list-toolbar">' +
          '<span class="sub">Run</span>' + runSelect +
          '<span class="sub">问题</span>' + qSelect +
          U.btn('重新聚合', { size: 'sm', icon: 'refresh', attrs: 'data-rival-reload' }) +
          '<span class="sub">快照详情并发 ' + CONCURRENCY + ' 条</span>' +
          '</div>'
      }) +
      '<div id="rivalResult"></div>';
  };

  G.views['monitor-rivals'].mount = function (ctx) {
    var runSel = document.getElementById('rivalRun');
    var qSel = document.getElementById('rivalQ');
    var result = document.getElementById('rivalResult');
    if (!result) return;

    function reload() {
      var runId = runSel ? runSel.value : VIEW.runId;
      var qid = qSel ? qSel.value : VIEW.qid;
      VIEW.runId = runId;
      VIEW.qid = qid;
      var target = '#/monitor-rivals?run=' + encodeURIComponent(runId) + '&qid=' + encodeURIComponent(qid);
      if (location.hash === target) G.app.render();
      else location.hash = target;
    }
    if (runSel) runSel.addEventListener('change', reload);
    if (qSel) qSel.addEventListener('change', reload);
    var btn = document.querySelector('[data-rival-reload]');
    if (btn) btn.addEventListener('click', reload);

    var seq = ++loadSeq;
    (async function () {
      try {
        var snapshots = await G.api.runSnapshots(VIEW.runId, { question_id: VIEW.qid, limit: 100 });
        if (seq !== loadSeq || !document.body.contains(result)) return;
        await loadDetails(snapshots, result, seq);
      } catch (e) {
        if (seq !== loadSeq || !document.body.contains(result)) return;
        result.innerHTML = U.card({
          title: '聚合失败',
          body: U.errorBar(e, { retryAttr: 'data-rival-retry' })
        });
        var r = result.querySelector('[data-rival-retry]');
        if (r) r.addEventListener('click', reload);
      }
    })();
  };

  /* ============================================================
     A1 & A1-1：类目入口与自动归类（category-rank）
     ============================================================ */
  var CAT_STATE = {
    wbId: null,
    url: '',
    category: '软件与工具 > 项目协作',
    classification: null
  };

  G.views['category-rank'] = async function (ctx) {
    var wb = ctx.workbench;
    if (CAT_STATE.wbId !== wb.workbench_id) {
      CAT_STATE.wbId = wb.workbench_id;
      CAT_STATE.classification = null;
      CAT_STATE.url = wb.name === '协研台演示工作台' ? 'https://demo.local/xieyantai/' : '';
    }
    var boardPromise = G.api.categoryLeaderboard({ category: CAT_STATE.category, workbench_id: wb.workbench_id });
    var clsPromise = CAT_STATE.classification
      ? Promise.resolve(CAT_STATE.classification)
      : (CAT_STATE.url
        ? G.api.classifySite({ url: CAT_STATE.url, workbench_id: wb.workbench_id })
        : Promise.resolve(null));
    var results = await Promise.all([boardPromise, clsPromise]);
    var board = results[0];
    var cls = results[1];
    CAT_STATE.classification = cls;

    var lbRows = (board.items || []).map(function (it) {
      return [
        { html: it.rank <= 3 ? U.tag('NO.' + it.rank, it.rank === 1 ? 'grad' : 'primary') : '<b class="mono">' + it.rank + '</b>' },
        { html: it.is_self ? '<b style="color:var(--primary)">' + U.esc(it.brand_name) + '（本品）</b>' : '<span class="strong">' + U.esc(it.brand_name) + '</span>' },
        { html: U.tag(it.relation, it.is_self ? 'primary' : 'neutral') },
        { html: '<span class="sub">' + U.esc(it.site_url) + '</span>' },
        { html: '<b class="mono">' + U.fmtNum(it.visibility_score) + '</b> 分', cls: 'num' },
        { html: U.fmtNum(it.mention_rate) + '%', cls: 'num' },
        { html: U.fmtNum(it.top1_rate) + '%', cls: 'num' },
        { html: U.fmtNum(it.top3_rate) + '%', cls: 'num' },
        { html: it.avg_rank == null ? '—' : '第 ' + U.fmtNum(it.avg_rank, 1) + ' 位', cls: 'num' },
        { html: '<a class="btn btn-sm btn-primary" href="' + U.esc(it.diagnosis_entry) + '">进入诊断</a>' }
      ];
    });

    var evRows = cls ? ((cls.category && cls.category.evidence) || []).map(function (ev) {
      return [
        { html: '<span class="strong">' + U.esc(ev.title) + '</span><div class="sub">' + U.esc(ev.document_url) + '</div>' },
        { html: '<div class="quote-block">' + U.esc(ev.quote) + '</div>' }
      ];
    }) : [];

    var compRows = cls ? (cls.competitors || []).map(function (c) {
      return [
        { html: '<span class="strong">' + U.esc(c.brand_name) + '</span>' },
        { html: U.tag(c.relation, c.relation === '直接竞品' ? 'danger' : 'neutral') },
        { html: '<span class="sub">' + U.esc(c.url) + '</span>' },
        { html: U.fmtNum(c.authority, 2), cls: 'num' },
        { html: '<span class="sub">' + U.esc(c.evidence_quote) + '</span>' }
      ];
    }) : [];

    var clsBody = '<div class="form-row">' +
      '<div class="field"><label class="label">目标站点网址</label><input class="input" id="clsUrl" value="' + U.esc(cls ? cls.url : (CAT_STATE.url || '')) + '" placeholder="https://your-brand.com/"></div>' +
      '<div class="field"><label class="label">品牌名称（可人工修改）</label><input class="input" id="clsBrand" value="' + U.esc(cls ? cls.profile.brand_name : (wb.self_brand_name || '')) + '"></div>' +
      '<div class="field"><label class="label">一级类目（附录 C）</label><input class="input" id="clsPrimary" value="' + U.esc(cls ? cls.category.primary : '软件与工具') + '"></div>' +
      '<div class="field"><label class="label">二级类目（附录 C）</label><input class="input" id="clsSecondary" value="' + U.esc(cls ? cls.category.secondary : '项目协作') + '"></div>' +
      '</div>' +
      '<div class="row gap-2 mb-4">' +
      U.btn('抓取网址并自动归类', { size: 'sm', variant: 'primary', icon: 'refresh', attrs: 'data-cls-auto' }) +
      (cls ? U.btn('保存人工修改', { size: 'sm', icon: 'check', attrs: 'data-cls-override' }) : '') +
      (cls ? (cls.modified ? U.tag('已人工修改', 'warning') : U.tag('自动归类 · 置信度 ' + Math.round(cls.category.confidence * 100) + '%', 'success')) : U.tag('请输入网址触发归类', 'neutral')) +
      '</div>' +
      '<div data-cls-err class="mb-4"></div>' +
      (cls
        ? '<div class="grid-2 mb-4" style="gap:var(--sp-4)">' +
          '<div>' +
          U.kv('品牌 / 别名', '<b>' + U.esc(cls.profile.brand_name) + '</b>（' + U.esc((cls.profile.aliases || []).join(' / ')) + '）') +
          U.kv('产品形态', U.esc(cls.profile.product_type)) +
          U.kv('目标人群', U.esc(cls.profile.target_users)) +
          '</div><div>' +
          U.kv('行业类目', U.tag(cls.category.label, 'primary')) +
          U.kv('强监管行业', cls.category.is_regulated ? U.tag('是', 'danger') : U.tag('否', 'neutral')) +
          U.kv('候选问题总数', cls.total_questions + ' 题（4 类意图分组）') +
          '</div></div>' +
          '<div class="sec-title">归类原文依据（Evidence）</div>' +
          U.table(['来源文档', '原文摘录'], evRows) +
          '<div class="sec-title mt-5">竞品归类清单（直接竞品 / 间接竞品 / 替代方案）</div>' +
          (compRows.length ? U.table(['品牌', '关系类型', '网址', { t: '权威度', cls: 'num' }, '归类依据'], compRows) : U.empty({ icon: 'target', title: '暂无竞品记录', desc: '可在品牌资料库录入竞品网址，或在新建工作台时补充竞品。' }))
        : U.empty({ icon: 'search', title: '输入真实网站 URL 并点击「抓取网址并自动归类」', desc: '系统将实时抓取网页文本提取画像、类目依据与竞品关系。' }));

    return '<div class="banner info mb-4">' + U.icon('info', 17) +
      '<div>输入网站域名或文章 URL 实时抽取画像、行业类目及竞品信息；排行榜基于当前工作台最新监测快照（run <span class="mono-id">' + U.esc(shortId(board.run_id)) + '</span>，样本 n=' + board.sample_count + '）实时计算。</div></div>' +
      U.card({
        title: '类目可见度排行榜',
        sub: '当前类目：' + board.category + ' · 基于 run ' + shortId(board.run_id) + '（' + board.sample_count + ' 条快照）',
        className: 'mb-4',
        tools: '<div class="row gap-2">' +
          '<input class="input" id="catInput" style="width:240px" value="' + U.esc(CAT_STATE.category) + '" placeholder="输入类目，如：软件与工具 > 项目协作">' +
          U.btn('查询排行榜', { size: 'sm', variant: 'primary', icon: 'search', attrs: 'data-cat-query' }) +
          '</div>',
        body: lbRows.length
          ? U.table(['排名', '品牌 / 站点', '关系', '站点网址', { t: '可见度得分', cls: 'num' }, { t: '提及率', cls: 'num' }, { t: '首位率', cls: 'num' }, { t: 'TOP3 率', cls: 'num' }, { t: '平均排名', cls: 'num' }, '操作'], lbRows, { scroll: true })
          : U.empty({ icon: 'target', title: '该工作台尚无监测快照数据', desc: '先运行一次监测任务后，类目排行榜会自动展示品牌得分对比。' })
      }) +
      U.card({
        title: '网址自动归类与人工修正',
        sub: '自动匹配行业分类并给出原文依据，支持人工覆盖校正',
        className: 'mb-4',
        body: clsBody
      });
  };

  G.views['category-rank'].mount = function (ctx) {
    var wb = ctx.workbench;
    var qBtn = document.querySelector('[data-cat-query]');
    if (qBtn) {
      qBtn.addEventListener('click', function () {
        var inp = document.getElementById('catInput');
        if (inp && inp.value.trim()) CAT_STATE.category = inp.value.trim();
        G.app.render();
      });
    }
    var autoBtn = document.querySelector('[data-cls-auto]');
    if (autoBtn) {
      autoBtn.addEventListener('click', async function () {
        var urlInp = document.getElementById('clsUrl');
        var nextUrl = urlInp ? urlInp.value.trim() : '';
        if (!nextUrl) {
          G.app.toast('请先输入需要归类的目标站点 URL', 'warn');
          return;
        }
        CAT_STATE.url = nextUrl;
        CAT_STATE.classification = null;
        G.app.render();
      });
    }
    var ovBtn = document.querySelector('[data-cls-override]');
    if (ovBtn) {
      ovBtn.addEventListener('click', async function () {
        var errBox = document.querySelector('[data-cls-err]');
        if (errBox) errBox.innerHTML = '';
        ovBtn.disabled = true;
        try {
          var res = await G.api.classifySite({
            url: document.getElementById('clsUrl').value.trim(),
            workbench_id: wb.workbench_id,
            overrides: {
              brand_name: document.getElementById('clsBrand').value.trim(),
              primary_category: document.getElementById('clsPrimary').value.trim(),
              secondary_category: document.getElementById('clsSecondary').value.trim()
            }
          });
          CAT_STATE.classification = res;
          G.app.toast('归类修改已生效');
          G.app.render();
        } catch (e) {
          ovBtn.disabled = false;
          if (errBox) { errBox.innerHTML = U.errorBar(e); G.app.fillIcons(errBox); }
        }
      });
    }
  };

  /* ============================================================
     真实引擎公网联网探测与人工导入（real-engine）
     ============================================================ */
  var SEARCH_PROVIDERS = [
    { id: 'bocha', label: '博查 Bocha（推荐中文公网）' },
    { id: 'tavily', label: 'Tavily Search' },
    { id: 'serper', label: 'Serper (Google CN)' }
  ];

  var LP_STATE = {
    mode: 'single',
    batchLimit: '3',
    batchIntent: 'all',
    batchTimer: null,
    questions: []
  };

  function stopBatchTimer() {
    if (LP_STATE.batchTimer) {
      clearInterval(LP_STATE.batchTimer);
      LP_STATE.batchTimer = null;
    }
  }

  function filteredBatchQuestions(qs, intent, limitVal) {
    var list = (qs || []).filter(function (q) {
      return !intent || intent === 'all' || q.intent === intent;
    });
    if (limitVal && limitVal !== 'all') {
      var n = Number(limitVal);
      if (n > 0) list = list.slice(0, n);
    }
    return list;
  }

  G.views['real-engine'] = async function (ctx) {
    stopBatchTimer();
    var wb = ctx.workbench;
    var pair = await Promise.all([
      G.api.questions(wb.workbench_id, { limit: 100, offset: 0 }),
      G.api.liveProbeStatus().catch(function () { return null; }),
      G.api.driftSchedule(wb.workbench_id).catch(function () { return null; })
    ]);
    var qs = (pair[0] && pair[0].items) || [];
    LP_STATE.questions = qs;
    var status = pair[1];
    var sched = pair[2];
    var qOpts = qs.map(function (q) {
      return '<option value="' + U.esc(q.question_id) + '">' + U.esc(q.text) + '（' + U.esc(q.intent) + '）</option>';
    }).join('');
    var engOpts = G.meta.engines.map(function (e) {
      return '<option value="' + U.esc(e.id) + '">' + U.esc(e.label) + '</option>';
    }).join('');
    var curProvider = (status && status.web_search_provider) || 'bocha';
    var spOpts = SEARCH_PROVIDERS.map(function (p) {
      return '<option value="' + U.esc(p.id) + '"' + (p.id === curProvider ? ' selected' : '') + '>' + U.esc(p.label) + '</option>';
    }).join('');

    var dsReady = Boolean(status && status.deepseek_configured);
    var wsReady = Boolean(status && status.web_search_configured);
    var statusTools =
      U.tag(dsReady ? 'DeepSeek API 已就绪' : 'DeepSeek 未配置', dsReady ? 'success' : 'danger') +
      U.tag(wsReady ? '联网搜索已就绪（' + curProvider + '）' : '未配置联网搜索 Key', wsReady ? 'success' : 'warning');

    var configHint = (!wsReady)
      ? '<div class="banner warn mb-4">' + U.icon('warn', 16) +
        '<div>当前未检测到 <code>WEB_SEARCH_API_KEY</code>。请在根目录 <code>.env</code> 中补充 <code>WEB_SEARCH_PROVIDER=tavily</code>（或 <code>bocha</code>）与 <code>WEB_SEARCH_API_KEY=你的密钥</code> 并重启服务，即可一键拉取公网实时检索结果交由 DeepSeek 分析。</div></div>'
      : '';

    var plannedChips = (status && Array.isArray(status.providers))
      ? status.providers.filter(function (p) { return p.status === 'planned'; }).map(function (p) {
          return U.tag(p.label + '（预留）', 'neutral');
        }).join(' ')
      : '';

    var modeSwitch = '<div class="row-wrap between gap-3 mb-4">' +
      U.seg([
        { value: 'single', label: '单题即时探测' },
        { value: 'batch', label: '批量问题集探测' }
      ], LP_STATE.mode, 'lp-mode') +
      (plannedChips ? '<div class="row-wrap gap-2" style="align-items:center"><span class="sub">多引擎扩展位：</span>' + plannedChips + '</div>' : '') +
      '</div>';

    var sharedFields =
      '<div class="field"><label class="label">归属引擎维度</label><select class="select" id="lpEngine">' + engOpts + '</select></div>' +
      '<div class="field"><label class="label">采集终端</label><select class="select" id="lpTerminal"><option value="web">Web 网页端</option><option value="app">APP 客户端</option></select></div>' +
      '<div class="field"><label class="label">联网搜索源</label><select class="select" id="lpSearchProvider">' + spOpts + '</select></div>' +
      '<div class="field" style="max-width:120px"><label class="label">检索条数</label><select class="select" id="lpMaxResults"><option value="3">3 条</option><option value="6" selected>6 条</option><option value="8">8 条</option></select></div>';

    var modeBody = '';
    if (LP_STATE.mode === 'batch') {
      var previewList = filteredBatchQuestions(qs, LP_STATE.batchIntent, LP_STATE.batchLimit);
      var intentOpts = ['all', '场景词', '对比词', '品牌词', '通用词'].map(function (it) {
        var lbl = it === 'all' ? '全部意图' : it;
        return '<option value="' + U.esc(it) + '"' + (LP_STATE.batchIntent === it ? ' selected' : '') + '>' + U.esc(lbl) + '</option>';
      }).join('');
      var limitOpts = [
        { v: '3', l: '前 3 题快速验证' },
        { v: '5', l: '前 5 题' },
        { v: '10', l: '前 10 题' },
        { v: 'all', l: '全部问题（共 ' + qs.length + ' 题）' }
      ].map(function (o) {
        return '<option value="' + U.esc(o.v) + '"' + (LP_STATE.batchLimit === o.v ? ' selected' : '') + '>' + U.esc(o.l) + '</option>';
      }).join('');

      var schedHours = Number((sched && sched.interval_hours) || 24);
      var schedFreqOpts = [
        { h: 24, l: '每日一次（每 24 小时）' },
        { h: 168, l: '每周一次（每 168 小时）' },
        { h: 12, l: '每 12 小时' },
        { h: 6, l: '每 6 小时' },
        { h: 72, l: '每 3 天（72 小时）' }
      ].map(function (o) {
        return '<option value="' + o.h + '"' + (schedHours === o.h ? ' selected' : '') + '>' + o.l + '</option>';
      }).join('');
      var schedStatusTag = sched && sched.enabled
        ? U.tag('已启用 · ' + (schedHours === 168 ? '每周' : (schedHours === 24 ? '每日' : '每 ' + schedHours + 'h')) + (sched.probe_mode === 'live_web' ? '公网复测' : '巡检'), 'success')
        : U.tag('未开启自动定时', 'neutral');
      var schedStrip =
        '<div class="a4-panel mt-4">' +
          '<div class="a4-sug-head">' +
            '<span class="strong">每日 / 每周自动定时批量复测</span>' +
            schedStatusTag +
            '<span class="grow"></span>' +
            '<a class="btn btn-sm btn-ghost" href="#/monitor-rank">查看长期排名趋势折线</a>' +
          '</div>' +
          '<div class="row-wrap gap-3 mt-3" style="align-items:center">' +
            '<label class="row gap-2" style="cursor:pointer"><input type="checkbox" id="lpSchedEnabled"' + (sched && sched.enabled ? ' checked' : '') + ' /><span>启用定时自动批量复测（DeepSeek 公网联网）</span></label>' +
            '<label class="row gap-2"><span>复测周期</span><select class="select" id="lpSchedHours">' + schedFreqOpts + '</select></label>' +
            U.btn('保存自动复测计划', { size: 'sm', attrs: 'data-lp-sched-save' }) +
            (qs.length ? U.btn('立即复测 Benchmark 题库', { size: 'sm', attrs: 'data-lp-sched-run' }) : '') +
          '</div>' +
          '<div class="sub mt-2">固定按「问题集管理」勾选的核心 Benchmark 题（若未勾选则自动取前 ' + Math.min(10, qs.length) + ' 题）执行；' +
            '上次执行：' + (sched && sched.last_run_at ? U.esc(U.fmtTime(sched.last_run_at)) : '尚未执行') +
            (sched && sched.next_run_at ? ' · 下次计划：' + U.esc(U.fmtTime(sched.next_run_at)) : '') +
            (sched && sched.last_error ? ' · 上次异常：' + U.esc(U.truncate(sched.last_error, 80)) : '') +
          '</div>' +
          '<div data-lp-sched-result class="mt-3"></div>' +
        '</div>';

      modeBody =
        '<div class="form-row">' +
          '<div class="field"><label class="label">探测题量</label><select class="select" id="lpBatchLimit">' + limitOpts + '</select></div>' +
          '<div class="field"><label class="label">意图筛选</label><select class="select" id="lpBatchIntent">' + intentOpts + '</select></div>' +
          sharedFields +
        '</div>' +
        '<div class="row-wrap between gap-3 mt-2">' +
          '<div class="row gap-3">' +
            U.btn('发起批量联网探测', { variant: 'primary', icon: 'search', attrs: 'data-lp-batch-submit' }) +
            '<span class="sub" id="lpBatchHint">当前将批量探测 <b>' + previewList.length + '</b> 题（单题独立抓取公网信源并汇总指标）</span>' +
          '</div>' +
        '</div>' +
        '<div data-lp-batch-result class="mt-4"></div>' +
        schedStrip;
    } else {
      modeBody =
        '<div class="form-row">' +
          '<div class="field"><label class="label">选择问题</label><select class="select" id="lpQuestion">' + qOpts + '</select></div>' +
          sharedFields +
        '</div>' +
        '<div class="row-wrap between gap-3 mt-2">' +
          '<div class="row gap-2">' + U.btn('发起 DeepSeek 联网探测', { variant: 'primary', icon: 'search', attrs: 'data-lp-submit' }) + '</div>' +
        '</div>' +
        '<div data-lp-result class="mt-4"></div>';
    }

    var liveCard = U.card({
      className: 'mb-4',
      title: 'DeepSeek 公网联网实时探测',
      sub: '调用真实公网搜索引擎抓取最新网页摘要 → 交由 DeepSeek 回答并自动计算排名与可见度快照',
      tools: statusTools,
      body: configHint + modeSwitch + modeBody
    });

    var manualCard = U.card({
      title: '人工导入公网回答（Web / APP）',
      sub: '支持粘贴 DeepSeek、Kimi、豆包、通义千问等公网客户端实际回答并生成快照指标',
      body: '<div class="form-row">' +
        '<div class="field"><label class="label">选择问题</label><select class="select" id="miQuestion">' + qOpts + '</select></div>' +
        '<div class="field"><label class="label">对应引擎</label><select class="select" id="miEngine">' + engOpts + '</select></div>' +
        '<div class="field"><label class="label">采集终端</label><select class="select" id="miTerminal">' +
        '<option value="web">Web 网页端</option><option value="app">APP 客户端</option></select></div>' +
        '<div class="field"><label class="label">来源标识</label><input class="input" id="miProvider" placeholder="如 deepseek-web / kimi-web / doubao-app / qwen-web" value="deepseek-web"></div>' +
        '</div>' +
        '<div class="field"><label class="label">真实引擎原始回答正文（必填）</label>' +
        '<textarea class="textarea" rows="4" id="miAnswer" placeholder="粘贴你在 DeepSeek / Kimi / 豆包 / 通义千问等国内 AI 客户端实际问出的完整回答全文…"></textarea></div>' +
        '<div class="form-row">' +
        '<div class="field"><label class="label">引用链接 URL（可选）</label><input class="input" id="miUrl" placeholder="https://..."></div>' +
        '<div class="field"><label class="label">引用片段摘录（可选）</label><input class="input" id="miQuote" placeholder="AI 回答所引用的原文段落"></div>' +
        '</div>' +
        '<div class="row gap-2 mt-4">' +
        U.btn('导入并生成真实快照', { variant: 'primary', icon: 'upload', attrs: 'data-mi-submit' }) +
        '</div>' +
        '<div data-mi-result class="mt-4"></div>'
    });

    return liveCard + manualCard;
  };

  G.views['real-engine'].mount = function (ctx) {
    var wb = ctx.workbench;
    stopBatchTimer();

    document.querySelectorAll('[data-lp-mode]').forEach(function (mBtn) {
      mBtn.addEventListener('click', function () {
        var next = mBtn.getAttribute('data-lp-mode');
        if (next && next !== LP_STATE.mode) {
          LP_STATE.mode = next;
          G.app.render();
        }
      });
    });

    var limitSel = document.getElementById('lpBatchLimit');
    var intentSel = document.getElementById('lpBatchIntent');
    function updateBatchHint() {
      if (limitSel) LP_STATE.batchLimit = limitSel.value;
      if (intentSel) LP_STATE.batchIntent = intentSel.value;
      var hint = document.getElementById('lpBatchHint');
      if (hint) {
        var list = filteredBatchQuestions(LP_STATE.questions, LP_STATE.batchIntent, LP_STATE.batchLimit);
        hint.innerHTML = '当前将批量探测 <b>' + list.length + '</b> 题（单题独立抓取公网信源并汇总指标）';
      }
    }
    if (limitSel) limitSel.addEventListener('change', updateBatchHint);
    if (intentSel) intentSel.addEventListener('change', updateBatchHint);

    var lpSchedSave = document.querySelector('[data-lp-sched-save]');
    if (lpSchedSave) {
      lpSchedSave.addEventListener('click', async function () {
        var box = document.querySelector('[data-lp-sched-result]');
        var enEl = document.getElementById('lpSchedEnabled');
        var hrEl = document.getElementById('lpSchedHours');
        var engEl = document.getElementById('lpEngine');
        var termEl = document.getElementById('lpTerminal');
        var spEl = document.getElementById('lpSearchProvider');
        var mrEl = document.getElementById('lpMaxResults');
        lpSchedSave.disabled = true;
        try {
          var saved = await G.api.updateDriftSchedule({
            workbench_id: wb.workbench_id,
            enabled: Boolean(enEl && enEl.checked),
            interval_hours: Number(hrEl ? hrEl.value : 24),
            engines: [engEl ? engEl.value : 'engine_a'],
            terminals: [termEl ? termEl.value : 'web'],
            samples: 1,
            probe_mode: 'live_web',
            search_provider: spEl ? spEl.value : null,
            max_results: Number(mrEl ? mrEl.value : 6)
          });
          G.app.toast(saved.enabled ? '已开启公网自动复测：每 ' + saved.interval_hours + ' 小时一次' : '已保存自动复测配置（未开启定时）');
          G.app.render();
        } catch (se) {
          lpSchedSave.disabled = false;
          if (box) { box.innerHTML = U.errorBar(se); G.app.fillIcons(box); }
        }
      });
    }

    var lpSchedRun = document.querySelector('[data-lp-sched-run]');
    if (lpSchedRun) {
      lpSchedRun.addEventListener('click', async function () {
        var box = document.querySelector('[data-lp-sched-result]');
        var engEl = document.getElementById('lpEngine');
        var termEl = document.getElementById('lpTerminal');
        var spEl = document.getElementById('lpSearchProvider');
        var mrEl = document.getElementById('lpMaxResults');
        lpSchedRun.disabled = true;
        if (box) box.innerHTML = '<div class="sub">正在对 Benchmark 题库执行 DeepSeek 公网复测并比对漂移…</div>';
        try {
          var bres = await G.api.runBenchmarkDrift({
            workbench_id: wb.workbench_id,
            engines: [engEl ? engEl.value : 'engine_a'],
            terminals: [termEl ? termEl.value : 'web'],
            samples: 1,
            probe_mode: 'live_web',
            search_provider: spEl ? spEl.value : null,
            max_results: Number(mrEl ? mrEl.value : 6)
          });
          lpSchedRun.disabled = false;
          G.app.toast('Benchmark 公网复测完成（' + bres.question_count + ' 题）');
          if (box) {
            box.innerHTML = '<div class="banner ok">' + U.icon('checkCircle', 17) +
              '<div>复测完成（' + bres.question_count + ' 题）：run <span class="mono-id">' + U.esc(bres.run_id) + '</span> · 漂移等级 <b>' +
              U.esc(bres.drift_check.severity) + '</b> · <a href="#/monitor-rank?run=' + encodeURIComponent(bres.run_id) + '">查看趋势与排名</a></div></div>';
            G.app.fillIcons(box);
          }
        } catch (be) {
          lpSchedRun.disabled = false;
          if (box) { box.innerHTML = U.errorBar(be); G.app.fillIcons(box); }
        }
      });
    }

    var lpBatchBtn = document.querySelector('[data-lp-batch-submit]');
    if (lpBatchBtn) {
      lpBatchBtn.addEventListener('click', async function () {
        var box = document.querySelector('[data-lp-batch-result]');
        var selected = filteredBatchQuestions(LP_STATE.questions, LP_STATE.batchIntent, LP_STATE.batchLimit);
        if (!selected.length) {
          if (box) { box.innerHTML = U.errorBar('当前筛选下没有可探测的问题，请切换意图或先在「问题集管理」新建问题'); G.app.fillIcons(box); }
          return;
        }
        lpBatchBtn.disabled = true;
        if (box) box.innerHTML = '<div class="sub">正在创建批量联网探测任务（共 ' + selected.length + ' 题）…</div>';
        try {
          var created = await G.api.liveProbeBatch({
            workbench_id: wb.workbench_id,
            question_ids: selected.map(function (q) { return q.question_id; }),
            engine: document.getElementById('lpEngine').value,
            terminals: [document.getElementById('lpTerminal').value],
            samples: 1,
            search_provider: document.getElementById('lpSearchProvider').value,
            max_results: Number(document.getElementById('lpMaxResults').value || 6)
          });
          var runId = created.run_id;
          G.app.toast('批量联网探测任务已启动（' + selected.length + ' 题）');

          function renderProgress(runObj) {
            if (!box || !document.body.contains(box)) return;
            var pct = Number(runObj.progress || 0);
            var cls = runObj.status === 'succeeded' ? 'ok' : (runObj.status === 'failed' ? 'warn' : '');
            box.innerHTML =
              '<div class="card" style="padding:14px 16px;background:var(--surface-2,#F7F9FC)">' +
                '<div class="row-wrap between gap-2 mb-2">' +
                  '<div class="strong">批量探测进行中 · run <span class="mono-id">' + U.esc(runId) + '</span></div>' +
                  U.btn('取消任务', { size: 'sm', attrs: 'data-lp-batch-cancel' }) +
                '</div>' +
                U.progressRow(pct, cls) +
                '<div class="sub mt-2">状态：<b>' + U.esc(runObj.status) + '</b> · 已完成 <b>' + (runObj.completed_samples || 0) +
                  ' / ' + (runObj.total_samples || selected.length) + '</b> 题 · 失败 <b>' + (runObj.failed_samples || 0) + '</b></div>' +
              '</div>';
            var cancelBtn = box.querySelector('[data-lp-batch-cancel]');
            if (cancelBtn) {
              cancelBtn.addEventListener('click', async function () {
                cancelBtn.disabled = true;
                try {
                  await G.api.cancelRun(runId);
                  G.app.toast('已发送取消请求');
                } catch (ce) {
                  cancelBtn.disabled = false;
                  G.app.toast('取消失败：' + ce.message, 'warn');
                }
              });
            }
          }

          async function renderFinished(runObj) {
            lpBatchBtn.disabled = false;
            if (!box || !document.body.contains(box)) return;
            var mData = null;
            var sData = null;
            try {
              var extra = await Promise.all([
                runObj.completed_samples > 0 ? G.api.runMetrics(runId, 'all').catch(function () { return null; }) : Promise.resolve(null),
                G.api.runSnapshots(runId, { limit: 100, offset: 0 }).catch(function () { return null; })
              ]);
              mData = extra[0];
              sData = extra[1];
            } catch (_e) { /* handled by nulls */ }

            var metricsMap = (mData && mData.metrics) || {};
            function mVal(k) { return metricsMap[k] && metricsMap[k].value != null ? U.fmtNum(metricsMap[k].value) : '—'; }
            var bannerCls = runObj.status === 'succeeded' ? 'ok' : (runObj.completed_samples > 0 ? 'warn' : 'danger');
            var bannerIcon = runObj.status === 'succeeded' ? 'checkCircle' : 'warn';
            var linksHtml =
              '<a href="#/monitor-rank?run=' + encodeURIComponent(runId) + '">排名监测</a> · ' +
              '<a href="#/monitor-rivals?run=' + encodeURIComponent(runId) + '">竞品聚合</a> · ' +
              '<a href="#/monitor-sources?run=' + encodeURIComponent(runId) + '">引用与镜像</a> · ' +
              '<a href="#/snapshot?run=' + encodeURIComponent(runId) + '">快照中心</a>';

            var snapItems = (sData && sData.items) || [];
            var snapRows = snapItems.map(function (it) {
              var rankTag = it.self_brand_rank != null
                ? U.tag('第 ' + it.self_brand_rank + ' 位', it.self_brand_rank === 1 ? 'success' : 'primary')
                : U.tag('未上榜', 'neutral');
              var citeTag = it.self_brand_cited ? U.tag('已引用', 'success') : '<span class="sub">否</span>';
              return [
                { html: '<span class="strong">' + U.esc(it.question || it.question_id) + '</span>' },
                { html: rankTag, cls: 'num' },
                { html: citeTag },
                { html: '<span class="sub">' + U.esc(U.truncate(it.answer_excerpt || '', 96)) + '</span>' },
                { html: '<a href="#/snapshot?run=' + encodeURIComponent(runId) + '&sid=' + encodeURIComponent(it.snapshot_id) + '">查看快照</a>' }
              ];
            });

            box.innerHTML =
              '<div class="banner ' + bannerCls + '">' + U.icon(bannerIcon, 17) +
                '<div>批量探测结束（' + U.esc(runObj.status) + '）：run <span class="mono-id">' + U.esc(runId) + '</span> · 完成 <b>' +
                  (runObj.completed_samples || 0) + ' / ' + (runObj.total_samples || selected.length) + '</b> 题 · 可见度 <b>' + mVal('visibility_score') +
                  '</b> 分 · 提及率 <b>' + mVal('mention_rate') + '%</b> · 首位率 <b>' + mVal('top1_rate') + '%</b> · TOP3 <b>' + mVal('top3_rate') +
                  '%</b>。<div class="mt-1">' + linksHtml + '</div></div></div>' +
              (snapRows.length
                ? '<div class="mt-3">' + U.table(['探测问题', { t: '本品排名', cls: 'num' }, '是否引用', '回答摘要', '详情'], snapRows, { scroll: true }) + '</div>'
                : '');
            G.app.fillIcons(box);
            if (runObj.status === 'succeeded') {
              G.app.toast('批量 DeepSeek 联网探测完成并已汇总可见度指标');
            }
          }

          renderProgress(created);
          var busy = false;
          LP_STATE.batchTimer = setInterval(async function () {
            if (!box || !document.body.contains(box)) {
              stopBatchTimer();
              return;
            }
            if (busy) return;
            busy = true;
            try {
              var cur = await G.api.run(runId);
              if (cur.status === 'succeeded' || cur.status === 'failed' || cur.status === 'cancelled') {
                stopBatchTimer();
                await renderFinished(cur);
              } else {
                renderProgress(cur);
              }
            } catch (pe) {
              stopBatchTimer();
              lpBatchBtn.disabled = false;
              if (box && document.body.contains(box)) {
                box.innerHTML = U.errorBar(pe);
                G.app.fillIcons(box);
              }
            } finally {
              busy = false;
            }
          }, 2000);
        } catch (e) {
          lpBatchBtn.disabled = false;
          if (box) { box.innerHTML = U.errorBar(e); G.app.fillIcons(box); }
        }
      });
    }

    var lpBtn = document.querySelector('[data-lp-submit]');
    if (lpBtn) {
      lpBtn.addEventListener('click', async function () {
        var box = document.querySelector('[data-lp-result]');
        var qEl = document.getElementById('lpQuestion');
        if (!qEl || !qEl.value) {
          if (box) { box.innerHTML = U.errorBar('请先在「问题集管理」新建至少 1 个问题'); G.app.fillIcons(box); }
          return;
        }
        lpBtn.disabled = true;
        if (box) box.innerHTML = '<div class="sub">正在调用公网搜索并由 DeepSeek 汇总生成回答…</div>';
        try {
          var res = await G.api.liveProbeRun({
            workbench_id: wb.workbench_id,
            question_id: qEl.value,
            engine: document.getElementById('lpEngine').value,
            terminal: document.getElementById('lpTerminal').value,
            search_provider: document.getElementById('lpSearchProvider').value,
            max_results: Number(document.getElementById('lpMaxResults').value || 6)
          });
          lpBtn.disabled = false;
          var vis = res.metrics && res.metrics.visibility_score ? res.metrics.visibility_score.value : '—';
          var recHtml = (res.recommendations || []).length
            ? '<div class="row-wrap gap-2 mt-3">' + res.recommendations.map(function (r) {
                return U.tag('第' + r.rank + '位 ' + r.brand + (r.cited ? ' · 引用' : ''), r.rank === 1 ? 'primary' : 'neutral');
              }).join('') + '</div>'
            : '<div class="sub mt-3">回答中暂未识别出工作台配置品牌。</div>';
          var webRows = (res.web_results || []).map(function (w) {
            return [
              { html: '<span class="mono-id">' + U.esc(w.domain || '—') + '</span>' },
              { html: '<a href="' + U.esc(w.url) + '" target="_blank" rel="noopener">' + U.esc(w.title) + '</a>' },
              { html: '<span class="sub">' + U.esc(U.truncate(w.snippet || '', 120)) + '</span>' }
            ];
          });
          if (box) {
            box.innerHTML = '<div class="banner ok">' + U.icon('checkCircle', 17) +
              '<div>探测完成：run <span class="mono-id">' + U.esc(res.run_id) + '</span> · 搜索源 <b>' + U.esc(res.search_provider) +
              '</b> · 模型 <b>' + U.esc(res.engine_model) + '</b> · 本品可见度得分 <b>' + U.esc(String(vis)) + '</b>。 ' +
              '<a href="#/snapshot?run=' + encodeURIComponent(res.run_id) + '&sid=' + encodeURIComponent(res.snapshot_id) + '">查看快照详情</a></div></div>' +
              recHtml +
              '<div class="a4-draft-body pre-wrap mt-3">' + U.esc(res.answer) + '</div>' +
              (webRows.length ? '<div class="mt-3">' + U.table(['公网域名', '检索网页', '摘要片段'], webRows, { scroll: true }) + '</div>' : '');
            G.app.fillIcons(box);
          }
          G.app.toast('DeepSeek 联网探测完成并已落库计算指标');
        } catch (e) {
          lpBtn.disabled = false;
          if (box) { box.innerHTML = U.errorBar(e); G.app.fillIcons(box); }
        }
      });
    }

    var btn = document.querySelector('[data-mi-submit]');
    if (!btn) return;
    btn.addEventListener('click', async function () {
      var box = document.querySelector('[data-mi-result]');
      btn.disabled = true;
      if (box) box.innerHTML = '<div class="sub">正在导入并计算指标…</div>';
      try {
        var citeUrl = document.getElementById('miUrl').value.trim();
        var citeQuote = document.getElementById('miQuote').value.trim();
        var citations = (citeUrl || citeQuote) ? [{ url: citeUrl || null, quote: citeQuote || null }] : [];
        var res = await G.api.manualImportRun({
          workbench_id: wb.workbench_id,
          question_id: document.getElementById('miQuestion').value,
          engine: document.getElementById('miEngine').value,
          terminal: document.getElementById('miTerminal').value,
          provider_name: document.getElementById('miProvider').value.trim() || 'manual-import',
          answer: document.getElementById('miAnswer').value.trim(),
          citations: citations
        });
        btn.disabled = false;
        var vis = res.metrics && res.metrics.visibility_score ? res.metrics.visibility_score.value : '—';
        if (box) {
          box.innerHTML = '<div class="banner ok">' + U.icon('checkCircle', 17) +
            '<div>导入成功：run <span class="mono-id">' + U.esc(res.run_id) + '</span> · 快照 <span class="mono-id">' + U.esc(res.snapshot_id) +
            '</span> · 模型 <b>' + U.esc(res.engine_model) + '</b> · 本品可见度得分 <b>' + U.esc(String(vis)) + '</b>。 ' +
            '<a href="#/snapshot?run=' + encodeURIComponent(res.run_id) + '&sid=' + encodeURIComponent(res.snapshot_id) + '">查看快照详情</a></div></div>';
          G.app.fillIcons(box);
        }
        G.app.toast('人工导入已生成快照并完成指标统计');
      } catch (e) {
        btn.disabled = false;
        if (box) { box.innerHTML = U.errorBar(e); G.app.fillIcons(box); }
      }
    });
  };
})();