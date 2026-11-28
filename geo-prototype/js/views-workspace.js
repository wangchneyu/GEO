/* ============================================================
   views-workspace.js — 实战工作台创建与管理（GET/POST /api/v1/workbenches）
   ============================================================ */
(function () {
  var G = window.GEO, U = G.ui;
  var DEMO_WB_NAME = '协研台演示工作台';
  var SHOW_REF = false;

  function card(w, current) {
    var isRef = w.name === DEMO_WB_NAME;
    return '<div class="brand-card">' +
      '<div class="bc-top">' +
      '<span class="bc-logo" style="background:var(--primary-grad)">' + U.esc(String(w.name || '?').slice(0, 2)) + '</span>' +
      '<div class="grow"><div class="strong" style="font-size:15px;color:var(--text-1)">' + U.esc(w.name) + '</div>' +
      '<div class="sub">本品：' + U.esc(w.self_brand_name || '未配置') + '</div></div>' +
      (current ? U.tag('当前工作台', 'primary') : (isRef ? U.tag('内置参考集', 'neutral') : U.tag('实战项目', 'success'))) + '</div>' +
      '<div class="bc-metrics">' +
      '<div class="m"><div class="mv">' + w.question_count + '</div><div class="mk">问题数</div></div>' +
      '<div class="m"><div class="mv" style="font-size:12px;word-break:break-all">' + U.esc(w.latest_corpus_version_id ? w.latest_corpus_version_id.slice(0, 8) + '…' : '无') + '</div><div class="mk">最新语料版本</div></div>' +
      '<div class="m"><div class="mv" style="font-size:12px">' + U.esc(U.fmtDate(w.created_at)) + '</div><div class="mk">创建日期</div></div>' +
      '</div>' +
      '<div class="row gap-2">' +
      (current
        ? U.btn('已在当前工作台', { size: 'sm', disabled: true, attrs: 'disabled' })
        : U.btn('切换到该工作台', { size: 'sm', variant: 'primary', icon: 'external', attrs: 'data-wb-switch="' + U.esc(w.workbench_id) + '"' })) +
      '<span class="sub">ID：<span class="mono-id">' + U.esc(w.workbench_id.slice(0, 8)) + '</span></span>' +
      '</div></div>';
  }

  function createProjectCard() {
    return U.card({
      title: '新建实战品牌项目（工作台）',
      sub: '配置品牌名、竞品与官网资料，自动建库并初始化基准问题集',
      className: 'mb-4',
      body: '<form id="createWbForm" autocomplete="off">' +
        '<div class="form-row">' +
        '<div class="field"><label class="label" for="wsName">项目名称 *</label>' +
        '<input class="input" id="wsName" required placeholder="例如：XX智能客服实战项目"></div>' +
        '<div class="field"><label class="label" for="wsSelfBrand">本品标准品牌名 *</label>' +
        '<input class="input" id="wsSelfBrand" required placeholder="例如：智答云"></div>' +
        '<div class="field"><label class="label" for="wsSelfAliases">本品别名（逗号分隔，可选）</label>' +
        '<input class="input" id="wsSelfAliases" placeholder="例如：智答, ZhiDa Cloud"></div>' +
        '<div class="field"><label class="label" for="wsCompetitors">核心竞品（逗号分隔，可选）</label>' +
        '<input class="input" id="wsCompetitors" placeholder="例如：竞品X, 竞品Y"></div>' +
        '</div>' +
        '<div class="form-row">' +
        '<div class="field"><label class="label" for="wsSiteUrl">品牌官网 / 产品页 URL（自动抓取正文，可选）</label>' +
        '<input class="input" id="wsSiteUrl" type="url" placeholder="https://example.com/product"></div>' +
        '<div class="field"><label class="label" for="wsSiteContent">或直接粘贴产品官方介绍正文（若官网有反爬/需登录时使用）</label>' +
        '<textarea class="textarea" id="wsSiteContent" rows="3" placeholder="粘贴公司官网简介、功能清单、定价与核心参数，系统将自动切分入库并提取可核验品牌事实。"></textarea></div>' +
        '</div>' +
        '<div id="createWbErr" class="mb-3"></div>' +
        '<div class="row-wrap gap-3" style="align-items:center">' +
        '<button type="submit" class="btn btn-primary" id="createWbSubmit">' + U.icon('plus', 15) + '创建实战工作台并初始化语料</button>' +
        '<span class="sub">创建后自动写入管理员权限、初始语料版本与 4 道默认核心 Benchmark 题，可直接跑 DeepSeek 监测。</span>' +
        '</div></form>'
    });
  }

  G.views = G.views || {};
  G.views.workbench = async function () {
    var res = await G.api.workbenches(100);
    var nonQA = (res.items || []).filter(function (w) { return !G.app.isQA(w.name); });
    var realItems = nonQA.filter(function (w) { return w.name !== DEMO_WB_NAME; });
    var hasRef = nonQA.some(function (w) { return w.name === DEMO_WB_NAME; });
    var visible = SHOW_REF ? nonQA : realItems;
    var cur = G.state.wbId();

    var toggleHtml = hasRef
      ? '<label class="row gap-2" style="cursor:pointer"><input type="checkbox" id="toggleRefWb"' + (SHOW_REF ? ' checked' : '') + ' /><span>显示内置参考工作台</span></label>'
      : '';

    var listBody = visible.length
      ? '<div class="grid-3">' + visible.map(function (w) { return card(w, w.workbench_id === cur); }).join('') + '</div>'
      : U.empty({
        icon: 'workspace',
        title: '尚未创建自定义实战工作台',
        desc: '请在上方填写你的真实品牌名、竞品与官网链接创建首个实战工作台（或勾选右上角“显示内置参考工作台”对照参考结构）。'
      });

    return createProjectCard() +
      U.card({
        title: '已有实战工作台（' + visible.length + '）',
        sub: '选中工作台后将驱动看板、监测、诊断与优化全链路',
        tools: toggleHtml,
        body: listBody
      });
  };

  G.views.workbench.mount = function () {
    var toggle = document.getElementById('toggleRefWb');
    if (toggle) {
      toggle.addEventListener('change', function () {
        SHOW_REF = Boolean(toggle.checked);
        G.app.render();
      });
    }

    var form = document.getElementById('createWbForm');
    if (form) {
      form.addEventListener('submit', async function (e) {
        e.preventDefault();
        var errBox = document.getElementById('createWbErr');
        var submit = document.getElementById('createWbSubmit');
        if (errBox) errBox.innerHTML = '';

        var name = (document.getElementById('wsName').value || '').trim();
        var selfBrand = (document.getElementById('wsSelfBrand').value || '').trim();
        var aliasRaw = (document.getElementById('wsSelfAliases').value || '').trim();
        var compRaw = (document.getElementById('wsCompetitors').value || '').trim();
        var siteUrl = (document.getElementById('wsSiteUrl').value || '').trim();
        var siteContent = (document.getElementById('wsSiteContent').value || '').trim();

        if (!name || !selfBrand) {
          if (errBox) { errBox.innerHTML = U.errorBar('请填写项目名称与本品标准品牌名'); G.app.fillIcons(errBox); }
          return;
        }
        var aliases = aliasRaw ? aliasRaw.split(/[,，、\s]+/).map(function (s) { return s.trim(); }).filter(Boolean) : [];
        var competitors = compRaw
          ? compRaw.split(/[,，、]+/).map(function (s) { return s.trim(); }).filter(Boolean).map(function (cn) { return { name: cn, aliases: [] }; })
          : [];

        if (submit) { submit.disabled = true; submit.textContent = '创建并抓取出库中…'; }
        try {
          var created = await G.api.createWorkbench({
            name: name,
            self_brand: selfBrand,
            self_aliases: aliases,
            competitors: competitors,
            site_url: siteUrl || null,
            site_content: siteContent || null,
            auto_bootstrap: true
          });
          await G.app.loadWorkbenches();
          G.state.setWb(created);
          G.app.toast('已创建并切换至实战工作台：' + created.name);
          location.hash = '#/library';
        } catch (err) {
          if (submit) { submit.disabled = false; submit.textContent = '创建实战工作台并初始化语料'; }
          if (errBox) { errBox.innerHTML = U.errorBar(err); G.app.fillIcons(errBox); }
          G.app.toast(err && err.message ? err.message : '创建失败', 'warn');
        }
      });
    }

    document.querySelectorAll('[data-wb-switch]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var id = btn.getAttribute('data-wb-switch');
        var wb = (G.app.workbenches || []).filter(function (w) { return w.workbench_id === id; })[0];
        if (!wb) { G.app.toast('工作台列表已变化，请刷新页面', 'warn'); return; }
        G.state.setWb(wb);
        G.app.toast('已切换工作台：' + wb.name);
        location.hash = '#/dashboard';
      });
    });
  };
})();
