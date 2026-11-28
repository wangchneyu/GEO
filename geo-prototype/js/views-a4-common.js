/* ============================================================
   views-a4-common.js — A4 页面共享的枚举标签与只读展示组件
   - 枚举来自契约 02 §3A（gap_type / execution_mode / evidence_type /
     suggestion status / draft status / channel），不是 mock 指标。
   - 只做展示拼装：所有文本由调用方经 U.esc 转义。
   ============================================================ */
(function () {
  var G = window.GEO = window.GEO || {};
  var U = G.ui;

  var LABELS = {
    stage: { recall: '召回', conversion: '引用转化', rank: '排名', engine: '引擎差异', unknown: '未知' },
    gap: {
      content_missing: '内容缺失',
      source_gap: '来源缺口',
      competitor_pressure: '竞品压力',
      engine_gap: '引擎差异',
      technical: '技术问题'
    },
    mode: { platform: '平台执行', need_info: '待补信息', outsource: '外包执行' },
    ev: {
      self_absent: '本品未出现',
      self_recalled_not_cited: '召回未引用',
      competitor_cited: '竞品被引用',
      rank_gap: '排名差距'
    },
    sugStatus: { open: '待处理', adopted: '已采纳', done: '已完成', ignored: '已忽略' },
    draftStatus: { draft: '草稿', verified: '已核验', rejected: '核验未通过', approved: '已批准', published: '已发布' },
    draftType: { hosted_page: '托管页', third_party_article: '第三方文章', page_rewrite: '页面改写' },
    claim: { supported: '有依据', unsupported: '无依据', forbidden: '禁用词' },
    factType: { product: '产品', price: '价格', case: '案例', faq: '常见问题', policy: '政策' },
    channel: {
      hosted_site: '托管知识站',
      zhihu: '知乎',
      '36kr': '36氪',
      sspai: '少数派',
      campus_bbs: '校园论坛'
    }
  };

  var TAG_TYPE = {
    stage: { recall: 'danger', conversion: 'warning', rank: 'primary', engine: 'info', unknown: 'neutral' },
    gap: { content_missing: 'warning', source_gap: 'primary', competitor_pressure: 'danger', engine_gap: 'info', technical: 'neutral' },
    mode: { platform: 'primary', need_info: 'warning', outsource: 'neutral' },
    ev: { self_absent: 'warning', self_recalled_not_cited: 'warning', competitor_cited: 'danger', rank_gap: 'info' },
    sugStatus: { open: 'warning', adopted: 'primary', done: 'success', ignored: 'neutral' },
    draftStatus: { draft: 'neutral', verified: 'success', rejected: 'danger', approved: 'primary', published: 'success' },
    claim: { supported: 'success', unsupported: 'danger', forbidden: 'danger' },
    factType: { product: 'primary', price: 'warning', case: 'info', faq: 'neutral', policy: 'neutral' },
    channel: { hosted_site: 'success', zhihu: 'info', '36kr': 'info', sspai: 'info', campus_bbs: 'neutral' }
  };

  /* 契约 §8 固定沙箱渠道常量（不是从 API 伪造的指标） */
  var CHANNELS = [
    { id: 'hosted_site', label: '托管知识站', source: 'owned', authority: '0.80' },
    { id: 'zhihu', label: '知乎', source: 'third_party', authority: '0.65' },
    { id: '36kr', label: '36氪', source: 'third_party', authority: '0.65' },
    { id: 'sspai', label: '少数派', source: 'third_party', authority: '0.65' },
    { id: 'campus_bbs', label: '校园论坛', source: 'third_party', authority: '0.65' }
  ];

  function label(group, key) {
    var map = LABELS[group] || {};
    if (key == null || key === '') return '—';
    return map[key] || String(key);
  }

  function tag(group, key) {
    if (key == null || key === '') return U.tag('—', 'neutral');
    var types = TAG_TYPE[group] || {};
    return U.tag(label(group, key), types[key] || 'neutral');
  }

  function shortId(id) {
    return id ? String(id).slice(0, 8) : '—';
  }

  function channelLabel(id) { return label('channel', id); }

  function channelMeta(id) {
    return CHANNELS.filter(function (c) { return c.id === id; })[0] || null;
  }

  /* expected_gain 的真实含义：null = 暂无历史效果库，不预估收益 */
  function gainHtml(v) {
    if (v == null) return '<span class="sub">null · 暂无历史效果数据，不预估收益</span>';
    return '<b class="mono">' + U.fmtNum(v) + '</b>';
  }

  /* 诊断建议证据表（snapshot / chunk / 品牌 / rank / quote 全部来自 API） */
  function evidenceTable(evidence) {
    var items = evidence || [];
    if (!items.length) {
      return '<div class="sub">该建议没有返回证据（契约要求至少 1 条；此处如实显示为空）。</div>';
    }
    var rows = items.map(function (e) {
      return [
        { html: tag('ev', e.evidence_type) },
        { html: U.esc(e.brand_name || '—') },
        { html: e.rank == null ? '—' : '<b class="mono">第 ' + U.esc(e.rank) + ' 位</b>', cls: 'num' },
        { html: '<span class="mono-id">' + U.esc(e.snapshot_id) + '</span>' },
        { html: '<span class="mono-id">' + U.esc(e.chunk_id) + '</span>' },
        { html: '<div class="quote-block">' + U.esc(e.quote || '') + '</div>' }
      ];
    });
    return U.table(['证据类型', '品牌', { t: 'rank', cls: 'num' }, 'snapshot_id', 'chunk_id', 'quote'], rows, { scroll: true });
  }

  function runOptionLabel(r) {
    if (!r) return '—';
    return shortId(r.run_id) + ' · ' + (r.status || '—') +
      (r.total_samples != null ? ' · 样本 ' + r.total_samples : '') +
      (r.created_at ? ' · ' + U.fmtTime(r.created_at) : '');
  }

  function rawJsonDetails(data, title) {
    return '<details class="mt-4"><summary class="sub">' + U.esc(title || '查看 API 原始响应') + '</summary>' +
      '<pre class="quote-block mt-2" style="max-height:320px;overflow:auto">' + U.esc(JSON.stringify(data, null, 2)) + '</pre></details>';
  }

  G.a4 = {
    LABELS: LABELS,
    CHANNELS: CHANNELS,
    label: label,
    tag: tag,
    shortId: shortId,
    channelLabel: channelLabel,
    channelMeta: channelMeta,
    gainHtml: gainHtml,
    evidenceTable: evidenceTable,
    runOptionLabel: runOptionLabel,
    rawJsonDetails: rawJsonDetails
  };
})();