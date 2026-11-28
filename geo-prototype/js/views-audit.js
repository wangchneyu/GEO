/* ============================================================
   views-audit.js — 审计日志（A5，真实 GET /api/v1/admin/audit）
   - 系统管理员：可查全部（不传 workbench_id）或按当前工作台过滤。
   - 工作台 admin：只能查本工作台；服务端无 workbench_id 会 403。
   - 其他角色：服务端会 403，此处直接给出明确无权限卡片。
   查询参数只含接口真实支持的 action / limit / offset。
   ============================================================ */
(function () {
  var G = window.GEO, U = G.ui;

  var view = {
    scope: null,        /* 'all' | 'wb'，系统管理员可切换 */
    action: '',
    limit: 20,
    offset: 0
  };

  function canView() {
    if (!G.auth.user) return false;
    if (G.auth.isSystemAdmin()) return true;
    return G.auth.canAdminAudit(G.state.wbId());
  }

  var RESULT = {
    success: { label: '成功', cls: 'success' },
    denied: { label: '被拒绝', cls: 'danger' },
    error: { label: '失败', cls: 'warning' }
  };

  function resultTag(v) {
    var m = RESULT[v] || { label: v || '—', cls: 'neutral' };
    return '<span class="tag tag-' + m.cls + '">' + U.esc(m.label) + '</span>';
  }

  function scopeOf() {
    if (!G.auth.isSystemAdmin()) return 'wb';
    return view.scope || (G.state.wbId() ? 'wb' : 'all');
  }

  function query() {
    var wbId = scopeOf() === 'wb' ? G.state.wbId() : null;
    return {
      workbench_id: wbId || undefined,
      action: view.action || undefined,
      limit: view.limit,
      offset: view.offset
    };
  }

  function shortId(s) {
    return s ? String(s).slice(0, 8) + '…' : '—';
  }

  function rowsTable(items) {
    var headers = [
      { t: '时间' }, { t: '操作者' }, { t: '动作' }, { t: '结果' },
      { t: '对象' }, { t: '工作台' }, { t: 'IP' }, { t: '详情' }
    ];
    var rows = items.map(function (r) {
      var obj = r.object_type
        ? '<span class="mono">' + U.esc(r.object_type) + '</span>' + (r.object_id ? '<div class="sub mono-id">' + U.esc(shortId(r.object_id)) + '</div>' : '')
        : '—';
      var detail = r.detail && Object.keys(r.detail).length
        ? '<span class="mono sub" title="' + U.esc(JSON.stringify(r.detail)) + '">' + U.esc(U.truncate(JSON.stringify(r.detail), 42)) + '</span>'
        : '—';
      return [
        { html: '<span class="mono">' + U.esc(U.fmtTime(r.created_at)) + '</span>' },
        { html: U.esc(r.actor_email || '（未知/匿名）') },
        { html: '<span class="mono">' + U.esc(r.action) + '</span>' },
        { html: resultTag(r.result) },
        { html: obj },
        { html: r.workbench_id ? '<span class="mono" title="' + U.esc(r.workbench_id) + '">' + U.esc(shortId(r.workbench_id)) + '</span>' : '<span class="sub">全局</span>' },
        { html: '<span class="mono sub">' + U.esc(r.ip || '—') + '</span>' },
        { html: detail }
      ];
    });
    return U.table(headers, rows, { scroll: true });
  }

  G.views = G.views || {};
  G.views.audit = async function () {
    if (!G.auth.user) return '';

    var wb = G.state.wb;
    if (!canView()) {
      return U.card({
        title: '审计日志',
        body: U.empty({
          icon: 'shield',
          title: '无审计访问权限',
          desc: '审计日志仅系统管理员或当前工作台的 admin 可查看。当前角色：' +
            U.esc(G.auth.roleLabel()) + '。服务端对越权请求返回 403，此页不会展示任何审计数据。',
          action: U.btn('返回首页看板', { variant: 'primary', attrs: 'data-go-page="dashboard"' })
        })
      });
    }
    if (!wb) {
      return U.card({ body: U.empty({ icon: 'workspace', title: '尚未选择工作台', desc: '请先在顶栏选择工作台。' }) });
    }

    var res = await G.api.audit(query());
    var items = res.items || [];
    var total = res.total || 0;
    var scoped = query().workbench_id;

    var scopeSeg = G.auth.isSystemAdmin()
      ? '<div class="row gap-2">' + U.seg([{ value: 'wb', label: '当前工作台' }, { value: 'all', label: '全部（系统）' }], scopeOf(), 'audit-scope') + '</div>'
      : U.tag('范围：当前工作台（服务端强制）', 'neutral');

    var head = '<div class="card mb-5"><div class="card-body">' +
      '<div class="row gap-3 wrap" style="align-items:flex-end">' +
      '<div class="grow"><div class="label">范围</div>' + scopeSeg +
      '<div class="sub mt-2">' + (scoped
        ? 'workbench_id = <span class="mono">' + U.esc(scoped) + '</span>'
        : '未传 workbench_id，系统管理员可查看全系统审计（含登录/登出等全局事件）') + '</div></div>' +
      '<div><label class="label" for="auditAction">动作精确匹配</label>' +
      '<input class="input" id="auditAction" type="text" style="width:260px" placeholder="如 POST /api/v1/runs 或 auth.login" value="' + U.esc(view.action) + '"></div>' +
      '<div><label class="label" for="auditLimit">每页</label>' +
      '<select class="input" id="auditLimit">' +
      [20, 50, 100].map(function (n) { return '<option value="' + n + '"' + (n === view.limit ? ' selected' : '') + '>' + n + ' 条</option>'; }).join('') +
      '</select></div>' +
      '<button class="btn btn-primary" type="button" data-audit-apply>' + U.icon('search', 15) + '查询</button>' +
      '</div></div></div>';

    var pager = '';
    var from = total === 0 ? 0 : view.offset + 1;
    var to = Math.min(view.offset + view.limit, total);
    pager = '<div class="row gap-2" style="justify-content:space-between;align-items:center">' +
      '<span class="sub">显示 ' + from + '–' + to + ' / 共 <b>' + total + '</b> 条</span>' +
      '<div class="row gap-2">' +
      U.btn('上一页', { size: 'sm', attrs: 'data-audit-prev', disabled: view.offset <= 0 }) +
      U.btn('下一页', { size: 'sm', attrs: 'data-audit-next', disabled: view.offset + view.limit >= total }) +
      '</div></div>';

    return head +
      U.card({
        title: '审计记录',
        sub: '数据来源：GET /api/v1/admin/audit · 所有非 GET 请求与登录/登出都会落审计；401/403 记为「被拒绝」',
        body: (items.length ? rowsTable(items) + '<div class="mt-4">' + pager + '</div>'
          : U.empty({ icon: 'shield', title: '没有匹配的审计记录', desc: '试试清空动作过滤，或切换范围。' }))
      }) +
      '<div class="sub mt-3">审计详情只含状态码与对象标识，不含密码、Token 或 Cookie。</div>';
  };

  G.views.audit.mount = function () {
    var apply = document.querySelector('[data-audit-apply]');
    function reload() { G.app.render(); }
    function reset() { view.offset = 0; }

    if (apply) {
      apply.addEventListener('click', function () {
        var input = document.getElementById('auditAction');
        var limitSel = document.getElementById('auditLimit');
        view.action = input ? input.value.trim() : '';
        view.limit = limitSel ? +limitSel.value || 20 : 20;
        reset();
        reload();
      });
    }
    document.querySelectorAll('[data-audit-scope]').forEach(function (b) {
      b.addEventListener('click', function () {
        view.scope = b.getAttribute('data-audit-scope');
        reset();
        reload();
      });
    });
    var prev = document.querySelector('[data-audit-prev]');
    if (prev) prev.addEventListener('click', function () {
      view.offset = Math.max(0, view.offset - view.limit);
      reload();
    });
    var next = document.querySelector('[data-audit-next]');
    if (next) next.addEventListener('click', function () {
      view.offset += view.limit;
      reload();
    });
    var actionInput = document.getElementById('auditAction');
    if (actionInput) actionInput.addEventListener('keydown', function (e) {
      if (e.key === 'Enter') {
        view.action = actionInput.value.trim();
        reset();
        reload();
      }
    });
  };
})();