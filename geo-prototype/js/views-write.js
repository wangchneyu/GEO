/* ============================================================
   views-write.js — 写作工作台（100% 真实 A4 API）
   - GET /drafts?workbench_id=&status=；GET /drafts/{id}
   - GET /questions 用于新建；支持 #/write?question_id=&diagnosis_id= 预填
   - POST /drafts / PATCH /drafts/{id} / POST verify / POST rewrite
   - body_markdown 以 pre-wrap 转义展示，不做 innerHTML 注入
   ============================================================ */
(function () {
  var G = window.GEO, U = G.ui, A = G.a4;
  var DRAFT_STATUSES = ['draft', 'verified', 'rejected', 'approved', 'published'];
  var DRAFT_TYPES = ['hosted_page', 'third_party_article', 'page_rewrite'];

  var VIEW = { wbId: null, status: '' };

  function ensureWb(wb) {
    if (VIEW.wbId !== wb.workbench_id) {
      VIEW.wbId = wb.workbench_id;
      VIEW.status = '';
    }
  }

  function go(hash) {
    if (location.hash === hash) G.app.render();
    else location.hash = hash;
  }

  function isMockModel(model) { return String(model || '').toLowerCase().indexOf('mock') >= 0; }

  function modelTag(model) {
    if (!model) return '<span class="sub">—</span>';
    if (isMockModel(model)) {
      return U.tag('Mock 生成', 'warning') + ' <span class="mono-id">' + U.esc(model) + '</span>';
    }
    return '<span class="mono-id">' + U.esc(model) + '</span>';
  }

  function usageHtml(usage) {
    if (!usage || !Object.keys(usage).length) return '<span class="sub">该草稿没有 usage 字段</span>';
    var keys = ['provider', 'model', 'prompt_tokens', 'completion_tokens', 'total_tokens', 'latency_ms', 'estimated', 'attempts', 'call_site'];
    var bits = keys.filter(function (k) { return usage[k] != null; }).map(function (k) {
      return '<span class="sub">' + U.esc(k) + '：<b class="mono">' + U.esc(String(usage[k])) + '</b></span>';
    });
    return '<div class="row-wrap gap-4">' + (bits.join('') || '<span class="sub">usage 为空</span>') + '</div>' +
      '<details class="mt-2"><summary class="sub">查看 usage 原始 JSON</summary>' +
      '<pre class="quote-block mt-2" style="max-height:240px;overflow:auto">' + U.esc(JSON.stringify(usage, null, 2)) + '</pre></details>';
  }

  function claimCounts(claims) {
    var c = { supported: 0, unsupported: 0, forbidden: 0 };
    (claims || []).forEach(function (x) { c[x.verdict] = (c[x.verdict] || 0) + 1; });
    return c;
  }

  function claimsTable(claims) {
    var items = claims || [];
    if (!items.length) {
      return '<div class="sub">该草稿没有 claims（未核验）。点击「重新核验」生成。</div>';
    }
    var rows = items.map(function (c) {
      return [
        { html: '<b class="mono">' + U.esc(c.position) + '</b>', cls: 'num' },
        { html: '<div class="a4-claim-text">' + U.esc(c.sentence) + '</div>' },
        { html: A.tag('claim', c.verdict) },
        { html: c.fact_id ? '<span class="mono-id">' + U.esc(c.fact_id) + '</span>' : '<span class="sub">—</span>' },
        { html: '<span class="sub">' + U.esc(c.note || '') + '</span>' }
      ];
    });
    return U.table(['#', '句子', '核验结论', 'fact_id', 'note'], rows, { scroll: true });
  }

  function questionsOptions(questions, selectedId) {
    return questions.map(function (q) {
      return '<option value="' + U.esc(q.question_id) + '"' + (q.question_id === selectedId ? ' selected' : '') + '>' +
        U.esc(U.truncate(q.text, 56)) + ' · ' + U.esc(q.intent) + '</option>';
    }).join('');
  }

  function newDraftCard(wb, questions, prefillQ, prefillDiag) {
    var activeQ = questions.filter(function (q) { return q.question_id === prefillQ; })[0] || questions[0];
    var diagNote = prefillDiag
      ? '<div class="sub mt-2">关联诊断：<span class="mono-id">' + U.esc(prefillDiag) + '</span>' +
        ' · <a href="#/diagnose?diagnosis_id=' + encodeURIComponent(prefillDiag) + '">查看诊断</a></div>'
      : '';
    if (!questions.length) {
      return U.card({
        title: '新建草稿',
        body: U.empty({
          icon: 'search',
          title: '问题集为空',
          desc: '草稿必须绑定工作台内的真实问题，请先在问题集管理创建问题。',
          action: '<a class="btn btn-primary" href="#/questions">问题集管理</a>'
        })
      });
    }
    return U.card({
      title: '新建草稿',
      sub: 'POST /drafts · 需要至少 1 条 active 品牌事实，后端调用 LLM 生成并逐句核验',
      body: '<div class="form-row">' +
        '<div class="field" style="flex:2"><label class="label">问题（来自 GET /questions）</label>' +
        '<select class="select" id="newDraftQuestion">' + questionsOptions(questions, activeQ && activeQ.question_id) + '</select>' +
        (questions.length >= 100 ? '<div class="sub mt-1">仅加载前 100 个问题（接口上限）。</div>' : '') + '</div>' +
        '<div class="field" style="max-width:220px"><label class="label">draft_type</label>' +
        '<select class="select" id="newDraftType">' +
        DRAFT_TYPES.map(function (t) {
          return '<option value="' + t + '">' + U.esc(A.label('draftType', t)) + '（' + t + '）</option>';
        }).join('') + '</select></div>' +
        '</div>' + diagNote +
        '<div class="row-wrap gap-3">' +
        U.btn('生成草稿', { variant: 'primary', icon: 'write', attrs: 'data-draft-create' + (prefillQ ? ' data-question="' + U.esc(prefillQ) + '"' : '') + (prefillDiag ? ' data-diagnosis="' + U.esc(prefillDiag) + '"' : '') }) +
        '<a class="btn btn-sm btn-ghost" href="#/library">去品牌资料库补事实</a>' +
        '<span class="sub">无 active facts 时接口返回 422，本页显示真实错误。</span>' +
        '</div>' +
        '<div data-draft-create-err class="mt-4"></div>'
    });
  }

  function draftsListCard(drafts, total, selected) {
    var segItems = [{ value: '', label: '全部' }].concat(DRAFT_STATUSES.map(function (s) {
      return { value: s, label: A.label('draftStatus', s) };
    }));
    var rows = (drafts || []).map(function (d) {
      var active = selected && d.draft_id === selected.draft_id;
      return [
        { html: '<span class="strong">' + U.esc(U.truncate(d.title, 42)) + '</span>' +
          '<div class="sub mono-id">' + U.esc(d.draft_id) + '</div>' },
        { html: A.tag('draftType', d.draft_type) },
        { html: A.tag('draftStatus', d.status) },
        { html: isMockModel(d.model) ? U.tag('Mock 生成', 'warning') : '<span class="sub">' + U.esc(d.model || '—') + '</span>' },
        { html: U.esc(U.fmtTime(d.updated_at)) },
        { html: (active ? '<span class="tag tag-primary">当前</span>' : '') +
          '<a class="btn btn-sm" href="#/write?draft_id=' + encodeURIComponent(d.draft_id) + '">打开</a>' }
      ];
    });
    return U.card({
      title: '草稿列表',
      sub: 'GET /drafts?workbench_id=…&status=… · 共 ' + total + ' 条',
      tools: '<div class="row gap-2">' + U.seg(segItems, VIEW.status || '', 'dstatus') + '</div>',
      body: (drafts || []).length
        ? U.table(['标题', '类型', '状态', 'model', '更新时间', '操作'], rows, { scroll: true })
        : U.empty({ icon: 'write', title: '该筛选下没有草稿', desc: '使用上方「新建草稿」生成；没有 active 事实时先到品牌资料库补录。' })
    });
  }

  function draftDetailCard(wb, d, questions) {
    var q = (questions || []).filter(function (x) { return x.question_id === d.question_id; })[0];
    var counts = claimCounts(d.claims);
    var published = d.status === 'published';
    return U.card({
      title: '草稿详情',
      sub: 'GET /drafts/' + U.esc(A.shortId(d.draft_id)) + '… · 更新于 ' + U.esc(U.fmtTime(d.updated_at)),
      tools: '<a class="btn btn-sm" href="#/orders?draft_id=' + encodeURIComponent(d.draft_id) + '">去发布</a>' +
        (published ? '' : U.btn('重新核验', { size: 'sm', icon: 'checkCircle', attrs: 'data-draft-verify="' + U.esc(d.draft_id) + '"' }) +
          U.btn('重写无依据句', { size: 'sm', icon: 'refresh', attrs: 'data-draft-rewrite="' + U.esc(d.draft_id) + '"' }) +
          U.btn('保存并重核验', { size: 'sm', variant: 'primary', attrs: 'data-draft-save="' + U.esc(d.draft_id) + '"' })),
      body: '<div data-draft-action-err class="mb-4"></div>' +
        '<div class="row-wrap gap-3 mb-4">' + A.tag('draftStatus', d.status) + A.tag('draftType', d.draft_type) +
        '<span class="sub">model：' + modelTag(d.model) + '</span></div>' +
        (isMockModel(d.model)
          ? '<div class="banner warn mb-4">' + U.icon('warn', 17) +
            '<div>model=<b>' + U.esc(d.model) + '</b>：该历史草稿生成于未配置真实大模型时的测试桩环境；当前实战模式请点击「重新生成」由真实模型产出。</div></div>'
          : '') +
        (published
          ? '<div class="banner info mb-4">' + U.icon('info', 17) +
            '<div>该草稿已发布：后端规则为 published 不可变（PATCH / verify / rewrite 均返回 409 published draft is immutable），本页已禁用编辑、重写与重新核验。需要调整内容请新建草稿再发布。</div></div>'
          : '') +
        '<div class="grid-2" style="gap:var(--sp-4)">' +
        '<div>' +
        U.kv('标题', U.esc(d.title)) +
        U.kv('问题', q ? U.esc(U.truncate(q.text, 80)) : '<span class="mono-id">' + U.esc(d.question_id) + '</span>') +
        U.kv('question_id', '<span class="mono-id">' + U.esc(d.question_id) + '</span>') +
        '</div>' +
        '<div>' +
        U.kv('diagnosis_id', d.diagnosis_id ? '<a class="mono-id" href="#/diagnose?diagnosis_id=' + encodeURIComponent(d.diagnosis_id) + '">' + U.esc(d.diagnosis_id) + '</a>' : '<span class="sub">无</span>') +
        U.kv('创建时间', U.esc(U.fmtTime(d.created_at))) +
        U.kv('claim 分布', A.tag('claim', 'supported') + ' ' + counts.supported + ' · ' +
          A.tag('claim', 'unsupported') + ' ' + counts.unsupported + ' · ' +
          A.tag('claim', 'forbidden') + ' ' + counts.forbidden) +
        '</div></div>' +
        '<div class="sec-title">usage</div>' + usageHtml(d.usage) +
        '<div class="sec-title">正文（body_markdown，按 pre-wrap 原样转义展示）</div>' +
        '<div class="a4-draft-body pre-wrap">' + U.esc(d.body_markdown) + '</div>' +
        '<div class="sec-title">逐句核验 claims</div>' + claimsTable(d.claims) +
        '<div class="sec-title">编辑</div>' +
        '<div class="field"><label class="label">标题</label>' +
        '<input class="input" id="draftTitle" type="text" value="' + U.esc(d.title) + '"' + (published ? ' disabled' : '') + '></div>' +
        '<div class="field"><label class="label">正文（markdown 文本，保存后自动重核验）</label>' +
        '<textarea class="textarea" id="draftBody" rows="10"' + (published ? ' disabled' : '') + '>' + U.esc(d.body_markdown) + '</textarea></div>' +
        '<div class="sub">PATCH /drafts/{id} 只接受 title / body_markdown；未通过核验时状态为 rejected，发布将被 409 拦截。重写只针对 unsupported / forbidden 句子。</div>'
    });
  }

  G.views = G.views || {};
  G.views.write = async function (ctx) {
    ensureWb(ctx.workbench);
    var wb = ctx.workbench;
    var wantedDraftId = ctx.params.draft_id || null;
    var prefillQ = ctx.params.question_id || '';
    var prefillDiag = ctx.params.diagnosis_id || '';

    var results = await Promise.all([
      G.api.questions(wb.workbench_id, { limit: 100, offset: 0 }),
      G.api.drafts(wb.workbench_id, { status: VIEW.status || null, limit: 50, offset: 0 })
    ]);
    var questions = results[0].items || [];
    var drafts = results[1].items || [];
    var total = results[1].total || drafts.length;

    var selected = wantedDraftId
      ? drafts.filter(function (d) { return d.draft_id === wantedDraftId; })[0] || null
      : drafts[0] || null;
    var selectedErr = null;
    if (wantedDraftId && !selected) {
      try {
        var one = await G.api.draft(wantedDraftId);
        if (one.workbench_id === wb.workbench_id) selected = one;
        else selectedErr = { message: '该草稿不属于当前工作台「' + wb.name + '」。', status: 404 };
      } catch (e) {
        selectedErr = e;
      }
    }

    var html = '<div class="banner info mb-5">' + U.icon('info', 17) +
      '<div>工作台：<b>' + U.esc(wb.name) + '</b> · 问题 <b>' + results[0].total + '</b> 个 · 当前筛选下草稿 <b>' + total +
      '</b> 篇。生成、逐句核验与重写全部走真实模型后端。</div></div>';

    html += '<div class="grid-2 mb-5">' + newDraftCard(wb, questions, prefillQ, prefillDiag) +
      draftsListCard(drafts, total, selected) + '</div>';

    if (selectedErr) {
      html += U.card({
        title: '草稿详情',
        body: U.errorBar(selectedErr) +
          '<div class="sub mt-4">draft_id ' + U.esc(wantedDraftId) + ' 无法读取或不属于当前工作台。</div>'
      });
    } else if (selected) {
      html += draftDetailCard(wb, selected, questions);
    } else {
      html += U.card({
        body: U.empty({ icon: 'write', title: '尚未选择草稿', desc: '从上方列表打开一篇草稿，或直接新建。' })
      });
    }

    return html;
  };

  G.views.write.mount = function (ctx) {
    var wb = ctx.workbench;

    document.querySelectorAll('[data-dstatus]').forEach(function (b) {
      b.addEventListener('click', function () {
        VIEW.status = b.getAttribute('data-dstatus') || '';
        G.app.render();
      });
    });

    var createBtn = document.querySelector('[data-draft-create]');
    if (createBtn) {
      createBtn.addEventListener('click', async function () {
        var qEl = document.getElementById('newDraftQuestion');
        var tEl = document.getElementById('newDraftType');
        var err = document.querySelector('[data-draft-create-err]');
        if (err) err.innerHTML = '';
        if (!qEl || !qEl.value) {
          if (err) { err.innerHTML = U.errorBar('请选择问题'); G.app.fillIcons(err); }
          return;
        }
        var body = { workbench_id: wb.workbench_id, question_id: qEl.value, draft_type: tEl.value };
        var diag = createBtn.getAttribute('data-diagnosis');
        if (diag) body.diagnosis_id = diag;
        createBtn.disabled = true;
        createBtn.textContent = '正在生成并核验…';
        try {
          var d = await G.api.createDraft(body);
          var c = claimCounts(d.claims);
          G.app.toast('草稿已生成：' + A.label('draftStatus', d.status) + '（supported ' + c.supported +
            ' / unsupported ' + c.unsupported + ' / forbidden ' + c.forbidden + '）');
          go('#/write?draft_id=' + encodeURIComponent(d.draft_id));
        } catch (e) {
          createBtn.disabled = false;
          createBtn.textContent = '生成草稿';
          if (err) { err.innerHTML = U.errorBar(e); G.app.fillIcons(err); }
          G.app.toast('生成失败：' + e.message, 'warn');
        }
      });
    }

    var verifyBtn = document.querySelector('[data-draft-verify]');
    if (verifyBtn) {
      var verifyId = verifyBtn.getAttribute('data-draft-verify');
      verifyBtn.addEventListener('click', async function () {
        var err = document.querySelector('[data-draft-action-err]');
        if (err) err.innerHTML = '';
        verifyBtn.disabled = true;
        try {
          var d = await G.api.verifyDraft(verifyId);
          var c = claimCounts(d.claims);
          G.app.toast('核验完成：' + A.label('draftStatus', d.status) + '（unsupported ' + c.unsupported + ' / forbidden ' + c.forbidden + '）');
          G.app.render();
        } catch (e) {
          verifyBtn.disabled = false;
          if (err) { err.innerHTML = U.errorBar(e); G.app.fillIcons(err); }
          G.app.toast('核验失败：' + e.message, 'warn');
        }
      });
    }

    var saveBtn = document.querySelector('[data-draft-save]');
    if (saveBtn) {
      var saveId = saveBtn.getAttribute('data-draft-save');
      saveBtn.addEventListener('click', async function () {
        var err = document.querySelector('[data-draft-action-err]');
        if (err) err.innerHTML = '';
        var titleEl = document.getElementById('draftTitle');
        var bodyEl = document.getElementById('draftBody');
        var payload = {};
        if (titleEl) payload.title = titleEl.value;
        if (bodyEl) payload.body_markdown = bodyEl.value;
        if (!payload.title && !payload.body_markdown) {
          if (err) { err.innerHTML = U.errorBar('标题与正文不能同时为空'); G.app.fillIcons(err); }
          return;
        }
        saveBtn.disabled = true;
        try {
          var d = await G.api.patchDraft(saveId, payload);
          G.app.toast('已保存并重核验：' + A.label('draftStatus', d.status));
          G.app.render();
        } catch (e) {
          saveBtn.disabled = false;
          if (err) { err.innerHTML = U.errorBar(e); G.app.fillIcons(err); }
          G.app.toast('保存失败：' + e.message, 'warn');
        }
      });
    }

    var rewriteBtn = document.querySelector('[data-draft-rewrite]');
    if (rewriteBtn) {
      var rewriteId = rewriteBtn.getAttribute('data-draft-rewrite');
      rewriteBtn.addEventListener('click', function () {
        U.modal({
          title: '重写无依据 / 禁用词句子',
          wide: true,
          body: '<div class="field"><label class="label">重写指令（必填）</label>' +
            '<textarea class="textarea" id="rewriteInstruction" rows="4" placeholder="例如：只用品牌事实库中的信息改写无依据句，不要新增数字。"></textarea></div>' +
            '<div class="sub">POST /drafts/{id}/rewrite 只对 unsupported / forbidden 句子调用 LLM；没有可重写句子时后端返回 409，本对话框会显示真实错误。</div>' +
            '<div data-rewrite-err class="mt-4"></div>',
          foot: U.btn('取消', { attrs: 'data-close' }) +
            U.btn('提交重写', { variant: 'primary', icon: 'refresh', attrs: 'data-rewrite-submit' }),
          onMount: function (dialog) {
            var submit = dialog.querySelector('[data-rewrite-submit]');
            submit.addEventListener('click', async function () {
              var input = dialog.querySelector('#rewriteInstruction');
              var err = dialog.querySelector('[data-rewrite-err]');
              var instruction = input ? input.value.trim() : '';
              if (!instruction) {
                if (err) { err.innerHTML = U.errorBar('重写指令不能为空'); G.app.fillIcons(err); }
                return;
              }
              submit.disabled = true;
              try {
                var d = await G.api.rewriteDraft(rewriteId, instruction);
                U.closeModal();
                G.app.toast('重写完成：' + A.label('draftStatus', d.status));
                G.app.render();
              } catch (e) {
                submit.disabled = false;
                if (err) { err.innerHTML = U.errorBar(e); G.app.fillIcons(err); }
              }
            });
          }
        });
      });
    }
  };
})();