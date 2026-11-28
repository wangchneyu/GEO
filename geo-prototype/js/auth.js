/* ============================================================
   auth.js — 当前用户 / 角色 / 前端 UX 权限（A5）
   权限真值在服务端（server/app/services/auth.py）；此处只用于
   显示角色与隐藏按钮，绝不作为访问控制依据。
   ============================================================ */
(function () {
  var G = window.GEO = window.GEO || {};

  var ROLE_LABELS = {
    system_admin: '系统管理员',
    admin: '品牌运营管理员',
    operator: '品牌运营',
    editor: '内容编辑',
    executive: '管理层',
    agency: '代理商'
  };

  var ROLE_PERMISSIONS = {
    admin: ['read', 'monitor_write', 'questions_write', 'diagnosis_read', 'diagnosis_write', 'draft_write', 'publish'],
    operator: ['read', 'monitor_write', 'questions_write', 'diagnosis_read', 'diagnosis_write', 'draft_write', 'publish'],
    editor: ['read', 'diagnosis_read', 'draft_write'],
    executive: ['read', 'diagnosis_read'],
    agency: ['read', 'monitor_write', 'questions_write', 'diagnosis_read', 'diagnosis_write', 'draft_write', 'publish']
  };

  var auth = {
    user: null,

    setUser: function (user) {
      auth.user = user || null;
    },

    membership: function (workbenchId) {
      if (!auth.user) return null;
      var wid = workbenchId || G.state.wbId();
      var list = auth.user.memberships || [];
      for (var i = 0; i < list.length; i += 1) {
        if (list[i].workbench_id === wid) return list[i];
      }
      return null;
    },

    role: function (workbenchId) {
      if (!auth.user) return null;
      if (auth.user.is_system_admin) return 'system_admin';
      var m = auth.membership(workbenchId);
      return m ? m.role : null;
    },

    roleLabel: function (role) {
      return ROLE_LABELS[role || auth.role()] || '未分配角色';
    },

    can: function (permission, workbenchId) {
      if (!auth.user) return false;
      if (auth.user.is_system_admin) return true;
      var role = auth.role(workbenchId);
      var perms = ROLE_PERMISSIONS[role] || [];
      return perms.indexOf(permission) >= 0;
    },

    canAdminAudit: function (workbenchId) {
      if (!auth.user) return false;
      if (auth.user.is_system_admin) return true;
      return auth.role(workbenchId) === 'admin';
    },

    isSystemAdmin: function () {
      return !!(auth.user && auth.user.is_system_admin);
    }
  };

  G.auth = auth;
})();