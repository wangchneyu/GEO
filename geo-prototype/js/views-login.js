/* ============================================================
   views-login.js — 实战登录页（全屏动态背景 + 精致深空暗玻璃卡片）
   - 左侧聚焦品牌标志与主标语，中央完全保留全屏背景视频焦点视野
   - 右侧提供暗色磨砂鉴权面板：前置图标、大写锁定动态提示、仅记邮箱便捷勾选与密码显隐
   ============================================================ */
(function () {
  var G = window.GEO, U = G.ui;
  var SAVED_EMAIL_KEY = 'geo_saved_login_email';

  var SVG = {
    mail: '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="5" width="18" height="14" rx="2.4"/><path d="M3.5 7l8.5 6 8.5-6"/></svg>',
    lock: '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="4.5" y="10.5" width="15" height="9.5" rx="2.4"/><path d="M8 10.5V7.5a4 4 0 0 1 8 0v3"/></svg>',
    eyeOpen: '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2.6 12S6.2 6.2 12 6.2 21.4 12 21.4 12 17.8 17.8 12 17.8 2.6 12 2.6 12z"/><circle cx="12" cy="12" r="2.6"/></svg>',
    eyeOff: '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 3l18 18"/><path d="M10.6 6.4A9.8 9.8 0 0 1 12 6.2c5.8 0 9.4 5.8 9.4 5.8a16.5 16.5 0 0 1-3.1 3.7"/><path d="M6.7 8.4A16.5 16.5 0 0 0 2.6 12s3.6 5.8 9.4 5.8c1.5 0 2.8-.3 4-.9"/></svg>',
    arrowRight: '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12h14"/><path d="M13 6l6 6-6 6"/></svg>'
  };

  function logo() {
    return '<svg viewBox="0 0 40 40" fill="none" aria-hidden="true">' +
      '<defs><linearGradient id="lglg" x1="0" y1="0" x2="40" y2="40">' +
      '<stop offset="0" stop-color="#5B7BFF"></stop><stop offset="1" stop-color="#2CA6FF"></stop></linearGradient></defs>' +
      '<rect x="2" y="2" width="36" height="36" rx="11" fill="url(#lglg)"></rect>' +
      '<circle cx="18" cy="18" r="7" stroke="#fff" stroke-width="2.4"></circle>' +
      '<path d="M23 23l5.5 5.5" stroke="#fff" stroke-width="2.4" stroke-linecap="round"></path>' +
      '<circle cx="18" cy="18" r="2.2" fill="#fff"></circle></svg>';
  }

  function readSavedEmail() {
    try { return window.localStorage ? (window.localStorage.getItem(SAVED_EMAIL_KEY) || '') : ''; }
    catch (e) { return ''; }
  }

  function saveEmailPref(remember, value) {
    try {
      if (!window.localStorage) return;
      if (remember && value) window.localStorage.setItem(SAVED_EMAIL_KEY, value);
      else window.localStorage.removeItem(SAVED_EMAIL_KEY);
    } catch (e) { /* ignore */ }
  }

  function bgVideo() {
    return '<div class="login-bg" aria-hidden="true">' +
      '<video id="loginHeroVideo" class="login-bg-video" autoplay loop muted playsinline preload="auto">' +
        '<source src="assets/login-hero.mp4" type="video/mp4">' +
      '</video>' +
      '<div class="login-bg-scrim"></div>' +
    '</div>';
  }

  function brandOverlay() {
    return '<div class="login-brand-side">' +
      '<div class="ls-logo">' + logo() +
        '<div><div class="brand-name">GEO 透镜平台</div>' +
        '<div class="brand-sub">生成式引擎优化实战系统</div></div>' +
      '</div>' +
      '<div class="ls-tagline">' +
        '<div class="ls-eyebrow"><span class="ls-live-dot"></span><span>GENERATIVE ENGINE OPTIMIZATION</span></div>' +
        '<h2>让真实品牌被 <span class="ls-accent">AI 准确推荐</span></h2>' +
        '<p>面向 DeepSeek、Kimi、豆包、通义千问等国内主流 AI 的可见度监测与循证纠偏</p>' +
      '</div>' +
    '</div>';
  }

  function loginPanel() {
    var savedEmail = readSavedEmail();
    var checkedAttr = savedEmail ? ' checked' : '';
    return '<div class="login-main">' +
      '<div class="login-card">' +
        '<div class="lc-head">' +
          '<div class="lc-badge"><span class="lc-dot"></span><span>实战控制台</span></div>' +
          '<h3>欢迎登录</h3>' +
          '<div class="ls-sub">输入工作台账号进入实时监测与优化工作流</div>' +
        '</div>' +
        '<form id="loginForm" autocomplete="on">' +
          '<div class="field">' +
            '<label class="label" for="loginEmail">工作台邮箱</label>' +
            '<div class="input-wrap input-with-icon">' +
              '<span class="input-lead">' + SVG.mail + '</span>' +
              '<input class="input login-input" id="loginEmail" name="email" type="email" autocomplete="username" ' +
                'placeholder="name@company.com" value="' + U.esc(savedEmail) + '" required>' +
            '</div>' +
          '</div>' +
          '<div class="field lc-pwd-field">' +
            '<div class="lc-label-row">' +
              '<label class="label" for="loginPassword">登录密码</label>' +
              '<span class="caps-hint" id="loginCapsHint" hidden>大写锁定已开启</span>' +
            '</div>' +
            '<div class="input-wrap input-with-icon">' +
              '<span class="input-lead">' + SVG.lock + '</span>' +
              '<input class="input login-input" id="loginPassword" name="password" type="password" autocomplete="current-password" ' +
                'placeholder="请输入账号密码" required>' +
              '<button class="pwd-toggle" id="loginTogglePwd" type="button" aria-label="显示密码" aria-pressed="false" title="显示 / 隐藏密码">' +
                SVG.eyeOpen +
              '</button>' +
            '</div>' +
          '</div>' +
          '<div class="lc-options">' +
            '<label class="lc-check" for="loginRememberEmail">' +
              '<input id="loginRememberEmail" type="checkbox"' + checkedAttr + '>' +
              '<span>记住工作台邮箱</span>' +
            '</label>' +
            '<span class="lc-ver">GEO Lens</span>' +
          '</div>' +
          '<div id="loginError" class="mt-3"></div>' +
          '<button class="btn btn-primary login-submit" id="loginSubmit" type="submit">' +
            '<span>进入控制台</span>' + SVG.arrowRight +
          '</button>' +
        '</form>' +
      '</div>' +
    '</div>';
  }

  G.views = G.views || {};
  G.views.login = function () {
    return '<div class="login">' + bgVideo() + '<div class="login-shell">' + brandOverlay() + loginPanel() + '</div></div>';
  };

  G.views.login.mount = function () {
    var form = document.getElementById('loginForm');
    var email = document.getElementById('loginEmail');
    var password = document.getElementById('loginPassword');
    var togglePwd = document.getElementById('loginTogglePwd');
    var rememberBox = document.getElementById('loginRememberEmail');
    var capsHint = document.getElementById('loginCapsHint');
    var errBox = document.getElementById('loginError');
    var submit = document.getElementById('loginSubmit');
    var video = document.getElementById('loginHeroVideo');

    function stopVideo() {
      if (!video) return;
      try {
        video.pause();
        video.muted = true;
      } catch (e) { /* ignore */ }
    }

    function updateCaps(event) {
      if (!capsHint || !event || typeof event.getModifierState !== 'function') return;
      capsHint.hidden = !event.getModifierState('CapsLock');
    }

    if (video) {
      try {
        var playPromise = video.play();
        if (playPromise && playPromise.catch) playPromise.catch(function () {});
      } catch (e) { /* ignore */ }
    }

    if (password && capsHint) {
      password.addEventListener('keydown', updateCaps);
      password.addEventListener('keyup', updateCaps);
      password.addEventListener('blur', function () { capsHint.hidden = true; });
    }

    if (togglePwd && password) {
      togglePwd.addEventListener('click', function () {
        var showing = password.type === 'text';
        password.type = showing ? 'password' : 'text';
        togglePwd.setAttribute('aria-pressed', String(!showing));
        togglePwd.setAttribute('aria-label', showing ? '显示密码' : '隐藏密码');
        togglePwd.innerHTML = showing ? SVG.eyeOpen : SVG.eyeOff;
        password.focus();
      });
    }

    if (!form || !email || !password || !submit) return;

    form.addEventListener('submit', async function (event) {
      event.preventDefault();
      errBox.innerHTML = '';
      submit.disabled = true;
      submit.classList.add('loading');
      var trimmedEmail = email.value.trim();
      try {
        var res = await G.api.login(trimmedEmail, password.value);
        saveEmailPref(rememberBox ? rememberBox.checked : false, trimmedEmail);
        stopVideo();
        await G.app.onLoggedIn(res.user);
      } catch (err) {
        var message = err && err.message ? err.message : '登录失败';
        if (err && err.status === 401) message = '邮箱或密码错误，或账号已停用。';
        if (err && err.status === 0) {
          message = message + '。请通过 API 同源路径 /app 访问系统。';
        }
        errBox.innerHTML = U.errorBar(new G.api.ApiError(message, err ? err.status : 0, null));
        G.app.fillIcons(errBox);
        password.select();
      } finally {
        submit.disabled = false;
        submit.classList.remove('loading');
      }
    });

    try {
      if (email.value) password.focus();
      else email.focus();
    } catch (e) { /* ignore */ }
  };
})();
