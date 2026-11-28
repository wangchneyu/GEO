/* ============================================================
   routes.js — 导航与路由配置（精简 5 组可折叠侧栏 + 兼容全部深链路由）
   ============================================================ */
(function () {
  var G = window.GEO = window.GEO || {};

  var LOCK = {
    agg: '后续数据聚合波次接入后开放',
    admin: '后续管理波次接入后开放'
  };

  /* 侧栏主导航仅保留实战可用的 5 个流程分组 */
  var groups = [
    {
      title: '总览与工作台',
      defaultOpen: true,
      items: [
        { key: 'dashboard', label: '首页看板', icon: 'dashboard', title: '首页看板' },
        { key: 'workbench', label: '工作台选择', icon: 'workspace', title: '工作台选择' },
        { key: 'agent', label: 'Agent 控制台', icon: 'robot', title: 'GEO Agent 智能体' }
      ]
    },
    {
      title: '引擎监测',
      items: [
        { key: 'monitor-rank', label: '排名监测', icon: 'monitor', title: '排名监测' },
        { key: 'monitor-rivals', label: '竞品监测', icon: 'target', title: '竞品监测' },
        { key: 'monitor-sources', label: '引用与镜像', icon: 'link', title: '引用源分析与平台认知镜像' },
        { key: 'monitor-sentiment', label: '口碑与幻觉', icon: 'chat', title: '口碑与 AI 幻觉纠偏' },
        { key: 'aiview', label: 'AI 视角', icon: 'heatMap', title: 'AI 视角透视' },
        { key: 'snapshot', label: '快照中心', icon: 'clock', title: '快照中心' },
        { key: 'questions', label: '问题集管理', icon: 'search', title: '问题集管理' },
        { key: 'real-engine', label: '真实引擎采集', icon: 'monitor', title: '真实引擎采集与人工导入' }
      ]
    },
    {
      title: '诊断与语料',
      items: [
        { key: 'diagnose', label: '单次诊断', icon: 'microscope', title: '单次诊断' },
        { key: 'insight', label: '诊断报告', icon: 'insight', title: '排名异常诊断' },
        { key: 'sourcepref', label: '竞品信源缺口', icon: 'layers', title: '引用链剥离与竞品信源缺口分析' },
        { key: 'category-rank', label: '类目排行榜', icon: 'target', title: '类目入口与自动归类' },
        { key: 'library', label: '品牌资料库', icon: 'doc', title: '品牌资料库' },
        { key: 'content-plan', label: '内容规划', icon: 'calendar', title: '内容规划' }
      ]
    },
    {
      title: '写作与发布',
      items: [
        { key: 'write', label: '写作工作台', icon: 'write', title: '写作工作台' },
        { key: 'hosted-site', label: '托管知识站', icon: 'layers', title: '托管知识站' },
        { key: 'delivery', label: '交付包', icon: 'code', title: '交付包（改造包）' },
        { key: 'channels', label: '渠道资源库', icon: 'publish', title: '渠道资源库' },
        { key: 'channel-plan', label: '渠道规划', icon: 'flow', title: '渠道规划' },
        { key: 'orders', label: '发布工单', icon: 'clipboard', title: '发布工单' }
      ]
    },
    {
      title: '归因与审计',
      items: [
        { key: 'track', label: '稿件追踪', icon: 'attribution', title: '稿件引用追踪' },
        { key: 'effectlib', label: '效果库与漂移预警', icon: 'trend', title: '建议效果库与算法漂移监测' },
        { key: 'audit', label: '审计日志', icon: 'shield', title: '审计日志' }
      ]
    }
  ];

  /* 后续拓展占位路由仅保留注册兼容（不在侧栏堆砌占高） */
  var futureRoutes = [
    { group: '洞察', key: 'topics', label: '话题挖掘', title: '话题智能挖掘', locked: LOCK.agg },
    { group: '归因', key: 'contrib', label: '贡献拆解', title: '优化贡献拆解', locked: LOCK.agg },
    { group: '归因', key: 'owned', label: '自有内容收录', title: '自有内容收录', locked: LOCK.agg },
    { group: '电商', key: 'ecommerce', label: '商品卡看板', title: '商品卡看板', locked: LOCK.agg },
    { group: '管理', key: 'users', label: '用户与角色', title: '用户与角色', locked: LOCK.admin },
    { group: '管理', key: 'wallet', label: '积分钱包', title: '积分钱包', locked: LOCK.admin },
    { group: '管理', key: 'engine-cfg', label: '引擎配置', title: '引擎配置', locked: LOCK.admin },
    { group: '管理', key: 'apikey', label: '开放 API 密钥', title: '开放 API 密钥', locked: LOCK.admin }
  ];

  var pages = {};
  groups.forEach(function (g, idx) {
    g.items.forEach(function (it) {
      pages[it.key] = {
        title: it.title || it.label,
        crumb: g.title + ' / ' + it.label,
        group: g.title,
        groupIndex: idx,
        label: it.label,
        locked: it.locked || null
      };
    });
  });
  futureRoutes.forEach(function (it) {
    pages[it.key] = {
      title: it.title || it.label,
      crumb: it.group + ' / ' + it.label,
      group: it.group,
      groupIndex: -1,
      label: it.label,
      locked: it.locked
    };
  });

  G.routes = { groups: groups, pages: pages, default: 'dashboard' };

  /* API 契约中的枚举 */
  G.meta = {
    engines: [
      { id: 'engine_a', label: '引擎 A' },
      { id: 'engine_b', label: '引擎 B' },
      { id: 'engine_c', label: '引擎 C' },
      { id: 'engine_v', label: '验证引擎 V', verify: true }
    ],
    terminals: [
      { id: 'web', label: 'Web 端' },
      { id: 'app', label: 'APP 端' }
    ],
    intents: ['场景词', '对比词', '品牌词', '通用词'],
    metricLabels: {
      visibility_score: { name: 'AI 可见度得分', unit: '分' },
      mention_rate: { name: '品牌提及率', unit: '%' },
      top1_rate: { name: '首位推荐率', unit: '%' },
      top3_rate: { name: 'TOP3 推荐率', unit: '%' },
      recall_rate: { name: '召回率', unit: '%' },
      citation_conversion_rate: { name: '引用转化率', unit: '%' }
    },
    engineLabel: function (id) {
      var m = G.meta.engines.filter(function (e) { return e.id === id; })[0];
      return m ? m.label : id;
    },
    terminalLabel: function (id) {
      var m = G.meta.terminals.filter(function (e) { return e.id === id; })[0];
      return m ? m.label : id;
    },
    metricLabel: function (name) {
      return G.meta.metricLabels[name] || { name: name, unit: '' };
    }
  };
})();
