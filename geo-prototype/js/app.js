/* ============================================================
   app.js — 应用外壳：工作台选择 / 筛选 / 异步路由 / Poll / Toast
   A3：页面视图为 async 函数，返回真实 API 渲染的 HTML；
        渲染带请求序号，切换页面/工作台后旧结果不会覆盖新页面。
   ============================================================ */
(function () {
  var G = window.GEO, U = G.ui, I = G.icons, R = G.routes, PAGES = R.pages;

  var content = document.getElementById('content');
  var appEl = document.getElementById('app');

  /* ---------- 图标 ---------- */
  function icoSize(el) {
    if (el.classList.contains('ni-icon')) return 16;
    if (el.classList.contains('ng-caret')) return 12;
    if (el.classList.contains('caret')) return 13;
    if (el.classList.contains('tick')) return 14;
    if (el.closest('.collapse-btn')) return 16;
    if (el.closest('.user-chip')) return 15;
    return 15;
  }
  function fillIcons(root) {
    (root || document).querySelectorAll('[data-ico]:not([data-filled])').forEach(function (el) {
      el.innerHTML = I.svg(el.getAttribute('data-ico'), icoSize(el));
      el.setAttribute('data-filled', '1');
    });
  }

  /* ---------- Toast ---------- */
  function toast(text, type) {
    var wrap = document.getElementById('toastWrap');
    var el = document.createElement('div');
    el.className = 'toast ' + (type || 'ok');
    var ic = type === 'info' ? 'info' : type === 'warn' ? 'warn' : 'checkCircle';
    el.innerHTML = I.svg(ic, 16) + '<span>' + U.esc(text) + '</span>';
    wrap.appendChild(el);
    setTimeout(function () {
      el.classList.add('out');
      setTimeout(function () { el.remove(); }, 260);
    }, 2400);
  }

  /* ---------- 可停止轮询（切换页面/工作台即停止） ---------- */
  var pollTimer = null;
  var pollKey = null;
  G.poll = {
    start: function (key, fn, ms) {
      this.stop();
      pollKey = key;
      pollTimer = setInterval(function () {
        if (pollKey !== key) return;
        try { fn(); } catch (e) { /* 单次轮询失败不打断，下次继续 */ }
      }, ms || 1000);
    },
    stop: function () {
      if (pollTimer) clearInterval(pollTimer);
      pollTimer = null;
      pollKey = null;
    },
    key: function () { return pollKey; }
  };

  /* ---------- 顶栏 ---------- */
  function isQA(name) { return /^QA/.test(String(name || '')); }

  function syncEngineChrome() {
    var label = document.getElementById('engineLabel');
    if (label) {
      if (G.state.engine === 'all') label.textContent = '全部引擎';
      else {
        var meta = G.meta.engines.filter(function (e) { return e.id === G.state.engine; })[0];
        label.textContent = (G.meta.engineLabel(G.state.engine)) + (meta && meta.verify ? '（仅验证）' : '');
      }
    }
    document.querySelectorAll('[data-engine-pick]').forEach(function (el) {
      el.classList.toggle('active', el.getAttribute('data-engine-pick') === G.state.engine);
    });
    document.querySelectorAll('[data-terminal]').forEach(function (el) {
      el.classList.toggle('active', el.getAttribute('data-terminal') === G.state.terminal);
    });
  }

  function buildEngineMenu() {
    var menu = document.getElementById('engineMenu');
    if (!menu) return;
    menu.innerHTML = '<div class="dd-head">AI 引擎（真实筛选）</div>' +
      '<div class="dd-item' + (G.state.engine === 'all' ? ' active' : '') + '" data-engine-pick="all">' +
      '<span>全部引擎</span><span class="tick" data-ico="check"></span></div>' +
      G.meta.engines.map(function (e) {
        return '<div class="dd-item' + (e.id === G.state.engine ? ' active' : '') + '" data-engine-pick="' + U.esc(e.id) + '">' +
          '<span>' + U.esc(e.label) + (e.verify ? '<span class="sub" style="margin-left:6px">仅验证</span>' : '') +
          '</span><span class="tick" data-ico="check"></span></div>';
      }).join('') +
      '<div class="dd-sep"></div><div class="dd-item" style="cursor:default"><span class="sub" style="line-height:1.6">' +
      '引擎筛选作用于快照列表、AI 视角与看板指标维度（engine:xxx）。</span></div>';
    fillIcons(menu);
  }

  function buildWbMenu() {
    var menu = document.getElementById('wbMenu');
    if (!menu) return;
    var all = G.app.workbenches || [];
    var isAdmin = G.auth.isSystemAdmin();
    var items = isAdmin ? all.filter(function (w) { return !isQA(w.name); }) : all;
    var curId = G.state.wbId();
    var total = G.app.workbenchTotal || all.length;
    var head = isAdmin
      ? '真实工作台 · 已加载 ' + items.length + ' / 共 ' + total + ' 个（已过滤 QA*）'
      : '我的工作台 · 共 ' + items.length + ' 个（服务端按成员过滤）';
    menu.innerHTML = '<div class="dd-head">' + head + '</div>' +
      '<div class="wb-search-wrap"><input class="input wb-search" type="text" placeholder="搜索工作台名称…" autocomplete="off"></div>' +
      '<div class="wb-list" data-wb-list>' +
      (items.length ? items.map(function (w) {
        return '<div class="dd-item wb-item' + (w.workbench_id === curId ? ' active' : '') + '" data-wb-pick="' + U.esc(w.workbench_id) + '">' +
          '<div class="grow"><div class="wb-name">' + U.esc(w.name) + '</div>' +
          '<div class="sub">本品：' + U.esc(w.self_brand_name || '未配置') + ' · 问题 ' + w.question_count + '</div></div>' +
          '<span class="tick" data-ico="check"></span></div>';
      }).join('') : '<div class="dd-head">没有可展示的工作台</div>') +
      '</div>' +
      (isAdmin && total > all.length ? '<div class="dd-sep"></div><div class="dd-head">仅加载前 ' + all.length + ' 个（接口上限 100）</div>' : '');
    fillIcons(menu);
    var search = menu.querySelector('.wb-search');
    var list = menu.querySelector('[data-wb-list]');
    if (search && list) {
      search.addEventListener('input', function () {
        var q = search.value.trim().toLowerCase();
        list.querySelectorAll('.wb-item').forEach(function (el) {
          var name = el.querySelector('.wb-name');
          var hit = !q || (name && name.textContent.toLowerCase().indexOf(q) >= 0);
          el.style.display = hit ? '' : 'none';
        });
      });
    }
  }

  function syncWbChrome() {
    var label = document.getElementById('wbLabel');
    if (label) label.textContent = G.state.wb ? G.state.wb.name : '未选择';
    buildWbMenu();
    syncUserChrome();
  }

  function syncUserChrome() {
    var user = G.auth.user;
    var nameEl = document.getElementById('userName');
    var roleEl = document.getElementById('userRole');
    var emailEl = document.getElementById('userEmail');
    if (nameEl) nameEl.textContent = user ? user.display_name : '未登录';
    if (roleEl) {
      roleEl.textContent = user
        ? G.auth.roleLabel() + (G.state.wb ? ' · ' + G.state.wb.name : '')
        : '—';
    }
    if (emailEl) emailEl.textContent = user ? user.email : '';
  }

  /* ---------- 导航（可折叠分组，默认仅展开总览与当前激活分组 + 手动展开项） ---------- */
  var manualOpenGroups = {};
  var activeGroupIdx = -1;

  function syncNavGroups() {
    document.querySelectorAll('#nav .nav-group').forEach(function (el) {
      var idx = el.getAttribute('data-nav-group');
      var isOpen = idx === '0' || String(activeGroupIdx) === idx || manualOpenGroups[idx] === true;
      if (manualOpenGroups[idx] === false && String(activeGroupIdx) !== idx) isOpen = false;
      el.classList.toggle('is-closed', !isOpen);
      var btn = el.querySelector('.nav-group-title');
      if (btn) btn.setAttribute('aria-expanded', String(isOpen));
    });
  }

  function buildNav() {
    var nav = document.getElementById('nav');
    nav.innerHTML = R.groups.map(function (g, idx) {
      var open = !!g.defaultOpen;
      return '<div class="nav-group' + (open ? '' : ' is-closed') + '" data-nav-group="' + idx + '">' +
        '<button type="button" class="nav-group-title" aria-expanded="' + (open ? 'true' : 'false') + '">' +
        '<span>' + U.esc(g.title) + '</span>' +
        '<span class="ng-caret" data-ico="down"></span>' +
        '</button>' +
        '<div class="nav-group-items">' +
        g.items.map(function (it) {
          return '<a class="nav-item" href="#/' + it.key + '" data-page="' + it.key + '">' +
            '<span class="ni-icon" data-ico="' + it.icon + '"></span><span class="ni-label">' + U.esc(it.label) + '</span>' +
            '</a>';
        }).join('') +
        '</div></div>';
    }).join('');
    fillIcons(nav);
    nav.querySelectorAll('.nav-group-title').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var wrap = btn.closest('.nav-group');
        if (!wrap) return;
        var idx = wrap.getAttribute('data-nav-group');
        var currentlyOpen = !wrap.classList.contains('is-closed');
        manualOpenGroups[idx] = !currentlyOpen;
        if (String(activeGroupIdx) === idx && currentlyOpen) activeGroupIdx = -1;
        syncNavGroups();
      });
    });
  }

  /* ---------- 路由 ---------- */
  function parseHash() {
    var h = (location.hash || '').replace(/^#\/?/, '');
    var qi = h.indexOf('?');
    var key = qi >= 0 ? h.slice(0, qi) : h;
    var params = {};
    if (qi >= 0) {
      new URLSearchParams(h.slice(qi + 1)).forEach(function (v, k) { params[k] = v; });
    }
    return { key: PAGES[key] ? key : R.default, params: params };
  }

  function lockedHtml(pg) {
    return U.card({
      className: 'locked-card',
      body: '<div class="empty-state">' +
        '<span class="es-ico">' + I.svg('shield', 26) + '</span>' +
        '<div class="es-title">' + U.esc(pg.title) + '</div>' +
        '<div class="es-desc">该页面依赖的后端能力将在<b>后续数据聚合波次 / 管理波次接入后开放</b>。' +
        '本页不渲染任何虚假或模拟指标。</div>' +
        '<div class="row gap-2" style="justify-content:center;margin-top:14px">' +
        U.btn('返回首页看板', { variant: 'primary', attrs: 'data-go-page="dashboard"' }) +
        U.btn('查看真实快照', { attrs: 'data-go-page="snapshot"' }) +
        '</div></div>'
    });
  }

  var renderSeq = 0;

  async function render() {
    if (!G.auth.user) {
      if (G.app.page !== 'login') showLogin();
      return;
    }
    var seq = ++renderSeq;
    G.poll.stop();
    U.closeModal();
    var r = parseHash();
    var pg = PAGES[r.key];
    G.app.page = r.key;
    G.app.params = r.params;

    appEl.classList.remove('login-mode');
    document.getElementById('pageTitle').textContent = pg.title;
    document.getElementById('crumb').textContent = pg.crumb + (pg.locked ? ' · 未接入' : '');
    activeGroupIdx = typeof pg.groupIndex === 'number' ? pg.groupIndex : -1;
    syncNavGroups();
    document.querySelectorAll('.nav-item').forEach(function (a) {
      a.classList.toggle('active', a.getAttribute('data-page') === r.key);
    });
    closeAllDd();
    syncEngineChrome();
    syncWbChrome();
    syncUserChrome();

    if (!G.state.wb) {
      content.innerHTML = U.card({
        body: U.empty({
          icon: 'workspace',
          title: '尚未选择工作台',
          desc: '请先在顶栏选择一个真实工作台，或前往「工作台选择」页面。',
          action: '<a class="btn btn-primary" href="#/workbench">选择工作台</a>'
        })
      });
      fillIcons(content);
      return;
    }

    if (pg.locked) {
      content.innerHTML = lockedHtml(pg);
      fillIcons(content);
      window.scrollTo(0, 0);
      return;
    }

    var fn = G.views[r.key];
    if (!fn) {
      content.innerHTML = U.card({ body: U.empty({ icon: 'info', title: '页面不存在', desc: '路由 ' + r.key + ' 未注册。' }) });
      fillIcons(content);
      return;
    }

    content.innerHTML = U.loadingCard('正在从 API 加载「' + pg.title + '」…');
    fillIcons(content);

    try {
      var ctx = { state: G.state, params: r.params, workbench: G.state.wb };
      var html = await fn(ctx);
      if (seq !== renderSeq) return; /* 旧请求结果丢弃 */
      content.innerHTML = html;
      fillIcons(content);
      if (typeof fn.mount === 'function') fn.mount(ctx);
    } catch (err) {
      if (seq !== renderSeq) return;
      if (!G.auth.user || (err && err.status === 401)) return;
      content.innerHTML = U.card({
        title: '页面加载失败',
        body: U.errorBar(err, { retryAttr: 'data-retry-page' }) +
          '<div class="sub mt-4">API base：' + U.esc(G.api.base()) + '</div>'
      });
      fillIcons(content);
      console.error(err);
    }
    window.scrollTo(0, 0);
  }

  function go(hash) { location.hash = hash; }

  /* ---------- 初选工作台 ---------- */
  function pickWorkbench(items) {
    var stored = G.state.loadWb();
    var byId = stored && items.filter(function (w) { return w.workbench_id === stored.workbench_id; })[0];
    if (byId) return byId;
    var realWb = items.filter(function (w) { return !isQA(w.name) && w.name !== '协研台演示工作台'; })[0];
    if (realWb) return realWb;
    var nonQA = items.filter(function (w) { return !isQA(w.name); })[0];
    return nonQA || items[0] || null;
  }

  async function loadWorkbenches() {
    var res = await G.api.workbenches(100);
    G.app.workbenches = res.items || [];
    G.app.workbenchTotal = res.total || (res.items || []).length;
    var filtered = G.auth.isSystemAdmin()
      ? G.app.workbenches.filter(function (w) { return !isQA(w.name); })
      : G.app.workbenches;
    var wb = pickWorkbench(filtered);
    if (wb) G.state.setWb(wb);
    syncWbChrome();
    return wb;
  }

  /* ---------- A5 登录门 ---------- */
  var hashBound = false;

  function bindHash() {
    if (hashBound) return;
    hashBound = true;
    window.addEventListener('hashchange', render);
  }

  function showLogin(message) {
    G.poll.stop();
    U.closeModal();
    if (G.app.page && G.app.page !== 'login') {
      try { sessionStorage.setItem('geo.auth.redirect', location.hash || ''); } catch (e) { /* ignore */ }
    }
    G.app.page = 'login';
    appEl.classList.add('login-mode');
    content.innerHTML = G.views.login
      ? G.views.login()
      : U.card({ body: U.empty({ icon: 'login', title: '登录页缺失', desc: 'views-login.js 未加载。' }) });
    fillIcons(content);
    if (G.views.login && G.views.login.mount) G.views.login.mount();
    if (message) toast(message, 'warn');
  }

  function handleUnauthorized() {
    if (G.app.page === 'login') return;
    if (!G.auth.user && !G.app.page) return;  // 初始 /me 校验由 init 处理
    G.auth.setUser(null);
    showLogin('登录已过期，请重新登录');
  }

  async function onLoggedIn(user) {
    G.auth.setUser(user);
    appEl.classList.remove('login-mode');
    syncUserChrome();
    try {
      await loadWorkbenches();
    } catch (err) {
      content.innerHTML = U.card({
        title: '无法加载工作台',
        body: U.errorBar(err) + '<div class="sub mt-4">API base：' + U.esc(G.api.base()) + '</div>'
      });
      fillIcons(content);
      return;
    }
    var redirect = '';
    try {
      redirect = sessionStorage.getItem('geo.auth.redirect') || '';
      sessionStorage.removeItem('geo.auth.redirect');
    } catch (e) { /* ignore */ }
    var target = redirect || location.hash || '#/' + R.default;
    if (target.charAt(0) !== '#') target = '#/' + target.replace(/^\/?/, '');
    try {
      history.replaceState(null, '', target);
    } catch (e) {
      location.hash = target;
    }
    bindHash();
    await render();
    toast('已登录：' + user.display_name + ' · ' + G.auth.roleLabel());
  }

  async function doLogout() {
    try { await G.api.logout(); } catch (e) { /* 网络失败也清前端会话状态 */ }
    G.state.setWb(null);
    G.auth.setUser(null);
    try { sessionStorage.removeItem('geo.auth.redirect'); } catch (e) { /* ignore */ }
    showLogin('已退出登录');
  }

  /* ---------- 事件 ---------- */
  function closeAllDd() {
    document.querySelectorAll('.dd.open').forEach(function (d) { d.classList.remove('open'); });
  }

  document.addEventListener('click', function (e) {
    var t = e.target;

    var ddToggle = t.closest('[data-dd-toggle]');
    if (ddToggle) {
      e.preventDefault();
      var dd = ddToggle.closest('.dd'), open = dd.classList.contains('open');
      closeAllDd();
      if (!open) dd.classList.add('open');
      return;
    }
    if (!t.closest('.dd')) closeAllDd();

    var wbPick = t.closest('[data-wb-pick]');
    if (wbPick) {
      var id = wbPick.getAttribute('data-wb-pick');
      var wb = (G.app.workbenches || []).filter(function (w) { return w.workbench_id === id; })[0];
      if (wb) {
        G.state.setWb(wb);
        syncWbChrome();
        closeAllDd();
        toast('已切换工作台：' + wb.name);
        render();
      }
      return;
    }

    var engPick = t.closest('[data-engine-pick]');
    if (engPick) {
      G.state.setEngine(engPick.getAttribute('data-engine-pick'));
      syncEngineChrome();
      closeAllDd();
      render();
      return;
    }

    var term = t.closest('[data-terminal]');
    if (term) {
      G.state.setTerminal(term.getAttribute('data-terminal'));
      syncEngineChrome();
      render();
      return;
    }

    var logoutBtn = t.closest('[data-logout]');
    if (logoutBtn) {
      e.preventDefault();
      closeAllDd();
      doLogout();
      return;
    }

    var goPage = t.closest('[data-go-page]');
    if (goPage) { go('#/' + goPage.getAttribute('data-go-page')); return; }

    if (t.closest('[data-retry-init]')) { location.reload(); return; }
    if (t.closest('[data-retry-page]')) { render(); return; }
  });

  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') { closeAllDd(); U.closeModal(); }
  });

  /* ---------- 初始化 ---------- */
  async function init() {
    document.getElementById('collapseBtn').addEventListener('click', function () {
      appEl.classList.toggle('collapsed');
    });
    buildNav();
    fillIcons(document);
    buildEngineMenu();
    syncEngineChrome();
    if (window.innerWidth < 900) appEl.classList.add('collapsed');

    G.api.setUnauthorizedHandler(handleUnauthorized);
    content.innerHTML = U.loadingCard('正在校验登录状态…');
    fillIcons(content);
    bindHash();
    try {
      var me = await G.api.me();
      await onLoggedIn(me.user);
    } catch (err) {
      if (err && err.status === 401) {
        showLogin();
        return;
      }
      content.innerHTML = U.card({
        title: '无法连接后端',
        body: U.errorBar(err, { retryAttr: 'data-retry-init' }) +
          '<div class="sub mt-4">API base：' + U.esc(G.api.base()) +
          '。会话 Cookie 为同源 Cookie，请通过 API 服务同源的 /app 路径打开。</div>'
      });
      fillIcons(content);
    }
  }

  G.app = {
    render: render,
    go: go,
    fillIcons: fillIcons,
    toast: toast,
    onLoggedIn: onLoggedIn,
    loadWorkbenches: loadWorkbenches,
    showLogin: showLogin,
    syncUserChrome: syncUserChrome,
    workbenches: [],
    workbenchTotal: 0,
    isQA: isQA,
    page: null,
    params: {}
  };

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();