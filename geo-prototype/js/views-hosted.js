/* ============================================================
   views-hosted.js — 托管知识站 / 改造包交付（100% 真实 A4 API）
   - GET/POST /hosted-sites/{workbench_id}；GET export → blob 下载
   - GET /diagnoses → GET /diagnoses/{id}/retrofit-package → blob 下载
   - 未构建显示真实空状态；404 / 409 / 422 一律显示后端原文
   ============================================================ */
(function () {
  var G = window.GEO, U = G.ui, A = G.a4;

  function go(hash) {
    if (location.hash === hash) G.app.render();
    else location.hash = hash;
  }

  function fmtSize(n) {
    if (n == null) return '—';
    if (n < 1024) return n + ' B';
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
    return (n / 1024 / 1024).toFixed(2) + ' MB';
  }

  /* ============================ 托管知识站 ============================ */
  G.views = G.views || {};
  G.views['hosted-site'] = async function (ctx) {
    var wb = ctx.workbench;
    var site = null, siteErr = null;
    try { site = await G.api.hostedSite(wb.workbench_id); }
    catch (e) { siteErr = e; }

    var built = site && site.built_at;
    var head = '<div class="banner info mb-5">' + U.icon('info', 17) +
      '<div>托管站是本地沙箱静态产物：只收录该工作台 <b>channel=hosted_site</b> 且发布记录 / 草稿均为 <b>published</b> 的内容，' +
      '不伪造未发布页面。构建与导出均调用真实后端；文件列表、缺失项原样展示。</div></div>';

    if (siteErr) {
      var notFound = siteErr.status === 404;
      return head + U.card({
        title: '托管知识站',
        sub: 'GET /hosted-sites/' + U.esc(wb.workbench_id),
        tools: U.btn('构建托管站', { variant: 'primary', size: 'sm', icon: 'publish', attrs: 'data-site-build' }),
        body: U.errorBar(siteErr) +
          '<div class="sub mt-3">' + (notFound
            ? '接口返回 404。契约要求「未构建返回 200 空状态」，因此该 404 通常表示当前后端进程尚未加载 A4c 托管站路由；请确认后端已更新并重启。在接口可用前，构建/导出同样会失败，本页不会伪造站点内容。'
            : '读取托管站失败，页面不展示任何占位文件或页面清单。') + '</div>' +
          '<div data-site-action-err class="mt-4"></div>'
      });
    }

    var builtAt = site.built_at;
    var pageCount = site.page_count || 0;
    var files = site.files || [];
    var pages = site.pages || [];
    var missing = site.missing || [];

    var stats = '<div class="a4-stat-row mb-4">' +
      '<div class="a4-stat"><div class="sub">构建时间 built_at</div><div class="a4-stat-val mono" style="font-size:14px">' +
      (builtAt ? U.esc(U.fmtTime(builtAt)) : '未构建') + '</div></div>' +
      '<div class="a4-stat"><div class="sub">页面数 page_count</div><div class="a4-stat-val mono">' + U.esc(pageCount) + '</div></div>' +
      '<div class="a4-stat"><div class="sub">文件数 files</div><div class="a4-stat-val mono">' + U.esc(files.length) + '</div></div>' +
      '<div class="a4-stat"><div class="sub">缺失项 missing</div><div class="a4-stat-val mono">' + U.esc(missing.length) + '</div></div>' +
      '</div>';

    var pageRows = pages.map(function (p) {
      var url = /^https?:\/\//i.test(String(p.url || '')) ? p.url : null;
      return [
        { html: '<b>' + U.esc(p.title || '（无标题）') + '</b><div class="sub mono-id">' + U.esc(p.publication_id) + '</div>' },
        { html: '<span class="mono">pages/' + U.esc(p.slug) + '.html</span>' },
        { html: url ? '<a class="mono" href="' + U.esc(url) + '" target="_blank" rel="noopener noreferrer">' + U.esc(U.truncate(url, 44)) + '</a>' : '<span class="sub">publication.url 为空</span>' },
        { html: p.published_at ? U.esc(U.fmtTime(p.published_at)) : '<span class="sub">—</span>' },
        { html: '<span class="mono-id">' + U.esc(A.shortId(p.draft_id)) + '…</span>' }
      ];
    });

    var missingRows = missing.map(function (m) {
      return [
        { html: '<span class="mono-id">' + U.esc(m.publication_id) + '</span>' },
        { html: m.draft_id ? '<span class="mono-id">' + U.esc(m.draft_id) + '</span>' : '<span class="sub">—</span>' },
        { html: '<span class="sub">' + U.esc(m.reason) + '</span>' }
      ];
    });

    return head + U.card({
      title: '托管知识站',
      sub: 'GET /hosted-sites/' + U.esc(wb.workbench_id) + ' · ' + (built ? '已构建' : '未构建（200 空状态）'),
      tools: '<div class="row gap-2">' +
        U.btn(built ? '重新构建' : '构建托管站', { variant: 'primary', size: 'sm', icon: 'publish', attrs: 'data-site-build' }) +
        U.btn('导出 zip', { size: 'sm', icon: 'download', attrs: 'data-site-export' + (built ? '' : ' disabled') }) +
        '</div>',
      body: '<div data-site-action-err class="mb-4"></div>' +
        (built
          ? stats +
            '<div class="sec-title">页面清单（pages）</div>' +
            (pages.length
              ? U.table(['标题 / publication', '文件', 'url', '发布时间', 'draft'], pageRows, { scroll: true })
              : '<div class="sub">构建结果 page_count=' + U.esc(pageCount) + '，但 pages 为空；如实展示，不补页面。</div>') +
            '<div class="sec-title">文件清单（files）</div>' +
            (files.length
              ? '<div class="a4-filelist">' + files.map(function (f) {
                return '<span class="mono">' + U.esc(f) + '</span>';
              }).join('') + '</div>'
              : '<div class="sub">files 为空。</div>') +
            '<div class="sec-title">缺失项（missing，原样展示）</div>' +
            (missing.length
              ? U.table(['publication_id', 'draft_id', '原因'], missingRows, { scroll: true })
              : '<div class="sub">没有缺失项。</div>') +
            '<div class="sub mt-3">导出会下载后端生成的 zip；文件名取自 Content-Disposition。若构建目录已被清理，下载会显示后端真实错误，不会生成空包。</div>'
          : U.empty({
            icon: 'layers',
            title: '尚未构建托管知识站',
            desc: 'GET 返回 200 空状态（built_at=null、page_count=0、files/pages/missing 均为空）。点击「构建托管站」调用 POST build；没有符合条件的 published 托管渠道发布时，构建结果会如实为 0 页。',
            action: '<a class="btn" href="#/orders">检查发布记录</a>'
          }))
    });
  };

  G.views['hosted-site'].mount = function (ctx) {
    var wb = ctx.workbench;
    var buildBtn = document.querySelector('[data-site-build]');
    if (buildBtn) {
      buildBtn.addEventListener('click', async function () {
        var err = document.querySelector('[data-site-action-err]');
        if (err) err.innerHTML = '';
        buildBtn.disabled = true;
        var old = buildBtn.textContent;
        buildBtn.textContent = '构建中…';
        try {
          var out = await G.api.buildHostedSite(wb.workbench_id);
          G.app.toast('构建完成：' + out.page_count + ' 页 / ' + (out.files || []).length + ' 个文件，缺失 ' + (out.missing || []).length + ' 项');
          G.app.render();
        } catch (e) {
          buildBtn.disabled = false;
          buildBtn.textContent = old;
          if (err) { err.innerHTML = U.errorBar(e); G.app.fillIcons(err); }
          G.app.toast('构建失败：' + e.message, 'warn');
        }
      });
    }

    var exportBtn = document.querySelector('[data-site-export]');
    if (exportBtn && !exportBtn.disabled) {
      exportBtn.addEventListener('click', async function () {
        var err = document.querySelector('[data-site-action-err]');
        if (err) err.innerHTML = '';
        exportBtn.disabled = true;
        try {
          var r = await G.api.downloadHostedSite(wb.workbench_id);
          G.app.toast('已下载 ' + r.filename + '（' + fmtSize(r.size) + '）');
        } catch (e) {
          if (err) { err.innerHTML = U.errorBar(e); G.app.fillIcons(err); }
          G.app.toast('导出失败：' + e.message, 'warn');
        }
        exportBtn.disabled = false;
      });
    }
  };

  /* ============================ 改造包交付 ============================ */
  G.views.delivery = async function (ctx) {
    var wb = ctx.workbench;
    var list = await G.api.diagnoses(wb.workbench_id, { limit: 50, offset: 0 });
    var items = list.items || [];
    var wanted = ctx.params.diagnosis_id || (items[0] && items[0].diagnosis_id) || '';
    var selected = items.filter(function (d) { return d.diagnosis_id === wanted; })[0] || null;
    var detail = null, detailErr = null;
    if (wanted) {
      try { detail = await G.api.diagnosis(wanted); }
      catch (e) { detailErr = e; }
    }

    var options = items.map(function (d) {
      return '<option value="' + U.esc(d.diagnosis_id) + '"' + (d.diagnosis_id === wanted ? ' selected' : '') + '>' +
        U.esc(A.shortId(d.diagnosis_id)) + '… · ' + U.esc(A.label('stage', d.weakest_stage)) +
        ' · ' + U.esc(U.fmtTime(d.created_at)) + '</option>';
    }).join('');

    var picker = U.card({
      title: '选择诊断',
      sub: 'GET /diagnoses?workbench_id=… · 共 ' + (list.total || items.length) + ' 条',
      body: items.length
        ? '<div class="form-row"><div class="field" style="flex:2"><label class="label">diagnosis_id</label>' +
          '<select class="select" id="deliveryDiagPicker">' + options + '</select></div>' +
          '<div class="field" style="max-width:220px"><label class="label">操作</label>' +
          '<a class="btn btn-sm btn-ghost" href="#/diagnose?diagnosis_id=' + encodeURIComponent(wanted) + '">查看诊断详情</a></div></div>' +
          '<div class="sub mt-2">支持直达链接：<span class="mono">#/delivery?diagnosis_id=…</span></div>'
        : U.empty({
          icon: 'insight',
          title: '还没有诊断',
          desc: '改造包必须来自真实诊断；先到诊断页对一次 succeeded run 生成诊断。',
          action: '<a class="btn btn-primary" href="#/diagnose">去诊断</a>'
        })
    });

    var suggestionStats = '';
    if (detail) {
      var counts = { open: 0, adopted: 0, done: 0, ignored: 0 };
      (detail.suggestions || []).forEach(function (s) { counts[s.status] = (counts[s.status] || 0) + 1; });
      suggestionStats = '<div class="a4-stat-row mb-4">' +
        '<div class="a4-stat"><div class="sub">建议总数</div><div class="a4-stat-val mono">' + (detail.suggestions || []).length + '</div></div>' +
        '<div class="a4-stat"><div class="sub">待处理 open</div><div class="a4-stat-val mono">' + counts.open + '</div></div>' +
        '<div class="a4-stat"><div class="sub">已采纳 adopted</div><div class="a4-stat-val mono">' + counts.adopted + '</div></div>' +
        '<div class="a4-stat"><div class="sub">已完成 / 已忽略</div><div class="a4-stat-val mono">' + counts.done + ' / ' + counts.ignored + '</div></div>' +
        '</div>';
    }

    var contents = '<div class="sec-title">改造包内容（契约定义）</div>' +
      U.table(['文件', '来源', '说明'], [
        ['work-order.md', '诊断建议', '按建议列出目标文件 / 建议改动 / execution_mode（platform / need_info / outsource），不添加未返回的建议。'],
        ['suggestions.json', '诊断建议 + 证据', '包含 suggestion 与 evidence 的 snapshot_id / chunk_id / quote 引用，供改造执行方核对。'],
        ['draft-*.md（可选）', '关联草稿（verified / approved / published）', '当存在与该诊断关联且 status 为 verified / approved / published 的草稿时打入；没有则不生成该文件。']
      ], { scroll: true }) +
      '<div class="sub mt-3">包内具体内容全部由后端 build_retrofit_package 生成，前端不预览、不补写任何条目；若诊断既无建议也无可用草稿，后端返回 404 <span class="mono">no retrofit content</span>，本页原文显示。</div>';

    var downloadCard = U.card({
      title: '下载改造包',
      sub: wanted ? ('diagnosis ' + U.esc(wanted)) : 'GET /diagnoses/{id}/retrofit-package',
      tools: wanted
        ? U.btn('下载 zip', { variant: 'primary', size: 'sm', icon: 'download', attrs: 'data-delivery-download="' + U.esc(wanted) + '"' })
        : '',
      body: '<div data-delivery-err class="mb-4"></div>' +
        (detailErr ? U.errorBar(detailErr) : suggestionStats) +
        (wanted ? contents : '<div class="sub">选择诊断后可下载其改造包。</div>') +
        '<div data-delivery-result class="mt-4"></div>'
    });

    return '<div class="banner info mb-5">' + U.icon('info', 17) +
      '<div>改造包是后端按真实诊断建议与证据生成的 zip（work-order.md / suggestions.json / 可选 draft-*.md）。' +
      '下载走统一 fetch→blob；后端返回 JSON 错误时会抛出 ApiError，绝不把错误 JSON 当文件保存。</div></div>' +
      picker + '<div class="mt-5">' + downloadCard + '</div>';
  };

  G.views.delivery.mount = function (ctx) {
    var picker = document.getElementById('deliveryDiagPicker');
    if (picker) {
      picker.addEventListener('change', function () {
        go('#/delivery?diagnosis_id=' + encodeURIComponent(picker.value));
      });
    }

    var btn = document.querySelector('[data-delivery-download]');
    if (btn) {
      var diagnosisId = btn.getAttribute('data-delivery-download');
      btn.addEventListener('click', async function () {
        var err = document.querySelector('[data-delivery-err]');
        var out = document.querySelector('[data-delivery-result]');
        if (err) err.innerHTML = '';
        if (out) out.innerHTML = '';
        btn.disabled = true;
        try {
          var r = await G.api.downloadRetrofit(diagnosisId);
          if (out) {
            out.innerHTML = '<div class="banner ok">' + U.icon('checkCircle', 17) +
              '<div>已触发下载 <b>' + U.esc(r.filename) + '</b>（' + U.esc(fmtSize(r.size)) + '）。文件由后端生成，前端未修改内容。</div></div>';
            G.app.fillIcons(out);
          }
          G.app.toast('已下载 ' + r.filename);
        } catch (e) {
          if (err) { err.innerHTML = U.errorBar(e); G.app.fillIcons(err); }
          G.app.toast('下载失败：' + e.message, 'warn');
        }
        btn.disabled = false;
      });
    }
  };
})();