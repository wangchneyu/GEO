/* ============================================================
   state.js — 全局筛选状态 + 持久化（A3）
   - 当前工作台、引擎、终端写入 localStorage，刷新后保持。
   - 只存真实 API 返回的工作台字段；没有 mock 品牌。
   ============================================================ */
(function () {
  var G = window.GEO = window.GEO || {};

  var LS_WB = 'geo.workbench';
  var LS_ENGINE = 'geo.filter.engine';
  var LS_TERMINAL = 'geo.filter.terminal';

  function read(key) {
    try { return localStorage.getItem(key); } catch (e) { return null; }
  }
  function write(key, val) {
    try {
      if (val == null) localStorage.removeItem(key);
      else localStorage.setItem(key, val);
    } catch (e) { /* ignore */ }
  }

  var state = {
    /* 当前工作台对象：{workbench_id,name,self_brand_name,question_count,latest_corpus_version_id,created_at} */
    wb: null,
    /* 顶栏筛选：engine: 'all'|engine_a..engine_v；terminal: 'all'|'web'|'app' */
    engine: read(LS_ENGINE) || 'all',
    terminal: read(LS_TERMINAL) || 'all'
  };

  state.loadWb = function () {
    var raw = read(LS_WB);
    if (!raw) return null;
    try {
      var wb = JSON.parse(raw);
      if (wb && wb.workbench_id) { state.wb = wb; return wb; }
    } catch (e) { /* ignore */ }
    return null;
  };

  state.setWb = function (wb) {
    state.wb = wb || null;
    write(LS_WB, wb ? JSON.stringify(wb) : null);
    if (G.bus) G.bus.emit('workbench', wb);
  };

  state.setEngine = function (v) {
    state.engine = v || 'all';
    write(LS_ENGINE, state.engine);
    if (G.bus) G.bus.emit('filter', { engine: state.engine, terminal: state.terminal });
  };

  state.setTerminal = function (v) {
    state.terminal = v || 'all';
    write(LS_TERMINAL, state.terminal);
    if (G.bus) G.bus.emit('filter', { engine: state.engine, terminal: state.terminal });
  };

  state.engineParam = function () { return state.engine === 'all' ? null : state.engine; };
  state.terminalParam = function () { return state.terminal === 'all' ? null : state.terminal; };
  state.wbId = function () { return state.wb ? state.wb.workbench_id : null; };
  state.selfBrand = function () { return state.wb ? state.wb.self_brand_name : null; };

  /* 指标维度：顶栏筛选只能映射单维度（GET /metrics 一次只接受一个 dimension）。 */
  state.metricDimension = function () {
    if (state.engine !== 'all') return 'engine:' + state.engine;
    if (state.terminal !== 'all') return 'terminal:' + state.terminal;
    return 'all';
  };
  state.metricDimensionLabel = function () {
    var d = state.metricDimension();
    if (d === 'all') return '全部引擎 × 终端';
    if (d.indexOf('engine:') === 0) return '引擎 ' + d.slice(7);
    return '终端 ' + d.slice(9);
  };

  /* 极简事件总线 */
  var handlers = {};
  G.bus = {
    on: function (name, fn) {
      (handlers[name] = handlers[name] || []).push(fn);
      return function () { G.bus.off(name, fn); };
    },
    off: function (name, fn) {
      handlers[name] = (handlers[name] || []).filter(function (f) { return f !== fn; });
    },
    emit: function (name, payload) {
      (handlers[name] || []).slice().forEach(function (fn) {
        try { fn(payload); } catch (e) { /* ignore */ }
      });
    }
  };

  G.state = state;
})();