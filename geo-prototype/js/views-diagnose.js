/* ============================================================
   views-diagnose.js — 单次诊断 / 诊断报告 / 内容规划（100% 真实 A4 API）
   - 单次诊断：GET /runs?status=succeeded 选 run → POST /diagnoses；
     支持 #/diagnose?diagnosis_id= 直接展示已有诊断；
     建议状态 PATCH /diagnoses/{id}/suggestions/{sid}；
     改造包下载 GET /diagnoses/{id}/retrofit-package。
   - 诊断报告：GET /diagnoses 列表 + GET /diagnoses/{id} 详情/状态分布/证据。
   - 内容规划：按 suggestion.status 分组 + 改状态 + 去写作。
   不生成任何 mock 指标；无数据一律空态。
   ============================================================ */
(function () {
  var G = window.GEO, U = G.ui, A = G.a4;
  var SUG_STATUSES = ['open', 'adopted', 'done', 'ignored'];

  var VIEW = { wbId: null, runId: null };

  function ensureWb(wb) {
    if (VIEW.wbId !== wb.workbench_id) {
      VIEW.wbId = wb.workbench_id;
      VIEW.runId = null;
    }
  }

  function go(hash) {
    if (location.hash === hash) G.app.render();
    else location.hash = hash;
  }

  function suggestStatusSelect(suggestionId, current, extraAttr) {
    var opts = SUG_STATUSES.map(function (k) {
      return '<option value="' + k + '"' + (k === current ? ' selected' : '') + '>' + U.esc(A.label('sugStatus', k)) + '</option>';
    }).join('');
    return '<select class="select" style="width:auto;min-width:104px" data-sug-status="' + U.esc(suggestionId) + '" ' +
      (extraAttr || '') + ' data-prev="' + U.esc(current) + '">' + opts + '</select>';
  }

  /* ---------- 建议面板（诊断详情复用） ---------- */
  function suggestionPanel(diagnosisId, s, withStatusControl) {
    var writeHref = '#/write?question_id=' + encodeURIComponent(s.question_id) +
      '&diagnosis_id=' + encodeURIComponent(diagnosisId);
    return '<div class="a4-panel">' +
      '<div class="a4-sug-head">' + A.tag('gap', s.gap_type) + A.tag('mode', s.execution_mode) +
      A.tag('sugStatus', s.status) +
      '<span class="sub">建议 <span class="mono-id">' + U.esc(s.suggestion_id) + '</span></span></div>' +
      '<div class="a4-sug-q mt-4">' + U.esc(s.question) + '</div>' +
      '<div class="a4-sug-action">' + U.esc(s.action) + '</div>' +
      '<div class="a4-sug-meta">理由：' + U.esc(s.rationale) + '</div>' +
      '<div class="row-wrap gap-4 mt-4">' +
      '<span class="sub">expected_gain：' + A.gainHtml(s.expected_gain) + '</span>' +
      '<span class="sub">question_id：<span class="mono-id">' + U.esc(s.question_id) + '</span></span>' +
      '<span class="grow"></span>' +
      (withStatusControl ? suggestStatusSelect(s.suggestion_id, s.status) : '') +
      '<a class="btn btn-sm" href="' + writeHref + '">为此问题写作</a>' +
      '</div>' +
      '<div class="mt-4"><div class="label">真实证据（citations / recommendations，' + (s.evidence || []).length + ' 条）</div>' +
      A.evidenceTable(s.evidence) + '</div>' +
      '</div>';
  }

  function diagnosisMeta(d) {
    return '<div class="grid-2" style="gap:var(--sp-3)">' +
      '<div>' + U.kv('诊断状态', U.tag(d.status || 'open', d.status === 'archived' ? 'neutral' : 'primary')) +
      U.kv('最弱一关', A.tag('stage', d.weakest_stage)) +
      U.kv('创建时间', U.esc(U.fmtTime(d.created_at))) + '</div>' +
      '<div>' + U.kv('current_run_id', '<span class="mono-id">' + U.esc(d.current_run_id) + '</span>') +
      U.kv('baseline_run_id', d.baseline_run_id ? '<span class="mono-id">' + U.esc(d.baseline_run_id) + '</span>' : '<span class="sub">无（首个成功 run）</span>') +
      U.kv('diagnosis_id', '<span class="mono-id">' + U.esc(d.diagnosis_id) + '</span>') + '</div>' +
      '</div>';
  }

  function diagnosisResultCard(d) {
    var suggestions = d.suggestions || [];
    var first = suggestions[0];
    var writeHref = first
      ? '#/write?question_id=' + encodeURIComponent(first.question_id) + '&diagnosis_id=' + encodeURIComponent(d.diagnosis_id)
      : '#/write';
    return U.card({
      title: '诊断结果',
      sub: 'GET /diagnoses/{id} · POST /diagnoses 返回体 · 结论与最弱一关由后端程序计算',
      tools: '<a class="btn btn-sm" href="#/library">去资料库</a>' +
        '<a class="btn btn-sm" href="' + writeHref + '">去写作</a>' +
        U.btn('下载改造包', { size: 'sm', variant: 'primary', icon: 'download', attrs: 'data-retrofit="' + U.esc(d.diagnosis_id) + '"' }) +
        '<a class="btn btn-sm btn-ghost" href="#/insight?id=' + encodeURIComponent(d.diagnosis_id) + '">诊断报告</a>',
      body: '<div data-diag-action-err class="mb-4"></div>' +
        '<div class="a4-panel mb-4"><div class="sub mb-4">结论（程序聚合，非 LLM 生成）</div>' +
        '<div class="pre-wrap">' + U.esc(d.conclusion) + '</div></div>' +
        diagnosisMeta(d) +
        '<div class="sub mt-4">下载改造包 GET /diagnoses/{id}/retrofit-package：无内容时接口返回 404，页面会显示真实错误。</div>'
    });
  }

  function runsCard(runs, selected, wb) {
    if (!runs.length) {
      return U.card({
        title: '选择监测 Run',
        body: U.empty({
          icon: 'monitor',
          title: '该工作台还没有 succeeded 状态的 run',
          desc: '诊断必须基于真实的成功监测 run。请先发起一次监测并等待完成。',
          action: '<a class="btn btn-primary" href="#/monitor-rank">发起监测</a>'
        })
      });
    }
    var picker = '<select class="select" id="diagRunPicker" style="width:auto;min-width:260px" title="选择 succeeded 的 run">' +
      runs.map(function (r) {
        return '<option value="' + U.esc(r.run_id) + '"' + (selected && r.run_id === selected.run_id ? ' selected' : '') + '>' +
          U.esc(A.runOptionLabel(r)) + '</option>';
      }).join('') + '</select>';
    var meta = selected
      ? '<div class="row-wrap gap-3 mb-4">' + U.statusTag(selected.status) +
        '<span class="sub">成功 ' + selected.completed_samples + ' / ' + selected.total_samples + ' · 失败 ' + selected.failed_samples + '</span>' +
        '<span class="sub">创建 ' + U.esc(U.fmtTime(selected.created_at)) + '</span></div>' +
        U.kv('run_id', '<span class="mono-id">' + U.esc(selected.run_id) + '</span>') +
        U.kv('语料版本', '<span class="mono-id">' + U.esc(selected.corpus_version_id || '—') + '</span>') +
        U.kv('工作台', U.esc(wb.name))
      : '';
    return U.card({
      title: '选择监测 Run',
      sub: 'GET /runs?workbench_id=…&status=succeeded · 默认最新一条；提交 POST /diagnoses 时 current_run_id 使用此 run',
      tools: picker + U.btn('开始诊断', { size: 'sm', variant: 'primary', icon: 'microscope', attrs: 'data-diag-create' }),
      body: meta +
        '<div data-diag-create-err class="mt-4"></div>' +
        '<div class="sub mt-4">诊断规则：召回率 &lt; 60 → recall；否则引用转化率 &lt; 50 → conversion；否则提及率 ≥ 50 且首位率 &lt; 50 → rank；否则跨引擎差异 ≥ 30 → engine；否则 unknown。建议只来自快照 citations / recommendations 的真实证据。</div>'
    });
  }

  function recentDiagnosesCard(items) {
    if (!items.length) {
      return U.card({
        title: '最近诊断',
        body: U.empty({ icon: 'insight', title: '还没有诊断记录', desc: '选择上方 run 并点击「开始诊断」生成第一条真实诊断。' })
      });
    }
    var rows = items.map(function (d) {
      return [
        { html: A.tag('stage', d.weakest_stage) },
        { html: '<span class="mono-id">' + U.esc(d.current_run_id) + '</span>' },
        { html: U.esc(U.fmtTime(d.created_at)) },
        { html: '<a class="btn btn-sm" href="#/diagnose?diagnosis_id=' + encodeURIComponent(d.diagnosis_id) + '">打开</a>' }
      ];
    });
    return U.card({
      title: '最近诊断',
      sub: 'GET /diagnoses?workbench_id=…&limit=5 · 共 ' + items.length + ' 条',
      body: U.table(['最弱一关', 'current_run_id', '创建时间', '操作'], rows)
    });
  }

  /* ============================================================
     单次诊断
     ============================================================ */
  G.views = G.views || {};
  G.views.diagnose = async function (ctx) {
    ensureWb(ctx.workbench);
    var wb = ctx.workbench;
    var wantedDiagnosis = ctx.params.diagnosis_id || null;
    var wantedRun = ctx.params.run || VIEW.runId || null;

    var results = await Promise.all([
      G.api.runs({ workbench_id: wb.workbench_id, status: 'succeeded', limit: 30 }),
      G.api.diagnoses(wb.workbench_id, { limit: 5 })
    ]);
    var runs = results[0].items || [];
    var recent = results[1].items || [];

    var selected = runs.filter(function (r) { return r.run_id === wantedRun; })[0] || runs[0] || null;
    if (selected) VIEW.runId = selected.run_id;

    var diagnosis = null;
    var diagnosisError = null;
    if (wantedDiagnosis) {
      try {
        diagnosis = await G.api.diagnosis(wantedDiagnosis);
        if (diagnosis.workbench_id !== wb.workbench_id) {
          diagnosis = null;
          diagnosisError = { message: '该诊断不属于当前工作台「' + wb.name + '」。', status: 404 };
        }
      } catch (e) {
        diagnosisError = e;
      }
    }

    var html = '<div class="banner info mb-5">' + U.icon('info', 17) +
      '<div>工作台：<b>' + U.esc(wb.name) + '</b> · 本品：<b>' + U.esc(wb.self_brand_name || '未配置') +
      '</b>。本页只展示 A4 真实诊断数据；succeeded run 共 ' + results[0].total + ' 条（本页取最近 30 条供选择）。</div></div>';

    if (wantedDiagnosis && diagnosisError) {
      html += U.card({
        body: U.empty({
          icon: 'warn',
          title: '诊断不存在（' + (diagnosisError.status || '错误') + '）',
          desc: 'diagnosis_id ' + wantedDiagnosis + ' 不存在或不属于「' + wb.name + '」。' + (diagnosisError.message ? '接口返回：' + diagnosisError.message : ''),
          action: '<a class="btn btn-primary" href="#/diagnose">返回单次诊断</a>'
        })
      });
    }

    if (diagnosis) {
      html += diagnosisResultCard(diagnosis) +
        '<div class="sec-title">改造建议（' + (diagnosis.suggestions || []).length + ' 条）' +
        '<span class="sub" style="font-weight:400">状态变更走 PATCH /diagnoses/{id}/suggestions/{sid}</span></div>' +
        '<div data-diag-sug-err></div>' +
        ((diagnosis.suggestions || []).length
          ? diagnosis.suggestions.map(function (s) { return suggestionPanel(diagnosis.diagnosis_id, s, true); }).join('')
          : U.card({ body: U.empty({ icon: 'insight', title: '本次诊断没有可执行建议', desc: '后端只为有真实引用证据的问题生成建议；没有证据时不生成，页面也不补造。' }) })) +
        '<div class="mt-4"></div>';
    }

    html += '<div class="grid-2-1 mb-5">' + runsCard(runs, selected, wb) + recentDiagnosesCard(recent) + '</div>';

    return html;
  };

  G.views.diagnose.mount = function (ctx) {
    var wb = ctx.workbench;

    var picker = document.getElementById('diagRunPicker');
    if (picker) {
      picker.addEventListener('change', function () {
        VIEW.runId = picker.value;
        go('#/diagnose?run=' + encodeURIComponent(picker.value));
      });
    }

    var create = document.querySelector('[data-diag-create]');
    if (create && picker) {
      create.addEventListener('click', async function () {
        var errBox = document.querySelector('[data-diag-create-err]');
        if (errBox) errBox.innerHTML = '';
        create.disabled = true;
        create.textContent = '正在诊断…';
        try {
          var d = await G.api.createDiagnosis({ workbench_id: wb.workbench_id, current_run_id: picker.value });
          G.app.toast('诊断已生成：最弱一关 ' + A.label('stage', d.weakest_stage) + '，建议 ' + (d.suggestions || []).length + ' 条');
          go('#/diagnose?diagnosis_id=' + encodeURIComponent(d.diagnosis_id));
        } catch (e) {
          create.disabled = false;
          create.textContent = '开始诊断';
          if (errBox) { errBox.innerHTML = U.errorBar(e); G.app.fillIcons(errBox); }
          G.app.toast(e.message, 'warn');
        }
      });
    }

    document.querySelectorAll('[data-retrofit]').forEach(function (btn) {
      btn.addEventListener('click', async function () {
        var id = btn.getAttribute('data-retrofit');
        var errBox = document.querySelector('[data-diag-action-err]');
        if (errBox) errBox.innerHTML = '';
        btn.disabled = true;
        try {
          var r = await G.api.downloadRetrofit(id);
          G.app.toast('改造包已开始下载：' + r.filename + '（' + Math.max(1, Math.round(r.size / 1024)) + ' KB）');
        } catch (e) {
          if (errBox) { errBox.innerHTML = U.errorBar(e); G.app.fillIcons(errBox); }
          G.app.toast('下载失败：' + e.message, 'warn');
        } finally {
          btn.disabled = false;
        }
      });
    });

    document.querySelectorAll('[data-sug-status]').forEach(function (sel) {
      sel.addEventListener('change', async function () {
        var diagnosisId = ctx.params.diagnosis_id;
        if (!diagnosisId) return;
        var suggestionId = sel.getAttribute('data-sug-status');
        var prev = sel.getAttribute('data-prev') || ''
        var errHost = document.querySelector('[data-diag-sug-err]');
        if (errHost) errHost.innerHTML = '';
        sel.disabled = true;
        try {
          await G.api.updateSuggestion(diagnosisId, suggestionId, sel.value);
          G.app.toast('建议状态已更新为「' + A.label('sugStatus', sel.value) + '」');
          G.app.render();
        } catch (e) {
          sel.value = prev;
          sel.disabled = false;
          if (errHost) { errHost.innerHTML = U.errorBar(e); G.app.fillIcons(errHost); }
          G.app.toast('状态更新失败：' + e.message, 'warn');
        }
      });
    });
  };

  /* ============================================================
     诊断报告（列表 + 选中详情）
     ============================================================ */
  G.views.insight = async function (ctx) {
    var wb = ctx.workbench;
    var listRes = await G.api.diagnoses(wb.workbench_id, { limit: 50 });
    var items = listRes.items || [];
    if (!items.length) {
      return U.card({
        body: U.empty({
          icon: 'insight',
          title: '「' + wb.name + '」还没有诊断报告',
          desc: '诊断报告来自真实监测 run 的程序化诊断，不会用演示数字填充。',
          action: '<a class="btn btn-primary" href="#/diagnose">去做第一次诊断</a>'
        })
      });
    }

    var selectedId = ctx.params.id || items[0].diagnosis_id;
    var detail = null;
    var detailErr = null;
    try {
      detail = await G.api.diagnosis(selectedId);
      if (detail.workbench_id !== wb.workbench_id) {
        detail = null;
        detailErr = { message: '该诊断不属于当前工作台。', status: 404 };
      }
    } catch (e) {
      detailErr = e;
    }

    var rows = items.map(function (d) {
      var active = d.diagnosis_id === selectedId;
      return [
        { html: A.tag('stage', d.weakest_stage) },
        { html: '<span class="mono-id">' + U.esc(d.current_run_id) + '</span>' },
        { html: U.esc(U.fmtTime(d.created_at)) },
        { html: '<span class="mono-id">' + U.esc(d.diagnosis_id) + '</span>' },
        { html: (active ? '<span class="tag tag-primary">当前</span>' : '') +
          '<a class="btn btn-sm" href="#/insight?id=' + encodeURIComponent(d.diagnosis_id) + '">查看</a>' }
      ];
    });

    var listCard = U.card({
      title: '诊断列表',
      sub: 'GET /diagnoses?workbench_id=… · 共 ' + listRes.total + ' 条',
      body: U.table(['最弱一关', 'current_run_id', '创建时间', 'diagnosis_id', '操作'], rows, { scroll: true })
    });

    var detailHtml = '';
    if (detailErr) {
      detailHtml = U.card({
        title: '诊断详情',
        body: U.errorBar(detailErr) +
          '<div class="sub mt-4">diagnosis_id ' + U.esc(selectedId) + ' 无法读取。可返回列表第一条重新选择。</div>'
      });
    } else if (detail) {
      var counts = { open: 0, adopted: 0, done: 0, ignored: 0 };
      (detail.suggestions || []).forEach(function (s) {
        counts[s.status] = (counts[s.status] || 0) + 1;
      });
      var dist = SUG_STATUSES.map(function (k) {
        return '<div class="a4-stat"><div class="v">' + counts[k] + '</div><div class="k">' +
          U.esc(A.label('sugStatus', k)) + '</div></div>';
      }).join('');
      var sugHtml = (detail.suggestions || []).length
        ? detail.suggestions.map(function (s) {
          var evCount = (s.evidence || []).length;
          return '<div class="a4-panel">' +
            '<div class="a4-sug-head">' + A.tag('gap', s.gap_type) + A.tag('mode', s.execution_mode) +
            A.tag('sugStatus', s.status) + '<span class="sub">证据 ' + evCount + ' 条</span></div>' +
            '<div class="a4-sug-q mt-4">' + U.esc(s.question) + '</div>' +
            '<div class="a4-sug-action">' + U.esc(s.action) + '</div>' +
            '<div class="sub mt-4">expected_gain：' + A.gainHtml(s.expected_gain) + '</div>' +
            '<details class="mt-4"><summary class="sub">展开真实证据（snapshot / chunk / rank / quote）</summary>' +
            '<div class="mt-4">' + A.evidenceTable(s.evidence) + '</div></details>' +
            '</div>';
        }).join('')
        : U.empty({ icon: 'insight', title: '该诊断没有建议', desc: '后端没有生成带证据的建议。' });

      detailHtml = U.card({
        title: '诊断详情',
        sub: 'GET /diagnoses/' + U.esc(A.shortId(detail.diagnosis_id)) + '… · 选中项',
        tools: '<a class="btn btn-sm btn-primary" href="#/diagnose?diagnosis_id=' + encodeURIComponent(detail.diagnosis_id) + '">在单次诊断中打开</a>' +
          '<a class="btn btn-sm" href="#/content-plan?id=' + encodeURIComponent(detail.diagnosis_id) + '">内容规划</a>',
        body: '<div class="a4-panel mb-4"><div class="sub mb-4">结论</div><div class="pre-wrap">' + U.esc(detail.conclusion) + '</div></div>' +
          diagnosisMeta(detail) +
          '<div class="sec-title">建议状态分布</div>' +
          '<div class="a4-stat-row">' + dist + '</div>' +
          '<div class="sec-title">建议与证据</div>' +
          sugHtml
      });
    }

    return '<div class="banner info mb-5">' + U.icon('info', 17) +
      '<div>工作台：<b>' + U.esc(wb.name) + '</b> · 诊断报告只读取 GET /diagnoses 与 GET /diagnoses/{id} 的真实数据；状态分布按当前诊断的 suggestions 实时计数。</div></div>' +
      '<div class="grid-main-aside mb-5">' + listCard + detailHtml + '</div>' +
      (detail ? U.card({
        title: '数据出处',
        body: U.kv('workbench_id', '<span class="mono-id">' + U.esc(wb.workbench_id) + '</span>') +
          U.kv('diagnosis_id', '<span class="mono-id">' + U.esc(detail.diagnosis_id) + '</span>') +
          U.kv('current_run_id', '<span class="mono-id">' + U.esc(detail.current_run_id) + '</span>') +
          U.kv('baseline_run_id', detail.baseline_run_id ? '<span class="mono-id">' + U.esc(detail.baseline_run_id) + '</span>' : '无') +
          '<div class="sub mt-4">本页不重复造数：列表来自 GET /diagnoses，详情与证据来自 GET /diagnoses/{id}。</div>'
      }) : '');
  };

  /* ============================================================
     内容规划（按建议状态分组）
     ============================================================ */
  G.views['content-plan'] = async function (ctx) {
    var wb = ctx.workbench;
    var listRes = await G.api.diagnoses(wb.workbench_id, { limit: 50 });
    var items = listRes.items || [];
    if (!items.length) {
      return U.card({
        body: U.empty({
          icon: 'calendar',
          title: '还没有诊断，无法生成内容规划',
          desc: '内容规划按诊断建议的 status 分组，不使用任何 mock 选题。',
          action: '<a class="btn btn-primary" href="#/diagnose">去做诊断</a>'
        })
      });
    }

    var selectedId = ctx.params.id || items[0].diagnosis_id;
    var diagnosis = null;
    var detailErr = null;
    try {
      diagnosis = await G.api.diagnosis(selectedId);
      if (diagnosis.workbench_id !== wb.workbench_id) {
        diagnosis = null;
        detailErr = { message: '该诊断不属于当前工作台。', status: 404 };
      }
    } catch (e) {
      detailErr = e;
    }

    var select = '<select class="select" id="planDiagPicker" style="width:auto;min-width:280px" title="选择诊断">' +
      items.map(function (d) {
        return '<option value="' + U.esc(d.diagnosis_id) + '"' + (d.diagnosis_id === selectedId ? ' selected' : '') + '>' +
          U.esc(A.shortId(d.diagnosis_id)) + ' · ' + U.esc(A.label('stage', d.weakest_stage)) + ' · ' + U.esc(U.fmtTime(d.created_at)) +
          '</option>';
      }).join('') + '</select>';

    var suggestionsPreview = (diagnosis && diagnosis.suggestions) || [];
    var firstPreview = suggestionsPreview.filter(function (s) { return s.status === 'open' || s.status === 'adopted'; })[0] || suggestionsPreview[0];
    var firstHref = firstPreview
      ? '#/write?question_id=' + encodeURIComponent(firstPreview.question_id) +
        '&diagnosis_id=' + encodeURIComponent(selectedId)
      : '#/write';

    var header = '<div class="banner info mb-5">' + U.icon('info', 17) +
      '<div>工作台：<b>' + U.esc(wb.name) + '</b> · 内容规划把当前诊断的 suggestions 按 <b>open / adopted / done / ignored</b> 分组；' +
      '<b>expected_gain = null</b> 表示后端暂无建议效果库与历史效果数据，不预估收益，页面也不补造提升数字。</div></div>' +
      U.card({
        title: '选择诊断',
        sub: 'GET /diagnoses?workbench_id=…；可改状态的建议来自 GET /diagnoses/{id}',
        tools: select +
          U.btn('为这些问题写作', { size: 'sm', variant: 'primary', icon: 'write', attrs: 'data-plan-write data-href="' + U.esc(firstHref) + '"' }) +
          '<a class="btn btn-sm btn-ghost" href="#/insight?id=' + encodeURIComponent(selectedId) + '">诊断报告</a>',
        body: '<div data-plan-err class="mt-2"></div>' +
          '<div class="sub">状态变更 PATCH /diagnoses/{id}/suggestions/{sid}；「为这些问题写作」跳转 #/write?question_id=&amp;diagnosis_id=。</div>'
      });

    if (detailErr) {
      return header + '<div class="mt-4"></div>' + U.card({ title: '内容规划', body: U.errorBar(detailErr) });
    }

    var suggestions = diagnosis.suggestions || [];
    var first = suggestions.filter(function (s) { return s.status === 'open' || s.status === 'adopted'; })[0] || suggestions[0];
    var body = '';
    SUG_STATUSES.forEach(function (st) {
      var group = suggestions.filter(function (s) { return s.status === st; });
      body += '<div class="sec-title">' + U.esc(A.label('sugStatus', st)) + '（' + group.length + '）</div>';
      if (!group.length) {
        body += '<div class="sub" style="margin-bottom:var(--sp-4)">该分组暂无建议。</div>';
        return;
      }
      body += group.map(function (s) {
        return '<div class="a4-panel">' +
          '<div class="a4-sug-head">' + A.tag('gap', s.gap_type) + A.tag('mode', s.execution_mode) +
          '<span class="sub">question_id：<span class="mono-id">' + U.esc(s.question_id) + '</span></span></div>' +
          '<div class="a4-sug-q mt-4">' + U.esc(s.question) + '</div>' +
          '<div class="a4-sug-action">' + U.esc(s.action) + '</div>' +
          '<div class="a4-sug-meta">理由：' + U.esc(s.rationale) + '</div>' +
          '<div class="row-wrap gap-4 mt-4">' +
          '<span class="sub">expected_gain：' + A.gainHtml(s.expected_gain) + '</span>' +
          '<span class="grow"></span>' +
          suggestStatusSelect(s.suggestion_id, s.status) +
          '<a class="btn btn-sm" href="#/write?question_id=' + encodeURIComponent(s.question_id) +
          '&diagnosis_id=' + encodeURIComponent(diagnosis.diagnosis_id) + '">为此问题写作</a>' +
          '</div></div>';
      }).join('');
    });

    return header + '<div class="mt-4"></div>' + U.card({
      title: '规划分组',
      sub: '诊断 ' + A.shortId(diagnosis.diagnosis_id) + ' · 最弱一关 ' + A.label('stage', diagnosis.weakest_stage) + ' · 建议 ' + suggestions.length + ' 条',
      tools: first ? '<a class="btn btn-sm btn-primary" href="#/write?question_id=' + encodeURIComponent(first.question_id) +
        '&diagnosis_id=' + encodeURIComponent(diagnosis.diagnosis_id) + '">为这些问题写作</a>' : '',
      body: '<div data-plan-sug-err></div>' + body
    });
  };

  G.views['content-plan'].mount = function (ctx) {
    var picker = document.getElementById('planDiagPicker');
    if (picker) {
      picker.addEventListener('change', function () {
        go('#/content-plan?id=' + encodeURIComponent(picker.value));
      });
    }

    var writeBtn = document.querySelector('[data-plan-write]');
    if (writeBtn) {
      writeBtn.addEventListener('click', function () {
        go(writeBtn.getAttribute('data-href') || '#/write');
      });
    }

    document.querySelectorAll('[data-sug-status]').forEach(function (sel) {
      sel.addEventListener('change', async function () {
        var id = ctx.params.id || (document.getElementById('planDiagPicker') || {}).value;
        if (!id) return;
        var suggestionId = sel.getAttribute('data-sug-status');
        var prev = sel.getAttribute('data-prev') || '';
        var errHost = document.querySelector('[data-plan-sug-err]');
        if (errHost) errHost.innerHTML = '';
        sel.disabled = true;
        try {
          await G.api.updateSuggestion(id, suggestionId, sel.value);
          G.app.toast('建议状态已更新为「' + A.label('sugStatus', sel.value) + '」');
          G.app.render();
        } catch (e) {
          sel.value = prev;
          sel.disabled = false;
          if (errHost) { errHost.innerHTML = U.errorBar(e); G.app.fillIcons(errHost); }
          G.app.toast('状态更新失败：' + e.message, 'warn');
        }
      });
    });
  };
})();