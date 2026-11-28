/* ============================================================
   views-library.js — 品牌资料库（100% 真实 A4 API）
   - GET /brand-facts?workbench_id=&status=active&limit=&offset=
   - POST /brand-facts/import {source:"owned_documents"} 或 {items:[...]}
   - 后端不提供编辑/删除端点，本页也不提供；导入结果如实显示
     created / skipped / total。
   ============================================================ */
(function () {
  var G = window.GEO, U = G.ui, A = G.a4;
  var PAGE_SIZE = 20;

  var VIEW = { wbId: null, page: 0, lastImport: null };

  function ensureWb(wb) {
    if (VIEW.wbId !== wb.workbench_id) {
      VIEW.wbId = wb.workbench_id;
      VIEW.page = 0;
      VIEW.lastImport = null;
    }
  }

  function importResultHtml(res, sourceLabel) {
    if (!res) return '';
    return '<div class="banner ' + (res.created > 0 ? 'ok' : 'info') + ' mb-4">' + U.icon('checkCircle', 17) +
      '<div>' + U.esc(sourceLabel) + '：新增 <b>' + res.created + '</b> 条，跳过 <b>' + res.skipped +
      '</b> 条（按 workbench_id + source_chunk_id + text 幂等），总共处理 <b>' + res.total + '</b> 条。' +
      (res.skipped > 0 && res.created === 0 ? ' 已存在的重复事实不会重复入库。' : '') + '</div></div>';
  }

  G.views = G.views || {};
  G.views.library = async function (ctx) {
    ensureWb(ctx.workbench);
    var wb = ctx.workbench;
    var offset = VIEW.page * PAGE_SIZE;

    var res = await G.api.brandFacts(wb.workbench_id, { status: 'active', limit: PAGE_SIZE, offset: offset });
    if (VIEW.page > 0 && offset >= res.total) {
      VIEW.page = 0;
      res = await G.api.brandFacts(wb.workbench_id, { status: 'active', limit: PAGE_SIZE, offset: 0 });
    }
    var items = res.items || [];
    var pageCount = Math.max(1, Math.ceil((res.total || 0) / PAGE_SIZE));

    var rows = items.map(function (f) {
      return [
        { html: A.tag('factType', f.fact_type) },
        { html: '<div class="a4-fact-text">' + U.esc(f.text) + '</div>' },
        { html: f.source_chunk_id ? '<span class="mono-id">' + U.esc(f.source_chunk_id) + '</span>' : '<span class="sub">手工补录</span>' },
        { html: f.source_document_id ? '<span class="mono-id">' + U.esc(f.source_document_id) + '</span>' : '<span class="sub">—</span>' },
        { html: U.esc(U.fmtTime(f.created_at)) }
      ];
    });

    var factsCard = U.card({
      title: '品牌事实（active）',
      sub: 'GET /brand-facts?workbench_id=…&status=active · 共 ' + res.total + ' 条 · 第 ' + (VIEW.page + 1) + ' / ' + pageCount + ' 页',
      body: (VIEW.lastImport ? importResultHtml(VIEW.lastImport.res, VIEW.lastImport.label) : '') +
        (items.length
          ? U.table(['fact_type', '事实文本', 'source_chunk_id', 'source_document_id', 'created_at'], rows, { scroll: true })
          : U.empty({
            icon: 'doc',
            title: '还没有品牌事实',
            desc: '写作核验要求每个事实句都有 brand_facts 依据。先从 owned 文档抽取，或手工补录一条事实。',
            action: '<span class="sub">使用下方「从 owned 文档抽取事实」或手工补录表单</span>'
          })) +
        '<div class="pager">' +
        '<span class="pg-info">每页 ' + PAGE_SIZE + ' 条 · 后端无编辑/删除端点，本页不提供这些操作</span>' +
        U.btn('上一页', { size: 'sm', attrs: 'data-fact-page="prev"' + (VIEW.page <= 0 ? ' disabled' : '') }) +
        U.btn('下一页', { size: 'sm', attrs: 'data-fact-page="next"' + (VIEW.page >= pageCount - 1 ? ' disabled' : '') }) +
        '</div>'
    });

    var importCard = U.card({
      title: '语料接入与品牌事实抽取',
      sub: '抓取真实网页或粘贴官方/第三方正文入库不可变版本，再用 DeepSeek 智能提炼结构化 BrandFact',
      body: '<div class="a4-panel">' +
        '<div class="a4-sug-q">1. 抓取真实网页 URL / 粘贴文档正文入库（构建新语料版本）</div>' +
        '<div class="form-row mt-3">' +
        '<div class="field" style="flex:2"><label class="label" for="ingestUrl">目标网页 URL（可与下方正文二选一或同时填写）</label>' +
        '<input class="input" id="ingestUrl" type="url" placeholder="https://your-brand.com/docs/pricing"></div>' +
        '<div class="field"><label class="label" for="ingestSourceType">信源类型</label><select class="select" id="ingestSourceType">' +
        '<option value="owned">官方自有页（owned）</option>' +
        '<option value="media">权威媒体报道（media）</option>' +
        '<option value="qa">问答社区帖子（qa）</option>' +
        '<option value="third_party">第三方评测（third_party）</option>' +
        '<option value="competitor">竞品对比页（competitor）</option>' +
        '</select></div>' +
        '<div class="field"><label class="label" for="ingestTitle">标题（抓取留空自动识别）</label>' +
        '<input class="input" id="ingestTitle" placeholder="可选，自动从 HTML 标题提取"></div>' +
        '</div>' +
        '<div class="field"><label class="label" for="ingestContent">直填正文内容（可选，不填则实时请求上方 URL 抓取清洗正文）</label>' +
        '<textarea class="textarea" rows="3" id="ingestContent" placeholder="粘贴文章、官网介绍、竞品对比或最新公告正文（支持 Markdown/HTML）。"></textarea></div>' +
        '<div class="row-wrap gap-3">' +
        U.btn('抓取/入库新语料版本', { variant: 'primary', icon: 'upload', attrs: 'data-corpus-ingest' }) +
        '<span class="sub">接口：POST /api/v1/corpus/ingest-urls（含 SSRF 校验，自动生成切片向量）</span>' +
        '</div>' +
        '<div data-corpus-ingest-err class="mt-3"></div>' +
        '</div>' +
        '<div class="a4-panel">' +
        '<div class="a4-sug-q">2. 从 owned 文档抽取品牌事实</div>' +
        '<div class="sub mt-3">支持使用 DeepSeek 智能提炼原子化可核验事实（含 product/price/case/faq/policy 分类），或按句子规则快速抽取；全部绑定真实 source_chunk_id 溯源。</div>' +
        '<div class="row-wrap gap-3 mt-4">' +
        U.btn('用 DeepSeek 智能提炼结构化事实', { variant: 'primary', icon: 'spark', attrs: 'data-fact-llm-extract' }) +
        U.btn('按规则从 owned 文档抽取', { icon: 'upload', attrs: 'data-fact-import' }) +
        '<span class="sub" data-fact-import-note>接口：POST /brand-facts/extract-llm &amp; /brand-facts/import</span>' +
        '</div>' +
        '<div data-fact-import-err class="mt-4"></div>' +
        '</div>' +
        '<div class="a4-panel">' +
        '<div class="a4-sug-q">3. 手工补录单条事实</div>' +
        '<div class="form-row mt-4">' +
        '<div class="field" style="flex:2"><label class="label">事实文本（必填，必须可被草稿引用）</label>' +
        '<textarea class="textarea" rows="3" id="factText" placeholder="例如：本产品旗舰版支持私有化部署，标准年费为 9800 元。"></textarea></div>' +
        '<div class="field" style="max-width:180px"><label class="label">fact_type</label>' +
        '<select class="select" id="factType">' +
        ['product', 'price', 'case', 'faq', 'policy'].map(function (t) {
          return '<option value="' + t + '">' + U.esc(A.label('factType', t)) + '（' + t + '）</option>';
        }).join('') + '</select></div>' +
        '</div>' +
        '<div class="row-wrap gap-3">' +
        U.btn('补录事实', { variant: 'primary', icon: 'plus', attrs: 'data-fact-manual' }) +
        '<span class="sub">POST /brand-facts/import {"items":[{"text","fact_type"}]}</span>' +
        '</div>' +
        '<div data-fact-manual-err class="mt-4"></div>' +
        '</div>'
    });

    return '<div class="banner info mb-5">' + U.icon('info', 17) +
      '<div>工作台：<b>' + U.esc(wb.name) + '</b> · 本品：<b>' + U.esc(wb.self_brand_name || '未配置') +
      '</b>。所有事实文本与来源字段均绑定真实语料片段（chunk_id / document_id），作为写稿核验与幻觉扫描的唯一 Ground Truth 基准。</div></div>' +
      '<div class="mb-5">' + factsCard + '</div>' +
      importCard;
  };

  G.views.library.mount = function (ctx) {
    var wb = ctx.workbench;

    document.querySelectorAll('[data-fact-page]').forEach(function (b) {
      b.addEventListener('click', function () {
        if (b.disabled) return;
        VIEW.page += b.getAttribute('data-fact-page') === 'next' ? 1 : -1;
        if (VIEW.page < 0) VIEW.page = 0;
        G.app.render();
      });
    });

    var ingestBtn = document.querySelector('[data-corpus-ingest]');
    if (ingestBtn) {
      ingestBtn.addEventListener('click', async function () {
        var err = document.querySelector('[data-corpus-ingest-err]');
        if (err) err.innerHTML = '';
        var url = (document.getElementById('ingestUrl').value || '').trim();
        var stype = document.getElementById('ingestSourceType').value || 'owned';
        var title = (document.getElementById('ingestTitle').value || '').trim();
        var bodyTxt = (document.getElementById('ingestContent').value || '').trim();
        if (!url && !bodyTxt) {
          if (err) { err.innerHTML = U.errorBar('请至少输入目标网页 URL 或正文内容'); G.app.fillIcons(err); }
          return;
        }
        ingestBtn.disabled = true;
        try {
          var res = await G.api.ingestCorpusUrls({
            workbench_id: wb.workbench_id,
            items: [{
              url: url || null,
              source_type: stype,
              title: title || null,
              content: bodyTxt || null
            }]
          });
          G.app.toast('语料入库成功：版本 ' + res.version_name + '（新增 ' + res.chunks_created + ' 个片段）');
          G.app.render();
        } catch (e) {
          ingestBtn.disabled = false;
          if (err) { err.innerHTML = U.errorBar(e); G.app.fillIcons(err); }
          G.app.toast('入库失败：' + e.message, 'warn');
        }
      });
    }

    var llmExtractBtn = document.querySelector('[data-fact-llm-extract]');
    if (llmExtractBtn) {
      llmExtractBtn.addEventListener('click', async function () {
        var err = document.querySelector('[data-fact-import-err]');
        var note = document.querySelector('[data-fact-import-note]');
        if (err) err.innerHTML = '';
        llmExtractBtn.disabled = true;
        if (note) note.textContent = 'DeepSeek 正在提炼结构化事实…';
        try {
          var res = await G.api.extractFactsLlm({ workbench_id: wb.workbench_id, max_chunks: 8 });
          VIEW.lastImport = { res: res, label: 'DeepSeek 智能提炼（' + res.model + '）' };
          G.app.toast('提炼完成：新增 ' + res.created + '，跳过 ' + res.skipped + '（' + res.model + '）');
          G.app.render();
        } catch (e) {
          llmExtractBtn.disabled = false;
          if (note) note.textContent = '接口：POST /brand-facts/extract-llm & /brand-facts/import';
          if (err) { err.innerHTML = U.errorBar(e); G.app.fillIcons(err); }
          G.app.toast('提炼失败：' + e.message, 'warn');
        }
      });
    }

    var importBtn = document.querySelector('[data-fact-import]');
    if (importBtn) {
      importBtn.addEventListener('click', async function () {
        var err = document.querySelector('[data-fact-import-err]');
        var note = document.querySelector('[data-fact-import-note]');
        if (err) err.innerHTML = '';
        importBtn.disabled = true;
        if (note) note.textContent = '正在抽取…';
        try {
          var res = await G.api.importBrandFacts(wb.workbench_id, { source: 'owned_documents' });
          VIEW.lastImport = { res: res, label: 'owned 文档抽取' };
          G.app.toast('抽取完成：新增 ' + res.created + '，跳过 ' + res.skipped + '，共 ' + res.total);
          G.app.render();
        } catch (e) {
          importBtn.disabled = false;
          if (note) note.textContent = '接口：POST /brand-facts/import {"source":"owned_documents"}';
          if (err) { err.innerHTML = U.errorBar(e); G.app.fillIcons(err); }
          G.app.toast('抽取失败：' + e.message, 'warn');
        }
      });
    }

    var manualBtn = document.querySelector('[data-fact-manual]');
    if (manualBtn) {
      manualBtn.addEventListener('click', async function () {
        var err = document.querySelector('[data-fact-manual-err]');
        var textEl = document.getElementById('factText');
        var typeEl = document.getElementById('factType');
        if (err) err.innerHTML = '';
        var text = textEl ? textEl.value.trim() : '';
        if (!text) {
          if (err) { err.innerHTML = U.errorBar('事实文本不能为空'); G.app.fillIcons(err); }
          return;
        }
        manualBtn.disabled = true;
        try {
          var res = await G.api.importBrandFacts(wb.workbench_id, {
            items: [{ text: text, fact_type: typeEl ? typeEl.value : 'product' }]
          });
          VIEW.lastImport = { res: res, label: '手工补录' };
          G.app.toast('补录完成：新增 ' + res.created + '，跳过 ' + res.skipped + '，共 ' + res.total);
          G.app.render();
        } catch (e) {
          manualBtn.disabled = false;
          if (err) { err.innerHTML = U.errorBar(e); G.app.fillIcons(err); }
          G.app.toast('补录失败：' + e.message, 'warn');
        }
      });
    }
  };
})();