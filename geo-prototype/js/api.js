/* ============================================================
   api.js — 统一 API 客户端（A3）
   - 同源 /demo 提供时使用 /api/v1；独立静态服务器 / file:// 默认
     http://127.0.0.1:8002/api/v1。
   - 可用 localStorage.geo_api_base 或 ?api=... 覆盖。
   - 所有页面请求必须走 G.api，禁止各视图散落 fetch。
   - 错误体 {"detail": "..."} 统一抛出 ApiError，由页面显示。
   ============================================================ */
(function () {
  var G = window.GEO = window.GEO || {};

  var DEFAULT_BASE = 'http://127.0.0.1:8002/api/v1';
  var LS_BASE = 'geo.api.base';
  var baseMemo = null;
  var unauthorizedHandler = null;

  function normalizeBase(v) {
    v = String(v || '').trim();
    if (!v) return '';
    while (v.length > 1 && v.slice(-1) === '/') v = v.slice(0, -1);
    return v;
  }

  function queryApiParam() {
    try {
      var search = location.search || '';
      var m = search.match(/[?&]api=([^&]+)/);
      return m ? decodeURIComponent(m[1]) : '';
    } catch (e) { return ''; }
  }

  function resolveBase() {
    if (baseMemo) return baseMemo;
    var qp = queryApiParam();
    if (qp) {
      try { localStorage.setItem(LS_BASE, normalizeBase(qp)); } catch (e) { /* ignore */ }
      baseMemo = normalizeBase(qp);
      return baseMemo;
    }
    try {
      var saved = localStorage.getItem(LS_BASE);
      if (saved) { baseMemo = normalizeBase(saved); return baseMemo; }
    } catch (e) { /* ignore */ }
    // /app（含兼容 /demo）由 FastAPI 同源提供，避免 CORS。
    if (
      location.pathname === '/app' ||
      location.pathname.indexOf('/app/') === 0 ||
      location.pathname === '/demo' ||
      location.pathname.indexOf('/demo/') === 0
    ) {
      baseMemo = '/api/v1';
      return baseMemo;
    }
    baseMemo = DEFAULT_BASE;
    return baseMemo;
  }

  function setBase(v) {
    baseMemo = normalizeBase(v);
    try {
      if (baseMemo) localStorage.setItem(LS_BASE, baseMemo);
      else localStorage.removeItem(LS_BASE);
    } catch (e) { /* ignore */ }
    return baseMemo;
  }

  function ApiError(message, status, payload) {
    this.name = 'ApiError';
    this.message = message || '请求失败';
    this.status = status || 0;
    this.payload = payload == null ? null : payload;
  }
  ApiError.prototype = Object.create(Error.prototype);
  ApiError.prototype.constructor = ApiError;

  function detailText(data) {
    if (data == null) return '';
    if (typeof data.detail === 'string') return data.detail;
    if (Array.isArray(data.detail)) {
      return data.detail.map(function (d) {
        var loc = d && d.loc ? d.loc.join('.') : '';
        return (loc ? loc + ': ' : '') + (d && d.msg ? d.msg : JSON.stringify(d));
      }).join('; ');
    }
    if (data.detail != null) return JSON.stringify(data.detail);
    if (data.message) return String(data.message);
    return '';
  }

  function buildQuery(params) {
    if (!params) return '';
    var parts = [];
    Object.keys(params).forEach(function (k) {
      var v = params[k];
      if (v == null || v === '') return;
      parts.push(encodeURIComponent(k) + '=' + encodeURIComponent(String(v)));
    });
    return parts.length ? '?' + parts.join('&') : '';
  }

  async function request(method, path, opt) {
    opt = opt || {};
    var base = resolveBase();
    var url = base + path + buildQuery(opt.query);
    var headers = { 'Accept': 'application/json' };
    if (opt.headers) {
      Object.keys(opt.headers).forEach(function (k) {
        if (opt.headers[k] != null) headers[k] = opt.headers[k];
      });
    }
    var init = { method: method, headers: headers, credentials: 'same-origin' };
    if (opt.body !== undefined) {
      headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(opt.body);
    }
    var res;
    try {
      res = await fetch(url, init);
    } catch (e) {
      throw new ApiError('无法连接后端 API（' + base + '）：' + (e && e.message ? e.message : '网络错误'), 0, null);
    }
    var text = await res.text();
    var data = null;
    if (text) {
      try { data = JSON.parse(text); } catch (e) { data = null; }
    }
    if (!res.ok) {
      if (res.status === 401 && path !== '/auth/login') notifyUnauthorized();
      var msg = detailText(data) || ('HTTP ' + res.status + ' ' + res.statusText);
      throw new ApiError(msg, res.status, data);
    }
    return data;
  }

  function notifyUnauthorized() {
    if (typeof unauthorizedHandler !== 'function') return;
    try { unauthorizedHandler(); } catch (e) { /* ignore */ }
  }

  function enc(v) { return encodeURIComponent(String(v == null ? '' : v)); }

  /* ---------- 文件下载（A4） ----------
     统一 fetch -> blob：JSON 错误必须抛 ApiError，绝不把错误 JSON 当文件保存。
     文件名优先取 Content-Disposition，缺失时用 path/时间戳 fallback。 */
  function dispositionFilename(cd) {
    if (!cd) return '';
    var star = /filename\*\s*=\s*([^;]+)/i.exec(cd);
    if (star) {
      var raw = star[1].trim().replace(/^"|"$/g, '');
      var m = /^[^']*''([\s\S]*)$/.exec(raw);
      var encoded = m ? m[1] : raw;
      try { return decodeURIComponent(encoded); } catch (e) { return encoded; }
    }
    var plain = /filename\s*=\s*([^;]+)/i.exec(cd);
    if (plain) {
      var v = plain[1].trim().replace(/^"|"$/g, '');
      try { return decodeURIComponent(v); } catch (e) { return v; }
    }
    return '';
  }

  async function download(path, query) {
    var base = resolveBase();
    var url = base + path + buildQuery(query);
    var res;
    try {
      res = await fetch(url, {
        method: 'GET',
        headers: { 'Accept': '*/*' },
        credentials: 'same-origin'
      });
    } catch (e) {
      throw new ApiError('无法连接后端 API（' + base + '）：' + (e && e.message ? e.message : '网络错误'), 0, null);
    }
    var contentType = (res.headers.get('Content-Type') || '').toLowerCase();
    if (!res.ok) {
      if (res.status === 401) notifyUnauthorized();
      var errText = await res.text();
      var errData = null;
      try { errData = errText ? JSON.parse(errText) : null; } catch (e) { errData = null; }
      var errMsg = detailText(errData) || ('HTTP ' + res.status + ' ' + res.statusText);
      throw new ApiError(errMsg, res.status, errData);
    }
    if (contentType.indexOf('application/json') >= 0) {
      var jsonText = await res.text();
      var jsonData = null;
      try { jsonData = jsonText ? JSON.parse(jsonText) : null; } catch (e) { jsonData = null; }
      throw new ApiError(detailText(jsonData) || '接口返回 JSON 而非文件，已阻止下载', res.status, jsonData);
    }
    var blob = await res.blob();
    var filename = dispositionFilename(res.headers.get('Content-Disposition') || '');
    if (!filename) {
      var tail = String(path || '').split('/').filter(Boolean).pop() || 'download';
      var ext = contentType.indexOf('zip') >= 0 ? '.zip' : (contentType.indexOf('html') >= 0 ? '.html' : '');
      var stamp = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);
      filename = 'geo-' + tail + '-' + stamp + ext;
    }
    var objectUrl = URL.createObjectURL(blob);
    var a = document.createElement('a');
    a.href = objectUrl;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () { URL.revokeObjectURL(objectUrl); }, 2000);
    return { filename: filename, size: blob.size };
  }

  var api = {
    ApiError: ApiError,
    base: resolveBase,
    setBase: setBase,
    request: request,

    health: function () { return request('GET', '/health'); },

    /* A5：认证与审计 */
    setUnauthorizedHandler: function (fn) { unauthorizedHandler = fn; },
    login: function (email, password) {
      return request('POST', '/auth/login', { body: { email: email, password: password } });
    },
    logout: function () { return request('POST', '/auth/logout'); },
    me: function () { return request('GET', '/me'); },
    audit: function (opt) {
      opt = opt || {};
      return request('GET', '/admin/audit', {
        query: {
          workbench_id: opt.workbench_id || null,
          actor_user_id: opt.actor_user_id || null,
          action: opt.action || null,
          limit: opt.limit || 20,
          offset: opt.offset || 0
        }
      });
    },

    workbenches: function (limit) {
      return request('GET', '/workbenches', { query: { limit: limit || 100, offset: 0 } });
    },

    questions: function (wid, opt) {
      opt = opt || {};
      return request('GET', '/questions', {
        query: {
          workbench_id: wid,
          intent: opt.intent || null,
          limit: opt.limit || 20,
          offset: opt.offset || 0
        }
      });
    },
    createQuestion: function (wid, text, intent) {
      return request('POST', '/questions', { body: { workbench_id: wid, text: text, intent: intent } });
    },
    importQuestions: function (wid, items) {
      return request('POST', '/questions/import', { body: { workbench_id: wid, questions: items } });
    },

    createRun: function (body, idempotencyKey) {
      var headers = {};
      if (idempotencyKey) headers['Idempotency-Key'] = idempotencyKey;
      return request('POST', '/runs', { body: body, headers: headers });
    },
    runs: function (opt) {
      opt = opt || {};
      return request('GET', '/runs', {
        query: {
          workbench_id: opt.workbench_id || null,
          status: opt.status || null,
          limit: opt.limit || 20,
          offset: opt.offset || 0
        }
      });
    },
    run: function (runId) { return request('GET', '/runs/' + enc(runId)); },
    cancelRun: function (runId) { return request('POST', '/runs/' + enc(runId) + '/cancel'); },
    runSnapshots: function (runId, opt) {
      opt = opt || {};
      return request('GET', '/runs/' + enc(runId) + '/snapshots', {
        query: {
          engine: opt.engine || null,
          terminal: opt.terminal || null,
          question_id: opt.question_id || null,
          limit: opt.limit || 20,
          offset: opt.offset || 0
        }
      });
    },
    runMetrics: function (runId, dimension) {
      return request('GET', '/runs/' + enc(runId) + '/metrics', { query: { dimension: dimension || 'all' } });
    },
    runTrend: function (wid, opt) {
      opt = opt || {};
      return request('GET', '/runs/trend', {
        query: {
          workbench_id: wid,
          dimension: opt.dimension || 'all',
          days: opt.days || 30,
          probe_mode: opt.probe_mode || 'all',
          limit: opt.limit || 30
        }
      });
    },
    runFunnel: function (runId) { return request('GET', '/runs/' + enc(runId) + '/funnel'); },

    snapshot: function (snapshotId) { return request('GET', '/snapshots/' + enc(snapshotId)); },

    job: function (jobId) { return request('GET', '/jobs/' + enc(jobId)); },
    cancelJob: function (jobId) { return request('POST', '/jobs/' + enc(jobId) + '/cancel'); },
    retryJob: function (jobId) { return request('POST', '/jobs/' + enc(jobId) + '/retry'); },

    /* ============================================================
       A4：品牌事实 / 诊断 / 写作核验 / 发布复测 / 归因 / 托管站 / 改造包
       （契约 02 §3A；所有查询带 workbench_id，错误统一 ApiError）
       ============================================================ */
    download: download,

    brandFacts: function (wid, opt) {
      opt = opt || {};
      return request('GET', '/brand-facts', {
        query: {
          workbench_id: wid,
          status: opt.status || null,
          limit: opt.limit || 20,
          offset: opt.offset || 0
        }
      });
    },
    importBrandFacts: function (wid, body) {
      body = body || {};
      var payload = { workbench_id: wid };
      if (body.source) payload.source = body.source;
      if (body.items) payload.items = body.items;
      return request('POST', '/brand-facts/import', { body: payload });
    },

    diagnoses: function (wid, opt) {
      opt = opt || {};
      return request('GET', '/diagnoses', {
        query: {
          workbench_id: wid,
          limit: opt.limit || 20,
          offset: opt.offset || 0
        }
      });
    },
    diagnosis: function (diagnosisId) { return request('GET', '/diagnoses/' + enc(diagnosisId)); },
    createDiagnosis: function (body) { return request('POST', '/diagnoses', { body: body }); },
    updateSuggestion: function (diagnosisId, suggestionId, status) {
      return request('PATCH', '/diagnoses/' + enc(diagnosisId) + '/suggestions/' + enc(suggestionId), {
        body: { status: status }
      });
    },

    drafts: function (wid, opt) {
      opt = opt || {};
      return request('GET', '/drafts', {
        query: {
          workbench_id: wid,
          status: opt.status || null,
          limit: opt.limit || 20,
          offset: opt.offset || 0
        }
      });
    },
    draft: function (draftId) { return request('GET', '/drafts/' + enc(draftId)); },
    createDraft: function (body) { return request('POST', '/drafts', { body: body }); },
    patchDraft: function (draftId, body) {
      return request('PATCH', '/drafts/' + enc(draftId), { body: body });
    },
    verifyDraft: function (draftId) { return request('POST', '/drafts/' + enc(draftId) + '/verify'); },
    rewriteDraft: function (draftId, instruction) {
      return request('POST', '/drafts/' + enc(draftId) + '/rewrite', { body: { instruction: instruction } });
    },

    publications: function (wid, opt) {
      opt = opt || {};
      return request('GET', '/publications', {
        query: {
          workbench_id: wid,
          draft_id: opt.draft_id || null,
          limit: opt.limit || 20,
          offset: opt.offset || 0
        }
      });
    },
    publication: function (publicationId) {
      return request('GET', '/publications/' + enc(publicationId));
    },
    createPublication: function (body) { return request('POST', '/publications', { body: body }); },
    retestPublication: function (publicationId) {
      return request('POST', '/publications/' + enc(publicationId) + '/retest');
    },
    comparison: function (publicationId) {
      return request('GET', '/publications/' + enc(publicationId) + '/comparison');
    },

    attribution: function (runId) {
      return request('GET', '/attribution', { query: { run_id: runId } });
    },

    hostedSite: function (wid) { return request('GET', '/hosted-sites/' + enc(wid)); },
    buildHostedSite: function (wid) { return request('POST', '/hosted-sites/' + enc(wid) + '/build'); },
    downloadHostedSite: function (wid) {
      return download('/hosted-sites/' + enc(wid) + '/export', null);
    },
    downloadRetrofit: function (diagnosisId) {
      return download('/diagnoses/' + enc(diagnosisId) + '/retrofit-package', null);
    },

    /* ============================================================
       A7：GEO Agent（契约 02 §3C；工具与确认门均由服务端执行）
       ============================================================ */
    agentSessions: function (wid, opt) {
      opt = opt || {};
      return request('GET', '/agent/sessions', {
        query: {
          workbench_id: wid,
          status: opt.status || null,
          limit: opt.limit || 10,
          offset: opt.offset || 0
        }
      });
    },
    agentSession: function (sessionId) {
      return request('GET', '/agent/sessions/' + enc(sessionId));
    },
    createAgentSession: function (body) {
      return request('POST', '/agent/sessions', { body: body });
    },
    agentMessage: function (sessionId, decision, note) {
      return request('POST', '/agent/sessions/' + enc(sessionId) + '/messages', {
        body: { decision: decision, note: note || null }
      });
    },

    /* A1 / A1-1 / A11：自动归类、类目排行榜与真实引擎人工导入 */
    classifySite: function (body) {
      return request('POST', '/corpus/classify', { body: body });
    },
    categoryLeaderboard: function (opt) {
      opt = opt || {};
      return request('GET', '/categories/leaderboard', {
        query: {
          category: opt.category || null,
          workbench_id: opt.workbench_id || null,
          run_id: opt.run_id || null
        }
      });
    },
    manualImportRun: function (body) {
      return request('POST', '/runs/manual-import', { body: body });
    },
    liveProbeStatus: function () {
      return request('GET', '/runs/live-probe/status');
    },
    liveProbeRun: function (body) {
      return request('POST', '/runs/live-probe', { body: body });
    },
    liveProbeBatch: function (body) {
      return request('POST', '/runs/live-probe/batch', { body: body });
    },

    /* V2：平台认知镜像 / 竞品信源缺口 / AI 幻觉纠偏 / 算法漂移 / 效果库 */
    sourceProfile: function (wid, runId) {
      return request('GET', '/intelligence/source-profile', {
        query: { workbench_id: wid, run_id: runId || null }
      });
    },
    citationGaps: function (body) {
      return request('POST', '/intelligence/citation-gaps', { body: body });
    },
    scanHallucinations: function (body) {
      return request('POST', '/intelligence/hallucinations/scan', { body: body });
    },
    hallucinations: function (wid, opt) {
      opt = opt || {};
      return request('GET', '/intelligence/hallucinations', {
        query: {
          workbench_id: wid,
          status: opt.status || null,
          limit: opt.limit || 20,
          offset: opt.offset || 0
        }
      });
    },
    updateHallucination: function (alertId, status) {
      return request('PATCH', '/intelligence/hallucinations/' + enc(alertId), {
        body: { status: status }
      });
    },
    correctHallucinationDraft: function (alertId, channel) {
      return request('POST', '/intelligence/hallucinations/' + enc(alertId) + '/correct-draft', {
        body: { channel: channel || 'hosted_site' }
      });
    },
    publishHallucinationCorrection: function (alertId, body) {
      return request('POST', '/intelligence/hallucinations/' + enc(alertId) + '/publish-correction', {
        body: body || {}
      });
    },
    setQuestionBenchmark: function (questionId, isBenchmark) {
      return request('PATCH', '/questions/' + enc(questionId) + '/benchmark', {
        body: { is_benchmark: Boolean(isBenchmark) }
      });
    },
    runDriftCheck: function (body) {
      return request('POST', '/intelligence/drift/check', { body: body });
    },
    driftChecks: function (wid, opt) {
      opt = opt || {};
      return request('GET', '/intelligence/drift', {
        query: { workbench_id: wid, limit: opt.limit || 20, offset: opt.offset || 0 }
      });
    },
    driftSchedule: function (wid) {
      return request('GET', '/intelligence/drift/schedule', {
        query: { workbench_id: wid }
      });
    },
    updateDriftSchedule: function (body) {
      return request('PUT', '/intelligence/drift/schedule', { body: body });
    },
    runBenchmarkDrift: function (body) {
      return request('POST', '/intelligence/drift/benchmark-run', { body: body });
    },
    effectLibrary: function (wid) {
      return request('GET', '/intelligence/effect-library', {
        query: { workbench_id: wid }
      });
    },
    createWorkbench: function (body) {
      return request('POST', '/workbenches', { body: body });
    },
    ingestCorpusUrls: function (body) {
      return request('POST', '/corpus/ingest-urls', { body: body });
    },
    extractFactsLlm: function (body) {
      return request('POST', '/brand-facts/extract-llm', { body: body });
    }
  };

  G.api = api;
})();