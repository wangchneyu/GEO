/* ============================================================
   views-agent.js — GEO Agent 控制台（A7，真实 /api/v1/agent/sessions）
   - 目标 + 意图 → 服务端确定性计划；步骤、观察、反思、审计全部来自真实 API。
   - 发布 / 发起监测 / 复测属于有外部影响的工具，服务端会插入确认门；
     本页只提交 approve/reject，不能绕过权限与确认。
   - 页面不生成任何数字；摘要与指标均来自步骤 output。
   ============================================================ */
(function () {
  var G = window.GEO, U = G.ui;

  var view = {
    goal: '诊断当前工作台的问题，生成一篇可发布的稿件，发布后完成复测。',
    intent: 'full',
    questionId: '',
    publicationId: '',
    channel: '',
    session: null,
    busy: false,
    error: ''
  };

  var INTENTS = [
    { value: 'auto', label: '自动识别目标' },
    { value: 'full', label: '全流程（诊断→写作→发布→复测）' },
    { value: 'diagnose', label: '只诊断' },
    { value: 'write', label: '内容生产' },
    { value: 'publish', label: '发布' },
    { value: 'retest', label: '复测对比' }
  ];

  var INTENT_LABELS = {};
  INTENTS.forEach(function (it) { INTENT_LABELS[it.value] = it.label; });

  var CHANNELS = [
    { value: '', label: '自动推荐（按平台认知镜像与缺口动态选渠）' },
    { value: 'hosted_site', label: '托管知识站' },
    { value: 'zhihu', label: '知乎' },
    { value: '36kr', label: '36氪' },
    { value: 'sspai', label: '少数派' },
    { value: 'campus_bbs', label: '校园论坛' }
  ];
  var CHANNEL_LABELS = {};
  CHANNELS.forEach(function (c) { if (c.value) CHANNEL_LABELS[c.value] = c.label; });

  var PRESET_GOALS = {
    full: {
      goal: '诊断当前工作台的问题，生成一篇可发布的稿件，发布到托管站后复测。',
      intent: 'full'
    },
    diagnose: {
      goal: '诊断当前工作台的问题，指出最弱关卡并给出可执行建议。',
      intent: 'diagnose'
    },
    write: {
      goal: '根据诊断建议写一篇可发布的优化稿。',
      intent: 'write'
    },
    retest: {
      goal: '对比指定发布前后的可见度变化。',
      intent: 'retest'
    }
  };

  var SESSION_STATUS = {
    running: { label: '执行中', cls: 'primary' },
    waiting_confirmation: { label: '等待确认', cls: 'warning' },
    completed: { label: '已完成', cls: 'success' },
    failed: { label: '失败', cls: 'danger' },
    cancelled: { label: '已取消', cls: 'neutral' }
  };

  var STEP_STATUS = {
    success: { label: '成功', cls: 'success' },
    denied: { label: '权限不足', cls: 'danger' },
    error: { label: '错误', cls: 'danger' },
    waiting_confirmation: { label: '等待确认', cls: 'warning' },
    skipped: { label: '已跳过', cls: 'neutral' },
    cancelled: { label: '已取消', cls: 'neutral' }
  };

  function tagOf(map, value) {
    var m = map[value] || { label: value || '—', cls: 'neutral' };
    return U.tag(m.label, m.cls);
  }

  function shortId(id) {
    return id ? String(id).slice(0, 8) + '…' : '—';
  }

  function intentLabel(v) {
    return INTENT_LABELS[v] || v || '—';
  }

  /* ---------- 启动表单 ---------- */
  function formCard(questions, publications) {
    var qOpts = ['<option value="">（不指定，服务端沿用现有问题集）</option>'].concat(
      questions.map(function (q) {
        var label = U.truncate(q.text || q.question_id, 56);
        return '<option value="' + U.esc(q.question_id) + '"' + (q.question_id === view.questionId ? ' selected' : '') + '>' +
          U.esc(label) + '</option>';
      })
    ).join('');
    var pOpts = ['<option value="">（不指定）</option>'].concat(
      publications.map(function (p) {
        var label = (CHANNEL_LABELS[p.channel] || p.channel) + ' · ' + p.status + ' · ' + shortId(p.publication_id) + ' · ' + U.fmtTime(p.created_at);
        return '<option value="' + U.esc(p.publication_id) + '"' + (p.publication_id === view.publicationId ? ' selected' : '') + '>' +
          U.esc(label) + '</option>';
      })
    ).join('');
    var iOpts = INTENTS.map(function (it) {
      return '<option value="' + U.esc(it.value) + '"' + (it.value === view.intent ? ' selected' : '') + '>' + U.esc(it.label) + '</option>';
    }).join('');
    var cOpts = CHANNELS.map(function (c) {
      return '<option value="' + U.esc(c.value) + '"' + (c.value === view.channel ? ' selected' : '') + '>' + U.esc(c.label) + '</option>';
    }).join('');

    var body = '<form id="agentForm" autocomplete="off">' +
      '<div class="field"><label class="label" for="agentGoal">Agent 目标（自然语言，服务端按关键词自动识别意图）</label>' +
      '<textarea class="textarea" id="agentGoal" rows="3" maxlength="2000" placeholder="例如：诊断排名下滑原因，写一篇优化稿，发布到托管站并复测">' +
      U.esc(view.goal) + '</textarea>' +
      '<div class="row gap-2 wrap mt-2 agent-presets">' +
      '<span class="sub">快捷目标</span>' +
      U.btn('全流程', { size: 'sm', attrs: 'data-agent-preset="full"' }) +
      U.btn('仅诊断', { size: 'sm', attrs: 'data-agent-preset="diagnose"' }) +
      U.btn('写稿', { size: 'sm', attrs: 'data-agent-preset="write"' }) +
      U.btn('复测', { size: 'sm', attrs: 'data-agent-preset="retest"' }) +
      '</div></div>' +
      '<div class="form-row mt-4">' +
      '<div class="field"><label class="label" for="agentIntent">意图</label>' +
      '<select class="select" id="agentIntent">' + iOpts + '</select>' +
      '<div class="sub mt-1">自动识别按关键词优先级：复测 &gt; 发布 &gt; 写作 &gt; 诊断；识别为复测时需选择发布记录。</div></div>' +
      '<div class="field"><label class="label" for="agentChannel">发布渠道（生成草稿/发布时使用）</label>' +
      '<select class="select" id="agentChannel">' + cOpts + '</select></div>' +
      '</div>' +
      '<div class="form-row mt-4">' +
      '<div class="field"><label class="label" for="agentQuestion">绑定问题（可选）</label>' +
      '<select class="select" id="agentQuestion">' + qOpts + '</select></div>' +
      '<div class="field"><label class="label" for="agentPublication">复测基准发布记录（复测意图必填）</label>' +
      '<select class="select" id="agentPublication">' + pOpts + '</select></div>' +
      '</div>' +
      '<div class="row gap-3 mt-5" style="align-items:center;flex-wrap:wrap">' +
      '<button class="btn btn-primary" type="submit"' + (view.busy ? ' disabled' : '') + '>' +
      (view.busy ? 'Agent 执行中…' : U.icon('robot', 15) + '启动 Agent') + '</button>' +
      '<span class="sub">启动后服务端会依次执行工具；遇到发布/监测/复测会暂停等待确认。</span>' +
      '</div>' +
      '<div class="sub mt-3">当前身份：<b>' + U.esc(G.auth.roleLabel()) + '</b>。每个工具都按该角色在服务端二次校验，前端不隐藏执行结果。</div>' +
      '</form>';

    return U.card({
      title: '启动新的 Agent 会话',
      sub: '计划由服务端确定性生成（非 LLM 编排）；目标、上下文与输出全部落库',
      body: body
    });
  }

  function rulesCard() {
    var body = '<ul class="agent-rules">' +
      '<li><b>计划 → 执行 → 观察 → 反思</b>：每步落库，失败或缺少前置数据时写反思并调整计划。</li>' +
      '<li><b>确认门</b>：发起监测、发布草稿、发起复测必须人工确认；拒绝即取消，不写入任何发布或任务。</li>' +
      '<li><b>权限真值在服务端</b>：工具使用发起人权限；越权步骤记为 denied 并终止会话。</li>' +
      '<li><b>可追溯</b>：摘要与数字只取自工具 output，每一步写 <span class="mono">agent.tool.*</span> 审计。</li>' +
      '<li><b>异步任务</b>：监测/复测提交后会话结束，任务完成后再查看结果；Agent 不伪造完成。</li>' +
      '</ul>';
    return U.card({ title: '运行规则', sub: '验收口径与契约 01/02 §3C 一致', body: body });
  }

  /* ---------- 运行面板 ---------- */
  function planStrip(session) {
    var bySeq = {};
    (session.steps || []).forEach(function (st) { bySeq[st.seq] = st; });
    var items = (session.plan || []).map(function (p) {
      var st = bySeq[p.seq];
      var cls = st ? st.status : 'pending';
      var label = p.seq + '. ' + p.title + (p.requires_confirmation ? '（需确认）' : '');
      var tip = st && st.observation ? st.observation : label;
      return '<span class="agent-plan-item ' + U.esc(cls) + '" title="' + U.esc(tip) + '">' + U.esc(label) + '</span>';
    });
    return '<div class="agent-plan">' + items.join('<span class="agent-plan-arrow">→</span>') + '</div>';
  }

  function jsonBlock(title, data) {
    if (!data || (typeof data === 'object' && !Object.keys(data).length)) return '';
    return '<details class="agent-json"><summary>' + U.esc(title) + '</summary><pre>' +
      U.esc(JSON.stringify(data, null, 2)) + '</pre></details>';
  }

  function stepCard(step) {
    var st = STEP_STATUS[step.status] || { label: step.status, cls: 'neutral' };
    var head = '<div class="as-head">' +
      '<span class="as-seq">' + step.seq + '</span>' +
      '<span class="as-title">' + U.esc(step.title) + '</span>' +
      '<span class="mono as-tool">' + U.esc(step.tool) + '</span>' +
      '<span class="tag tag-' + st.cls + '">' + U.esc(st.label) + '</span>' +
      (step.requires_confirmation ? '<span class="tag tag-neutral">需确认</span>' : '') +
      '</div>';
    return '<div class="agent-step ' + U.esc(step.status) + '">' + head +
      (step.observation ? '<div class="as-obs">' + U.esc(step.observation) + '</div>' : '') +
      (step.decision ? '<div class="as-dec"><b>反思</b>' + U.esc(step.decision) + '</div>' : '') +
      jsonBlock('输入参数', step.input) + jsonBlock('工具输出', step.output) +
      '</div>';
  }

  function confirmCard(session) {
    var pending = null;
    (session.steps || []).forEach(function (st) {
      if (st.status === 'waiting_confirmation' && !pending) pending = st;
    });
    if (!pending) return '';
    var args = pending.input || {};
    var detail = Object.keys(args).map(function (k) {
      return U.kv(k, '<span class="mono">' + U.esc(typeof args[k] === 'object' ? JSON.stringify(args[k]) : args[k]) + '</span>');
    }).join('');
    return '<div class="agent-confirm">' +
      '<div class="ac-title">' + U.icon('warn', 16) + '等待人工确认：' + U.esc(pending.title) + '</div>' +
      (pending.observation ? '<div class="ac-sub">' + U.esc(pending.observation) + '</div>' : '') +
      (detail ? '<div class="ac-args">' + detail + '</div>' : '') +
      '<div class="field mt-4"><label class="label" for="agentNote">备注（可选，写入消息）</label>' +
      '<input class="input" id="agentNote" type="text" maxlength="500" placeholder="例如：确认发布到托管站"></div>' +
      '<div class="row gap-2 mt-4">' +
      U.btn('通过并继续', { variant: 'primary', attrs: 'data-agent-approve' }) +
      U.btn('拒绝（取消会话）', { attrs: 'data-agent-reject' }) +
      '</div>' +
      '<div class="sub mt-3">通过后服务端会重新校验权限、执行工具并写审计；拒绝只取消会话，不产生发布或监测任务。</div>' +
      '</div>';
  }

  function sessionCard(session) {
    var st = SESSION_STATUS[session.status] || { label: session.status, cls: 'neutral' };
    var tools = '<span class="tag tag-' + st.cls + '">' + U.esc(st.label) + '</span>' +
      U.btn('刷新', { size: 'sm', attrs: 'data-agent-refresh' }) +
      U.btn('收起', { size: 'sm', attrs: 'data-agent-close' });

    var head = '<div class="agent-meta">' +
      '<div class="am-goal">' + U.esc(session.goal) + '</div>' +
      '<div class="sub mt-2">意图：' + U.esc(intentLabel(session.intent)) +
      ' · 会话 <span class="mono-id">' + U.esc(session.session_id) + '</span>' +
      ' · 创建 ' + U.esc(U.fmtTime(session.created_at)) +
      (session.completed_at ? ' · 结束 ' + U.esc(U.fmtTime(session.completed_at)) : '') +
      '</div></div>';

    var steps = (session.steps || []).map(stepCard).join('');
    var summary = session.summary
      ? '<div class="agent-summary"><div class="label">结果摘要（仅由工具输出组成）</div><div class="as-text">' + U.esc(session.summary) + '</div></div>'
      : '';

    return U.card({
      title: '本次运行',
      sub: '计划、步骤与输出均来自 GET /api/v1/agent/sessions/{id}',
      tools: tools,
      body: head + planStrip(session) +
        '<div class="agent-timeline mt-4">' + (steps || U.empty({ icon: 'robot', title: '尚无步骤', desc: '该会话还未执行任何工具。' })) + '</div>' +
        confirmCard(session) + summary
    });
  }

  function historyCard(list) {
    var items = (list && list.items) || [];
    if (!items.length) {
      return U.card({
        title: '最近会话',
        body: U.empty({ icon: 'robot', title: '还没有 Agent 会话', desc: '启动一次会话后，这里会列出你的历史运行，可随时回放计划、观察与审计。' })
      });
    }
    var headers = [{ t: '时间' }, { t: '目标' }, { t: '意图' }, { t: '状态' }, { t: '摘要' }, { t: '' }];
    var rows = items.map(function (s) {
      return [
        { html: '<span class="mono">' + U.esc(U.fmtTime(s.created_at)) + '</span>' },
        { html: U.esc(U.truncate(s.goal, 60)) },
        { html: U.esc(intentLabel(s.intent)) },
        { html: tagOf(SESSION_STATUS, s.status) },
        { html: s.summary ? U.esc(U.truncate(s.summary, 70)) : '<span class="sub">—</span>' },
        { html: U.btn('查看', { size: 'sm', attrs: 'data-agent-open="' + U.esc(s.session_id) + '"' }) }
      ];
    });
    return U.card({
      title: '最近会话',
      sub: '只列出当前账号可见的会话（系统管理员可见全部）',
      tools: U.btn('刷新列表', { size: 'sm', attrs: 'data-agent-refresh' }),
      body: U.table(headers, rows, { scroll: true })
    });
  }

  G.views = G.views || {};
  G.views.agent = async function () {
    if (!G.auth.user) return '';
    var wb = G.state.wb;
    if (!wb) {
      return U.card({ body: U.empty({ icon: 'workspace', title: '尚未选择工作台', desc: '请先在顶栏选择工作台。' }) });
    }
    var wid = wb.workbench_id;
    if (view.session && view.session.workbench_id !== wid) view.session = null;

    var sessions = { items: [], total: 0 };
    var questions = [];
    var publications = [];
    try {
      var res = await Promise.all([
        G.api.agentSessions(wid, { limit: 10 }),
        G.api.questions(wid, { limit: 100 }).catch(function () { return { items: [] }; }),
        G.api.publications(wid, { limit: 50 }).catch(function () { return { items: [] }; })
      ]);
      sessions = res[0] || sessions;
      questions = (res[1] && res[1].items) || [];
      publications = (res[2] && res[2].items) || [];
    } catch (err) {
      view.error = err && err.message ? err.message : String(err);
    }

    if (view.session) {
      try {
        view.session = await G.api.agentSession(view.session.session_id);
      } catch (err) {
        if (err && err.status === 404) {
          view.session = null;
          view.error = '该会话已不可见（可能属于其他工作台或账号）。';
        }
      }
    }

    var errBar = view.error
      ? '<div class="error-bar" role="alert">' + U.icon('warn', 17) +
        '<div class="grow"><b>操作未完成</b><div class="eb-msg">' + U.esc(view.error) + '</div></div></div>'
      : '';
    var main = '<div class="agent-grid">' + formCard(questions, publications) + rulesCard() + '</div>';
    var panel = view.session
      ? sessionCard(view.session)
      : U.card({ body: U.empty({ icon: 'robot', title: '尚未选中会话', desc: '填写目标并启动，或从下方历史会话中打开一次运行进行回放。' }) });

    return errBar + main + '<div class="mt-5">' + panel + '</div><div class="mt-5">' + historyCard(sessions) + '</div>';
  };

  G.views.agent.mount = function () {
    var form = document.getElementById('agentForm');
    if (form) {
      form.addEventListener('submit', async function (e) {
        e.preventDefault();
        if (view.busy) return;
        var goal = (document.getElementById('agentGoal') || {}).value || '';
        goal = goal.trim();
        var intent = (document.getElementById('agentIntent') || {}).value || 'auto';
        var questionId = (document.getElementById('agentQuestion') || {}).value || '';
        var publicationId = (document.getElementById('agentPublication') || {}).value || '';
        var channel = (document.getElementById('agentChannel') || {}).value || '';
        view.goal = goal;
        view.intent = intent;
        view.questionId = questionId;
        view.publicationId = publicationId;
        view.channel = channel;
        view.error = '';
        if (!goal) { view.error = '请填写 Agent 目标。'; G.app.render(); return; }
        if (intent === 'retest' && !publicationId) {
          view.error = '复测意图需要选择一条发布记录（publication_id）。';
          G.app.render();
          return;
        }
        view.busy = true;
        var submit = form.querySelector('button[type="submit"]');
        if (submit) { submit.disabled = true; submit.textContent = 'Agent 执行中…'; }
        try {
          view.session = await G.api.createAgentSession({
            workbench_id: G.state.wbId(),
            goal: goal,
            intent: intent,
            question_id: questionId || null,
            publication_id: publicationId || null,
            channel: channel || null
          });
          G.app.toast('会话已创建；遇到确认门会在此暂停', 'success');
        } catch (err) {
          view.error = err && err.message ? err.message : String(err);
        } finally {
          view.busy = false;
          G.app.render();
        }
      });
    }

    document.querySelectorAll('[data-agent-preset]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var preset = PRESET_GOALS[btn.getAttribute('data-agent-preset')];
        if (!preset) return;
        var goalEl = document.getElementById('agentGoal');
        var intentEl = document.getElementById('agentIntent');
        if (goalEl) goalEl.value = preset.goal;
        if (intentEl) intentEl.value = preset.intent;
        if (preset.intent === 'retest') {
          var pub = document.getElementById('agentPublication');
          if (pub) pub.focus();
        }
      });
    });

    document.querySelectorAll('[data-agent-open]').forEach(function (btn) {
      btn.addEventListener('click', async function () {
        var id = btn.getAttribute('data-agent-open');
        if (!id) return;
        btn.disabled = true;
        try {
          view.session = await G.api.agentSession(id);
          view.error = '';
        } catch (err) {
          view.error = err && err.message ? err.message : String(err);
        }
        G.app.render();
      });
    });

    document.querySelectorAll('[data-agent-refresh]').forEach(function (btn) {
      btn.addEventListener('click', function () { G.app.render(); });
    });

    var close = document.querySelector('[data-agent-close]');
    if (close) {
      close.addEventListener('click', function () {
        view.session = null;
        view.error = '';
        G.app.render();
      });
    }

    function decide(decision) {
      if (!view.session || view.busy) return;
      view.busy = true;
      var noteInput = document.getElementById('agentNote');
      var note = noteInput ? noteInput.value.trim() : '';
      document.querySelectorAll('[data-agent-approve],[data-agent-reject]').forEach(function (b) { b.disabled = true; });
      G.api.agentMessage(view.session.session_id, decision, note).then(function (session) {
        view.session = session;
        view.error = '';
        G.app.toast(decision === 'approve' ? '已确认，服务端继续执行' : '已拒绝，会话取消且无写入', decision === 'approve' ? 'success' : 'info');
      }).catch(function (err) {
        view.error = err && err.message ? err.message : String(err);
      }).finally(function () {
        view.busy = false;
        G.app.render();
      });
    }

    var approve = document.querySelector('[data-agent-approve]');
    if (approve) approve.addEventListener('click', function () { decide('approve'); });
    var reject = document.querySelector('[data-agent-reject]');
    if (reject) reject.addEventListener('click', function () { decide('reject'); });
  };
})();