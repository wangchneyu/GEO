/* ============================================================
   icons.js — 内联 SVG 图标库（全部手写，无任何外部图标字体）
   ============================================================ */
(function () {
  var P = {
    dashboard: '<rect x="3" y="3" width="7.5" height="7.5" rx="1.8"/><rect x="13.5" y="3" width="7.5" height="7.5" rx="1.8"/><rect x="3" y="13.5" width="7.5" height="7.5" rx="1.8"/><rect x="13.5" y="13.5" width="7.5" height="7.5" rx="1.8"/>',
    monitor: '<path d="M3 12h4l2.4-6 4.2 13L16 12h5"/>',
    insight: '<path d="M9.5 18h5"/><path d="M10.5 21h3"/><path d="M12 3a6 6 0 0 0-3.7 10.7c.5.4.8 1 .8 1.7h5.8c0-.7.3-1.3.8-1.7A6 6 0 0 0 12 3z"/>',
    write: '<path d="M4 20.5h4L19 9.5a2.12 2.12 0 0 0-3-3L5 17.5v3z"/><path d="M13.5 7.5l3 3"/>',
    publish: '<path d="M21 3L10.5 13.5"/><path d="M21 3l-7 18-3.5-7.5L3 10z"/>',
    attribution: '<path d="M4 4v16h16"/><path d="M8 16.5v-4M12.5 16.5V8M17 16.5v-6.5"/>',
    agent: '<path d="M12 3l1.7 4.5L18.5 9l-4.8 1.5L12 15l-1.7-4.5L5.5 9l4.8-1.5z"/><path d="M18 15.5l.9 2.3 2.3.9-2.3.9-.9 2.3-.9-2.3-2.3-.9 2.3-.9z"/>',
    ecommerce: '<path d="M6 8h12l-1 12H7L6 8z"/><path d="M9 8V6.2A3 3 0 0 1 15 6.2V8"/>',
    workspace: '<path d="M12 3l9 4.8-9 4.8-9-4.8L12 3z"/><path d="M3 12.6l9 4.8 9-4.8"/>',
    bell: '<path d="M6 17h12l-1.2-2.2V10a4.8 4.8 0 0 0-9.6 0v4.8L6 17z"/><path d="M10 20a2 2 0 0 0 4 0"/>',
    down: '<path d="M6 9l6 6 6-6"/>',
    up: '<path d="M6 15l6-6 6 6"/>',
    right: '<path d="M9 6l6 6-6 6"/>',
    left: '<path d="M15 6l-6 6 6 6"/>',
    arrowUp: '<path d="M12 19V6"/><path d="M6 12l6-6 6 6"/>',
    arrowDown: '<path d="M12 5v13"/><path d="M6 12l6 6 6-6"/>',
    upRight: '<path d="M7 17L17 7"/><path d="M9 7h8v8"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    minus: '<path d="M5 12h14"/>',
    download: '<path d="M12 4v11"/><path d="M8 11l4 4 4-4"/><path d="M5 20h14"/>',
    upload: '<path d="M12 20V9"/><path d="M8 13l4-4 4 4"/><path d="M5 4h14"/>',
    search: '<circle cx="11" cy="11" r="6"/><path d="M20 20l-3.6-3.6"/>',
    filter: '<path d="M4 6h16M7 12h10M10 18h4"/>',
    close: '<path d="M6 6l12 12M18 6L6 18"/>',
    user: '<circle cx="12" cy="8" r="3.6"/><path d="M5 20c0-3.5 3-5.5 7-5.5s7 2 7 5.5"/>',
    play: '<path d="M8 5l11 7-11 7z"/>',
    check: '<path d="M5 12.5l4.4 4.4L19 7"/>',
    checkCircle: '<circle cx="12" cy="12" r="9"/><path d="M8.4 12.4l2.6 2.6 4.6-5"/>',
    star: '<path d="M12 3.6l2.6 5.2 5.8.9-4.2 4 1 5.8-5.2-2.7-5.2 2.7 1-5.8-4.2-4 5.8-.9z"/>',
    link: '<path d="M10 13.5a4.6 4.6 0 0 0 6.6 0l1.9-1.9a4.6 4.6 0 0 0-6.6-6.6l-1 1"/><path d="M14 10.5a4.6 4.6 0 0 0-6.6 0l-1.9 1.9a4.6 4.6 0 0 0 6.6 6.6l1-1"/>',
    external: '<path d="M14 4h6v6"/><path d="M20 4l-8.5 8.5"/><path d="M19 14v5a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/>',
    calendar: '<rect x="3.5" y="5" width="17" height="15.5" rx="2.6"/><path d="M3.5 9.6h17M8 3.4v3M16 3.4v3"/>',
    refresh: '<path d="M20 11.5a8 8 0 0 0-13.7-4.8L4 9"/><path d="M4 5v4h4"/><path d="M4 12.5a8 8 0 0 0 13.7 4.8L20 15"/><path d="M20 19v-4h-4"/>',
    settings: '<circle cx="12" cy="12" r="3"/><path d="M12 3v2.4M12 18.6V21M4.4 7.6l2.1 1.2M17.5 15.2l2.1 1.2M4.4 16.4l2.1-1.2M17.5 8.8l2.1-1.2"/>',
    copy: '<rect x="9" y="9" width="11" height="11" rx="2.2"/><path d="M15 5.6A1.6 1.6 0 0 0 13.4 4H5.6A1.6 1.6 0 0 0 4 5.6v7.8A1.6 1.6 0 0 0 5.6 15"/>',
    dots: '<path d="M6 12h.01M12 12h.01M18 12h.01"/>',
    warn: '<path d="M12 4l8.5 15H3.5L12 4z"/><path d="M12 10.2v3.8M12 16.6v.01"/>',
    shield: '<path d="M12 3.5l7 2.5v5c0 4.2-2.9 7.6-7 8.6-4.1-1-7-4.4-7-8.6V6l7-2.5z"/><path d="M9 12l2.1 2.1L15 10.2"/>',
    doc: '<path d="M6 4a1 1 0 0 1 1-1h7l4 4v13a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1V4z"/><path d="M13.5 3v4H18"/><path d="M9 13h6M9 16.5h6"/>',
    video: '<rect x="3" y="6" width="12.5" height="12" rx="2.6"/><path d="M15.5 11l5-3v8l-5-3z"/>',
    trend: '<path d="M3 17l5-5 3.5 3L21 6"/><path d="M15 6h6v6"/>',
    target: '<circle cx="12" cy="12" r="8.5"/><circle cx="12" cy="12" r="4.4"/><circle cx="12" cy="12" r="1"/>',
    clock: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.4V12l3 1.9"/>',
    info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5.2M12 7.9v.01"/>',
    pin: '<path d="M12 21s6.5-5.4 6.5-10.5A6.5 6.5 0 0 0 5.5 10.5C5.5 15.6 12 21 12 21z"/><circle cx="12" cy="10.4" r="2.4"/>',
    gift: '<rect x="3.5" y="9" width="17" height="11" rx="2.2"/><path d="M3.5 13h17M12 9v11"/><path d="M12 9S10.6 4 8.2 4a2.1 2.1 0 0 0 0 5H12zM12 9s1.4-5 3.8-5a2.1 2.1 0 0 1 0 5H12z"/>',
    collapseMini: '<path d="M13 6l-6 6 6 6"/><path d="M19 6l-6 6 6 6"/>',
    robot: '<rect x="4" y="8" width="16" height="11" rx="3.2"/><path d="M12 4.4V8"/><circle cx="9.2" cy="13" r="1.1"/><circle cx="14.8" cy="13" r="1.1"/><path d="M9.6 16.3h4.8"/>',
    eye: '<path d="M2.6 12S6.2 6.2 12 6.2 21.4 12 21.4 12 17.8 17.8 12 17.8 2.6 12 2.6 12z"/><circle cx="12" cy="12" r="2.6"/>',
    wallet: '<rect x="3" y="6" width="18" height="13" rx="2.6"/><path d="M3 10h18"/><circle cx="16.4" cy="14" r="1.2"/>',
    spark: '<path d="M12 3l1.7 4.5L18.5 9l-4.8 1.5L12 15l-1.7-4.5L5.5 9l4.8-1.5z"/>',
    layers: '<path d="M12 3l9 4.8-9 4.8-9-4.8L12 3z"/><path d="M3 12.6l9 4.8 9-4.8"/><path d="M3 17.4l9 4.8 9-4.8"/>',
    microscope: '<path d="M6 20h12"/><path d="M9 20a6 6 0 0 0 3-11.2"/><path d="M8 5.5l3 3"/><path d="M11.5 4.2l3.3-1.4 2.6 4.6-3.3 1.4z"/>',
    login: '<path d="M14.5 4H18a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-3.5"/><path d="M10 12H3.5"/><path d="M6.5 8.5L3 12l3.5 3.5"/>',
    logout: '<path d="M9.5 4H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h3.5"/><path d="M14 12h6.5"/><path d="M17.5 8.5L21 12l-3.5 3.5"/>',
    key: '<circle cx="8" cy="12" r="3.4"/><path d="M11.4 12H21M18 12v3.2M15.2 12v2.2"/>',
    funnel: '<path d="M3.5 5h17l-6.5 7.6V19l-4-2.2v-4.2z"/>',
    flask: '<path d="M9 3h6"/><path d="M10 3v6.2L5.8 17a2 2 0 0 0 1.7 3h9a2 2 0 0 0 1.7-3L14 9.2V3"/><path d="M7.2 14.5h9.6"/>',
    clipboard: '<rect x="6" y="4.5" width="12" height="16" rx="2.2"/><path d="M9.5 4.5h5v2.6h-5z"/><path d="M9 12h6M9 15.5h4"/>',
    code: '<path d="M8.5 8L4 12l4.5 4"/><path d="M15.5 8L20 12l-4.5 4"/><path d="M13.5 5l-3 14"/>',
    userCog: '<circle cx="10" cy="8" r="3.6"/><path d="M4 20c0-3.4 2.7-5.4 6-5.4"/><circle cx="18" cy="17" r="2.4"/><path d="M18 13.6v1.4M18 19v1.4M14.8 15.2l1.2.7M20 18.1l1.2.7M14.8 18.8l1.2-.7M20 15.9l1.2-.7"/>',
    heatMap: '<rect x="3" y="3" width="18" height="18" rx="2.4"/><path d="M3 9h18M3 15h18M9 3v18M15 3v18"/>',
    chat: '<path d="M4 5.5h16v10.5H9l-5 4z"/><path d="M8 9.5h8M8 12.5h5"/>',
    coins: '<ellipse cx="12" cy="6.5" rx="7" ry="3"/><path d="M5 6.5v5c0 1.7 3.1 3 7 3s7-1.3 7-3v-5"/><path d="M5 11.5v5c0 1.7 3.1 3 7 3s7-1.3 7-3v-5"/>',
    flow: '<rect x="3" y="4" width="6" height="5" rx="1.4"/><rect x="15" y="15" width="6" height="5" rx="1.4"/><path d="M9 6.5h4.5a2 2 0 0 1 2 2V15"/><path d="M6 9v6.5a2 2 0 0 0 2 2h7"/>',
    panel: '<rect x="3" y="4" width="18" height="16" rx="2.4"/><path d="M15 4v16"/>',
    arrowRightLeft: '<path d="M4 8h13M14 5l3 3-3 3"/><path d="M20 16H7M10 13l-3 3 3 3"/>',
    gavel: '<path d="M14 4l6 6-2.4 2.4-6-6z"/><path d="M9.5 8.5l6 6"/><path d="M3 21h10"/><path d="M6.5 18.5l6-6"/>'
  };
  var FILL = { star: true, play: true, spark: true };
  function build(name, size, filled) {
    size = size || 18;
    var inner = P[name] || '';
    if (filled) {
      return '<svg viewBox="0 0 24 24" width="' + size + '" height="' + size + '" fill="currentColor" stroke="none" aria-hidden="true">' + inner + '</svg>';
    }
    return '<svg viewBox="0 0 24 24" width="' + size + '" height="' + size + '" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + inner + '</svg>';
  }
  window.GEO = window.GEO || {};
  window.GEO.icons = {
    svg: function (name, size) { return build(name, size, FILL[name]); },
    has: function (name) { return !!P[name]; }
  };
})();
