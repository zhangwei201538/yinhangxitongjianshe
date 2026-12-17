(function () {
  'use strict';

  const NOW = new Date();
  const iso = (minutes) => new Date(NOW.getTime() + minutes * 60000).toISOString();
  const pad = (value) => String(value).padStart(2, '0');
  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

  function escapeHTML(value) {
    return String(value ?? '').replace(/[&<>"']/g, (character) => ({
      '&': '&amp;',
      '<': '&lt;',
      '>': '&gt;',
      '"': '&quot;',
      "'": '&#39;'
    }[character]));
  }

  function icon(name, size = 16) {
    return `<svg class="od-icon" style="--od-icon-size:${size}px" aria-hidden="true"><use href="#i-${name}"></use></svg>`;
  }

  function formatTime(value) {
    const date = value instanceof Date ? value : new Date(value);
    return `${pad(date.getHours())}:${pad(date.getMinutes())}`;
  }

  function formatShortDate(value) {
    const date = value instanceof Date ? value : new Date(value);
    return `${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
  }

  function formatDateTime(value) {
    const date = value instanceof Date ? value : new Date(value);
    return `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${formatTime(date)}`;
  }

  function formatCertificateDate(value) {
    const date = value instanceof Date ? value : new Date(value);
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
  }

  function formatMinutes(minutes) {
    const safe = Math.max(0, Math.round(minutes));
    if (safe < 1) return '不到 1 分钟';
    if (safe < 60) return `${safe} 分钟`;
    const hours = Math.floor(safe / 60);
    const rest = safe % 60;
    return rest ? `${hours} 小时 ${rest} 分` : `${hours} 小时`;
  }

  function elapsedText(value, direction = 'past') {
    const target = new Date(value).getTime();
    const delta = direction === 'past' ? Date.now() - target : target - Date.now();
    if (delta <= 0) return direction === 'past' ? '刚刚' : '已到期';
    return formatMinutes(delta / 60000);
  }

  function randomHex(length) {
    const bytes = new Uint8Array(Math.ceil(length / 2));
    if (window.crypto && window.crypto.getRandomValues) {
      window.crypto.getRandomValues(bytes);
    } else {
      for (let index = 0; index < bytes.length; index += 1) {
        bytes[index] = Math.floor(Math.random() * 256);
      }
    }
    return Array.from(bytes).map((byte) => byte.toString(16).padStart(2, '0')).join('').slice(0, length);
  }

  const departments = [
    {
      id: 'fintech',
      name: '金融科技部',
      children: [
        {
          id: 'rd',
          name: '研发中心',
          children: [
            { id: 'platform', name: '平台研发部' },
            { id: 'qa', name: '质量保障部' },
            { id: 'delivery', name: '应用交付部' }
          ]
        },
        { id: 'data', name: '数据管理部' },
        { id: 'architecture', name: '架构管理部' }
      ]
    },
    { id: 'ops', name: '运维中心' },
    { id: 'security', name: '安全合规部' }
  ];

  const deptIndex = new Map();
  const deptParent = new Map();

  function indexDepartments(nodes, parentId = null, trail = []) {
    nodes.forEach((node) => {
      deptIndex.set(node.id, node);
      if (parentId) deptParent.set(node.id, parentId);
      if (node.children) indexDepartments(node.children, node.id, trail.concat(node.name));
    });
  }

  indexDepartments(departments);

  function departmentTrail(id) {
    const names = [];
    let current = id;
    while (current) {
      const node = deptIndex.get(current);
      if (node) names.unshift(node.name);
      current = deptParent.get(current);
    }
    return names;
  }

  function departmentName(id) {
    return deptIndex.get(id)?.name || '未分配';
  }

  function descendantDepartmentIds(id) {
    const ids = new Set([id]);
    const node = deptIndex.get(id);
    if (node?.children) {
      node.children.forEach((child) => {
        descendantDepartmentIds(child.id).forEach((childId) => ids.add(childId));
      });
    }
    return ids;
  }

  const people = [
    { id: 'p1', empNo: 'FTD-0421', name: '陈知远', deptId: 'platform', title: '身份平台管理员', email: 'chenzhiyuan@bank.com.cn', status: 'bound', subject: 'aam:sub:FTD0421:7f31c9a2', lastSync: iso(-8) },
    { id: 'p2', empNo: 'SEC-0088', name: '张工', deptId: 'security', title: '安全管理员', email: 'zhanggong@bank.com.cn', status: 'bound', subject: 'aam:sub:SEC0088:4e8a2d16', lastSync: iso(-11) },
    { id: 'p3', empNo: 'FTD-0562', name: '周砚', deptId: 'platform', title: '研发工程师', email: 'zhouyan@bank.com.cn', status: 'bound', subject: 'aam:sub:FTD0562:9b27c401', lastSync: iso(-9) },
    { id: 'p4', empNo: 'QA-0117', name: '唐可', deptId: 'qa', title: '测试开发工程师', email: 'tangke@bank.com.cn', status: 'pending', subject: '', lastSync: iso(-62) },
    { id: 'p5', empNo: 'OPS-0244', name: '钱宁', deptId: 'ops', title: '系统运维工程师', email: 'qianning@bank.com.cn', status: 'bound', subject: 'aam:sub:OPS0244:1c734e9a', lastSync: iso(-14) },
    { id: 'p6', empNo: 'OPS-0281', name: '苏棠', deptId: 'ops', title: '站点可靠性工程师', email: 'sutang@bank.com.cn', status: 'bound', subject: 'aam:sub:OPS0281:5d92ab77', lastSync: iso(-12) },
    { id: 'p7', empNo: 'FTD-0613', name: '罗骁', deptId: 'delivery', title: '发布经理', email: 'luoxiao@bank.com.cn', status: 'bound', subject: 'aam:sub:FTD0613:8a30f2c5', lastSync: iso(-10) },
    { id: 'p8', empNo: 'SEC-0091', name: '许青', deptId: 'security', title: '合规审计', email: 'xuqing@bank.com.cn', status: 'bound', subject: 'aam:sub:SEC0091:3e18b6d0', lastSync: iso(-13) },
    { id: 'p9', empNo: 'DATA-0312', name: '沈拓', deptId: 'data', title: '数据工程师', email: 'shentuo@fintech.bank.com.cn', status: 'pending', subject: '', lastSync: iso(-54) },
    { id: 'p10', empNo: 'FTD-0744', name: '韩露', deptId: 'platform', title: '前端工程师', email: 'hanlu@bank.com.cn', status: 'bound', subject: 'aam:sub:FTD0744:6f04d8b1', lastSync: iso(-7) },
    { id: 'p11', empNo: 'ARC-0056', name: '顾言', deptId: 'architecture', title: '架构师', email: 'guyan@bank.com.cn', status: 'error', subject: 'aam:sub:ARC0056:9f21c3e8', lastSync: iso(-88) },
    { id: 'p12', empNo: 'OPS-0306', name: '陆遥', deptId: 'ops', title: '可观测性工程师', email: 'luyao@bank.com.cn', status: 'error', subject: 'aam:sub:OPS0306:0b61a7f4', lastSync: iso(-73) }
  ];

  const sessions = [
    { id: 's1', name: '周砚', deptId: 'platform', city: '上海', ip: '10.18.42.17', device: 'Chrome · macOS 15', risk: 'low', loginAt: iso(-181) },
    { id: 's2', name: '陈知远', deptId: 'platform', city: '上海', ip: '10.18.8.44', device: 'Safari · iPadOS 18', risk: 'trusted', loginAt: iso(-270) },
    { id: 's3', name: '钱宁', deptId: 'ops', city: '北京', ip: '10.22.6.31', device: 'Chrome · Windows 11', risk: 'low', loginAt: iso(-96) },
    { id: 's4', name: '苏棠', deptId: 'ops', city: '新加坡', ip: '103.24.88.15', device: 'Firefox · Windows 11', risk: 'high', loginAt: iso(-64), alertLevel: 'high', alertTitle: '异地登录待复核', alertDetail: '上海 → 新加坡，前后登录间隔 46 分钟，当前会话尚未命中常用设备。' },
    { id: 's5', name: '许青', deptId: 'security', city: '上海', ip: '10.18.9.73', device: 'Edge · Windows 11', risk: 'low', loginAt: iso(-141) },
    { id: 's6', name: '唐可', deptId: 'qa', city: '杭州', ip: '10.31.4.92', device: 'Chrome · macOS 15', risk: 'medium', loginAt: iso(-286), alertLevel: 'medium', alertTitle: '新设备登录', alertDetail: '首次使用新的 macOS 设备，已完成 MFA，但尚未完成设备核验。' }
  ];

  const requests = [
    { id: 'A-2026-1206', employeeId: 'p6', employeeName: '苏棠', dept: '运维中心', role: 'Ops', scope: '生产变更执行', hours: 2, status: 'approved', appliedAt: iso(-92), approvedAt: iso(-75), expiresAt: iso(45), reason: '执行网关证书轮换，变更窗口 13:00—14:00。', ticket: 'OPS-2026-1836' },
    { id: 'A-2026-1205', employeeId: 'p4', employeeName: '唐可', dept: '质量保障部', role: 'QA', scope: '预发布环境部署', hours: 8, status: 'pending', appliedAt: iso(-16), expiresAt: null, reason: '验证批量对账任务在预发布环境的完整链路。', ticket: 'QA-2026-0731' },
    { id: 'A-2026-1204', employeeId: 'p3', employeeName: '周砚', dept: '平台研发部', role: 'Dev', scope: '生产日志只读', hours: 4, status: 'pending', appliedAt: iso(-38), expiresAt: null, reason: '排查支付网关间歇性超时，需要查看生产日志定位请求链路。', ticket: 'OPS-2026-1842' },
    { id: 'A-2026-1203', employeeId: 'p7', employeeName: '罗骁', dept: '应用交付部', role: 'Dev', scope: '制品库发布', hours: 4, status: 'approved', appliedAt: iso(-160), approvedAt: iso(-140), expiresAt: iso(100), reason: '发布月末批量结算服务的修复制品。', ticket: 'DEL-2026-0917' },
    { id: 'A-2026-1202', employeeId: 'p10', employeeName: '韩露', dept: '平台研发部', role: 'Dev', scope: '测试数据读取', hours: 8, status: 'rejected', appliedAt: iso(-242), rejectedAt: iso(-220), expiresAt: null, reason: '复现测试环境数据差异。', ticket: 'QA-2026-0728' }
  ];

  const systems = [
    { id: 'delivery', name: '研发交付中心', category: 'CI/CD 与制品仓库', monogram: '研', protocol: 'OIDC', status: 'healthy', last: '12:42' },
    { id: 'release', name: '发布审核中心', category: '变更审批与发布门禁', monogram: '发', protocol: 'OIDC', status: 'healthy', last: '12:40' },
    { id: 'infra', name: '基础设施运维台', category: '主机、网络与中间件', monogram: '基', protocol: 'OIDC + step-up', status: 'healthy', last: '12:37' },
    { id: 'observability', name: '可观测性协作台', category: '指标、日志与链路追踪', monogram: '观', protocol: 'OAuth2', status: 'degraded', last: '12:21' },
    { id: 'ledger', name: '核心账务网关', category: '账务记账与总账接口', monogram: '账', protocol: 'OAuth2', status: 'healthy', last: '12:35' },
    { id: 'aam', name: 'AAM 管理门户', category: '身份治理与策略控制台', monogram: 'AM', protocol: 'OIDC', status: 'healthy', last: '12:38' }
  ];

  const clients = [
    {
      id: 'aam_9f3c2d81',
      slug: 'dev-release-hub',
      name: '研发交付中心',
      description: '交付流水线与制品仓库',
      environment: 'prod',
      protocol: 'OIDC',
      pkce: true,
      enabled: true,
      scopes: ['openid', 'profile', 'email', 'aam.roles'],
      redirects: ['https://dev-release-hub.bank.internal/oauth/callback'],
      secret: 'aam_sk_8d2f6b31a94c7e05d18f2a67',
      grantTypes: ['authorization_code', 'refresh_token'],
      tokenTTL: 15,
      certExpiry: iso(60 * 24 * 85),
      secretAgeDays: 12,
      roleMappings: [
        { group: 'aam-dev', role: 'developer' },
        { group: 'aam-qa', role: 'qa_reviewer' },
        { group: 'aam-ops', role: 'ops_operator' }
      ],
      updatedAt: iso(-244)
    },
    {
      id: 'aam_release_7d21',
      slug: 'release-audit-center',
      name: '发布审核中心',
      description: '变更审批与发布门禁',
      environment: 'prod',
      protocol: 'OIDC',
      pkce: true,
      enabled: true,
      scopes: ['openid', 'profile', 'email', 'aam.roles', 'aam.audit'],
      redirects: ['https://release-audit-center.bank.internal/auth/callback'],
      secret: 'aam_sk_31c8be6d0472fa95e26d8b14',
      grantTypes: ['authorization_code', 'refresh_token'],
      tokenTTL: 10,
      certExpiry: iso(60 * 24 * 210),
      secretAgeDays: 45,
      roleMappings: [
        { group: 'aam-qa', role: 'qa_reviewer' },
        { group: 'aam-ops', role: 'ops_operator' },
        { group: 'aam-sec', role: 'auditor' }
      ],
      updatedAt: iso(-360)
    },
    {
      id: 'aam_ops_4b8e',
      slug: 'infra-ops-console',
      name: '基础设施运维台',
      description: '生产只读与高风险变更执行',
      environment: 'prod',
      protocol: 'OIDC',
      pkce: true,
      enabled: true,
      scopes: ['openid', 'profile', 'aam.roles', 'offline_access'],
      redirects: ['https://infra-ops-console.bank.internal/oauth/callback'],
      secret: 'aam_sk_65f1c09a7e3d4b28d1940f7a',
      grantTypes: ['authorization_code', 'refresh_token'],
      tokenTTL: 10,
      certExpiry: iso(60 * 24 * 12),
      secretAgeDays: 210,
      roleMappings: [
        { group: 'aam-ops', role: 'ops_operator' },
        { group: 'aam-dev', role: 'viewer' }
      ],
      updatedAt: iso(-512)
    },
    {
      id: 'aam_obs_2c19',
      slug: 'observability-collab',
      name: '可观测性协作台',
      description: '指标、日志与链路追踪',
      environment: 'staging',
      protocol: 'OAuth2',
      pkce: false,
      enabled: true,
      scopes: ['openid', 'profile', 'aam.roles'],
      redirects: ['https://observability-collab.bank.internal/oauth/callback'],
      secret: 'aam_sk_9d48e2c5a10f7b63e21c8d40',
      grantTypes: ['client_credentials'],
      tokenTTL: 30,
      certExpiry: iso(60 * 24 * 150),
      secretAgeDays: 90,
      roleMappings: [
        { group: 'aam-ops', role: 'viewer' },
        { group: 'aam-qa', role: 'viewer' }
      ],
      updatedAt: iso(-196)
    },
    {
      id: 'aam_ledger_6f02',
      slug: 'core-ledger-gateway',
      name: '核心账务网关',
      description: '账务记账与总账接口',
      environment: 'prod',
      protocol: 'OAuth2',
      pkce: false,
      enabled: true,
      scopes: ['openid', 'aam.roles', 'offline_access'],
      redirects: ['https://core-ledger-gateway.bank.internal/auth/callback'],
      secret: 'aam_sk_7b03ca91e5d24f68a0c8b372',
      grantTypes: ['client_credentials', 'refresh_token'],
      tokenTTL: 5,
      certExpiry: iso(60 * 24 * 330),
      secretAgeDays: 5,
      roleMappings: [
        { group: 'aam-ops', role: 'ops_operator' },
        { group: 'aam-sec', role: 'auditor' }
      ],
      updatedAt: iso(-28)
    },
    {
      id: 'aam_admin_8c47',
      slug: 'aam-admin-portal',
      name: 'AAM 管理门户',
      description: '身份治理与策略控制台',
      environment: 'dev',
      protocol: 'OIDC',
      pkce: true,
      enabled: true,
      scopes: ['openid', 'profile', 'email', 'aam.roles', 'aam.audit'],
      redirects: ['https://aam-admin-portal.bank.internal/oauth/callback'],
      secret: 'aam_sk_2e98f0c4a716d3b859e42f06',
      grantTypes: ['authorization_code'],
      tokenTTL: 15,
      certExpiry: iso(60 * 24 * 420),
      secretAgeDays: 18,
      roleMappings: [
        { group: 'aam-sec', role: 'auditor' },
        { group: 'aam-dev', role: 'developer' }
      ],
      updatedAt: iso(-14)
    }
  ];

  const notifications = [
    { id: 'n1', title: '2 项临时权限待审批', detail: 'A-2026-1204 / 1205 · 等待安全审批', view: 'access', read: false, alert: false },
    { id: 'n2', title: '异地登录待复核', detail: '苏棠 · 新加坡 · 已标记高风险', view: 'audit', sessionId: 's4', read: false, alert: true },
    { id: 'n3', title: '可观测性握手延迟', detail: '最近成功握手 12:21，建议检查网络策略', view: 'sso', read: false, alert: false }
  ];

  const logs = [
    { id: 'l1', time: iso(-12), actor: '张工', event: '审批临时权限', resource: 'A-2026-1206', result: '成功', ip: '10.18.8.44' },
    { id: 'l2', time: iso(-28), actor: '张工', event: '更新 MFA 策略', resource: '全局登录策略', result: '成功', ip: '10.18.9.12' },
    { id: 'l3', time: iso(-46), actor: '苏棠', event: '登录统一身份中心', resource: 'Bank AAM', result: '成功', ip: '103.24.88.15' },
    { id: 'l4', time: iso(-55), actor: '唐可', event: '注册新设备', resource: '设备指纹', result: '需复核', ip: '10.31.4.92' },
    { id: 'l5', time: iso(-90), actor: '张工', event: '轮换 Client Secret', resource: '发布审核中心', result: '成功', ip: '10.18.8.44' },
    { id: 'l6', time: iso(-118), actor: '系统', event: '自动回收临时权限', resource: 'A-2026-1198', result: '成功', ip: '内部服务' },
    { id: 'l7', time: iso(-150), actor: '张工', event: '审批临时权限', resource: 'A-2026-1203', result: '成功', ip: '10.18.9.12' },
    { id: 'l8', time: iso(-181), actor: '周砚', event: '登录下游系统', resource: '研发交付中心', result: '成功', ip: '10.18.42.17' },
    { id: 'l9', time: iso(-220), actor: '系统', event: '阻断异地登录', resource: 'Bank AAM', result: '已阻断', ip: '103.24.88.15' },
    { id: 'l10', time: iso(-260), actor: '许青', event: '导出审计摘要', resource: '安全审计中心', result: '成功', ip: '10.18.9.73' }
  ];

  const state = {
    currentView: 'overview',
    deptFilter: 'all',
    expandedDepts: new Set(['fintech', 'rd']),
    peopleSearch: '',
    bindingFilter: 'all',
    appSearch: '',
    appStatusFilter: 'all',
    sidebarEnvironment: 'all',
    requestTab: 'pending',
    sessionTab: 'sessions',
    sessionSearch: '',
    riskFilter: 'all',
    logSearch: '',
    highlightSessionId: null,
    activeSessions: 326,
    revokedToday: 0,
    editingClientId: null,
    selectedClientId: clients[0].id,
    appMappings: [],
    selectedEmployeeId: null,
    pendingRevoke: null,
    testingSystems: new Set(),
    testingAll: false,
    lastRefresh: new Date(NOW),
    matrix: {
      repo: { dev: 'allow', qa: 'read', ops: 'deny' },
      dev: { dev: 'allow', qa: 'allow', ops: 'deny' },
      staging: { dev: 'read', qa: 'allow', ops: 'allow' },
      'prod-change': { dev: 'deny', qa: 'approve', ops: 'execute' },
      'prod-read': { dev: 'deny', qa: 'deny', ops: 'allow' },
      audit: { dev: 'deny', qa: 'read', ops: 'read' }
    },
    sessionPolicy: {
      accessTTL: 15,
      refreshTTL: 8,
      idleTimeout: 30
    }
  };

  const viewLabels = {
    overview: '安全总览',
    apps: 'OIDC 应用接入',
    access: 'RBAC 权限矩阵',
    sso: 'MFA 与会话策略',
    keys: '密钥与证书',
    audit: '登录审计',
    directory: '组织目录'
  };

  const environmentLabels = {
    prod: '生产',
    staging: '预发布',
    dev: '开发'
  };

  const matrixResources = [
    { key: 'repo', label: '代码仓库' },
    { key: 'dev', label: '开发环境' },
    { key: 'staging', label: '预发布环境' },
    { key: 'prod-change', label: '生产变更' },
    { key: 'prod-read', label: '生产只读' },
    { key: 'audit', label: '审计日志' }
  ];

  const permissionOptions = [
    { value: 'allow', label: '允许' },
    { value: 'read', label: '只读' },
    { value: 'approve', label: '审批' },
    { value: 'execute', label: '执行' },
    { value: 'deny', label: '未授予' }
  ];

  const peopleStatus = {
    bound: { label: '已绑定', className: 'badge-success' },
    pending: { label: '待绑定', className: 'badge-warning' },
    error: { label: '绑定异常', className: 'badge-danger' }
  };

  const riskStatus = {
    high: { label: '高风险', className: 'badge-danger' },
    medium: { label: '中风险', className: 'badge-warning' },
    low: { label: '正常', className: 'badge-neutral' },
    trusted: { label: '受信', className: 'badge-success' }
  };

  const requestStatus = {
    pending: { label: '待审批', className: 'badge-warning' },
    approved: { label: '已批准', className: 'badge-blue' },
    rejected: { label: '已驳回', className: 'badge-neutral' },
    revoked: { label: '已回收', className: 'badge-neutral' },
    expired: { label: '已到期', className: 'badge-neutral' }
  };

  const roleOptions = [
    { value: 'viewer', label: '只读成员' },
    { value: 'developer', label: '研发工程师' },
    { value: 'qa_reviewer', label: '质量审核' },
    { value: 'ops_operator', label: '运维操作' },
    { value: 'auditor', label: '审计员' }
  ];

  function addLog(actor, event, resource, result, ip = '10.18.8.44') {
    logs.unshift({
      id: `l-${Date.now()}-${Math.random().toString(16).slice(2, 6)}`,
      time: new Date().toISOString(),
      actor,
      event,
      resource,
      result,
      ip
    });
    if (logs.length > 60) logs.pop();
  }

  function activeSessions() {
    return sessions.filter((session) => !session.revoked);
  }

  function pendingRequests() {
    return requests.filter((request) => request.status === 'pending');
  }

  function approvedRequests() {
    return requests.filter((request) => request.status === 'approved');
  }

  function peopleForDepartment(id) {
    if (id === 'all') return people.slice();
    const ids = descendantDepartmentIds(id);
    return people.filter((person) => ids.has(person.deptId));
  }

  function countDepartmentPeople(id) {
    return peopleForDepartment(id).length;
  }

  function findPerson(id) {
    return people.find((person) => person.id === id);
  }

  function findClient(id) {
    return clients.find((client) => client.id === id);
  }

  function refreshNavigationBadges() {
    const pending = pendingRequests().length;
    const riskSessions = activeSessions().filter((session) => session.risk === 'high' || session.risk === 'medium').length;

    const setBadge = (element, count) => {
      if (!element) return;
      element.textContent = String(count);
      element.hidden = count === 0;
    };

    setBadge($('#nav-access-badge'), pending);
    setBadge($('#nav-audit-badge'), riskSessions);
    const auditBadge = $('#nav-audit-badge');
    if (auditBadge) auditBadge.setAttribute('aria-label', `${riskSessions} 条安全告警`);
    setBadge($('#notify-count'), notifications.filter((notification) => !notification.read).length);
  }

  function renderOverview() {
    const riskSessions = activeSessions().filter((session) => session.risk === 'high' || session.risk === 'medium');
    const degraded = systems.filter((system) => system.status !== 'healthy').length;
    const pending = pendingRequests().length;

    $('#metric-systems').textContent = String(systems.length);
    $('#metric-sessions').textContent = String(state.activeSessions);
    $('#metric-pending').textContent = String(pending);
    $('#metric-alerts').textContent = String(riskSessions.length);
    $('#metric-systems-note').textContent = degraded ? `${systems.length - degraded} 个正常 · ${degraded} 个握手延迟` : '全部系统连接正常';
    $('#metric-sessions-note').innerHTML = `<strong>${riskSessions.length}</strong> 个会话有待复核标记`;

    $('#overview-systems').innerHTML = systems.map((system) => {
      const status = system.status === 'healthy'
        ? '<span class="badge badge-success">正常</span>'
        : '<span class="badge badge-warning">握手延迟</span>';
      return `
        <div class="system-row">
          <span class="system-mono">${escapeHTML(system.monogram)}</span>
          <div class="system-copy">
            <span class="system-name">${escapeHTML(system.name)}</span>
            <span class="system-meta">${escapeHTML(system.protocol)} · ${escapeHTML(system.last)}</span>
          </div>
          ${status}
        </div>
      `;
    }).join('');

    renderOverviewTodos(riskSessions);
    renderOverviewRisk(riskSessions);
  }

  function renderOverviewTodos(riskSessions) {
    const items = [];
    const pending = pendingRequests();
    const high = riskSessions.filter((session) => session.risk === 'high');
    const medium = riskSessions.filter((session) => session.risk === 'medium');
    const bindingIssues = people.filter((person) => person.status === 'error').length;
    const degraded = systems.filter((system) => system.status !== 'healthy');

    if (pending.length) {
      const oldest = pending.slice().sort((a, b) => new Date(a.appliedAt) - new Date(b.appliedAt))[0];
      items.push({
        tone: '',
        title: '临时权限待审批',
        desc: `${pending.length} 个申请等待处理，最早提交于 ${formatTime(oldest.appliedAt)}。`,
        action: '前往审批',
        attrs: 'data-view="access" data-request-tab="pending"'
      });
    }

    if (high.length) {
      const session = high[0];
      items.push({
        tone: 'is-danger',
        title: '高风险会话待复核',
        desc: `${session.name} · ${session.city} · ${session.ip}，已标记高风险。`,
        action: '定位会话',
        attrs: `data-session-jump="${session.id}"`
      });
    }

    if (medium.length) {
      const session = medium[0];
      items.push({
        tone: 'is-warning',
        title: '新设备登录待核验',
        desc: `${session.name} · ${session.device}，尚未完成设备核验。`,
        action: '查看会话',
        attrs: `data-session-jump="${session.id}"`
      });
    }

    if (bindingIssues) {
      items.push({
        tone: 'is-warning',
        title: '行员绑定异常',
        desc: `${bindingIssues} 个 aam_subject 绑定需要人工核验。`,
        action: '查看目录',
        attrs: 'data-view="directory" data-binding-filter="error"'
      });
    }

    if (degraded.length) {
      const system = degraded[0];
      items.push({
        tone: 'is-warning',
        title: '系统握手延迟',
        desc: `${system.name}最近成功握手 ${system.last}，建议检查网络策略。`,
        action: '查看接入',
        attrs: 'data-view="sso"'
      });
    }

    $('#todo-count').textContent = String(items.length);
    $('#overview-todos').innerHTML = items.length ? items.map((item) => `
      <div class="todo-item">
        <span class="todo-marker ${item.tone}" aria-hidden="true"></span>
        <div class="todo-copy">
          <span class="todo-title">${escapeHTML(item.title)}</span>
          <span class="todo-desc">${escapeHTML(item.desc)}</span>
        </div>
        <button class="text-btn todo-link" type="button" ${item.attrs}>
          ${escapeHTML(item.action)} ${icon('arrow-right', 13)}
        </button>
      </div>
    `).join('') : '<p class="panel-meta">当前没有需要处理的安全事项。</p>';
  }

  function renderOverviewRisk(riskSessions) {
    const ordered = riskSessions.slice().sort((a, b) => {
      const weight = { high: 2, medium: 1 };
      return (weight[b.risk] || 0) - (weight[a.risk] || 0);
    }).slice(0, 2);

    $('#overview-sessions').innerHTML = ordered.length ? ordered.map((session) => {
      const risk = riskStatus[session.risk];
      return `
        <div class="risk-row">
          <span class="risk-avatar">${escapeHTML(Array.from(session.name)[0])}</span>
          <div class="risk-copy">
            <div class="risk-name-row">
              <span class="risk-name">${escapeHTML(session.name)}</span>
              <span class="badge ${risk.className}">${risk.label}</span>
            </div>
            <span class="risk-meta">${escapeHTML(departmentName(session.deptId))} · ${escapeHTML(session.city)} · ${escapeHTML(session.device)}</span>
          </div>
          <button class="text-btn risk-action" type="button" data-session-jump="${session.id}">处理</button>
        </div>
      `;
    }).join('') : '<p class="panel-meta">当前没有需要复核的高风险会话。</p>';
  }

  function renderIntegratedSystems() {
    $('#integrated-systems').innerHTML = systems.map((system) => {
      const testing = state.testingAll || state.testingSystems.has(system.id);
      const status = system.status === 'healthy'
        ? '<span class="badge badge-success">正常</span>'
        : '<span class="badge badge-warning">握手延迟</span>';
      return `
        <div class="integration-row">
          <span class="integration-icon">${escapeHTML(system.monogram)}</span>
          <div class="integration-copy">
            <div class="integration-name">
              <strong>${escapeHTML(system.name)}</strong>
              ${status}
            </div>
            <span class="integration-meta">${escapeHTML(system.category)} · ${escapeHTML(system.protocol)} · 最近 ${escapeHTML(system.last)}</span>
          </div>
          <button class="btn btn-secondary btn-sm integration-action" type="button" data-test-system="${system.id}" ${testing ? 'disabled' : ''}>
            ${testing ? '检测中' : '测试连接'}
          </button>
        </div>
      `;
    }).join('');

    const testAllButton = $('#test-all-systems');
    if (testAllButton) {
      testAllButton.disabled = state.testingAll;
      testAllButton.innerHTML = `${icon('refresh', 15)}${state.testingAll ? '检测中…' : '测试全部连接'}`;
    }
  }

  function testSystem(id) {
    if (state.testingAll || state.testingSystems.has(id)) return;
    const system = systems.find((item) => item.id === id);
    if (!system) return;
    state.testingSystems.add(id);
    renderIntegratedSystems();
    window.setTimeout(() => {
      state.testingSystems.delete(id);
      system.last = formatTime(new Date());
      system.status = 'healthy';
      renderOverview();
      renderIntegratedSystems();
      showToast(`${system.name}连接正常，握手已更新。`, 'success');
    }, 700);
  }

  function testAllSystems() {
    if (state.testingAll) return;
    state.testingAll = true;
    state.testingSystems.clear();
    renderIntegratedSystems();
    window.setTimeout(() => {
      const time = formatTime(new Date());
      systems.forEach((system) => {
        system.last = time;
        system.status = 'healthy';
      });
      state.testingAll = false;
      renderOverview();
      renderIntegratedSystems();
      showToast(`${systems.length} 个系统连接正常，握手状态已更新。`, 'success');
    }, 950);
  }

  function setSSOStep(step) {
    $$('.sso-step', $('#view-sso')).forEach((panel) => {
      panel.hidden = Number(panel.dataset.step) !== step;
    });
    $$('.stepper-item').forEach((item) => {
      const current = Number(item.dataset.step);
      item.classList.toggle('is-current', current === step);
      item.classList.toggle('is-done', current < step);
    });
    if (step === 1) {
      const input = $('#login-id');
      if (input) window.setTimeout(() => input.focus(), 30);
    }
    if (step === 2) {
      const input = $('#mfa-code');
      if (input) window.setTimeout(() => input.focus(), 30);
    }
  }

  function resetCredentialFlow() {
    const credentialForm = $('#credential-form');
    const mfaForm = $('#mfa-form');
    if (credentialForm) credentialForm.reset();
    if (mfaForm) mfaForm.reset();
    const loginId = $('#login-id');
    if (loginId) loginId.value = 'SEC-0088';
    const credentialError = $('#credential-error');
    const mfaError = $('#mfa-error');
    if (credentialError) credentialError.hidden = true;
    if (mfaError) mfaError.hidden = true;
    const credentialSubmit = $('#credential-submit');
    const mfaSubmit = $('#mfa-submit');
    if (credentialSubmit) {
      credentialSubmit.disabled = false;
      credentialSubmit.textContent = '继续 · 验证 MFA';
    }
    if (mfaSubmit) {
      mfaSubmit.disabled = false;
      mfaSubmit.textContent = '完成认证';
    }
    setSSOStep(1);
  }

  function updatePolicySummary(silent = false) {
    const mfa = $('#policy-mfa')?.checked;
    const location = $('#policy-location')?.checked;
    const device = $('#policy-device')?.checked;
    const parts = [
      mfa ? '所有行员强制 MFA' : 'MFA 可由系统管理员豁免',
      location ? '异地登录二次校验' : '异地登录不额外校验',
      device ? '受信设备信任 7 天' : '受信设备不自动续期'
    ];
    const summary = $('#policy-summary');
    if (summary) summary.textContent = `当前策略：${parts.join('；')}。`;
    if (!silent) {
      addLog('张工', '更新 MFA 策略', '全局登录策略', '成功');
      renderLogs();
      showToast(mfa ? 'MFA 策略已在演示环境更新。' : '强制 MFA 已关闭，请确认这是受控的演示变更。', mfa ? 'success' : 'warning');
    }
  }

  function saveSessionPolicy() {
    const accessTTL = Number($('#policy-access-ttl')?.value);
    const refreshTTL = Number($('#policy-refresh-ttl')?.value);
    const idleTimeout = Number($('#policy-idle-timeout')?.value);
    if (!Number.isFinite(accessTTL) || accessTTL < 5 || accessTTL > 60) {
      showToast('访问令牌 TTL 需在 5 到 60 分钟之间。', 'warning');
      return;
    }
    if (!Number.isFinite(refreshTTL) || refreshTTL < 1 || refreshTTL > 24) {
      showToast('刷新令牌 TTL 需在 1 到 24 小时之间。', 'warning');
      return;
    }
    if (!Number.isFinite(idleTimeout) || idleTimeout < 5 || idleTimeout > 120) {
      showToast('空闲会话超时需在 5 到 120 分钟之间。', 'warning');
      return;
    }
    state.sessionPolicy = { accessTTL, refreshTTL, idleTimeout };
    const accessDetail = $('#detail-access-ttl');
    const refreshDetail = $('#detail-refresh-ttl');
    const idleDetail = $('#detail-idle-timeout');
    const postureIdle = $('#posture-idle');
    if (accessDetail) accessDetail.textContent = `${accessTTL} 分钟`;
    if (refreshDetail) refreshDetail.textContent = `${refreshTTL} 小时`;
    if (idleDetail) idleDetail.textContent = `${idleTimeout} 分钟`;
    if (postureIdle) postureIdle.textContent = `${idleTimeout} 分钟`;
    addLog('张工', '更新会话超时策略', '全局登录策略', '成功');
    renderLogs();
    showToast(`会话策略已保存：访问令牌 ${accessTTL} 分钟，空闲超时 ${idleTimeout} 分钟。`, 'success');
  }

  function filteredClients() {
    const query = state.appSearch.trim().toLowerCase();
    return clients.filter((client) => {
      const matchesQuery = !query || `${client.name} ${client.slug} ${client.id} ${client.description}`.toLowerCase().includes(query);
      const matchesStatus = state.appStatusFilter === 'all'
        || (state.appStatusFilter === 'active' && client.enabled)
        || (state.appStatusFilter === 'disabled' && !client.enabled);
      return matchesQuery && matchesStatus;
    });
  }

  function displayClientName(client) {
    return client.name;
  }

  function environmentLabel(value) {
    return environmentLabels[value] || '未知';
  }

  function daysUntil(value) {
    if (!value) return 0;
    return Math.ceil((new Date(value).getTime() - Date.now()) / 86400000);
  }

  function daysSince(value) {
    if (!value) return 0;
    return Math.floor((Date.now() - new Date(value).getTime()) / 86400000);
  }

  function certificateState(value) {
    const days = daysUntil(value);
    if (days < 0) return '已过期';
    if (days <= 30) return `${days} 天内到期`;
    if (days <= 90) return `${days} 天后到期`;
    return '有效';
  }

  function filteredSidebarClients() {
    if (state.sidebarEnvironment === 'all') return clients.slice();
    return clients.filter((client) => client.environment === state.sidebarEnvironment);
  }

  function renderSidebarApps() {
    const list = $('#sidebar-app-list');
    if (!list) return;
    const filtered = filteredSidebarClients();
    const count = $('#sidebar-app-count');
    if (count) count.textContent = String(filtered.length);
    list.innerHTML = filtered.length ? filtered.map((client) => {
      const active = client.id === state.selectedClientId;
      return `
        <button class="sidebar-app ${active ? 'is-active' : ''}" type="button" data-sidebar-app="${client.id}" ${active ? 'aria-current="true"' : ''}>
          <span class="sidebar-app-index">${pad(clients.indexOf(client) + 1)}</span>
          <span class="sidebar-app-copy">
            <span class="sidebar-app-name">${escapeHTML(client.slug)}</span>
            <span class="sidebar-app-meta">${escapeHTML(displayClientName(client))} · ${escapeHTML(environmentLabel(client.environment))}</span>
          </span>
          <span class="sidebar-app-mark" aria-hidden="true">${icon('chevron-right', 13)}</span>
        </button>
      `;
    }).join('') : '<p class="sidebar-empty">当前环境没有接入应用。</p>';
  }

  function renderClientDetail() {
    const body = $('#client-detail-body');
    if (!body) return;
    const client = findClient(state.selectedClientId) || clients[0];
    if (!client) return;
    state.selectedClientId = client.id;

    $('#client-detail-title').textContent = displayClientName(client);
    $('#client-detail-subtitle').textContent = `${client.description} · ${client.protocol} · 最近更新 ${formatDateTime(client.updatedAt)}`;

    const roleLabel = (value) => roleOptions.find((option) => option.value === value)?.label || value;
    const maskedSecret = `${client.secret.slice(0, 8)}${'•'.repeat(12)}${client.secret.slice(-4)}`;
    const grantOptions = [
      { value: 'authorization_code', label: '授权码' },
      { value: 'refresh_token', label: '刷新令牌' },
      { value: 'client_credentials', label: '客户端凭证' },
      { value: 'urn:ietf:params:oauth:grant-type:device_code', label: '设备码' }
    ];
    const scopeOptions = ['openid', 'profile', 'email', 'aam.roles', 'aam.audit', 'offline_access'];
    const grantMarkup = grantOptions.map((option) => `
      <label class="check-chip">
        <input type="checkbox" value="${option.value}" ${(client.grantTypes || []).includes(option.value) ? 'checked' : ''}>
        <span>${option.label}</span>
      </label>
    `).join('');
    const scopeMarkup = scopeOptions.map((scope) => `
      <label class="check-chip">
        <input type="checkbox" value="${scope}" ${client.scopes.includes(scope) ? 'checked' : ''}>
        <span>${scope}</span>
      </label>
    `).join('');
    const roleMarkup = client.roleMappings.length ? client.roleMappings.map((mapping) => `
      <tr>
        <td><code>${escapeHTML(mapping.group)}</code></td>
        <td>${escapeHTML(roleLabel(mapping.role))}</td>
      </tr>
    `).join('') : '<tr><td colspan="2" class="table-empty-cell">尚未配置角色映射。</td></tr>';

    body.innerHTML = `
      <form class="client-config-form" id="client-detail-form" novalidate>
        <div class="client-form-grid">
          <section class="config-group" aria-labelledby="config-protocol-title">
            <div class="config-group-head">
              <h3 id="config-protocol-title">OIDC 客户端参数</h3>
              <span class="config-group-index">01</span>
            </div>
            <div class="config-group-body">
              <div class="config-field">
                <label for="detail-client-id">Client ID</label>
                <div class="config-input-row">
                  <input class="input mono" id="detail-client-id" type="text" value="${escapeHTML(client.id)}" readonly>
                  <button class="icon-btn icon-btn-sm" type="button" aria-label="复制 Client ID" data-copy="${escapeHTML(client.id)}" data-copy-label="Client ID">${icon('copy', 14)}</button>
                </div>
              </div>
              <div class="config-field">
                <label for="detail-client-secret">Client Secret</label>
                <div class="config-input-row">
                  <input class="input mono" id="detail-client-secret" type="text" value="${escapeHTML(maskedSecret)}" readonly>
                  <button class="icon-btn icon-btn-sm" type="button" aria-label="复制 Client Secret" data-copy="${escapeHTML(client.secret)}" data-copy-label="Client Secret">${icon('copy', 14)}</button>
                </div>
                <span class="field-hint">仅展示脱敏值，轮换后旧密钥立即失效。</span>
              </div>
              <div class="config-field">
                <label for="detail-redirects">Redirect URIs</label>
                <textarea class="input config-textarea" id="detail-redirects" rows="3" spellcheck="false">${escapeHTML(client.redirects.join('\n'))}</textarea>
                <span class="field-hint">每行一个 HTTPS 回调地址。</span>
              </div>
              <div class="config-field">
                <span class="config-label">Grant Types</span>
                <div class="check-chip-row" id="detail-grants">${grantMarkup}</div>
              </div>
              <div class="config-field config-field-split">
                <div>
                  <label for="detail-token-ttl">访问令牌 TTL（分钟）</label>
                  <input class="input" id="detail-token-ttl" type="number" min="5" max="1440" value="${Number(client.tokenTTL) || 15}">
                </div>
                <label class="check-chip config-check-alone">
                  <input type="checkbox" id="detail-pkce" ${client.pkce ? 'checked' : ''}>
                  <span>启用 PKCE S256</span>
                </label>
              </div>
              <div class="config-field">
                <span class="config-label">Scopes</span>
                <div class="check-chip-row" id="detail-scopes">${scopeMarkup}</div>
              </div>
              <div class="config-field">
                <label for="detail-enabled">应用状态</label>
                <select class="select" id="detail-enabled">
                  <option value="true" ${client.enabled ? 'selected' : ''}>启用</option>
                  <option value="false" ${!client.enabled ? 'selected' : ''}>停用</option>
                </select>
              </div>
            </div>
          </section>

          <section class="config-group" aria-labelledby="config-identity-title">
            <div class="config-group-head">
              <h3 id="config-identity-title">证书与角色映射</h3>
              <span class="config-group-index">02</span>
            </div>
            <div class="config-group-body">
              <table class="parameter-table parameter-table-compact">
                <tbody>
                  <tr>
                    <th scope="row">应用名称</th>
                    <td>${escapeHTML(client.name)}</td>
                  </tr>
                  <tr>
                    <th scope="row">应用 slug</th>
                    <td><code>${escapeHTML(client.slug || client.id)}</code></td>
                  </tr>
                  <tr>
                    <th scope="row">部署环境</th>
                    <td><span class="tag">${escapeHTML(environmentLabel(client.environment))}</span></td>
                  </tr>
                  <tr>
                    <th scope="row">协议</th>
                    <td><span class="tag">${escapeHTML(client.protocol)}</span></td>
                  </tr>
                  <tr>
                    <th scope="row">证书到期</th>
                    <td>${formatCertificateDate(client.certExpiry)} <span class="field-hint">${escapeHTML(certificateState(client.certExpiry))}</span></td>
                  </tr>
                  <tr>
                    <th scope="row">最近更新</th>
                    <td>${formatDateTime(client.updatedAt)}</td>
                  </tr>
                </tbody>
              </table>

              <div class="config-subhead">
                <span class="config-label">角色映射</span>
                <button class="text-link" type="button" id="detail-edit-client">编辑映射 ${icon('arrow-right', 13)}</button>
              </div>
              <div class="table-wrap">
                <table class="data-table role-map-table role-map-compact">
                  <thead>
                    <tr><th scope="col">AAM 组</th><th scope="col">下游角色</th></tr>
                  </thead>
                  <tbody>${roleMarkup}</tbody>
                </table>
              </div>
              <p class="config-footnote">未映射的 AAM 组不会获得下游系统角色。</p>
            </div>
          </section>
        </div>

        <div class="client-form-foot">
          <span class="field-hint">保存后写入审计日志；已签发令牌不会自动吊销。</span>
          <div class="client-form-actions">
            <button class="text-btn" type="button" id="detail-reset-client">放弃修改</button>
          </div>
        </div>
      </form>
    `;
  }

  function saveClientDetail() {
    const client = findClient(state.selectedClientId);
    const form = $('#client-detail-form');
    if (!client || !form) return;

    const redirects = $('#detail-redirects').value.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
    if (!redirects.length) {
      showToast('至少填写一个 Redirect URI。', 'warning');
      $('#detail-redirects')?.focus();
      return;
    }
    if (redirects.some((line) => !/^https:\/\//i.test(line))) {
      showToast('Redirect URI 必须使用 HTTPS 协议。', 'warning');
      $('#detail-redirects')?.focus();
      return;
    }

    const grantTypes = $$('#detail-grants input:checked').map((input) => input.value);
    if (!grantTypes.length) {
      showToast('至少选择一种 Grant Type。', 'warning');
      return;
    }

    const scopes = $$('#detail-scopes input:checked').map((input) => input.value);
    if (client.protocol === 'OIDC' && !scopes.includes('openid')) {
      showToast('OIDC 应用必须包含 openid scope。', 'warning');
      return;
    }

    const tokenTTL = Number($('#detail-token-ttl').value);
    if (!Number.isFinite(tokenTTL) || tokenTTL < 5 || tokenTTL > 1440) {
      showToast('访问令牌 TTL 需在 5 到 1440 分钟之间。', 'warning');
      $('#detail-token-ttl')?.focus();
      return;
    }

    client.redirects = redirects;
    client.grantTypes = grantTypes;
    client.scopes = scopes;
    client.tokenTTL = Math.round(tokenTTL);
    client.pkce = $('#detail-pkce').checked;
    client.enabled = $('#detail-enabled').value === 'true';
    client.updatedAt = new Date().toISOString();
    addLog('张工', '更新应用配置', displayClientName(client), '成功');
    renderAll();
    showToast(`${displayClientName(client)} 的 OIDC 配置已保存。`, 'success');
  }

  function resetClientDetail() {
    renderClientDetail();
    showToast('已恢复为上次保存的配置。', 'warning');
  }

  function renderApps() {
    const total = clients.length;
    const pkce = clients.filter((client) => client.pkce).length;
    const oauth = clients.filter((client) => client.protocol === 'OAuth2').length;
    const disabled = clients.filter((client) => !client.enabled).length;

    $('#app-total').textContent = String(total);
    $('#app-pkce-stat').textContent = String(pkce);
    $('#app-oauth').textContent = String(oauth);
    $('#app-disabled').textContent = String(disabled);

    const filtered = filteredClients();
    $('#app-result-count').textContent = `${filtered.length} 个应用`;

    $('#apps-table-body').innerHTML = filtered.length ? filtered.map((client) => `
      <tr>
        <td data-label="应用">
          <div class="cell-stack">
            <span class="cell-primary">${escapeHTML(client.name)}</span>
            <span class="cell-secondary">${escapeHTML(client.slug)} · ${escapeHTML(environmentLabel(client.environment))}</span>
          </div>
        </td>
        <td data-label="Client ID"><span class="mono">${escapeHTML(client.id)}</span></td>
        <td data-label="协议"><span class="tag ${client.protocol === 'OIDC' ? 'tag-blue' : ''}">${escapeHTML(client.protocol)}</span></td>
        <td data-label="PKCE"><span class="tag ${client.pkce ? 'tag-success' : ''}">${client.pkce ? '开启' : '关闭'}</span></td>
        <td data-label="状态"><span class="pill-state ${client.enabled ? 'is-active' : 'is-disabled'}">${client.enabled ? '已启用' : '已停用'}</span></td>
        <td data-label="更新">${formatShortDate(client.updatedAt)}</td>
        <td>
          <div class="row-actions">
            <button class="link-btn" type="button" data-rotate-client="${client.id}">轮换密钥</button>
            <button class="link-btn" type="button" data-edit-client="${client.id}">配置</button>
            <button class="link-btn link-btn-danger" type="button" data-delete-client="${client.id}">删除</button>
          </div>
        </td>
      </tr>
    `).join('') : '<tr><td colspan="7" class="table-empty-cell">没有匹配的应用。调整关键词或状态筛选后再试。</td></tr>';
  }

  function renderKeys() {
    const tbody = $('#keys-table-body');
    if (!tbody) return;
    const expiring = clients.filter((client) => {
      const days = daysUntil(client.certExpiry);
      return days >= 0 && days <= 90;
    }).length;
    const rotating = clients.filter((client) => (client.secretAgeDays || 0) >= 180).length;

    $('#keys-total').textContent = String(clients.length);
    $('#keys-expiring').textContent = String(expiring);
    $('#keys-certificates').textContent = String(clients.length);
    $('#keys-rotating').textContent = String(rotating);
    $('#keys-panel-meta').textContent = `${clients.length} 个客户端 · ${expiring} 个证书待续期`;

    tbody.innerHTML = clients.map((client) => {
      const certDays = daysUntil(client.certExpiry);
      const certClass = certDays < 0 || certDays <= 30 ? 'badge-danger' : certDays <= 90 ? 'badge-warning' : 'badge-success';
      const secretClass = (client.secretAgeDays || 0) >= 180 ? 'badge-warning' : 'badge-neutral';
      return `
        <tr>
          <td data-label="应用">
            <div class="cell-stack">
              <span class="cell-primary">${escapeHTML(client.name)}</span>
              <span class="cell-secondary">${escapeHTML(client.slug)}</span>
            </div>
          </td>
          <td data-label="Client ID"><span class="mono">${escapeHTML(client.id)}</span></td>
          <td data-label="环境"><span class="tag">${escapeHTML(environmentLabel(client.environment))}</span></td>
          <td data-label="Secret 更新"><span class="badge ${secretClass}">${client.secretAgeDays || 0} 天前</span></td>
          <td data-label="证书到期">
            <div class="cell-stack">
              <span class="cell-primary">${formatCertificateDate(client.certExpiry)}</span>
              <span class="cell-secondary">${escapeHTML(certificateState(client.certExpiry))}</span>
            </div>
          </td>
          <td data-label="状态"><span class="badge ${certClass}">${certDays < 0 ? '已过期' : certDays <= 30 ? '即将到期' : certDays <= 90 ? '需续期' : '有效'}</span></td>
          <td>
            <div class="row-actions">
              <button class="link-btn" type="button" data-rotate-client="${client.id}">轮换密钥</button>
              <button class="link-btn" type="button" data-edit-client="${client.id}">配置</button>
            </div>
          </td>
        </tr>
      `;
    }).join('');
  }

  function issueTestToken() {
    const panel = $('#token-panel');
    const value = $('#test-token-value');
    if (!panel || !value) return;
    value.textContent = `aam_tok_${randomHex(48)}`;
    panel.hidden = false;
    addLog('张工', '签发测试令牌', 'AAM 管理门户', '成功');
    renderLogs();
    showToast('测试令牌已签发，15 分钟内有效。', 'success');
  }

  function revokeTestToken() {
    const panel = $('#token-panel');
    const value = $('#test-token-value');
    if (!panel || panel.hidden) {
      showToast('当前没有待吊销的测试令牌。', 'warning');
      return;
    }
    panel.hidden = true;
    if (value) value.textContent = '';
    addLog('张工', '吊销测试令牌', 'AAM 管理门户', '成功');
    renderLogs();
    showToast('测试令牌已吊销。', 'success');
  }

  function openAppDialog(clientId = null) {
    const dialog = $('#app-dialog');
    const client = clientId ? findClient(clientId) : null;
    if (client) state.selectedClientId = client.id;
    state.editingClientId = client ? client.id : null;
    state.appMappings = client
      ? client.roleMappings.map((mapping) => ({ ...mapping }))
      : [{ group: 'aam-dev', role: 'developer' }, { group: 'aam-qa', role: 'qa_reviewer' }];

    $('#app-dialog-title').textContent = client ? '配置应用接入' : '新增应用接入';
    $('#app-dialog-subtitle').textContent = client
      ? '调整 Client 策略后保存，已有令牌不会被自动吊销。'
      : '创建新的 Client，并配置回调、PKCE 与角色映射。';
    $('#app-name').value = client ? client.name : '';
    $('#app-client-id').value = client ? client.id : `aam_${randomHex(10)}`;
    $('#app-client-secret').value = client ? client.secret : `aam_sk_${randomHex(32)}`;
    $('#app-redirects').value = client ? client.redirects.join('\n') : '';
    $('#app-protocol').value = client ? client.protocol : 'OIDC';
    $('#app-pkce').checked = client ? client.pkce : true;
    $('#app-enabled').checked = client ? client.enabled : true;

    $$('#scope-set input').forEach((input) => {
      input.checked = client ? client.scopes.includes(input.value) : ['openid', 'profile', 'email'].includes(input.value);
    });

    $('#app-form-alert').hidden = true;
    $('#app-name-error').hidden = true;
    $('#app-redirects-error').hidden = true;
    $('#app-scope-error').hidden = true;
    setSecretVisibility(false);
    renderRoleMappings();

    state.lastDialogTrigger = document.activeElement;
    if (!dialog.open) dialog.showModal();
    window.setTimeout(() => $('#app-name')?.focus(), 30);
  }

  function setSecretVisibility(visible) {
    const input = $('#app-client-secret');
    const button = $('#toggle-secret');
    if (!input || !button) return;
    input.type = visible ? 'text' : 'password';
    button.setAttribute('aria-label', visible ? '隐藏 Client Secret' : '显示或隐藏 Client Secret');
    const use = $('use', button);
    if (use) use.setAttribute('href', visible ? '#i-eye-off' : '#i-eye');
  }

  function renderRoleMappings() {
    const list = $('#role-map-list');
    if (!list) return;
    if (!state.appMappings.length) {
      list.innerHTML = '<p class="field-hint">尚未配置角色映射。未映射的组不会获得下游系统角色。</p>';
      return;
    }
    list.innerHTML = state.appMappings.map((mapping, index) => `
      <div class="role-map-row" data-map-index="${index}">
        <label class="field">
          <span>AAM 组</span>
          <input class="input mono map-group" type="text" value="${escapeHTML(mapping.group)}" placeholder="例如：aam-dev">
        </label>
        <label class="field">
          <span>应用角色</span>
          <select class="select map-role">
            ${roleOptions.map((option) => `<option value="${option.value}" ${option.value === mapping.role ? 'selected' : ''}>${option.label}</option>`).join('')}
          </select>
        </label>
        <button class="role-map-remove" type="button" data-remove-map="${index}" aria-label="移除第 ${index + 1} 条角色映射">
          ${icon('x', 16)}
        </button>
      </div>
    `).join('');
  }

  function syncMappingsFromDom() {
    state.appMappings = $$('#role-map-list .role-map-row').map((row) => ({
      group: $('.map-group', row)?.value.trim() || '',
      role: $('.map-role', row)?.value || 'viewer'
    }));
  }

  function validateRedirects(value) {
    const lines = value.split('\n').map((line) => line.trim()).filter(Boolean);
    if (!lines.length) return { valid: false, message: '至少填写一个 Redirect URI。' };
    for (const line of lines) {
      try {
        const parsed = new URL(line);
        if (parsed.protocol !== 'https:') return { valid: false, message: 'Redirect URI 必须使用 HTTPS 协议。' };
      } catch (error) {
        return { valid: false, message: `无法识别回调地址：${line}` };
      }
    }
    return { valid: true, lines };
  }

  function saveApp(event) {
    event.preventDefault();
    const name = $('#app-name').value.trim();
    const redirectResult = validateRedirects($('#app-redirects').value);
    const scopes = $$('#scope-set input:checked').map((input) => input.value);
    let firstInvalid = null;

    $('#app-form-alert').hidden = true;
    $('#app-name-error').hidden = true;
    $('#app-redirects-error').hidden = true;
    $('#app-scope-error').hidden = true;

    if (!name) {
      $('#app-name-error').textContent = '请填写应用名称，用于在审计日志中识别 Client。';
      $('#app-name-error').hidden = false;
      firstInvalid = firstInvalid || $('#app-name');
    }

    if (!redirectResult.valid) {
      $('#app-redirects-error').textContent = redirectResult.message;
      $('#app-redirects-error').hidden = false;
      firstInvalid = firstInvalid || $('#app-redirects');
    }

    if (!scopes.includes('openid')) {
      $('#app-scope-error').textContent = 'OIDC 应用必须包含 openid scope。';
      $('#app-scope-error').hidden = false;
      firstInvalid = firstInvalid || $('#scope-set input[value="openid"]');
    }

    if (!name || !redirectResult.valid || !scopes.includes('openid')) {
      $('#app-form-alert').textContent = '请修正标记的字段后再保存配置。';
      $('#app-form-alert').hidden = false;
      firstInvalid?.focus();
      return;
    }

    syncMappingsFromDom();
    const mappings = state.appMappings.filter((mapping) => mapping.group);
    const clientId = $('#app-client-id').value;
    const existing = state.editingClientId ? findClient(state.editingClientId) : null;
    const clientData = {
      id: clientId,
      slug: existing?.slug || `app-${randomHex(6)}`,
      name,
      description: existing?.description || '新接入应用',
      environment: existing?.environment || 'dev',
      protocol: $('#app-protocol').value,
      pkce: $('#app-pkce').checked,
      enabled: $('#app-enabled').checked,
      scopes,
      redirects: redirectResult.lines,
      secret: $('#app-client-secret').value,
      secretAgeDays: existing && existing.secret === $('#app-client-secret').value ? (existing.secretAgeDays || 0) : 0,
      grantTypes: existing?.grantTypes || ['authorization_code'],
      tokenTTL: existing?.tokenTTL || 15,
      certExpiry: existing?.certExpiry || iso(60 * 24 * 365),
      roleMappings: mappings,
      updatedAt: new Date().toISOString()
    };

    if (state.editingClientId) {
      const index = clients.findIndex((client) => client.id === state.editingClientId);
      if (index !== -1) clients[index] = { ...clients[index], ...clientData };
      addLog('张工', '更新应用接入', name, '成功');
      showToast(`${name} 的接入配置已保存。`, 'success');
    } else {
      clients.unshift(clientData);
      state.sidebarEnvironment = 'all';
      const envFilter = $('#sidebar-env-filter');
      if (envFilter) envFilter.value = 'all';
      addLog('张工', '新增应用接入', name, '成功');
      showToast(`${name} 已加入接入清单。`, 'success');
    }

    state.editingClientId = null;
    state.selectedClientId = clientId;
    closeDialog($('#app-dialog'), false);
    if (state.currentView !== 'apps') {
      navigateTo('apps', { focus: false });
    } else {
      renderAll();
    }
    window.setTimeout(() => {
      const detail = $('#client-detail-panel');
      if (detail) {
        const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
        detail.scrollIntoView({ behavior: reduced ? 'auto' : 'smooth', block: 'start' });
        $('#client-detail-title')?.focus({ preventScroll: true });
      }
    }, 80);
  }

  function renderDirectoryStats() {
    const bound = people.filter((person) => person.status === 'bound').length;
    const pending = people.filter((person) => person.status === 'pending').length;
    const errors = people.filter((person) => person.status === 'error').length;
    $('#directory-total').textContent = String(people.length);
    $('#directory-bound').textContent = String(bound);
    $('#directory-pending').textContent = String(pending);
    $('#directory-error').textContent = String(errors);
    $('#org-all-count').textContent = String(people.length);
  }

  function renderDeptTree() {
    const allButton = $('.org-all');
    if (allButton) {
      const active = state.deptFilter === 'all';
      allButton.classList.toggle('is-active', active);
      allButton.setAttribute('aria-pressed', String(active));
    }

    const renderNodes = (nodes, depth) => nodes.map((node) => {
      const count = countDepartmentPeople(node.id);
      const hasChildren = Array.isArray(node.children) && node.children.length > 0;
      const expanded = state.expandedDepts.has(node.id);
      const selected = state.deptFilter === node.id;
      const toggle = hasChildren
        ? `<button class="tree-toggle" type="button" data-tree-toggle="${node.id}" aria-label="${expanded ? '收起' : '展开'}${escapeHTML(node.name)}" aria-expanded="${expanded}">${icon('chevron-right', 13)}</button>`
        : '<span class="tree-spacer" aria-hidden="true"></span>';
      return `
        <div class="tree-row" style="--depth:${depth}">
          ${toggle}
          <button class="tree-select ${selected ? 'is-active' : ''}" type="button" data-dept="${node.id}">
            <span>${escapeHTML(node.name)}</span>
            <span class="org-count">${count}</span>
          </button>
        </div>
        ${hasChildren && expanded ? renderNodes(node.children, depth + 1) : ''}
      `;
    }).join('');

    $('#dept-tree').innerHTML = renderNodes(departments, 0);
  }

  function filteredPeople() {
    const query = state.peopleSearch.trim().toLowerCase();
    const deptIds = state.deptFilter === 'all' ? null : descendantDepartmentIds(state.deptFilter);
    return people.filter((person) => {
      const matchesDept = !deptIds || deptIds.has(person.deptId);
      const matchesBinding = state.bindingFilter === 'all' || person.status === state.bindingFilter;
      const haystack = `${person.name} ${person.empNo} ${person.email} ${person.title} ${departmentName(person.deptId)}`.toLowerCase();
      return matchesDept && matchesBinding && (!query || haystack.includes(query));
    });
  }

  function renderPeopleTable() {
    const filtered = filteredPeople();
    const wrap = $('#people-table-body')?.closest('.table-wrap');
    const empty = $('#people-empty');

    $('#people-count').textContent = `${filtered.length} 位行员`;
    $('#people-result-count').textContent = `${filtered.length} 人`;

    if (wrap) wrap.hidden = filtered.length === 0;
    if (empty) empty.hidden = filtered.length !== 0;

    $('#people-table-body').innerHTML = filtered.map((person) => {
      const status = peopleStatus[person.status];
      return `
        <tr>
          <td data-label="行员">
            <div class="cell-stack">
              <span class="cell-primary">${escapeHTML(person.name)}</span>
              <span class="cell-secondary mono">${escapeHTML(person.empNo)}</span>
            </div>
          </td>
          <td data-label="部门">
            <div class="cell-stack">
              <span>${escapeHTML(departmentName(person.deptId))}</span>
              <span class="cell-secondary">${escapeHTML(departmentTrail(person.deptId).join(' / '))}</span>
            </div>
          </td>
          <td data-label="岗位">${escapeHTML(person.title)}</td>
          <td data-label="企业邮箱"><span class="cell-secondary">${escapeHTML(person.email)}</span></td>
          <td data-label="aam_subject"><span class="badge ${status.className}">${status.label}</span></td>
          <td>
            <div class="row-actions">
              <button class="link-btn" type="button" data-view-employee="${person.id}">查看</button>
            </div>
          </td>
        </tr>
      `;
    }).join('');
  }

  function renderDirectory() {
    renderDirectoryStats();
    renderDeptTree();
    renderPeopleTable();
  }

  function requestTone(status) {
    if (status === 'pending') return 'badge-warning';
    if (status === 'approved') return 'badge-blue';
    return 'badge-neutral';
  }

  function requestMeta(request) {
    if (request.status === 'pending') {
      return `<span>提交 ${formatTime(request.appliedAt)}</span><strong>已等待 ${elapsedText(request.appliedAt, 'past')}</strong>`;
    }
    if (request.status === 'approved') {
      return `<span>到期 ${formatTime(request.expiresAt)}</span><strong>剩余 ${elapsedText(request.expiresAt, 'future')}</strong>`;
    }
    if (request.status === 'rejected') {
      return `<span>${formatDateTime(request.rejectedAt)}</span><strong>已驳回</strong>`;
    }
    if (request.status === 'revoked') {
      return `<span>${formatDateTime(request.revokedAt)}</span><strong>已手动回收</strong>`;
    }
    return `<span>到期 ${formatTime(request.expiresAt)}</span><strong>已自动回收</strong>`;
  }

  function expireRequests() {
    let changed = false;
    requests.forEach((request) => {
      if (request.status === 'approved' && request.expiresAt && new Date(request.expiresAt).getTime() <= Date.now()) {
        request.status = 'expired';
        request.revokedAt = new Date().toISOString();
        addLog('系统', '自动回收临时权限', request.id, '成功', '内部服务');
        changed = true;
      }
    });
    return changed;
  }

  function renderMatrix() {
    const tbody = $('#matrix-body');
    if (!tbody) return;
    tbody.innerHTML = matrixResources.map((resource) => {
      const assignments = state.matrix[resource.key] || {};
      return `
        <tr>
          <th scope="row">${escapeHTML(resource.label)}</th>
          ${['dev', 'qa', 'ops'].map((role) => `
            <td>
              <select class="select matrix-select" data-matrix-resource="${resource.key}" data-matrix-role="${role}" aria-label="${escapeHTML(resource.label)} ${role.toUpperCase()} 权限">
                ${permissionOptions.map((option) => `<option value="${option.value}" ${assignments[role] === option.value ? 'selected' : ''}>${option.label}</option>`).join('')}
              </select>
            </td>
          `).join('')}
        </tr>
      `;
    }).join('');
  }

  function saveMatrix() {
    $$('#matrix-body select[data-matrix-resource]').forEach((select) => {
      const resource = select.dataset.matrixResource;
      const role = select.dataset.matrixRole;
      if (!state.matrix[resource]) state.matrix[resource] = {};
      state.matrix[resource][role] = select.value;
    });
    addLog('张工', '更新 RBAC 权限矩阵', '全局策略', '成功');
    renderLogs();
    showToast('RBAC 权限矩阵已保存，策略版本更新为 2026.12。', 'success');
  }

  function renderRequests() {
    const counts = {
      pending: pendingRequests().length,
      active: approvedRequests().length,
      all: requests.length
    };

    $$('[data-request-tab]').forEach((button) => {
      const key = button.dataset.requestTab;
      const labels = { pending: '待审批', active: '生效中', all: '全部' };
      button.textContent = `${labels[key]} ${counts[key]}`;
      const active = state.requestTab === key;
      button.classList.toggle('is-active', active);
      button.setAttribute('aria-selected', String(active));
    });

    $('#request-pending-count').textContent = String(counts.pending);
    $('#request-active-count').textContent = String(counts.active);

    let filtered = requests.slice();
    if (state.requestTab === 'pending') filtered = filtered.filter((request) => request.status === 'pending');
    if (state.requestTab === 'active') filtered = filtered.filter((request) => request.status === 'approved');

    filtered.sort((a, b) => {
      if (state.requestTab === 'active') return new Date(a.expiresAt) - new Date(b.expiresAt);
      if (state.requestTab === 'pending') return new Date(a.appliedAt) - new Date(b.appliedAt);
      return new Date(b.appliedAt) - new Date(a.appliedAt);
    });

    if (!filtered.length) {
      const emptyCopy = state.requestTab === 'pending'
        ? '当前没有待审批的临时权限申请。'
        : state.requestTab === 'active'
          ? '当前没有生效中的临时权限。'
          : '当前没有临时权限记录。';
      $('#request-list').innerHTML = `
        <div class="empty-state">
          <span class="empty-mark">${icon('shield', 22)}</span>
          <h3>${emptyCopy}</h3>
          <p>新的申请会出现在这里，并保留完整的审批与回收记录。</p>
          <button class="btn btn-secondary btn-sm" type="button" data-open-access-dialog>申请临时权限</button>
        </div>
      `;
      return;
    }

    $('#request-list').innerHTML = filtered.map((request) => {
      const status = requestStatus[request.status];
      const actions = request.status === 'pending'
        ? `
          <button class="link-btn" type="button" data-request-reject="${request.id}">驳回</button>
          <button class="btn btn-primary btn-sm" type="button" data-request-approve="${request.id}">批准</button>
        `
        : request.status === 'approved'
          ? `<button class="link-btn link-btn-danger" type="button" data-request-revoke="${request.id}">立即回收</button>`
          : '';

      return `
        <article class="request-item">
          <div class="request-main">
            <div class="request-title-row">
              <strong>${escapeHTML(request.employeeName)}</strong>
              <span class="badge ${status.className}">${status.label}</span>
              <span class="tag">${escapeHTML(request.id)}</span>
            </div>
            <p class="request-subtitle">${escapeHTML(request.dept)} · ${escapeHTML(request.role)} · ${escapeHTML(request.scope)} · ${request.hours} 小时</p>
            <p class="request-reason">“${escapeHTML(request.reason)}”${request.ticket ? ` · ${escapeHTML(request.ticket)}` : ''}</p>
          </div>
          <div class="request-meta">${requestMeta(request)}</div>
          <div class="request-actions">${actions}</div>
        </article>
      `;
    }).join('');
  }

  function approveRequest(id) {
    const request = requests.find((item) => item.id === id);
    if (!request || request.status !== 'pending') return;
    request.status = 'approved';
    request.approvedAt = new Date().toISOString();
    request.expiresAt = new Date(Date.now() + request.hours * 3600000).toISOString();
    addLog('张工', '审批临时权限', request.id, '成功');
    showToast(`${request.employeeName} 的临时权限已批准，${request.hours} 小时后自动回收。`, 'success');
    renderAll();
  }

  function rejectRequest(id) {
    const request = requests.find((item) => item.id === id);
    if (!request || request.status !== 'pending') return;
    request.status = 'rejected';
    request.rejectedAt = new Date().toISOString();
    addLog('张工', '驳回临时权限', request.id, '成功');
    showToast(`${request.employeeName} 的临时权限申请已驳回。`, 'warning');
    renderAll();
  }

  function revokeRequest(id) {
    const request = requests.find((item) => item.id === id);
    if (!request || request.status !== 'approved') return;
    request.status = 'revoked';
    request.revokedAt = new Date().toISOString();
    addLog('张工', '手动回收临时权限', request.id, '成功');
    showToast(`${request.employeeName} 的临时权限已回收。`, 'warning');
    renderAll();
  }

  function openRequestRevokeDialog(id) {
    const request = requests.find((item) => item.id === id && item.status === 'approved');
    if (!request) return;
    state.pendingRevoke = { type: 'request', id };
    $('#revoke-dialog-kicker').textContent = '权限回收';
    $('#revoke-dialog-title').textContent = '回收临时权限';
    $('#revoke-dialog-subtitle').textContent = '该操作会立即终止当前临时权限，并通知申请人。';
    $('#revoke-user-line').textContent = `确认回收 ${request.employeeName} 的临时权限？`;
    $('#revoke-detail-line').textContent = `${request.dept} · ${request.role} · ${request.scope} · 剩余 ${elapsedText(request.expiresAt, 'future')}。`;
    $('#confirm-revoke').textContent = '确认回收';
    const dialog = $('#revoke-dialog');
    state.lastDialogTrigger = document.activeElement;
    if (!dialog.open) dialog.showModal();
    window.setTimeout(() => $('.modal-foot [data-close-dialog]', dialog)?.focus(), 30);
  }

  function nextRequestId() {
    const maximum = requests.reduce((max, request) => {
      const number = Number(request.id.split('-').pop());
      return Number.isFinite(number) ? Math.max(max, number) : max;
    }, 1200);
    return `A-2026-${maximum + 1}`;
  }

  function populateApplicantSelect() {
    const select = $('#request-employee');
    if (!select) return;
    select.innerHTML = people
      .slice()
      .sort((a, b) => a.name.localeCompare(b.name, 'zh-CN'))
      .map((person) => `<option value="${person.id}" ${person.id === 'p1' ? 'selected' : ''}>${escapeHTML(person.name)} · ${escapeHTML(departmentName(person.deptId))}</option>`)
      .join('');
  }

  function openAccessDialog() {
    populateApplicantSelect();
    const form = $('#access-form');
    form.reset();
    populateApplicantSelect();
    $('#access-form-alert').hidden = true;
    $('#request-scope-error').hidden = true;
    $('#request-reason-error').hidden = true;
    const dialog = $('#access-dialog');
    state.lastDialogTrigger = document.activeElement;
    if (!dialog.open) dialog.showModal();
    window.setTimeout(() => $('#request-employee')?.focus(), 30);
  }

  function submitAccessRequest(event) {
    event.preventDefault();
    const scope = $('#request-scope').value;
    const reason = $('#request-reason').value.trim();
    let firstInvalid = null;
    $('#access-form-alert').hidden = true;
    $('#request-scope-error').hidden = true;
    $('#request-reason-error').hidden = true;

    if (!scope) {
      $('#request-scope-error').textContent = '请选择需要的最小权限范围。';
      $('#request-scope-error').hidden = false;
      firstInvalid = firstInvalid || $('#request-scope');
    }
    if (reason.length < 6) {
      $('#request-reason-error').textContent = '请填写至少 6 个字符的申请理由，便于审批人判断。';
      $('#request-reason-error').hidden = false;
      firstInvalid = firstInvalid || $('#request-reason');
    }

    if (!scope || reason.length < 6) {
      $('#access-form-alert').textContent = '请补全权限范围与申请理由后再提交。';
      $('#access-form-alert').hidden = false;
      firstInvalid?.focus();
      return;
    }

    const employeeId = $('#request-employee').value;
    const employee = findPerson(employeeId);
    const hours = Number($('#request-duration').value);
    const ticket = $('#request-ticket').value.trim();
    const request = {
      id: nextRequestId(),
      employeeId,
      employeeName: employee?.name || '未命名行员',
      dept: employee ? departmentName(employee.deptId) : '未分配',
      role: $('#request-role').value,
      scope,
      hours,
      status: 'pending',
      appliedAt: new Date().toISOString(),
      expiresAt: null,
      reason,
      ticket
    };

    requests.unshift(request);
    state.requestTab = 'pending';
    addLog('张工', '提交临时权限申请', request.id, '待审批');
    closeDialog($('#access-dialog'));
    renderAll();
    showToast('临时权限申请已提交，等待审批。', 'success');
  }

  function openEmployeeDialog(id) {
    const person = findPerson(id);
    if (!person) return;
    state.selectedEmployeeId = id;
    fillEmployeeDialog(person);
    const dialog = $('#employee-dialog');
    state.lastDialogTrigger = document.activeElement;
    if (!dialog.open) dialog.showModal();
    window.setTimeout(() => $('.modal-foot [data-close-dialog]', dialog)?.focus(), 30);
  }

  function fillEmployeeDialog(person) {
    const status = peopleStatus[person.status];
    const trail = departmentTrail(person.deptId).join(' / ');
    $('#employee-dialog-title').textContent = `${person.name} · 行员身份`;
    $('#employee-dialog-subtitle').textContent = `${trail} · ${person.title}`;
    $('#employee-dialog-body').innerHTML = `
      <div class="employee-hero">
        <span class="employee-avatar">${escapeHTML(Array.from(person.name)[0])}</span>
        <div class="employee-main">
          <h3>${escapeHTML(person.name)}</h3>
          <p>${escapeHTML(person.empNo)} · ${escapeHTML(departmentName(person.deptId))}</p>
          <div class="employee-tags">
            <span class="badge ${status.className}">${status.label}</span>
            <span class="tag">${escapeHTML(person.email.split('@')[1] || '')}</span>
          </div>
        </div>
      </div>
      <dl class="detail-pairs">
        <div class="detail-pair"><dt>行员工号</dt><dd>${escapeHTML(person.empNo)}</dd></div>
        <div class="detail-pair"><dt>岗位</dt><dd>${escapeHTML(person.title)}</dd></div>
        <div class="detail-pair is-wide"><dt>所属组织</dt><dd>${escapeHTML(trail)}</dd></div>
        <div class="detail-pair is-wide"><dt>企业邮箱</dt><dd>${escapeHTML(person.email)}</dd></div>
        <div class="detail-pair"><dt>最近同步</dt><dd>${formatDateTime(person.lastSync)}</dd></div>
        <div class="detail-pair"><dt>邮箱域校验</dt><dd>${person.email.endsWith('@bank.com.cn') || person.email.endsWith('@fintech.bank.com.cn') ? '通过白名单' : '未通过'}</dd></div>
      </dl>
      <div class="subject-panel">
        <div class="subject-panel-head">
          <span>AAM SUBJECT</span>
          <span class="badge ${status.className}">${status.label}</span>
        </div>
        <code class="subject-code">${escapeHTML(person.subject || '尚未生成，等待身份同步')}</code>
      </div>
    `;
    $('#sync-subject').hidden = person.status === 'bound';
  }

  function syncSelectedSubject() {
    const person = findPerson(state.selectedEmployeeId);
    if (!person) return;
    person.status = 'bound';
    person.subject = `aam:sub:${person.empNo.replace('-', '')}:${randomHex(8)}`;
    person.lastSync = new Date().toISOString();
    addLog('张工', '同步 aam_subject', `${person.name} · ${person.empNo}`, '成功');
    fillEmployeeDialog(person);
    renderAll();
    showToast(`${person.name} 的 aam_subject 已绑定。`, 'success');
  }

  function syncDirectory() {
    const button = $('#sync-directory');
    if (!button || button.disabled) return;
    const original = button.innerHTML;
    button.disabled = true;
    button.textContent = '同步中…';
    window.setTimeout(() => {
      const time = new Date().toISOString();
      people.forEach((person) => { person.lastSync = time; });
      addLog('张工', '同步行员目录', '组织目录', '成功');
      renderAll();
      button.disabled = false;
      button.innerHTML = original;
      const issues = people.filter((person) => person.status !== 'bound').length;
      showToast(issues ? `目录同步完成，${issues} 个身份绑定仍需人工处理。` : '目录同步完成，全部行员身份已绑定。', issues ? 'warning' : 'success');
    }, 750);
  }

  function refreshAudit() {
    const button = $('#refresh-audit');
    if (!button || button.disabled) return;
    button.disabled = true;
    button.textContent = '刷新中…';
    window.setTimeout(() => {
      state.lastRefresh = new Date();
      renderAudit();
      button.disabled = false;
      button.innerHTML = `${icon('refresh', 16)}刷新数据`;
      showToast('演示审计数据已刷新。', 'success');
    }, 600);
  }

  function filteredSessions() {
    const query = state.sessionSearch.trim().toLowerCase();
    return activeSessions().filter((session) => {
      const matchesQuery = !query || `${session.name} ${departmentName(session.deptId)} ${session.city} ${session.ip} ${session.device}`.toLowerCase().includes(query);
      const matchesRisk = state.riskFilter === 'all'
        || (state.riskFilter === 'low' && (session.risk === 'low' || session.risk === 'trusted'))
        || session.risk === state.riskFilter;
      return matchesQuery && matchesRisk;
    }).sort((a, b) => {
      const weight = { high: 3, medium: 2, low: 1, trusted: 0 };
      return (weight[b.risk] || 0) - (weight[a.risk] || 0);
    });
  }

  function renderSessions() {
    const filtered = filteredSessions();
    const wrap = $('#sessions-table-body')?.closest('.table-wrap');
    const empty = $('#sessions-empty');
    if (wrap) wrap.hidden = filtered.length === 0;
    if (empty) empty.hidden = filtered.length !== 0;

    $('#session-result-count').textContent = `${filtered.length} 个会话 · ${formatTime(state.lastRefresh)} 更新`;
    $('#sessions-table-body').innerHTML = filtered.map((session) => {
      const risk = riskStatus[session.risk];
      const mobile = session.device.includes('iPadOS') || session.device.includes('iOS') || session.device.includes('Android');
      const highlight = state.highlightSessionId === session.id ? 'is-highlight' : '';
      return `
        <tr class="session-row ${highlight}" data-session-id="${session.id}" tabindex="-1">
          <td data-label="行员">
            <div class="cell-stack">
              <span class="cell-primary">${escapeHTML(session.name)}</span>
              <span class="cell-secondary">${escapeHTML(departmentName(session.deptId))}</span>
            </div>
          </td>
          <td data-label="位置 / IP">
            <div class="login-location">
              <span class="location-main">${escapeHTML(session.city)}</span>
              <span class="location-ip">${escapeHTML(session.ip)}</span>
            </div>
          </td>
          <td data-label="设备">
            <div class="device-cell">
              ${icon(mobile ? 'smartphone' : 'monitor', 15)}
              <span>${escapeHTML(session.device)}</span>
            </div>
          </td>
          <td data-label="登录时间">${formatTime(session.loginAt)}</td>
          <td data-label="风险"><span class="badge ${risk.className}">${risk.label}</span></td>
          <td>
            <div class="row-actions">
              <button class="link-btn link-btn-danger" type="button" data-session-revoke="${session.id}">强制下线</button>
            </div>
          </td>
        </tr>
      `;
    }).join('');
  }

  function renderAlerts() {
    const alertSessions = activeSessions()
      .filter((session) => session.alertLevel)
      .sort((a, b) => (a.risk === 'high' ? -1 : 1) - (b.risk === 'high' ? -1 : 1));

    if (!alertSessions.length) {
      $('#alert-list').innerHTML = `
        <div class="context-banner">
          <span class="status-dot status-dot-success"></span>
          <p><strong>当前没有待复核的异常登录。</strong> 会话风险扫描保持开启。</p>
        </div>
      `;
      return;
    }

    $('#alert-list').innerHTML = alertSessions.map((session) => {
      const high = session.alertLevel === 'high';
      const risk = high
        ? '<span class="badge badge-danger">高风险</span>'
        : '<span class="badge badge-warning">中风险</span>';
      return `
        <article class="alert-card ${high ? 'alert-high' : 'alert-medium'}">
          <span class="alert-icon">${icon(high ? 'warning' : 'monitor', 19)}</span>
          <div class="alert-copy">
            <div class="alert-title-row">
              <h2>${escapeHTML(session.alertTitle)}</h2>
              ${risk}
            </div>
            <p>${escapeHTML(session.name)}（${escapeHTML(departmentName(session.deptId))}） · ${formatTime(session.loginAt)} · ${escapeHTML(session.alertDetail)}</p>
          </div>
          <button class="btn btn-secondary btn-sm" type="button" data-session-jump="${session.id}">定位会话</button>
        </article>
      `;
    }).join('');
  }

  function filteredLogs() {
    const query = state.logSearch.trim().toLowerCase();
    if (!query) return logs.slice();
    return logs.filter((entry) => `${entry.actor} ${entry.event} ${entry.resource} ${entry.result} ${entry.ip}`.toLowerCase().includes(query));
  }

  function renderLogs() {
    const filtered = filteredLogs();
    $('#log-result-count').textContent = `${filtered.length} 条事件`;
    $('#logs-table-body').innerHTML = filtered.length ? filtered.map((entry) => {
      const resultClass = entry.result === '成功'
        ? 'tag-success'
        : entry.result === '已阻断'
          ? 'tag-danger'
          : entry.result === '需复核'
            ? 'tag-warning'
            : 'tag';
      return `
        <tr>
          <td data-label="时间">${formatDateTime(entry.time)}</td>
          <td data-label="操作人">${escapeHTML(entry.actor)}</td>
          <td data-label="事件">${escapeHTML(entry.event)}</td>
          <td data-label="资源">${escapeHTML(entry.resource)}</td>
          <td data-label="结果"><span class="tag ${resultClass}">${escapeHTML(entry.result)}</span></td>
          <td data-label="来源 IP"><span class="mono">${escapeHTML(entry.ip)}</span></td>
        </tr>
      `;
    }).join('') : '<tr><td colspan="6" class="table-empty-cell">没有匹配的审计事件，调整关键词后再试。</td></tr>';
  }

  function renderAudit() {
    const riskSessions = activeSessions().filter((session) => session.risk === 'high' || session.risk === 'medium');
    $('#audit-active-count').textContent = String(state.activeSessions);
    $('#audit-risk-count').textContent = String(riskSessions.filter((session) => session.risk === 'high').length);
    $('#audit-revoked-count').textContent = String(state.revokedToday);
    const sessionNote = $('#audit-session-note');
    if (sessionNote) sessionNote.textContent = `含演示会话 ${activeSessions().length} 个`;

    renderAlerts();
    renderSessions();
    renderLogs();

    $$('[data-session-tab]').forEach((button) => {
      const active = button.dataset.sessionTab === state.sessionTab;
      button.classList.toggle('is-active', active);
      button.setAttribute('aria-selected', String(active));
    });
    $('#session-panel').hidden = state.sessionTab !== 'sessions';
    $('#logs-panel').hidden = state.sessionTab !== 'logs';
  }

  function jumpToSession(id) {
    const session = activeSessions().find((item) => item.id === id);
    if (!session) {
      showToast('该会话已不在线，可能已被吊销。', 'warning');
      renderAudit();
      return;
    }
    state.sessionTab = 'sessions';
    state.sessionSearch = '';
    state.riskFilter = session.risk === 'high' ? 'high' : 'medium';
    state.highlightSessionId = id;
    const searchInput = $('#session-search');
    const riskFilter = $('#risk-filter');
    if (searchInput) searchInput.value = '';
    if (riskFilter) riskFilter.value = state.riskFilter;
    closeNotify();
    navigateTo('audit', { focus: false, skipRender: true });
    renderAudit();
    window.setTimeout(() => {
      const row = document.querySelector(`[data-session-id="${id}"]`);
      if (row) {
        const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
        row.scrollIntoView({ behavior: reduced ? 'auto' : 'smooth', block: 'center' });
        row.focus({ preventScroll: true });
      }
    }, 80);
    showToast('已定位到待复核会话。', 'warning');
  }

  function openClientSecretDialog(id) {
    const client = findClient(id);
    if (!client) return;
    state.pendingRevoke = { type: 'client-secret', id };
    $('#revoke-dialog-kicker').textContent = '密钥轮换';
    $('#revoke-dialog-title').textContent = '轮换 Client Secret';
    $('#revoke-dialog-subtitle').textContent = '轮换后旧密钥立即失效，使用旧密钥的集成需要同步更新。';
    $('#revoke-user-line').textContent = `确认轮换 ${displayClientName(client)} 的 Client Secret？`;
    $('#revoke-detail-line').textContent = `${client.protocol} · ${displayClientName(client)} · 现有令牌不会被立即吊销，但新令牌只能使用新密钥签发。`;
    $('#confirm-revoke').textContent = '确认轮换';
    const dialog = $('#revoke-dialog');
    state.lastDialogTrigger = document.activeElement;
    if (!dialog.open) dialog.showModal();
    window.setTimeout(() => $('.modal-foot [data-close-dialog]', dialog)?.focus(), 30);
  }

  function openClientDeleteDialog(id) {
    const client = findClient(id);
    if (!client) return;
    if (clients.length <= 1) {
      showToast('至少需要保留一个接入应用，无法删除最后一个客户端。', 'warning');
      return;
    }
    state.pendingRevoke = { type: 'client-delete', id };
    $('#revoke-dialog-kicker').textContent = '应用下线';
    $('#revoke-dialog-title').textContent = '删除应用接入';
    $('#revoke-dialog-subtitle').textContent = '删除后客户端立即失效，历史审计记录仍会保留。';
    $('#revoke-user-line').textContent = `确认删除 ${displayClientName(client)}？`;
    $('#revoke-detail-line').textContent = `${client.slug} · ${environmentLabel(client.environment)} · ${client.protocol}。删除操作不可撤销，请先确认下游系统已完成迁移。`;
    $('#confirm-revoke').textContent = '确认删除';
    const dialog = $('#revoke-dialog');
    state.lastDialogTrigger = document.activeElement;
    if (!dialog.open) dialog.showModal();
    window.setTimeout(() => $('.modal-foot [data-close-dialog]', dialog)?.focus(), 30);
  }

  function openRevokeDialog(id) {
    const session = activeSessions().find((item) => item.id === id);
    if (!session) return;
    state.pendingRevoke = { type: 'session', id };
    $('#revoke-dialog-kicker').textContent = '强制下线';
    $('#revoke-dialog-title').textContent = '强制下线会话';
    $('#revoke-dialog-subtitle').textContent = '该操作会立即吊销当前会话及关联的短期令牌。';
    $('#revoke-user-line').textContent = `确认将 ${session.name} 的会话强制下线？`;
    $('#revoke-detail-line').textContent = `${departmentName(session.deptId)} · ${session.city} · ${session.ip} · ${session.device}。下游系统将无法继续使用现有令牌。`;
    $('#confirm-revoke').textContent = '确认强制下线';
    const dialog = $('#revoke-dialog');
    state.lastDialogTrigger = document.activeElement;
    if (!dialog.open) dialog.showModal();
    window.setTimeout(() => $('.modal-foot [data-close-dialog]', dialog)?.focus(), 30);
  }

  function confirmRevoke() {
    const pending = state.pendingRevoke;
    state.pendingRevoke = null;
    if (!pending) {
      closeDialog($('#revoke-dialog'));
      return;
    }
    if (pending.type === 'request') {
      closeDialog($('#revoke-dialog'), false);
      revokeRequest(pending.id);
      return;
    }
    if (pending.type === 'client-secret') {
      const client = findClient(pending.id);
      if (!client) {
        closeDialog($('#revoke-dialog'));
        return;
      }
      client.secret = `aam_sk_${randomHex(32)}`;
      client.secretAgeDays = 0;
      client.updatedAt = new Date().toISOString();
      addLog('张工', '轮换 Client Secret', displayClientName(client), '成功');
      closeDialog($('#revoke-dialog'), false);
      renderAll();
      showToast(`${displayClientName(client)} 的 Client Secret 已轮换。`, 'success');
      return;
    }
    if (pending.type === 'client-delete') {
      const index = clients.findIndex((client) => client.id === pending.id);
      if (index === -1) {
        closeDialog($('#revoke-dialog'));
        return;
      }
      const [removed] = clients.splice(index, 1);
      if (state.selectedClientId === removed.id) {
        const visible = filteredSidebarClients();
        state.selectedClientId = visible[0]?.id || clients[0].id;
      }
      if (state.sidebarEnvironment !== 'all' && !filteredSidebarClients().length) {
        state.sidebarEnvironment = 'all';
        const envFilter = $('#sidebar-env-filter');
        if (envFilter) envFilter.value = 'all';
      }
      addLog('张工', '删除应用接入', displayClientName(removed), '成功');
      closeDialog($('#revoke-dialog'), false);
      renderAll();
      showToast(`${displayClientName(removed)} 已从接入清单移除。`, 'success');
      return;
    }
    const session = sessions.find((item) => item.id === pending.id && !item.revoked);
    if (!session) {
      closeDialog($('#revoke-dialog'));
      return;
    }
    session.revoked = true;
    state.activeSessions = Math.max(0, state.activeSessions - 1);
    state.revokedToday += 1;
    if (state.highlightSessionId === session.id) state.highlightSessionId = null;
    addLog('张工', '强制下线会话', `${session.name} · ${session.ip}`, '成功');
    closeDialog($('#revoke-dialog'), false);
    renderAll();
    showToast(`${session.name} 的会话已强制下线，下游令牌同步失效。`, 'success');
  }

  function renderNotifications() {
    const unread = notifications.filter((notification) => !notification.read).length;
    const count = $('#notify-count');
    if (count) {
      count.textContent = String(unread);
      count.hidden = unread === 0;
    }
    const toggle = $('#notify-toggle');
    if (toggle) toggle.setAttribute('aria-label', unread ? `安全通知，${unread} 条未读` : '安全通知，全部已读');

    $('#notify-list').innerHTML = notifications.length ? notifications.map((notification) => `
      <button class="notify-item ${notification.read ? 'is-read' : ''} ${notification.alert ? 'is-alert' : ''}" type="button" data-notify-id="${notification.id}">
        <span class="notify-dot" aria-hidden="true"></span>
        <span class="notify-copy">
          <span class="notify-title">${escapeHTML(notification.title)}</span>
          <span class="notify-detail">${escapeHTML(notification.detail)}</span>
        </span>
      </button>
    `).join('') : `
      <div class="empty-state">
        <span class="empty-mark">${icon('bell', 21)}</span>
        <h3>安全通知已清空</h3>
        <p>新的审批、异常登录和系统告警会显示在这里。</p>
      </div>
    `;
    refreshNavigationBadges();
  }

  function handleNotificationClick(id) {
    const notification = notifications.find((item) => item.id === id);
    if (!notification) return;
    notification.read = true;
    renderNotifications();
    closeNotify();
    if (notification.sessionId) {
      jumpToSession(notification.sessionId);
    } else if (notification.view) {
      navigateTo(notification.view);
    }
  }

  function toggleNotify(force) {
    const popover = $('#notify-popover');
    const toggle = $('#notify-toggle');
    if (!popover || !toggle) return;
    const shouldOpen = typeof force === 'boolean' ? force : popover.hidden;
    popover.hidden = !shouldOpen;
    toggle.setAttribute('aria-expanded', String(shouldOpen));
  }

  function closeNotify() {
    toggleNotify(false);
  }

  function toggleUserMenu(force) {
    const popover = $('#user-popover');
    const toggle = $('#user-menu-toggle');
    if (!popover || !toggle) return;
    const shouldOpen = typeof force === 'boolean' ? force : popover.hidden;
    popover.hidden = !shouldOpen;
    toggle.setAttribute('aria-expanded', String(shouldOpen));
  }

  function closeUserMenu() {
    toggleUserMenu(false);
  }

  function openSidebar() {
    document.body.classList.add('nav-open');
    $('#mobile-scrim').hidden = false;
    $('#menu-toggle').setAttribute('aria-expanded', 'true');
  }

  function closeSidebar() {
    document.body.classList.remove('nav-open');
    $('#mobile-scrim').hidden = true;
    $('#menu-toggle').setAttribute('aria-expanded', 'false');
  }

  function navigateTo(view, options = {}) {
    if (!viewLabels[view]) return;
    state.currentView = view;
    $$('.view').forEach((panel) => {
      const active = panel.dataset.viewPanel === view;
      panel.hidden = !active;
      panel.classList.toggle('is-active', active);
    });
    $$('.nav-link').forEach((link) => {
      if (link.dataset.view === view) {
        link.setAttribute('aria-current', 'page');
      } else {
        link.removeAttribute('aria-current');
      }
    });
    closeSidebar();
    closeNotify();
    closeUserMenu();
    if (!options.skipRender) renderAll();
    if (options.scroll !== false) window.scrollTo({ top: 0, behavior: 'auto' });
    if (options.focus !== false) {
      const heading = $(`#view-${view} h1`);
      if (heading) window.setTimeout(() => heading.focus({ preventScroll: true }), 30);
    }
  }

  function renderAll() {
    expireRequests();
    renderOverview();
    renderIntegratedSystems();
    renderSidebarApps();
    renderClientDetail();
    renderApps();
    renderKeys();
    renderDirectory();
    renderMatrix();
    renderRequests();
    renderAudit();
    renderNotifications();
    refreshNavigationBadges();
  }

  function showToast(message, tone = 'success') {
    const region = $('#toast-region');
    if (!region) return;
    while (region.children.length >= 4) region.firstElementChild?.remove();
    const toast = document.createElement('div');
    toast.className = `toast is-${tone}`;
    toast.setAttribute('role', 'status');
    toast.innerHTML = `<span class="toast-icon">${icon(tone === 'success' ? 'check' : 'warning', 17)}</span><span>${escapeHTML(message)}</span>`;
    region.appendChild(toast);
    window.setTimeout(() => {
      toast.classList.add('is-leaving');
      window.setTimeout(() => toast.remove(), 200);
    }, 3800);
  }

  async function copyValue(value, label) {
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(value);
      } else {
        const textarea = document.createElement('textarea');
        textarea.value = value;
        textarea.setAttribute('readonly', '');
        textarea.style.position = 'fixed';
        textarea.style.opacity = '0';
        document.body.appendChild(textarea);
        textarea.select();
        document.execCommand('copy');
        textarea.remove();
      }
      showToast(`${label}已复制。`, 'success');
    } catch (error) {
      showToast('复制失败，请手动选择文本。', 'danger');
    }
  }

  function closeDialog(dialog, restoreFocus = true) {
    if (!dialog || !dialog.open) return;
    const trigger = state.lastDialogTrigger;
    dialog.close();
    if (!restoreFocus) return;
    const fallback = $(`#view-${state.currentView} h1`);
    window.setTimeout(() => {
      if (trigger && document.contains(trigger)) {
        trigger.focus();
      } else if (fallback) {
        fallback.focus({ preventScroll: true });
      }
    }, 20);
  }

  function setupEventListeners() {
    document.addEventListener('click', (event) => {
      const closeButton = event.target.closest('[data-close-dialog]');
      if (closeButton) {
        const dialog = closeButton.closest('dialog');
        closeDialog(dialog);
        return;
      }

      const notifyButton = event.target.closest('[data-notify-id]');
      if (notifyButton) {
        handleNotificationClick(notifyButton.dataset.notifyId);
        return;
      }

      const sessionJump = event.target.closest('[data-session-jump]');
      if (sessionJump) {
        jumpToSession(sessionJump.dataset.sessionJump);
        return;
      }

      const viewButton = event.target.closest('[data-view]');
      if (viewButton) {
        const requestedTab = viewButton.getAttribute('data-request-tab');
        if (requestedTab) state.requestTab = requestedTab;
        const bindingFilter = viewButton.getAttribute('data-binding-filter');
        if (bindingFilter) {
          state.bindingFilter = bindingFilter;
          state.peopleSearch = '';
          const filter = $('#binding-filter');
          const search = $('#people-search');
          if (filter) filter.value = bindingFilter;
          if (search) search.value = '';
        }
        navigateTo(viewButton.dataset.view);
        return;
      }

      const deptButton = event.target.closest('[data-dept]');
      if (deptButton) {
        state.deptFilter = deptButton.dataset.dept;
        let parent = deptParent.get(state.deptFilter);
        while (parent) {
          state.expandedDepts.add(parent);
          parent = deptParent.get(parent);
        }
        renderDirectory();
        return;
      }

      const treeToggle = event.target.closest('[data-tree-toggle]');
      if (treeToggle) {
        const id = treeToggle.dataset.treeToggle;
        if (state.expandedDepts.has(id)) {
          state.expandedDepts.delete(id);
        } else {
          state.expandedDepts.add(id);
        }
        renderDeptTree();
        return;
      }

      const sidebarApp = event.target.closest('[data-sidebar-app]');
      if (sidebarApp) {
        state.selectedClientId = sidebarApp.dataset.sidebarApp;
        navigateTo('apps', { focus: false });
        window.setTimeout(() => {
          const detail = $('#client-detail-panel');
          if (detail) {
            const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
            detail.scrollIntoView({ behavior: reduced ? 'auto' : 'smooth', block: 'start' });
            $('#client-detail-title')?.focus({ preventScroll: true });
          }
        }, 60);
        return;
      }

      const appButton = event.target.closest('[data-open-app-dialog]');
      if (appButton) {
        openAppDialog();
        return;
      }

      const detailEditButton = event.target.closest('#detail-edit-client');
      if (detailEditButton) {
        openAppDialog(state.selectedClientId);
        return;
      }

      const detailRotateButton = event.target.closest('#detail-rotate-secret');
      if (detailRotateButton) {
        openClientSecretDialog(state.selectedClientId);
        return;
      }

      const detailSaveButton = event.target.closest('#detail-save-client');
      if (detailSaveButton) {
        saveClientDetail();
        return;
      }

      const detailResetButton = event.target.closest('#detail-reset-client');
      if (detailResetButton) {
        resetClientDetail();
        return;
      }

      const rotateClientButton = event.target.closest('[data-rotate-client]');
      if (rotateClientButton) {
        openClientSecretDialog(rotateClientButton.dataset.rotateClient);
        return;
      }

      const deleteClientButton = event.target.closest('[data-delete-client]');
      if (deleteClientButton) {
        openClientDeleteDialog(deleteClientButton.dataset.deleteClient);
        return;
      }

      const editClientButton = event.target.closest('[data-edit-client]');
      if (editClientButton) {
        openAppDialog(editClientButton.dataset.editClient);
        return;
      }

      const testButton = event.target.closest('[data-test-system]');
      if (testButton) {
        testSystem(testButton.dataset.testSystem);
        return;
      }

      const approveButton = event.target.closest('[data-request-approve]');
      if (approveButton) {
        approveRequest(approveButton.dataset.requestApprove);
        return;
      }

      const rejectButton = event.target.closest('[data-request-reject]');
      if (rejectButton) {
        rejectRequest(rejectButton.dataset.requestReject);
        return;
      }

      const revokeRequestButton = event.target.closest('[data-request-revoke]');
      if (revokeRequestButton) {
        openRequestRevokeDialog(revokeRequestButton.dataset.requestRevoke);
        return;
      }

      const requestTabButton = event.target.closest('[data-request-tab]');
      if (requestTabButton) {
        state.requestTab = requestTabButton.dataset.requestTab;
        renderRequests();
        return;
      }

      const auditTabButton = event.target.closest('[data-session-tab]');
      if (auditTabButton) {
        state.sessionTab = auditTabButton.dataset.sessionTab;
        renderAudit();
        return;
      }

      const revokeSessionButton = event.target.closest('[data-session-revoke]');
      if (revokeSessionButton) {
        openRevokeDialog(revokeSessionButton.dataset.sessionRevoke);
        return;
      }

      const employeeButton = event.target.closest('[data-view-employee]');
      if (employeeButton) {
        openEmployeeDialog(employeeButton.dataset.viewEmployee);
        return;
      }

      const openAccessButton = event.target.closest('[data-open-access-dialog]');
      if (openAccessButton) {
        openAccessDialog();
        return;
      }

      const copyButton = event.target.closest('[data-copy]');
      if (copyButton) {
        copyValue(copyButton.dataset.copy, copyButton.dataset.copyLabel || '内容');
        return;
      }

      const signoutButton = event.target.closest('[data-demo-signout]');
      if (signoutButton) {
        closeUserMenu();
        showToast('演示环境不连接真实账号，退出操作未执行。', 'warning');
        return;
      }

      if (!event.target.closest('.notify-wrap')) closeNotify();
      if (!event.target.closest('.user-menu-wrap')) closeUserMenu();
    });

    $('#user-menu-toggle').addEventListener('click', () => {
      closeNotify();
      toggleUserMenu();
    });

    $('#menu-toggle').addEventListener('click', () => {
      if (document.body.classList.contains('nav-open')) closeSidebar();
      else openSidebar();
    });

    $('#mobile-scrim').addEventListener('click', closeSidebar);

    $('#notify-toggle').addEventListener('click', () => toggleNotify());

    $('#mark-all-read').addEventListener('click', () => {
      notifications.forEach((notification) => { notification.read = true; });
      renderNotifications();
      showToast('安全通知已全部标记为已读。', 'success');
    });

    $('#copy-sso-endpoint').addEventListener('click', () => {
      copyValue('https://sso.bank.internal/login', 'SSO 地址');
    });

    $('#credential-form').addEventListener('submit', (event) => {
      event.preventDefault();
      const user = $('#login-id').value.trim();
      const password = $('#login-password').value;
      const error = $('#credential-error');
      if (!user || !password) {
        error.textContent = '请填写工号或邮箱与统一身份密码后继续。';
        error.hidden = false;
        (!user ? $('#login-id') : $('#login-password')).focus();
        return;
      }
      error.hidden = true;
      const submit = $('#credential-submit');
      submit.disabled = true;
      submit.textContent = '正在校验…';
      window.setTimeout(() => {
        submit.disabled = false;
        submit.textContent = '继续 · 验证 MFA';
        setSSOStep(2);
      }, 480);
    });

    $('#mfa-form').addEventListener('submit', (event) => {
      event.preventDefault();
      const code = $('#mfa-code').value.trim();
      const error = $('#mfa-error');
      if (!/^\d{6}$/.test(code)) {
        error.textContent = '请输入 6 位数字动态口令；演示环境可输入任意 6 位数字。';
        error.hidden = false;
        $('#mfa-code').focus();
        return;
      }
      error.hidden = true;
      const submit = $('#mfa-submit');
      submit.disabled = true;
      submit.textContent = '正在验证…';
      window.setTimeout(() => {
        submit.disabled = false;
        submit.textContent = '完成认证';
        setSSOStep(3);
      }, 620);
    });

    $('#mfa-back').addEventListener('click', () => {
      const error = $('#mfa-error');
      if (error) error.hidden = true;
      setSSOStep(1);
    });

    $('#mfa-resend').addEventListener('click', () => {
      showToast('新的动态口令已发送至受信设备（演示）。', 'success');
    });

    $('#login-reset').addEventListener('click', resetCredentialFlow);

    ['policy-mfa', 'policy-location', 'policy-device'].forEach((id) => {
      $('#' + id)?.addEventListener('change', () => updatePolicySummary(false));
    });

    $('#test-all-systems').addEventListener('click', testAllSystems);

    $('#matrix-save').addEventListener('click', saveMatrix);

    $('#sidebar-env-filter').addEventListener('change', (event) => {
      state.sidebarEnvironment = event.target.value;
      const filtered = filteredSidebarClients();
      if (filtered.length && !filtered.some((client) => client.id === state.selectedClientId)) {
        state.selectedClientId = filtered[0].id;
        renderClientDetail();
      }
      renderSidebarApps();
    });

    $('#save-session-policy').addEventListener('click', saveSessionPolicy);

    $('#issue-test-token').addEventListener('click', issueTestToken);

    $('#revoke-test-token').addEventListener('click', revokeTestToken);

    $('#copy-test-token').addEventListener('click', () => {
      if ($('#token-panel').hidden) {
        showToast('当前没有可复制的测试令牌。', 'warning');
        return;
      }
      copyValue($('#test-token-value').textContent, '测试令牌');
    });

    document.addEventListener('submit', (event) => {
      if (event.target.id !== 'client-detail-form') return;
      event.preventDefault();
      saveClientDetail();
    });

    $('#app-form').addEventListener('submit', saveApp);

    $('#toggle-secret').addEventListener('click', () => {
      const input = $('#app-client-secret');
      setSecretVisibility(input.type === 'password');
    });

    $('#copy-client-id').addEventListener('click', () => {
      copyValue($('#app-client-id').value, 'Client ID');
    });

    $('#copy-secret').addEventListener('click', () => {
      copyValue($('#app-client-secret').value, 'Client Secret');
    });

    $('#rotate-secret').addEventListener('click', () => {
      $('#app-client-secret').value = `aam_sk_${randomHex(32)}`;
      setSecretVisibility(false);
      showToast('新的 Client Secret 已生成，保存配置后生效。', 'warning');
    });

    $('#add-role-map').addEventListener('click', () => {
      syncMappingsFromDom();
      state.appMappings.push({ group: '', role: 'viewer' });
      renderRoleMappings();
      const rows = $$('#role-map-list .role-map-row');
      const last = rows[rows.length - 1];
      $('.map-group', last)?.focus();
    });

    $('#role-map-list').addEventListener('click', (event) => {
      const remove = event.target.closest('[data-remove-map]');
      if (!remove) return;
      syncMappingsFromDom();
      state.appMappings.splice(Number(remove.dataset.removeMap), 1);
      renderRoleMappings();
    });

    $('#scope-set').addEventListener('change', () => {
      if ($('#scope-set input[value="openid"]')?.checked) {
        $('#app-scope-error').hidden = true;
      }
    });

    $('#app-name').addEventListener('blur', () => {
      const value = $('#app-name').value.trim();
      const error = $('#app-name-error');
      if (!value) {
        error.textContent = '请填写应用名称，用于在审计日志中识别 Client。';
        error.hidden = false;
      } else {
        error.hidden = true;
      }
    });

    $('#app-redirects').addEventListener('blur', () => {
      const value = $('#app-redirects').value.trim();
      if (!value) return;
      const result = validateRedirects(value);
      const error = $('#app-redirects-error');
      if (!result.valid) {
        error.textContent = result.message;
        error.hidden = false;
      } else {
        error.hidden = true;
      }
    });

    $('#app-search').addEventListener('input', (event) => {
      state.appSearch = event.target.value;
      renderApps();
    });

    $('#app-status-filter').addEventListener('change', (event) => {
      state.appStatusFilter = event.target.value;
      renderApps();
    });

    $('#sync-directory').addEventListener('click', syncDirectory);

    $('#people-search').addEventListener('input', (event) => {
      state.peopleSearch = event.target.value;
      renderPeopleTable();
    });

    $('#binding-filter').addEventListener('change', (event) => {
      state.bindingFilter = event.target.value;
      renderPeopleTable();
    });

    $('#reset-people-filter').addEventListener('click', () => {
      state.peopleSearch = '';
      state.bindingFilter = 'all';
      state.deptFilter = 'all';
      $('#people-search').value = '';
      $('#binding-filter').value = 'all';
      renderDirectory();
    });

    $('#new-request-btn').addEventListener('click', openAccessDialog);
    $('#access-form').addEventListener('submit', submitAccessRequest);
    $('#sync-subject').addEventListener('click', syncSelectedSubject);

    $('#session-search').addEventListener('input', (event) => {
      state.sessionSearch = event.target.value;
      renderSessions();
    });

    $('#risk-filter').addEventListener('change', (event) => {
      state.riskFilter = event.target.value;
      renderSessions();
    });

    $('#reset-session-filter').addEventListener('click', () => {
      state.sessionSearch = '';
      state.riskFilter = 'all';
      state.highlightSessionId = null;
      $('#session-search').value = '';
      $('#risk-filter').value = 'all';
      renderSessions();
    });

    $('#log-search').addEventListener('input', (event) => {
      state.logSearch = event.target.value;
      renderLogs();
    });

    $('#refresh-audit').addEventListener('click', refreshAudit);
    $('#confirm-revoke').addEventListener('click', confirmRevoke);

    $('#login-id').addEventListener('input', () => {
      $('#credential-error').hidden = true;
    });

    $('#login-password').addEventListener('input', () => {
      $('#credential-error').hidden = true;
    });

    $('#mfa-code').addEventListener('input', () => {
      $('#mfa-error').hidden = true;
    });

    window.addEventListener('resize', () => {
      if (window.innerWidth > 1024) closeSidebar();
    });

    document.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      if (document.body.classList.contains('nav-open')) closeSidebar();
      if (!$('#notify-popover')?.hidden) closeNotify();
      if (!$('#user-popover')?.hidden) closeUserMenu();
    });

    window.setInterval(() => {
      if (expireRequests()) renderAll();
      else renderRequests();
    }, 60000);
  }

  renderAll();
  updatePolicySummary(true);
  setSSOStep(1);
  setupEventListeners();
})();
