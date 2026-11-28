/* ============================================================
   views-publish.js — 发布订单 / 渠道 / 渠道计划（100% 真实 A4 API）
   - GET/POST /publications；POST /publications/{id}/retest → GET /jobs/{id}
   - GET /publications/{id}/comparison（before/after/CI/significant/sample_count）
   - 渠道为契约固定沙箱常量，页面绝不展示 DA/粉丝/报价等虚构指标
   ============================================================ */
(function () {
  var G = window.GEO, U = G.ui, A = G.a4;
  var TERMINAL = { succeeded: 1, failed: 1, cancelled: 1 };
  var METRIC_ORDER = ['visibility_score', 'mention_rate', 'top1_rate', 'top3_rate'];

  function go(hash) {
    if (location.hash === hash) G.app.render();
    else location.hash = hash;
  }

  function metricLabel(name) {
    var map = {
      visibility_score: 'AI 可见度得分',
      mention_rate: '品牌提及率',
      top1_rate: '首位推荐率',
      top3_rate: 'TOP3 推荐率'
    };
    return map[name] || name;
  }

  function metricValue(m) {
    if (!m) return '<span class="sub">—</span>';
    return '<b class="mono">' + U.fmtNum(m.value) + '</b><div class="sub">CI [' + U.fmtNum(m.ci_low) + '~' + U.fmtNum(m.ci_high) + ']</div>';
  }

  function safeUrl(url) {
    var s = String(url || '');
    if (!/^https?:\/\//i.test(s)) return null;
    return s;
  }

  function draftTitleMap(drafts) {
    var map = {};
    (drafts || []).forEach(function (d) { map[d.draft_id] = d.title; });
    return map;
  }

  async function fetchAllPublications(wid) {
    var all = [], total = 0, page = 0, limit = 100;
    while (page < 10) {
      var res = await G.api.publications(wid, { limit: limit, offset: page * limit });
      total = res.total || 0;
      all = all.concat(res.items || []);
      if (all.length >= total || !(res.items || []).length) break;
      page += 1;
    }
    return { items: all, total: total };
  }

  function comparisonTable(cmp) {
    var keys = METRIC_ORDER.slice();
    Object.keys(cmp.before || {}).forEach(function (k) { if (keys.indexOf(k) < 0) keys.push(k); });
    Object.keys(cmp.after || {}).forEach(function (k) { if (keys.indexOf(k) < 0) keys.push(k); });
    var rows = keys.map(function (k) {
      var b = (cmp.before || {})[k], a = (cmp.after || {})[k], d = (cmp.delta || {})[k];
      return [
        { html: '<b>' + U.esc(metricLabel(k)) + '</b><div class="sub mono">' + U.esc(k) + '</div>' },
        { html: metricValue(b), cls: 'num' },
        { html: metricValue(a), cls: 'num' },
        { html: d ? '<b class="mono">' + (d.value > 0 ? '+' : '') + U.fmtNum(d.value) + '</b>' +
          '<div class="sub">CI [' + U.fmtNum(d.ci_low) + '~' + U.fmtNum(d.ci_high) + ']</div>' : '<span class="sub">—</span>', cls: 'num' },
        { html: d ? U.tag(d.significant ? '显著' : '不显著', d.significant ? 'success' : 'neutral') : '<span class="sub">—</span>' }
      ];
    });
    var beforeSamples = cmp.sample_count_before, afterSamples = cmp.sample_count_after;
    var n1 = Number(beforeSamples) <= 1 || Number(afterSamples) <= 1;
    return '<div class="banner ' + (n1 ? 'warn' : 'info') + ' mb-4">' + U.icon(n1 ? 'warn' : 'info', 17) +
      '<div>样本量：复测前 <b>n=' + U.esc(beforeSamples) + '</b>，复测后 <b>n=' + U.esc(afterSamples) + '</b>。' +
      (n1 ? '样本 n=1 时区间退化，仅反映单次实验结果，建议多采样（samples≥3）后再评估统计学显著性。' : '显著性来自后端对 delta 的重抽样区间（不显著不等于无变化）。') +
      '</div></div>' +
      U.table(['指标', { t: '复测前', cls: 'num' }, { t: '复测后', cls: 'num' }, { t: 'delta', cls: 'num' }, '是否显著'], rows, { scroll: true }) +
      '<div class="sub mt-3">baseline_run_id <span class="mono-id">' + U.esc(cmp.baseline_run_id) + '</span> · retest_run_id <span class="mono-id">' + U.esc(cmp.retest_run_id) + '</span> · brand ' + U.esc(cmp.brand_name) + '</div>' +
      A.rawJsonDetails(cmp, '查看 comparison 原始响应');
  }

  function publicationRow(p, titles, selected, canRetest) {
    var url = safeUrl(p.url);
    return [
      { html: '<span class="strong">' + U.esc(U.truncate(titles[p.draft_id] || '（草稿未在前 100 条列表中）', 34)) + '</span>' +
        '<div class="sub mono-id">' + U.esc(p.draft_id) + '</div>' },
      { html: A.tag('channel', p.channel) },
      { html: U.statusTag(p.status) },
      { html: '<span class="mono-id">' + U.esc(A.shortId(p.corpus_version_id)) + '</span>' +
        (p.document_id ? '<div class="sub mono-id">' + U.esc(A.shortId(p.document_id)) + '</div>' : '') },
      { html: url ? '<a class="mono" href="' + U.esc(url) + '" target="_blank" rel="noopener noreferrer">' + U.esc(U.truncate(url, 40)) + '</a>' : '<span class="sub">—</span>' },
      { html: '<div>' + U.esc(U.fmtTime(p.published_at || p.created_at)) + '</div>' +
        (p.retest_run_id ? '<div class="sub mono-id">复测 ' + U.esc(A.shortId(p.retest_run_id)) + '</div>' : '') },
      { html: '<div class="row gap-2">' +
        '<a class="btn btn-sm' + (selected ? ' btn-primary' : '') + '" href="#/orders?publication_id=' + encodeURIComponent(p.publication_id) + '">对比</a>' +
        (p.status === 'published'
          ? U.btn('复测', { size: 'sm', icon: 'refresh', attrs: 'data-retest="' + U.esc(p.publication_id) + '"' })
          : U.btn('复测', { size: 'sm', disabled: true, title: '仅 published 记录可复测' })) +
        '</div>' }
    ];
  }

  /* ============================ 发布订单 ============================ */
  G.views = G.views || {};
  G.views.orders = async function (ctx) {
    var wb = ctx.workbench;
    var wantedDraft = ctx.params.draft_id || '';
    var wantedPub = ctx.params.publication_id || '';

    var results = await Promise.all([
      G.api.drafts(wb.workbench_id, { limit: 100, offset: 0 }),
      G.api.publications(wb.workbench_id, { limit: 50, offset: 0 })
    ]);
    var drafts = results[0].items || [];
    var pubs = results[1].items || [];
    var titles = draftTitleMap(drafts);
    var releasable = drafts.filter(function (d) { return d.status === 'verified' || d.status === 'published'; });
    var publishedCount = releasable.filter(function (d) { return d.status === 'published'; }).length;
    var usedByDraft = {};
    pubs.forEach(function (p) {
      (usedByDraft[p.draft_id] = usedByDraft[p.draft_id] || {})[p.channel] = p.status;
    });

    var selectedPub = pubs.filter(function (p) { return p.publication_id === wantedPub; })[0] || null;
    var pubErr = null;
    if (wantedPub && !selectedPub) {
      try {
        var one = await G.api.publication(wantedPub);
        if (one.workbench_id === wb.workbench_id) selectedPub = one;
        else pubErr = { message: '该发布记录不属于当前工作台。', status: 404 };
      } catch (e) { pubErr = e; }
    }

    var cmp = null, cmpErr = null;
    if (selectedPub && selectedPub.retest_run_id) {
      try { cmp = await G.api.comparison(selectedPub.publication_id); }
      catch (e) { cmpErr = e; }
    }

    var createBody;
    if (!releasable.length) {
      createBody = U.empty({
        icon: 'checkCircle',
        title: '没有可发布的草稿',
        desc: 'POST /publications 只接受 status=verified 或 published 的草稿。请先到写作工作台生成并核验草稿。',
        action: '<div class="row-wrap gap-2"><a class="btn btn-primary" href="#/write">去写作</a><a class="btn" href="#/orders">刷新</a></div>'
      });
    } else {
      var initialDraft = releasable.filter(function (d) { return d.draft_id === wantedDraft; })[0] || releasable[0];
      var initialUsed = Object.keys(usedByDraft[initialDraft.draft_id] || {});
      createBody = '<div class="form-row">' +
        '<div class="field" style="flex:2"><label class="label">可发布草稿（verified / published）</label>' +
        '<select class="select" id="pubDraft">' + releasable.map(function (d) {
          var used = Object.keys(usedByDraft[d.draft_id] || {});
          return '<option value="' + U.esc(d.draft_id) + '" data-used="' + U.esc(used.join(',')) + '"' +
            (d.draft_id === initialDraft.draft_id ? ' selected' : '') + '>' +
            U.esc(U.truncate(d.title, 46)) + ' · ' + U.esc(A.label('draftStatus', d.status)) + ' · ' + U.esc(A.shortId(d.draft_id)) + '</option>';
        }).join('') + '</select></div>' +
        '<div class="field" style="max-width:240px"><label class="label">渠道（沙箱模拟渠道）</label>' +
        '<select class="select" id="pubChannel">' + A.CHANNELS.map(function (c) {
          var hit = initialUsed.indexOf(c.id) >= 0;
          return '<option value="' + U.esc(c.id) + '" data-base="' + U.esc(c.label + '（' + c.id + '）') + '"' + (hit ? ' disabled' : '') + '>' +
            U.esc(c.label + '（' + c.id + '）' + (hit ? ' · 已发布' : '')) + '</option>';
        }).join('') + '</select>' +
        '<div class="sub mt-1" data-pub-channel-note></div></div></div>' +
        '<div class="sub">渠道为契约固定沙箱常量：hosted_site=owned/0.80，其余=third_party/0.65；不代表真实收录或流量。' +
        '同一草稿可按不同渠道分别发布；同一 (draft_id, channel) 重复提交时后端幂等返回已有记录（HTTP 200）。</div>' +
        '<div class="row-wrap gap-3 mt-4">' + U.btn('创建发布记录', { variant: 'primary', icon: 'publish', attrs: 'data-pub-create' }) +
        '<span class="sub">可发布 ' + releasable.length + ' 篇（已发布 ' + publishedCount + ' 篇）</span></div>' +
        '<div data-pub-create-err class="mt-4"></div>';
    }

    var rows = pubs.map(function (p) { return publicationRow(p, titles, selectedPub && p.publication_id === selectedPub.publication_id, true); });

    var html = '<div class="banner info mb-5">' + U.icon('info', 17) +
      '<div><b>实验对照发布渠道</b>：各渠道写入独立不可变语料版本并由可控 RAG + DeepSeek 引擎执行复测对比；如需实际外发，可结合托管站导出包进行部署或复制到对应平台发布。</div></div>' +
      '<div class="grid-2 mb-5">' +
      U.card({
        title: '创建发布记录',
        sub: 'POST /publications · 接受 verified / published 草稿',
        body: createBody
      }) +
      U.card({
        title: '发布记录',
        sub: 'GET /publications?workbench_id=… · 共 ' + (results[1].total || pubs.length) + ' 条（显示前 50 条）',
        body: pubs.length
          ? U.table(['草稿', '渠道', '状态', 'corpus / document', 'url', '发布 / 复测', '操作'], rows, { scroll: true })
          : U.empty({ icon: 'publish', title: '还没有发布记录', desc: '从已核验草稿创建第一条沙箱发布记录。' })
      }) + '</div>' +
      '<div data-retest-host class="mb-5"></div>';

    html += U.card({
      title: '复测对比',
      sub: selectedPub
        ? ('publication ' + U.esc(A.shortId(selectedPub.publication_id)) + '… · ' + A.channelLabel(selectedPub.channel) + ' · ' + U.esc(selectedPub.status))
        : 'GET /publications/{id}/comparison',
      tools: selectedPub && selectedPub.status === 'published'
        ? U.btn('复测并刷新对比', { size: 'sm', icon: 'refresh', attrs: 'data-retest="' + U.esc(selectedPub.publication_id) + '"' })
        : '',
      body: !selectedPub
        ? (pubErr ? U.errorBar(pubErr) : U.empty({
          icon: 'trend',
          title: '选择一条发布记录',
          desc: '点击列表中的「对比」查看复测前后指标；没有复测记录的发布记录不会显示任何对比数字。'
        }))
        : (!selectedPub.retest_run_id
          ? U.empty({
            icon: 'refresh',
            title: '尚未复测',
            desc: '该发布记录还没有 retest_run_id。点击「复测并刷新对比」触发 POST /publications/{id}/retest，轮询 Job 完成后再请求 comparison。'
          })
          : (cmp
            ? comparisonTable(cmp)
            : '<div>' + U.errorBar(cmpErr) + '<div class="sub mt-3">comparison 只有在复测 Job succeeded 后才可用；当前如实显示后端状态，不展示任何占位数字。</div></div>'))
    });

    return html;
  };

  G.views.orders.mount = function (ctx) {
    var createBtn = document.querySelector('[data-pub-create]');
    var draftSel = document.getElementById('pubDraft');
    var channelSel = document.getElementById('pubChannel');

    function syncChannelOptions() {
      if (!draftSel || !channelSel) return;
      var opt = draftSel.options[draftSel.selectedIndex];
      var used = ((opt && opt.getAttribute('data-used')) || '').split(',').filter(Boolean);
      var first = null;
      Array.prototype.forEach.call(channelSel.options, function (o) {
        var hit = used.indexOf(o.value) >= 0;
        o.disabled = hit;
        o.textContent = (o.getAttribute('data-base') || o.value) + (hit ? ' · 已发布' : '');
        if (!hit && !first) first = o;
      });
      channelSel.value = first ? first.value : '';
      if (createBtn) createBtn.disabled = !first;
      var note = document.querySelector('[data-pub-channel-note]');
      if (note) {
        if (!used.length) note.textContent = '该草稿尚未发布，可选择任一沙箱渠道。';
        else if (used.length >= A.CHANNELS.length) note.textContent = '该草稿已覆盖全部 ' + A.CHANNELS.length + ' 个沙箱渠道，无法再创建新发布记录。';
        else note.textContent = '该草稿已发布渠道：' + used.map(function (ch) { return A.channelLabel(ch); }).join('、') +
          '；已发布渠道不可重复创建，请选择其余渠道。';
      }
    }

    if (draftSel) draftSel.addEventListener('change', syncChannelOptions);
    syncChannelOptions();

    if (createBtn) {
      createBtn.addEventListener('click', async function () {
        var dEl = document.getElementById('pubDraft');
        var cEl = document.getElementById('pubChannel');
        var err = document.querySelector('[data-pub-create-err]');
        if (err) err.innerHTML = '';
        if (!dEl || !dEl.value || !cEl || !cEl.value) {
          if (err) { err.innerHTML = U.errorBar('请选择可发布草稿与未发布渠道'); G.app.fillIcons(err); }
          return;
        }
        createBtn.disabled = true;
        try {
          var p = await G.api.createPublication({
            workbench_id: ctx.workbench.workbench_id,
            draft_id: dEl.value,
            channel: cEl.value
          });
          G.app.toast('发布记录已创建：' + A.channelLabel(p.channel) + ' · ' + p.status);
          go('#/orders?publication_id=' + encodeURIComponent(p.publication_id));
        } catch (e) {
          createBtn.disabled = false;
          if (err) { err.innerHTML = U.errorBar(e); G.app.fillIcons(err); }
          G.app.toast('创建失败：' + e.message, 'warn');
        }
      });
    }

    document.querySelectorAll('[data-retest]').forEach(function (btn) {
      btn.addEventListener('click', async function () {
        var publicationId = btn.getAttribute('data-retest');
        var host = document.querySelector('[data-retest-host]');
        btn.disabled = true;
        if (host) {
          host.innerHTML = U.card({
            title: '复测任务',
            sub: 'POST /publications/' + U.esc(A.shortId(publicationId)) + '…/retest · 提交中',
            body: '<div class="row-wrap gap-3"><span data-retest-text>正在提交复测…</span></div>' +
              '<div class="progress mt-3"><i style="width:0%"></i></div>'
          });
        }
        try {
          var r = await G.api.retestPublication(publicationId);
          if (host) {
            host.querySelector('[data-retest-text]').textContent = '复测 Job 已提交：' + r.job_id + ' · 等待执行…';
          }
          G.app.toast('复测任务已提交：' + A.shortId(r.job_id));
          G.poll.start('orders-retest:' + r.job_id, async function () {
            var panel = document.querySelector('[data-retest-host]');
            if (!panel) return;
            try {
              var j = await G.api.job(r.job_id);
              var txt = panel.querySelector('[data-retest-text]');
              var bar = panel.querySelector('.progress > i');
              if (txt) txt.textContent = 'Job ' + j.status + ' · progress ' + j.progress + '% · completed ' + j.completed + '/' + j.total + (j.failed ? ' · failed ' + j.failed : '');
              if (bar) bar.style.width = j.progress + '%';
              if (TERMINAL[j.status]) {
                G.poll.stop();
                if (j.status === 'succeeded') {
                  G.app.toast('复测完成，加载前后对比');
                  go('#/orders?publication_id=' + encodeURIComponent(publicationId));
                } else {
                  if (panel) {
                    panel.innerHTML = U.card({
                      title: '复测未成功',
                      sub: 'Job ' + U.esc(j.job_id),
                      body: U.errorBar({
                        message: '复测 Job ' + j.status + '：' + (j.error_message || '后端未返回 error_message') +
                          (j.error_code ? '（' + j.error_code + '）' : ''),
                        status: j.status
                      }) + '<div class="sub mt-3">job 失败 / 取消时不会生成 comparison，本页不展示任何对比数字。</div>' +
                        '<div class="row-wrap gap-2 mt-4"><a class="btn btn-sm" href="#/monitor">去监测查看 Job</a>' +
                        '<button class="btn btn-sm" type="button" data-retest-refresh>刷新页面</button></div>'
                    });
                    G.app.fillIcons(panel);
                    var again = panel.querySelector('[data-retest-refresh]');
                    if (again) again.addEventListener('click', function () { G.app.render(); });
                  }
                }
              }
            } catch (e) { /* 单次轮询失败不打断，下次重试 */ }
          }, 1200);
        } catch (e) {
          if (host) {
            host.innerHTML = U.card({
              title: '复测提交失败',
              body: U.errorBar(e) + '<div class="sub mt-3">POST /publications/{id}/retest 返回真实错误，未进行任何本地伪造。</div>'
            });
            G.app.fillIcons(host);
          }
          btn.disabled = false;
          G.app.toast('复测提交失败：' + e.message, 'warn');
        }
      });
    });
  };

  /* ============================ 渠道 ============================ */
  G.views.channels = async function (ctx) {
    var wb = ctx.workbench;
    var res = await fetchAllPublications(wb.workbench_id);
    var pubs = res.items || [];
    var byChannel = {};
    A.CHANNELS.forEach(function (c) { byChannel[c.id] = { total: 0, published: 0, last: null }; });
    pubs.forEach(function (p) {
      if (!byChannel[p.channel]) byChannel[p.channel] = { total: 0, published: 0, last: null };
      byChannel[p.channel].total += 1;
      if (p.status === 'published') {
        byChannel[p.channel].published += 1;
        var t = p.published_at || p.created_at;
        if (t && (!byChannel[p.channel].last || t > byChannel[p.channel].last)) byChannel[p.channel].last = t;
      }
    });

    var rows = A.CHANNELS.map(function (c) {
      var s = byChannel[c.id];
      return [
        { html: '<b>' + U.esc(c.label) + '</b><div class="sub mono">' + U.esc(c.id) + '</div>' },
        { html: A.tag('channel', c.id) },
        { html: c.source === 'owned' ? U.tag('自有站 owned', 'success') : U.tag('第三方 third_party', 'neutral') },
        { html: '<b class="mono">' + U.esc(c.authority) + '</b><div class="sub">契约固定权重常量</div>' },
        { html: '<b class="mono">' + s.total + '</b><div class="sub">真实发布记录</div>' },
        { html: '<b class="mono">' + s.published + '</b><div class="sub">status=published</div>' },
        { html: s.last ? U.esc(U.fmtTime(s.last)) : '<span class="sub">无发布</span>' }
      ];
    });

    return '<div class="banner warn mb-5">' + U.icon('warn', 17) +
      '<div><b>沙箱模拟渠道，不代表真实收录 / 流量</b>。渠道清单与权重是契约 §8 的固定常量（hosted_site=owned/0.80，其余=third_party/0.65），不是抓取或估算的渠道指标；发布数来自 GET /publications 的真实记录。</div></div>' +
      U.card({
        title: '渠道清单与真实发布量',
        sub: '固定 5 个沙箱渠道 · 共 ' + res.total + ' 条发布记录' + (pubs.length < res.total ? '（当前仅统计前 ' + pubs.length + ' 条）' : ''),
        tools: '<a class="btn btn-sm btn-primary" href="#/orders">去创建发布</a>',
        body: U.table(['渠道', '枚举', '来源', '权威度常量', '发布记录数', '已发布', '最近发布'], rows, { scroll: true }) +
          '<div class="sub mt-3">本页不提供 DA、粉丝数、报价或任何渠道效果评分；这些数据后端尚未接入。</div>'
      }) +
      U.card({
        title: '渠道计划入口',
        sub: '按已核验草稿与真实发布记录计算缺口',
        body: '<div class="row-wrap gap-3"><a class="btn" href="#/channel-plan">查看渠道计划</a>' +
          '<a class="btn" href="#/write">去写作</a><span class="sub">渠道计划只计算「已核验未发布」的覆盖缺口，不发明渠道效果分。</span></div>'
      });
  };

  /* ============================ 渠道计划 ============================ */
  G.views['channel-plan'] = async function (ctx) {
    var wb = ctx.workbench;
    var results = await Promise.all([
      G.api.drafts(wb.workbench_id, { status: 'verified', limit: 100, offset: 0 }),
      G.api.drafts(wb.workbench_id, { status: 'published', limit: 100, offset: 0 }),
      fetchAllPublications(wb.workbench_id),
      G.api.questions(wb.workbench_id, { limit: 100, offset: 0 })
    ]);
    var plannable = (results[0].items || []).concat(results[1].items || []);
    var pubs = results[2].items || [];
    var questions = results[3].items || [];
    var qMap = {};
    questions.forEach(function (q) { qMap[q.question_id] = q.text; });

    var pubByDraft = {};
    pubs.forEach(function (p) {
      (pubByDraft[p.draft_id] = pubByDraft[p.draft_id] || []).push(p);
    });

    var channelCoverage = {};
    A.CHANNELS.forEach(function (c) { channelCoverage[c.id] = 0; });
    plannable.forEach(function (d) {
      var seen = {};
      (pubByDraft[d.draft_id] || []).forEach(function (p) { seen[p.channel] = 1; });
      Object.keys(seen).forEach(function (ch) { if (channelCoverage[ch] != null) channelCoverage[ch] += 1; });
    });

    var totalGaps = 0;
    var rows = plannable.map(function (d) {
      var list = pubByDraft[d.draft_id] || [];
      var seen = {};
      list.forEach(function (p) { seen[p.channel] = 1; });
      var missing = A.CHANNELS.filter(function (c) { return !seen[c.id]; });
      totalGaps += missing.length;
      return [
        { html: '<b>' + U.esc(U.truncate(d.title, 40)) + '</b><div class="sub mono-id">' + U.esc(d.draft_id) + '</div>' +
          '<div class="mt-1">' + A.tag('draftStatus', d.status) + '</div>' },
        { html: qMap[d.question_id] ? U.esc(U.truncate(qMap[d.question_id], 46)) : '<span class="mono-id">' + U.esc(d.question_id) + '</span>' },
        { html: list.length ? list.map(function (p) { return A.tag('channel', p.channel); }).join(' ') : '<span class="sub">尚未发布</span>' },
        { html: missing.length
          ? missing.map(function (c) { return A.tag('channel', c.id); }).join(' ')
          : U.tag('已覆盖全部渠道', 'success') },
        { html: '<b class="mono">' + missing.length + '</b>' },
        { html: '<a class="btn btn-sm' + (missing.length ? ' btn-primary' : '') + '" href="#/orders?draft_id=' + encodeURIComponent(d.draft_id) + '">' + (missing.length ? '去发布' : '查看发布') + '</a>' }
      ];
    });

    var covRows = A.CHANNELS.map(function (c) {
      return [
        { html: A.tag('channel', c.id) },
        { html: U.esc(c.label) },
        { html: '<b class="mono">' + (channelCoverage[c.id] || 0) + '</b> / ' + plannable.length + ' 篇可规划草稿' },
        { html: '<a class="btn btn-sm btn-ghost" href="#/channels">渠道说明</a>' }
      ];
    });

    return '<div class="banner info mb-5">' + U.icon('info', 17) +
      '<div>渠道计划只根据真实「可发布草稿（verified / published）」与 GET /publications 记录，计算尚未发布的渠道缺口；不包含任何编造的渠道效果评分或流量预测。</div></div>' +
      U.card({
        title: '可发布草稿覆盖情况',
        sub: 'GET /drafts?status=verified + status=published · 共 ' + plannable.length + ' 篇 · 缺失渠道合计 ' + totalGaps,
        body: plannable.length
          ? U.table(['草稿', '问题', '已发布渠道', '尚未发布渠道', '缺口数', '操作'], rows, { scroll: true })
          : U.empty({
            icon: 'checkCircle',
            title: '没有可规划的草稿',
            desc: '先用写作工作台生成草稿并通过逐句核验，渠道计划才会有真实输入。',
            action: '<a class="btn btn-primary" href="#/write">去写作</a>'
          })
      }) +
      U.card({
        title: '各渠道覆盖',
        sub: '分母为当前可规划草稿数；不是渠道效果指标',
        body: plannable.length ? U.table(['渠道', '名称', '已覆盖草稿', '说明'], covRows, { scroll: true })
          : '<div class="sub">暂无可统计的草稿。</div>'
      });
  };
})();