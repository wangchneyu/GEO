/* ============================================================
   views-monitor.js — 排名监测 / 问题集管理（100% 真实 A2 API）
   - 问题：GET/POST /questions、POST /questions/import
   - 发起 run：POST /runs（Idempotency-Key）→ GET /jobs/{id} 轮询，
     支持 POST /jobs/{id}/cancel|retry
   - 排名：只来自 GET /runs/{id}/snapshots，不使用任何 mock 排名
   ============================================================ */
(function () {
  var G = window.GEO, U = G.ui;

  var VIEW = {
    wbId: null,
    intent: '',
    page: 0,
    pageSize: 8,
    runId: null,
    job: null,
    trendDays: 30,
    trendMode: 'all',
    trendMetric: 'visibility'
  };

  function shortId(id) { return id ? String(id).slice(0, 8) : '—'; }

  function ensureWorkbench(wb) {
    if (VIEW.wbId !== wb.workbench_id) {
      VIEW.wbId = wb.workbench_id;
      VIEW.intent = '';
      VIEW.page = 0;
      VIEW.runId = null;
      VIEW.job = null;
    }
  }

  /* ---------- 最近一次 job：跨页面保留（sessionStorage） ---------- */
  var LS_JOB = 'geo.lastJob';
  function saveJob(job) {
    VIEW.job = job;
    try {
      sessionStorage.setItem(LS_JOB, JSON.stringify({
        workbench_id: job.workbench_id,
        job_id: job.job_id,
        run_id: job.run_id
      }));
    } catch (e) { /* ignore */ }
  }
  function clearJob() {
    VIEW.job = null;
    try { sessionStorage.removeItem(LS_JOB); } catch (e) { /* ignore */ }
  }
  function readJobRef(wbId) {
    try {
      var raw = sessionStorage.getItem(LS_JOB);
      if (!raw) return null;
      var ref = JSON.parse(raw);
      if (!ref || ref.workbench_id !== wbId) return null;
      return ref;
    } catch (e) { return null; }
  }

  function idemKey() {
    try {
      if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
    } catch (e) { /* ignore */ }
    return 'a3-' + Date.now() + '-' + Math.random().toString(16).slice(2);
  }

  /* ---------- Job 面板 ---------- */
  function jobPanelHtml(job) {
    var running = job.status === 'pending' || job.status === 'running';
    var failed = job.status === 'failed';
    var links = job.run_id
      ? '<a class="btn btn-sm" href="#/dashboard?run=' + encodeURIComponent(job.run_id) + '">查看指标</a>' +
        '<a class="btn btn-sm" href="#/snapshot?run=' + encodeURIComponent(job.run_id) + '">查看快照</a>' +
        '<a class="btn btn-sm btn-ghost" href="#/aiview?run=' + encodeURIComponent(job.run_id) + '">AI 视角</a>'
      : '';
    return '<div class="job-panel" id="jobPanel">' +
      '<div class="jp-top">' + U.statusTag(job.status) +
      '<b>Job ' + U.esc(shortId(job.job_id)) + '</b>' +
      '<span class="jp-id">' + U.esc(job.job_id) + '</span>' +
      '<span class="grow"></span>' +
      (running ? U.btn('取消任务', { size: 'sm', attrs: 'data-job-cancel="' + U.esc(job.job_id) + '"' }) : '') +
      (failed ? U.btn('重试', { size: 'sm', variant: 'primary', icon: 'refresh', attrs: 'data-job-retry="' + U.esc(job.job_id) + '"' }) : '') +
      links + '</div>' +
      '<div class="mt-4" id="jobBarWrap">' + U.progressRow(job.progress) + '</div>' +
      '<div class="row-wrap gap-4 mt-4" style="font-size:var(--fs-aux);color:var(--text-2)">' +
      '<span>完成 <b id="jobCompleted" class="mono">' + job.completed + '</b> / ' + job.total + '</span>' +
      '<span>失败 <b id="jobFailed" class="mono">' + job.failed + '</b> / ' + job.total + '</span>' +
      '<span>进度 <b id="jobPv" class="mono">' + job.progress + '%</b></span>' +
      '<span class="sub">attempts ' + job.attempts + ' / ' + job.max_attempts + '</span>' +
      (job.run_id ? '<span class="sub">run_id：<span class="mono-id">' + U.esc(job.run_id) + '</span></span>' : '') +
      '</div>' +
      ((job.error_code || job.error_message)
        ? '<div class="jp-err">' + U.esc(job.error_code || 'error') + ' · ' + U.esc(job.error_message || '') + '</div>' : '') +
      '</div>';
  }

  /* ---------- 对话框：发起监测 ---------- */
  function openRunDialog(questions, preselectedId) {
    var checks = questions.map(function (q) {
      var checked = preselectedId ? q.question_id === preselectedId : q.question_id === (questions[0] && questions[0].question_id);
      return '<label class="check"><input type="checkbox" name="qpick" value="' + U.esc(q.question_id) + '"' + (checked ? ' checked' : '') + '>' +
        '<span>' + U.esc(q.text) + ' ' + U.tag(q.intent, 'neutral') + '</span></label>';
    }).join('');
    var body =
      '<div class="field"><label class="label">选择问题（多选，默认第一题）</label>' +
      '<div class="check-grid">' + (checks || '<div class="sub">该工作台没有问题，请先在问题集管理新建。</div>') + '</div>' +
      '<div class="sub mt-2">共 ' + questions.length + ' 个问题可选（接口单页上限 100）。</div></div>' +
      '<div class="form-row">' +
      '<div class="field"><label class="label">AI 引擎（多选）</label><div class="engine-checks">' +
      G.meta.engines.map(function (e) {
        var isV = e.verify;
        return '<label class="check"><input type="checkbox" name="engpick" value="' + U.esc(e.id) + '"' + (isV ? '' : ' checked') + '>' +
          '<span>' + U.esc(e.label) + (isV ? '（仅验证）' : '') + '</span></label>';
      }).join('') + '</div></div>' +
      '<div class="field"><label class="label">终端（多选）</label><div class="engine-checks">' +
      G.meta.terminals.map(function (t) {
        return '<label class="check"><input type="checkbox" name="termpick" value="' + U.esc(t.id) + '" checked><span>' + U.esc(t.label) + '</span></label>';
      }).join('') + '</div></div>' +
      '<div class="field" style="max-width:160px"><label class="label">采样次数（1–10）</label>' +
      '<select class="select" name="samples">' + [1, 2, 3, 4, 5, 6, 7, 8, 9, 10].map(function (n) {
        return '<option value="' + n + '"' + (n === 1 ? ' selected' : '') + '>' + n + '</option>';
      }).join('') + '</select></div>' +
      '</div>' +
      '<div class="banner info">' + U.icon('info', 17) +
      '<div>提交时生成 <b>Idempotency-Key</b>；同一 key 重复提交不会重复执行。提交后本页轮询 job 进度，可取消 / 重试。</div></div>' +
      '<div data-run-err class="mt-4"></div>';

    U.modal({
      title: '发起监测 Run',
      wide: true,
      body: body,
      foot: U.btn('取消', { attrs: 'data-close' }) +
        U.btn('提交监测任务', { variant: 'primary', icon: 'monitor', attrs: 'data-run-submit' }),
      onMount: function (dialog) {
        dialog.querySelector('[data-run-submit]').addEventListener('click', async function () {
          var btn = dialog.querySelector('[data-run-submit]');
          var errBox = dialog.querySelector('[data-run-err]');
          var ids = Array.prototype.map.call(dialog.querySelectorAll('input[name="qpick"]:checked'), function (x) { return x.value; });
          var engines = Array.prototype.map.call(dialog.querySelectorAll('input[name="engpick"]:checked'), function (x) { return x.value; });
          var terminals = Array.prototype.map.call(dialog.querySelectorAll('input[name="termpick"]:checked'), function (x) { return x.value; });
          var samples = +dialog.querySelector('select[name="samples"]').value;

          if (!ids.length) { errBox.innerHTML = U.errorBar('请至少选择 1 个问题'); return; }
          if (!engines.length) { errBox.innerHTML = U.errorBar('请至少选择 1 个引擎'); return; }
          if (!terminals.length) { errBox.innerHTML = U.errorBar('请至少选择 1 个终端'); return; }

          btn.disabled = true;
          errBox.innerHTML = '<div class="sub">正在提交 POST /runs …</div>';
          try {
            var res = await G.api.createRun({
              workbench_id: VIEW.wbId,
              question_ids: ids,
              engines: engines,
              terminals: terminals,
              samples: samples,
              max_attempts: 3
            }, idemKey());
            saveJob({
              job_id: res.job_id,
              run_id: res.run_id,
              workbench_id: VIEW.wbId
            });
            VIEW.runId = res.run_id;
            U.closeModal();
            G.app.toast('监测任务已提交：job ' + shortId(res.job_id) + '（共 ' + res.total_samples + ' 个样本）');
            /* 跳到该 run 的监测详情（rank 页顶部 job 面板持续轮询进度）。 */
            var target = '#/monitor-rank?run=' + encodeURIComponent(res.run_id);
            if (location.hash === target) G.app.render();
            else location.hash = target;
          } catch (e) {
            btn.disabled = false;
            errBox.innerHTML = U.errorBar(e);
            G.app.fillIcons(errBox);
          }
        });
      }
    });
  }

  /* ---------- 对话框：新建问题 ---------- */
  function openQuestionDialog() {
    U.modal({
      title: '新建监控问题',
      body: '<div class="field"><label class="label">问题文本（必填）</label>' +
        '<textarea class="textarea" rows="3" name="qtext" placeholder="例如：大学生做课题用什么工具管理进度"></textarea></div>' +
        '<div class="field"><label class="label">问题意图</label><select class="select" name="qintent">' +
        G.meta.intents.map(function (i) { return '<option value="' + U.esc(i) + '">' + U.esc(i) + '</option>'; }).join('') +
        '</select></div><div data-form-err class="mt-4"></div>',
      foot: U.btn('取消', { attrs: 'data-close' }) + U.btn('创建问题', { variant: 'primary', icon: 'plus', attrs: 'data-q-submit' }),
      onMount: function (dialog) {
        dialog.querySelector('[data-q-submit]').addEventListener('click', async function () {
          var btn = dialog.querySelector('[data-q-submit]');
          var err = dialog.querySelector('[data-form-err]');
          var text = dialog.querySelector('textarea[name="qtext"]').value.trim();
          var intent = dialog.querySelector('select[name="qintent"]').value;
          if (!text) { err.innerHTML = U.errorBar('问题文本不能为空'); return; }
          btn.disabled = true;
          try {
            await G.api.createQuestion(VIEW.wbId, text, intent);
            U.closeModal();
            G.app.toast('问题已创建');
            G.app.render();
          } catch (e) {
            btn.disabled = false;
            err.innerHTML = U.errorBar(e);
            G.app.fillIcons(err);
          }
        });
      }
    });
  }

  /* ---------- 对话框：批量导入 ---------- */
  function openImportDialog() {
    U.modal({
      title: '批量导入问题',
      wide: true,
      body: '<div class="field"><label class="label">文本格式：每行「问题|意图」，意图可省略（使用下方默认意图）</label>' +
        '<textarea class="textarea" rows="8" name="itext" placeholder="大学生做课题用什么工具管理进度|场景词&#10;协研台和竞品B哪个好|对比词"></textarea></div>' +
        '<div class="form-row">' +
        '<div class="field"><label class="label">默认意图（行内未写意图时使用）</label><select class="select" name="idefault">' +
        G.meta.intents.map(function (i) { return '<option value="' + U.esc(i) + '">' + U.esc(i) + '</option>'; }).join('') + '</select></div>' +
        '<div class="field"><label class="label">或上传 JSON 文件</label><input class="input" type="file" name="ifile" accept=".json,application/json">' +
        '<div class="sub mt-1">支持 [{"text":"…","intent":"场景词"}] 或 {"questions":[…]}；文件优先级高于文本。</div></div>' +
        '</div><div data-form-err class="mt-4"></div>',
      foot: U.btn('取消', { attrs: 'data-close' }) + U.btn('开始导入', { variant: 'primary', icon: 'upload', attrs: 'data-i-submit' }),
      onMount: function (dialog) {
        dialog.querySelector('[data-i-submit]').addEventListener('click', async function () {
          var btn = dialog.querySelector('[data-i-submit]');
          var err = dialog.querySelector('[data-form-err]');
          var defIntent = dialog.querySelector('select[name="idefault"]').value;
          var fileInput = dialog.querySelector('input[name="ifile"]');
          var items = [];
          try {
            if (fileInput.files && fileInput.files[0]) {
              var text = await fileInput.files[0].text();
              var parsed = JSON.parse(text);
              var arr = Array.isArray(parsed) ? parsed : (parsed && Array.isArray(parsed.questions) ? parsed.questions : null);
              if (!arr) throw new Error('JSON 必须为数组，或包含 questions 数组');
              items = arr.map(function (x) {
                return { text: String((x && x.text) || '').trim(), intent: (x && x.intent) || defIntent };
              });
            } else {
              var raw = dialog.querySelector('textarea[name="itext"]').value;
              items = raw.split(/\r?\n/).map(function (line) { return line.trim(); }).filter(Boolean).map(function (line) {
                var seg = line.split('|');
                var text = (seg[0] || '').trim();
                var intent = (seg[1] || '').trim() || defIntent;
                return { text: text, intent: intent };
              });
            }
          } catch (e) {
            err.innerHTML = U.errorBar('解析失败：' + e.message);
            return;
          }
          items = items.filter(function (x) { return x.text; });
          if (!items.length) { err.innerHTML = U.errorBar('没有可导入的问题'); return; }
          var bad = items.filter(function (x) { return G.meta.intents.indexOf(x.intent) < 0; });
          if (bad.length) { err.innerHTML = U.errorBar('存在非法意图：' + bad[0].intent + '（限 ' + G.meta.intents.join('/') + '）'); return; }
          btn.disabled = true;
          err.innerHTML = '<div class="sub">正在导入 ' + items.length + ' 条…</div>';
          try {
            var res = await G.api.importQuestions(VIEW.wbId, items);
            U.closeModal();
            G.app.toast('导入完成：新增 ' + res.created + '，跳过重复 ' + res.skipped + '，共 ' + res.total);
            G.app.render();
          } catch (e) {
            btn.disabled = false;
            err.innerHTML = U.errorBar(e);
            G.app.fillIcons(err);
          }
        });
      }
    });
  }

  /* ---------- 问题表 ---------- */
  function bindBenchmarkButtons() {
    document.querySelectorAll('[data-q-bench]').forEach(function (b) {
      b.addEventListener('click', async function () {
        var parts = b.getAttribute('data-q-bench').split(':');
        var qid = parts[0];
        var nextVal = parts[1] === '1';
        b.disabled = true;
        try {
          await G.api.setQuestionBenchmark(qid, nextVal);
          G.app.toast(nextVal ? '已加入核心 Benchmark 巡检题库' : '已移出 Benchmark 题库');
          G.app.render();
        } catch (e) {
          b.disabled = false;
          G.app.toast(e.message, 'warn');
        }
      });
    });
  }

  function questionsCard(wb, qs, runs) {
    var total = qs.total || 0;
    var pageCount = Math.max(1, Math.ceil(total / VIEW.pageSize));
    var rows = (qs.items || []).map(function (q) {
      var isBench = Boolean(q.is_benchmark);
      return [
        { html: '<span class="strong">' + U.esc(q.text) + '</span><div class="sub mono-id">' + U.esc(q.question_id) + '</div>' },
        { html: U.tag(q.intent, 'primary') },
        { html: '<div class="row gap-2" style="align-items:center">' +
          (isBench ? U.tag('核心 Benchmark', 'success') : U.tag('常规', 'neutral')) +
          U.btn(isBench ? '移出' : '设为核心题', { size: 'sm', attrs: 'data-q-bench="' + U.esc(q.question_id) + ':' + (isBench ? '0' : '1') + '"' }) +
          '</div>' },
        { html: U.esc(U.fmtTime(q.created_at)) },
        { html: U.btn('发起监测', { size: 'sm', attrs: 'data-run-q="' + U.esc(q.question_id) + '"' }) }
      ];
    });
    var seg = U.seg(['全部'].concat(G.meta.intents), VIEW.intent || '全部', 'qintent');
    return U.card({
      title: '基准问题集',
      sub: '共 ' + total + ' 题 · 第 ' + (VIEW.page + 1) + ' / ' + pageCount + ' 页',
      tools: '<div class="row gap-2">' + seg + '</div>',
      body: U.table(['问题', '意图', 'Benchmark 题库', '创建时间', '操作'], rows, { scroll: true }) +
        '<div class="pager">' +
        '<span class="pg-info">每页 ' + VIEW.pageSize + ' 题</span>' +
        U.btn('上一页', { size: 'sm', attrs: 'data-q-page="prev"' + (VIEW.page <= 0 ? ' disabled' : '') }) +
        U.btn('下一页', { size: 'sm', attrs: 'data-q-page="next"' + (VIEW.page >= pageCount - 1 ? ' disabled' : '') }) +
        '</div>' +
        '<div class="row gap-2 mt-4">' +
        U.btn('新建问题', { size: 'sm', icon: 'plus', attrs: 'data-q-new' }) +
        U.btn('批量导入', { size: 'sm', icon: 'upload', attrs: 'data-q-import' }) +
        U.btn('发起监测', { size: 'sm', variant: 'primary', icon: 'monitor', attrs: 'data-run-open' }) +
        '</div>'
    });
  }

  function runsCard(runs, selected, snapshots) {
    if (!runs.length) {
      return U.card({
        title: 'Run 与排名',
        body: U.empty({ icon: 'monitor', title: '该工作台还没有 run', desc: '发起监测后，这里会列出真实 run，并从快照读取本品排名。' })
      });
    }
    var picker = '<select class="select" id="rankRunPicker" title="切换 run">' +
      runs.map(function (r) {
        return '<option value="' + U.esc(r.run_id) + '"' + (selected && r.run_id === selected.run_id ? ' selected' : '') + '>' +
          shortId(r.run_id) + ' · ' + U.esc(r.status) + ' · ' + r.progress + '%</option>';
      }).join('') + '</select>';
    var run = selected;
    var snapTotal = snapshots && !snapshots.error ? snapshots.total : null;
    return U.card({
      title: 'Run 概览',
      sub: '最近 ' + runs.length + ' 条监测记录',
      tools: picker + U.btn('刷新', { size: 'sm', icon: 'refresh', attrs: 'data-rank-refresh' }),
      body: run
        ? '<div class="row gap-3 mb-3">' + U.statusTag(run.status) +
          '<span class="sub">进度 ' + run.progress + '% · 成功 ' + run.completed_samples + ' / ' + run.total_samples + ' · 失败 ' + run.failed_samples + '</span></div>' +
          ((run.status === 'pending' || run.status === 'running') ? U.progressRow(run.progress) : '') +
          '<div class="mt-3">' +
          U.kv('run_id', '<span class="mono-id">' + U.esc(shortId(run.run_id)) + '</span>') +
          U.kv('创建时间', U.fmtTime(run.created_at)) +
          U.kv('快照总数', snapTotal == null ? '—' : String(snapTotal)) +
          '</div>' +
          '<div class="row gap-2 mt-4">' +
          '<a class="btn btn-sm" href="#/dashboard?run=' + encodeURIComponent(run.run_id) + '">查看指标</a>' +
          '<a class="btn btn-sm" href="#/snapshot?run=' + encodeURIComponent(run.run_id) + '">快照中心</a>' +
          '</div>'
        : U.empty({ icon: 'monitor', title: '暂无 run' })
    });
  }

  function rankCard(selected, snapshots) {
    if (!selected) {
      return U.card({ title: '本品排名（快照）', body: U.empty({ icon: 'monitor', title: '尚无 run', desc: '请先发起监测。' }) });
    }
    if (snapshots && snapshots.error) {
      return U.card({
        title: '本品排名（快照）',
        sub: 'run ' + shortId(selected.run_id),
        body: U.errorBar(snapshots.error)
      });
    }
    var items = (snapshots && snapshots.items) || [];
    if (!items.length) {
      return U.card({
        title: '本品排名（快照）',
        sub: 'run ' + shortId(selected.run_id) + ' · GET /runs/{id}/snapshots',
        body: U.empty({
          icon: 'search',
          title: '该 run 暂无匹配快照',
          desc: '可能是 run 尚未产生快照，或顶栏引擎/终端筛选过窄。'
        })
      });
    }
    var rows = items.map(function (s) {
      var rank = s.self_brand_rank == null ? U.tag('未提及', 'neutral') : '<b class="mono">第 ' + s.self_brand_rank + ' 位</b>';
      return [
        { html: '<span class="strong">' + U.esc(s.question) + '</span><div class="sub mono-id">' + U.esc(s.question_id) + '</div>' },
        { html: U.tag(G.meta.engineLabel(s.engine), s.engine === 'engine_v' ? 'primary' : 'neutral') },
        { html: U.tag(G.meta.terminalLabel(s.terminal), 'info') },
        { html: '#' + s.sample_index, cls: 'num' },
        { html: rank },
        { html: s.self_brand_cited ? U.tag('带引用', 'success') : U.tag('无引用', 'neutral') },
        { html: '<span class="sub">' + U.esc(U.truncate(s.answer_excerpt, 90)) + '</span>' },
        { html: U.btn('快照', { size: 'sm', attrs: 'data-snap-go="' + U.esc(s.snapshot_id) + '"' }) }
      ];
    });
    var filterNote = [];
    if (G.state.engine !== 'all') filterNote.push('引擎 ' + G.meta.engineLabel(G.state.engine));
    if (G.state.terminal !== 'all') filterNote.push('终端 ' + G.meta.terminalLabel(G.state.terminal));
    return U.card({
      title: '本品排名（快照）',
      sub: 'run ' + shortId(selected.run_id) + ' · ' + (filterNote.length ? '筛选：' + filterNote.join(' / ') : '全部引擎 × 终端') +
        ' · 共 ' + snapshots.total + ' 条，展示 ' + items.length + ' 条',
      tools: '<a class="btn btn-sm btn-ghost" href="#/snapshot?run=' + encodeURIComponent(selected.run_id) + '">进入快照中心</a>',
      body: U.table(['问题', '引擎', '终端', { t: '采样', cls: 'num' }, '本品排名', '引用', '回答摘录', '操作'], rows, { scroll: true }) +
        (snapshots.total > items.length ? '<div class="sub mt-2">已展示前 ' + items.length + ' 条快照。</div>' : '')
    });
  }

  function trendCard(trend) {
    var C = G.charts;
    var points = (trend && trend.points) || [];
    var modeOpts = [
      { v: 'all', l: '全部口径' },
      { v: 'live_web', l: '仅公网联网' },
      { v: 'sandbox', l: '仅沙箱复测' }
    ].map(function (o) {
      return '<option value="' + o.v + '"' + (VIEW.trendMode === o.v ? ' selected' : '') + '>' + o.l + '</option>';
    }).join('');
    var dayOpts = [
      { v: 7, l: '近 7 天' },
      { v: 30, l: '近 30 天' },
      { v: 90, l: '近 90 天' }
    ].map(function (o) {
      return '<option value="' + o.v + '"' + (Number(VIEW.trendDays) === o.v ? ' selected' : '') + '>' + o.l + '</option>';
    }).join('');
    var tools =
      '<div class="row-wrap gap-2">' +
        '<select class="select" id="trendModePicker" style="width:128px">' + modeOpts + '</select>' +
        '<select class="select" id="trendDaysPicker" style="width:108px">' + dayOpts + '</select>' +
        U.seg([
          { value: 'visibility', label: '可见度 & 提及率' },
          { value: 'rank', label: '平均排名位次' }
        ], VIEW.trendMetric, 'trend-metric') +
      '</div>';

    var subText = trend
      ? U.esc(trend.brand_name) + ' · 维度 ' + U.esc(trend.dimension) + ' · 共 ' + points.length + ' 次有效采样'
      : '暂无趋势数据';
    var summaryHtml = '';
    if (points.length) {
      var deltaStr = trend.visibility_delta == null
        ? '—'
        : ((trend.visibility_delta >= 0 ? '+' : '') + U.fmtNum(trend.visibility_delta, 1) + ' 分');
      summaryHtml =
        '<div class="row-wrap gap-3 mb-3">' +
          '<span class="sub">最新可见度：<b class="mono">' + (trend.latest_visibility != null ? U.fmtNum(trend.latest_visibility, 1) : '—') + '</b> 分</span>' +
          '<span class="sub">较上次变化：<b class="mono">' + U.esc(deltaStr) + '</b></span>' +
          '<span class="sub">最新提及率：<b class="mono">' + (trend.latest_mention_rate != null ? U.fmtNum(trend.latest_mention_rate, 1) + '%' : '—') + '</b></span>' +
          '<span class="sub">最新平均排名：<b class="mono">' + (trend.latest_avg_rank != null ? '第 ' + U.fmtNum(trend.latest_avg_rank, 2) + ' 位' : '—') + '</b></span>' +
        '</div>';
    }

    var bodyHtml = '';
    if (points.length < 2) {
      bodyHtml = summaryHtml + U.empty({
        icon: 'trend',
        title: '趋势折线至少需要 2 次采样',
        desc: '当前筛选下共有 ' + points.length + ' 次监测；可在「真实引擎采集」配置每日/每周自动定时批量复测，形成长期排名波动曲线。',
        action: '<a class="btn btn-sm" href="#/real-engine">前往配置自动复测</a>'
      });
    } else if (VIEW.trendMetric === 'rank') {
      var rankedPts = points.filter(function (p) { return p.avg_rank != null; });
      if (rankedPts.length < 2) {
        bodyHtml = summaryHtml + U.empty({
          icon: 'trend',
          title: '含有效排名的样本不足 2 次',
          desc: '至少需要 2 次监测中有本品上榜排位，才能绘制平均排名变化折线。'
        });
      } else {
        var rLabels = rankedPts.map(function (p) { return p.label + (p.probe_mode === 'live_web' ? '·公网' : ''); });
        bodyHtml = summaryHtml +
          C.line({
            size: 'sm',
            labels: rLabels,
            yMin: 1,
            legend: true,
            series: [{ name: '平均推荐位次（越小越靠前）', color: 'var(--warning)', data: rankedPts.map(function (p) { return p.avg_rank; }) }]
          }) +
          '<div class="sub mt-2">注：纵轴为品牌每次上榜推荐位次均值（第 1 位最优）。</div>';
      }
    } else {
      var labels = points.map(function (p) { return p.label + (p.probe_mode === 'live_web' ? '·公网' : ''); });
      bodyHtml = summaryHtml +
        C.line({
          size: 'sm',
          area: true,
          exactRange: true,
          yMin: 0,
          yMax: 100,
          labels: labels,
          legend: true,
          series: [
            { name: 'AI 可见度得分', color: 'var(--primary)', data: points.map(function (p) { return p.visibility_score != null ? p.visibility_score : 0; }) },
            { name: '品牌提及率(%)', color: 'var(--success)', data: points.map(function (p) { return p.mention_rate != null ? p.mention_rate : 0; }) },
            { name: 'TOP3 推荐率(%)', color: '#7B61FF', data: points.map(function (p) { return p.top3_rate != null ? p.top3_rate : 0; }) }
          ]
        });
    }

    return U.card({
      className: 'mb-4',
      title: '长期排名与可见度趋势折线',
      sub: subText,
      tools: tools,
      body: bodyHtml
    });
  }

  /* ---------- 排名监测 ---------- */
  G.views = G.views || {};
  G.views['monitor-rank'] = async function (ctx) {
    ensureWorkbench(ctx.workbench);
    var wb = ctx.workbench;
    var offset = VIEW.page * VIEW.pageSize;

    var results = await Promise.all([
      G.api.questions(wb.workbench_id, { intent: VIEW.intent || null, limit: VIEW.pageSize, offset: offset }),
      G.api.questions(wb.workbench_id, { limit: 100, offset: 0 }),
      G.api.runs({ workbench_id: wb.workbench_id, limit: 20 }),
      G.api.runTrend(wb.workbench_id, {
        dimension: G.state.metricDimension(),
        days: VIEW.trendDays,
        probe_mode: VIEW.trendMode,
        limit: 30
      }).catch(function () { return null; })
    ]);
    var qs = results[0];
    var allQs = results[1];
    var runsRes = results[2];
    var trend = results[3];
    var runs = runsRes.items || [];
    var wantedRun = ctx.params.run || VIEW.runId;
    var invalidRunId = null;
    /* 深链/持久化 run 可能已不在最近 20 条内：按 id 补取，避免静默切到别的 run。 */
    if (wantedRun && !runs.some(function (r) { return r.run_id === wantedRun; })) {
      try {
        var one = await G.api.run(wantedRun);
        if (one.workbench_id === wb.workbench_id) runs = [one].concat(runs);
        else if (ctx.params.run) invalidRunId = ctx.params.run;
      } catch (e) {
        if (ctx.params.run && e.status === 404) invalidRunId = ctx.params.run;
        else if (!ctx.params.run) { /* 持久化的旧 run 失效时回退最近一条 */ }
        else throw e;
      }
    }
    if (invalidRunId) {
      return U.card({
        body: U.empty({
          icon: 'warn',
          title: 'Run 不存在（404）',
          desc: 'run_id ' + invalidRunId + ' 不存在或不属于「' + wb.name + '」。本页不会自动切换到其他 run。',
          action: '<a class="btn btn-primary" href="#/monitor-rank">返回最新 run</a>'
        })
      });
    }

    if (VIEW.page > 0 && offset >= qs.total) {
      VIEW.page = 0;
      qs = await G.api.questions(wb.workbench_id, { intent: VIEW.intent || null, limit: VIEW.pageSize, offset: 0 });
    }

    var runSel = wantedRun || (runs[0] && runs[0].run_id);
    var selected = runs.filter(function (r) { return r.run_id === runSel; })[0] || runs[0] || null;
    if (selected) VIEW.runId = selected.run_id;

    var snapshots = null;
    if (selected) {
      snapshots = await G.api.runSnapshots(selected.run_id, {
        engine: G.state.engineParam(),
        terminal: G.state.terminalParam(),
        limit: 100
      }).then(function (d) { return d; }, function (e) { return { error: e }; });
    }

    /* 最近 job 面板 */
    var job = null;
    var ref = readJobRef(wb.workbench_id);
    if (ref) {
      job = await G.api.job(ref.job_id).then(
        function (d) { return d; },
        function (e) { if (e.status === 404) clearJob(); return null; }
      );
      if (job) saveJob(job);
    }

    var jobBar = job
      ? U.card({
          className: 'mb-4',
          title: '监测任务进度',
          tools: U.btn('发起监测', { variant: 'primary', size: 'sm', icon: 'monitor', attrs: 'data-run-open' }) +
            U.btn('新建问题', { size: 'sm', icon: 'plus', attrs: 'data-q-new' }) +
            U.btn('批量导入', { size: 'sm', icon: 'upload', attrs: 'data-q-import' }),
          body: jobPanelHtml(job)
        })
      : '<div class="card dash-run-bar mb-4"><div class="dash-bar-row">' +
          '<div class="dash-bar-left"><span class="dash-bar-title">监测与题库</span>' +
          '<span class="dash-bar-chips"><span class="dash-bar-chip">' + U.esc(wb.name) + '</span>' +
          '<span class="dash-bar-chip">本品：' + U.esc(wb.self_brand_name || '未配置') + '</span>' +
          '<span class="dash-bar-chip">共 ' + wb.question_count + ' 题</span></span></div>' +
          '<div class="dash-bar-actions">' +
            U.btn('发起监测', { variant: 'primary', size: 'sm', icon: 'monitor', attrs: 'data-run-open' }) +
            U.btn('新建问题', { size: 'sm', icon: 'plus', attrs: 'data-q-new' }) +
            U.btn('批量导入', { size: 'sm', icon: 'upload', attrs: 'data-q-import' }) +
          '</div></div></div>';

    return jobBar +
      '<div class="grid-main-aside mb-4">' +
      questionsCard(wb, qs, runs) +
      runsCard(runs, selected, snapshots) +
      '</div>' +
      trendCard(trend) +
      rankCard(selected, snapshots);
  };

  G.views['monitor-rank'].mount = function (ctx) {
    var wb = ctx.workbench;
    var allQsPromise = G.api.questions(wb.workbench_id, { limit: 100, offset: 0 });

    async function withQuestions(fn) {
      try {
        var res = await allQsPromise;
        fn(res.items || []);
      } catch (e) { G.app.toast(e.message, 'warn'); }
    }

    document.querySelectorAll('[data-run-open]').forEach(function (b) {
      b.addEventListener('click', function () { withQuestions(function (qs) { openRunDialog(qs); }); });
    });
    document.querySelectorAll('[data-run-q]').forEach(function (b) {
      b.addEventListener('click', function () {
        var qid = b.getAttribute('data-run-q');
        withQuestions(function (qs) { openRunDialog(qs, qid); });
      });
    });
    document.querySelectorAll('[data-q-new]').forEach(function (b) {
      b.addEventListener('click', openQuestionDialog);
    });
    document.querySelectorAll('[data-q-import]').forEach(function (b) {
      b.addEventListener('click', openImportDialog);
    });
    bindBenchmarkButtons();
    document.querySelectorAll('[data-qintent]').forEach(function (b) {
      b.addEventListener('click', function () {
        var v = b.getAttribute('data-qintent');
        VIEW.intent = v === '全部' ? '' : v;
        VIEW.page = 0;
        G.app.render();
      });
    });
    document.querySelectorAll('[data-q-page]').forEach(function (b) {
      b.addEventListener('click', function () {
        if (b.disabled) return;
        VIEW.page += b.getAttribute('data-q-page') === 'next' ? 1 : -1;
        if (VIEW.page < 0) VIEW.page = 0;
        G.app.render();
      });
    });
    var picker = document.getElementById('rankRunPicker');
    if (picker) {
      picker.addEventListener('change', function () {
        VIEW.runId = picker.value;
        var target = '#/monitor-rank?run=' + encodeURIComponent(picker.value);
        if (location.hash === target) G.app.render();
        else location.hash = target;
      });
    }
    var refresh = document.querySelector('[data-rank-refresh]');
    if (refresh) refresh.addEventListener('click', function () { G.app.render(); });

    var tMode = document.getElementById('trendModePicker');
    if (tMode) {
      tMode.addEventListener('change', function () {
        VIEW.trendMode = tMode.value || 'all';
        G.app.render();
      });
    }
    var tDays = document.getElementById('trendDaysPicker');
    if (tDays) {
      tDays.addEventListener('change', function () {
        VIEW.trendDays = Number(tDays.value || 30);
        G.app.render();
      });
    }
    document.querySelectorAll('[data-trend-metric]').forEach(function (b) {
      b.addEventListener('click', function () {
        var m = b.getAttribute('data-trend-metric');
        if (m && m !== VIEW.trendMetric) {
          VIEW.trendMetric = m;
          G.app.render();
        }
      });
    });

    document.querySelectorAll('[data-snap-go]').forEach(function (b) {
      b.addEventListener('click', function () {
        var sid = b.getAttribute('data-snap-go');
        location.hash = '#/snapshot?run=' + encodeURIComponent(VIEW.runId) + '&sid=' + encodeURIComponent(sid);
      });
    });

    /* job 操作 + 轮询 */
    var panel = document.getElementById('jobPanel');
    if (!panel) return;
    var jobId = panel.querySelector('.jp-id') ? panel.querySelector('.jp-id').textContent.trim() : null;
    if (!jobId) return;
    var cancel = panel.querySelector('[data-job-cancel]');
    if (cancel) {
      cancel.addEventListener('click', async function () {
        cancel.disabled = true;
        try {
          var j = await G.api.cancelJob(jobId);
          saveJob(j);
          G.app.toast('已请求取消 job');
          G.app.render();
        } catch (e) { cancel.disabled = false; G.app.toast(e.message, 'warn'); }
      });
    }
    var retry = panel.querySelector('[data-job-retry]');
    if (retry) {
      retry.addEventListener('click', async function () {
        retry.disabled = true;
        try {
          var j = await G.api.retryJob(jobId);
          saveJob(j);
          G.app.toast('已重试 job（attempts ' + j.attempts + ' / ' + j.max_attempts + '）');
          G.app.render();
        } catch (e) { retry.disabled = false; G.app.toast(e.message, 'warn'); }
      });
    }

    var stTag = panel.querySelector('.tag');
    var isRunning = stTag && (stTag.textContent === '等待中' || stTag.textContent === '执行中');
    if (!isRunning) return;

    G.poll.start('job:' + jobId, async function () {
      if (!document.getElementById('jobPanel')) return;
      try {
        var j = await G.api.job(jobId);
        saveJob(j);
        var host = document.getElementById('jobPanel');
        if (!host) return;
        var tag = host.querySelector('.tag');
        if (tag) tag.outerHTML = U.statusTag(j.status);
        var pv = document.getElementById('jobPv');
        if (pv) pv.textContent = j.progress + '%';
        var bar = host.querySelector('.progress > i');
        if (bar) bar.style.width = j.progress + '%';
        var pv2 = host.querySelector('.progress-row .pv');
        if (pv2) pv2.textContent = j.progress + '%';
        var comp = document.getElementById('jobCompleted');
        if (comp) comp.textContent = j.completed;
        var fail = document.getElementById('jobFailed');
        if (fail) fail.textContent = j.failed;
        if (j.status === 'succeeded' || j.status === 'failed' || j.status === 'cancelled') {
          G.poll.stop();
          G.app.toast('Job 已进入终态：' + j.status, j.status === 'succeeded' ? 'ok' : 'warn');
          G.app.render();
        }
      } catch (e) { /* 下次重试 */ }
    }, 1000);
  };

  /* ---------- 问题集管理 ---------- */
  G.views.questions = async function (ctx) {
    ensureWorkbench(ctx.workbench);
    var wb = ctx.workbench;
    var offset = VIEW.page * VIEW.pageSize;
    var results = await Promise.all([
      G.api.questions(wb.workbench_id, { intent: VIEW.intent || null, limit: VIEW.pageSize, offset: offset }),
      G.api.questions(wb.workbench_id, { limit: 100, offset: 0 }),
      G.api.runs({ workbench_id: wb.workbench_id, limit: 1 })
    ]);
    var qs = results[0];
    var allQs = results[1];
    var hasRun = (results[2].items || []).length > 0;
    if (VIEW.page > 0 && offset >= qs.total) {
      VIEW.page = 0;
      qs = await G.api.questions(wb.workbench_id, { intent: VIEW.intent || null, limit: VIEW.pageSize, offset: 0 });
    }
    var pageCount = Math.max(1, Math.ceil((qs.total || 0) / VIEW.pageSize));

    var intentCount = {};
    G.meta.intents.forEach(function (i) { intentCount[i] = 0; });
    (allQs.items || []).forEach(function (q) { intentCount[q.intent] = (intentCount[q.intent] || 0) + 1; });

    var rows = (qs.items || []).map(function (q) {
      var isBench = Boolean(q.is_benchmark);
      return [
        { html: '<span class="strong">' + U.esc(q.text) + '</span><div class="sub mono-id">' + U.esc(q.question_id) + '</div>' },
        { html: U.tag(q.intent, 'primary') },
        { html: '<div class="row gap-2" style="align-items:center">' +
          (isBench ? U.tag('核心 Benchmark', 'success') : U.tag('常规', 'neutral')) +
          U.btn(isBench ? '移出' : '设为核心题', { size: 'sm', attrs: 'data-q-bench="' + U.esc(q.question_id) + ':' + (isBench ? '0' : '1') + '"' }) +
          '</div>' },
        { html: U.esc(U.fmtTime(q.created_at)) },
        { html: U.btn('以此题发起监测', { size: 'sm', attrs: 'data-run-q="' + U.esc(q.question_id) + '"' }) }
      ];
    });

    var dist = G.meta.intents.map(function (i) {
      return { label: i, value: intentCount[i] || 0, color: 'var(--primary-grad)' };
    });

    return '<div class="banner info mb-5">' + U.icon('info', 17) +
      '<div>工作台：<b>' + U.esc(wb.name) + '</b> · 问题总数 <b>' + (allQs.total != null ? allQs.total : '—') +
      '</b> · 本页数据来自 GET /questions（意图过滤与分页均由接口返回的 total 驱动）。</div></div>' +
      '<div class="grid-2-1 mb-5">' +
      U.card({
        title: '问题集列表',
        sub: '第 ' + (VIEW.page + 1) + ' / ' + pageCount + ' 页 · 每页 ' + VIEW.pageSize + ' 题',
        tools: '<div class="row gap-2">' + U.seg(['全部'].concat(G.meta.intents), VIEW.intent || '全部', 'qintent') + '</div>',
        body: U.table(['问题', '意图', 'Benchmark 题库', '创建时间', '操作'], rows, { scroll: true }) +
          '<div class="pager"><span class="pg-info">共 ' + (qs.total || 0) + ' 题</span>' +
          U.btn('上一页', { size: 'sm', attrs: 'data-q-page="prev"' + (VIEW.page <= 0 ? ' disabled' : '') }) +
          U.btn('下一页', { size: 'sm', attrs: 'data-q-page="next"' + (VIEW.page >= pageCount - 1 ? ' disabled' : '') }) +
          '</div>'
      }) +
      U.card({
        title: '意图分布',
        sub: '按前 100 条问题统计（真实数据）',
        body: U.barList(dist.map(function (d) { return { label: d.label, value: d.value, color: 'var(--primary-grad)' }; }), { unit: ' 题' }) +
          '<div class="row gap-2 mt-4">' +
          U.btn('新建问题', { size: 'sm', icon: 'plus', attrs: 'data-q-new' }) +
          U.btn('批量导入', { size: 'sm', icon: 'upload', attrs: 'data-q-import' }) +
          (hasRun ? '' : U.btn('发起首次监测', { size: 'sm', variant: 'primary', icon: 'monitor', attrs: 'data-run-open' })) +
          '</div>' +
          '<div class="sub mt-3">导入支持每行「问题|意图」，或 JSON 文件。同一工作台重复问题会被后端跳过。</div>'
      }) +
      '</div>' +
      U.card({
        title: '发起监测',
        sub: '选择一个或多个问题、引擎与终端，提交 POST /runs',
        body: U.btn('发起监测 Run', { variant: 'primary', icon: 'monitor', attrs: 'data-run-open' }) +
          '<span class="sub" style="margin-left:10px">提交后进入排名监测页查看 job 进度与快照排名。</span>'
      });
  };

  G.views.questions.mount = function (ctx) {
    var wb = ctx.workbench;
    async function withQuestions(fn) {
      try {
        var res = await G.api.questions(wb.workbench_id, { limit: 100, offset: 0 });
        fn(res.items || []);
      } catch (e) { G.app.toast(e.message, 'warn'); }
    }
    document.querySelectorAll('[data-run-open]').forEach(function (b) {
      b.addEventListener('click', function () { withQuestions(function (qs) { openRunDialog(qs); }); });
    });
    document.querySelectorAll('[data-run-q]').forEach(function (b) {
      b.addEventListener('click', function () {
        var qid = b.getAttribute('data-run-q');
        withQuestions(function (qs) { openRunDialog(qs, qid); });
      });
    });
    document.querySelectorAll('[data-q-new]').forEach(function (b) { b.addEventListener('click', openQuestionDialog); });
    document.querySelectorAll('[data-q-import]').forEach(function (b) { b.addEventListener('click', openImportDialog); });
    bindBenchmarkButtons();
    document.querySelectorAll('[data-qintent]').forEach(function (b) {
      b.addEventListener('click', function () {
        var v = b.getAttribute('data-qintent');
        VIEW.intent = v === '全部' ? '' : v;
        VIEW.page = 0;
        G.app.render();
      });
    });
    document.querySelectorAll('[data-q-page]').forEach(function (b) {
      b.addEventListener('click', function () {
        if (b.disabled) return;
        VIEW.page += b.getAttribute('data-q-page') === 'next' ? 1 : -1;
        if (VIEW.page < 0) VIEW.page = 0;
        G.app.render();
      });
    });
  };
})();