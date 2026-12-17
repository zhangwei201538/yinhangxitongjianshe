"use strict";

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
const esc = (value) =>
  String(value).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const pad = (n) => String(n).padStart(2, "0");
const clamp = (v, min, max) => Math.min(max, Math.max(min, v));
const WEEK = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];

function timeHMS(date) {
  return pad(date.getHours()) + ":" + pad(date.getMinutes()) + ":" + pad(date.getSeconds());
}
function timeHM(date) {
  return pad(date.getHours()) + ":" + pad(date.getMinutes());
}
function nowHM() {
  return timeHM(new Date());
}
function clockSpan(ms) {
  const total = Math.floor(Math.max(0, ms) / 1000);
  return pad(Math.floor(total / 3600)) + ":" + pad(Math.floor((total % 3600) / 60)) + ":" + pad(total % 60);
}

const RANGE_META = {
  "1h": { points: 60, minutes: 60 },
  "6h": { points: 72, minutes: 360 },
  "24h": { points: 96, minutes: 1440 }
};
const RANGE_LABEL = { "1h": "近 1 小时", "6h": "近 6 小时", "24h": "近 24 小时" };

const METRICS = [
  { id: "cpu", eyebrow: "计算资源", title: "CPU 使用率", unit: "%", tone: "#A33B3C", span: 3, base: 58, vol: 18, min: 20, max: 100, note: "12 个核心系统均值" },
  { id: "qps", eyebrow: "请求吞吐", title: "交易 QPS", unit: "req/s", tone: "#1F4E79", span: 3, base: 4200, vol: 700, min: 1600, max: 7200, note: "核心交易入口合计" },
  { id: "mem", eyebrow: "JVM / 容器", title: "内存使用率", unit: "%", tone: "#2F6B4F", span: 2, base: 67, vol: 10, min: 40, max: 96, note: "堆内存水位 P90" },
  { id: "disk", eyebrow: "存储", title: "磁盘水位", unit: "%", tone: "#6E5A2E", span: 2, base: 61, vol: 5, min: 40, max: 88, note: "数据盘使用率均值" },
  { id: "p99", eyebrow: "核心链路", title: "P99 延迟", unit: "ms", tone: "#B5651D", span: 2, base: 186, vol: 34, min: 80, max: 620, note: "转账 / 支付 / 登录链路", threshold: 300 }
];

const VIEW_META = {
  dashboard: {
    eyebrow: "业务运行监控",
    title: "指标监控大盘",
    sub: "全行 12 个核心系统 · Prometheus 15 秒抓取 · 上海 / 北京双活"
  },
  logs: {
    eyebrow: "日志管理",
    title: "实时日志检索",
    sub: "近 1 小时 4.2 万条 · 按应用与级别过滤 · 支持 Trace 定位"
  },
  alerts: {
    eyebrow: "告警管理",
    title: "告警规则与渠道",
    sub: "8 条规则 · 4 个通知渠道 · 加签校验已启用"
  },
  incident: {
    eyebrow: "应急管理",
    title: "应急协同与排班",
    sub: "事件 INC-20261216-014 · P1 处置中"
  },
  wiki: {
    eyebrow: "知识管理",
    title: "复盘知识库",
    sub: "6 篇文档 · 4 篇 Postmortem · 按系统与场景检索"
  }
};

const NAV_ITEMS = [
  { id: "dashboard", label: "指标监控大盘", icon: "grid" },
  { id: "logs", label: "实时日志检索", icon: "logs" },
  { id: "alerts", label: "告警规则与渠道", icon: "alerts" },
  { id: "incident", label: "应急协同与排班", icon: "incident" },
  { id: "wiki", label: "复盘知识库", icon: "wiki" }
];

const APPS = [
  {
    id: "all", name: "全局聚合视角", code: "ALL", scope: "全行 12 个核心系统",
    factor: {},
    settings: { interval: "15s", retention: "15", logDays: "7", sample: "100%", source: "Prometheus 2.51 · 上海主" },
    ruleTargets: null
  },
  {
    id: "cbs", name: "核心账务系统", code: "CBS", scope: "账务核心 · 上海 / 北京双活",
    factor: { cpu: 1.12, qps: 0.82, mem: 1.1, disk: 0.92, p99: 1.18 },
    settings: { interval: "15s", retention: "30", logDays: "30", sample: "100%", source: "Prometheus 2.51 · 上海主" },
    ruleTargets: ["CBS"]
  },
  {
    id: "pcc", name: "统一支付网关", code: "PCC", scope: "支付清算 · 上海 / 北京双活",
    factor: { cpu: 1.05, qps: 1.18, mem: 1.02, disk: 0.95, p99: 1.35 },
    settings: { interval: "15s", retention: "30", logDays: "90", sample: "100%", source: "Prometheus 2.51 · 上海主" },
    ruleTargets: ["PCC"]
  },
  {
    id: "paas", name: "Visual PaaS Demo", code: "PAAS", scope: "PaaS 演示租户 · 单活",
    factor: { cpu: 0.62, qps: 0.42, mem: 0.72, disk: 0.7, p99: 0.55 },
    settings: { interval: "1m", retention: "7", logDays: "3", sample: "50%", source: "VictoriaMetrics · 演示集群" },
    ruleTargets: ["MB", "OPENAPI"]
  },
  {
    id: "ops", name: "AETHER-OPS", code: "OPS", scope: "运维中台 · 灰度环境",
    factor: { cpu: 0.55, qps: 0.45, mem: 0.62, disk: 0.72, p99: 0.48 },
    settings: { interval: "30s", retention: "15", logDays: "7", sample: "10%", source: "Prometheus Agent · 灰度" },
    ruleTargets: ["RISK", "MQ", "DW"]
  }
];

const RULE_THRESHOLDS = {
  r1: { value: 300, unit: "ms" },
  r2: { value: 0.5, unit: "%" },
  r3: { value: 800, unit: "ms" },
  r4: { value: 20, unit: "%" },
  r5: { value: 100000, unit: "条" },
  r6: { value: 1, unit: "%" },
  r7: { value: 10, unit: "次" },
  r8: { value: 3600, unit: "秒" }
};

const ICON = {
  grid: '<svg class="od-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3.5" y="3.5" width="7" height="7" rx="1.8"/><rect x="13.5" y="3.5" width="7" height="7" rx="1.8"/><rect x="3.5" y="13.5" width="7" height="7" rx="1.8"/><rect x="13.5" y="13.5" width="7" height="7" rx="1.8"/></svg>',
  logs: '<svg class="od-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3.5" y="4.5" width="17" height="15" rx="2.4"/><path d="M7 9l3 3-3 3M13 15h4"/></svg>',
  alerts: '<svg class="od-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M18 15H6l1.2-2.2V10a4.8 4.8 0 0 1 9.6 0v2.8L18 15Z"/><path d="M10.2 18a2 2 0 0 0 3.6 0"/></svg>',
  incident: '<svg class="od-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="2.2"/><path d="M7.8 7.8a6 6 0 0 0 0 8.4M16.2 7.8a6 6 0 0 1 0 8.4M5 5a10 10 0 0 0 0 14M19 5a10 10 0 0 1 0 14"/></svg>',
  wiki: '<svg class="od-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4.5 5.5c2-1.4 4-1.4 6.5 0v14c-2.5-1.4-4.5-1.4-6.5 0Z"/><path d="M19.5 5.5c-2-1.4-4-1.4-6.5 0v14c2.5-1.4 4.5-1.4 6.5 0Z"/></svg>',
  search: '<svg class="od-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="11" cy="11" r="6.2"/><path d="M16 16l4 4"/></svg>',
  close: '<svg class="od-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg>',
  plus: '<svg class="od-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>',
  send: '<svg class="od-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4.5 12L19 5l-4 14-3.6-6.1L4.5 12Z"/></svg>',
  check: '<svg class="od-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7"/></svg>',
  arrow: '<svg class="od-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M7 17L17 7M9 7h8v8"/></svg>',
  chat: '<svg class="od-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 12.5c0 3.6-3.6 6.5-8 6.5a9.6 9.6 0 0 1-2.8-.4L5 20l1.2-3.1A6.2 6.2 0 0 1 4 12.5C4 8.9 7.6 6 12 6s8 2.9 8 6.5Z"/></svg>',
  users: '<svg class="od-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="9" cy="8.5" r="3"/><path d="M3.5 19c0-3 2.5-5 5.5-5s5.5 2 5.5 5"/><path d="M15.5 6.2a3 3 0 0 1 0 5.6M17.5 14.4c2 .6 3.4 2.3 3.4 4.6"/></svg>',
  code: '<svg class="od-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 7l-4 5 4 5M15 7l4 5-4 5"/></svg>',
  phone: '<svg class="od-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M8.2 4.5l2 3-1.8 1.8a11 11 0 0 0 5.3 5.3l1.8-1.8 3 2v2.7c0 .9-.7 1.6-1.6 1.6C9.9 19 5 14.1 4.4 7.1c-.1-.9.6-1.6 1.5-1.6h2.3Z"/></svg>',
  refresh: '<svg class="od-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M19 12a7 7 0 1 1-2.2-5.1M19 4v4h-4"/></svg>'
};

function icon(name, size) {
  const svg = ICON[name] || "";
  return svg.replace('class="od-icon"', 'class="od-icon" style="--od-icon-size:' + (size || 18) + "px\"");
}

const state = {
  view: "dashboard",
  app: "all",
  range: "1h",
  logApp: "all",
  logLevel: "all",
  logQ: "",
  live: true,
  targetFilter: "all",
  historySeverity: "all",
  wikiTab: "docs",
  docQuery: "",
  pmQuery: "",
  docId: "doc-cbs-sop",
  pmId: "PM-2026-014",
  traceId: null,
  settings: {},
  thresholds: {}
};

const seriesCache = new Map();
const KIND_LABEL = { system: "系统", notify: "通知", human: "人工", comms: "协同" };

function appDef() {
  return APPS.find((a) => a.id === state.app) || APPS[0];
}

function settingsOf(appId) {
  if (!state.settings[appId]) {
    const def = APPS.find((a) => a.id === appId) || APPS[0];
    state.settings[appId] = Object.assign({}, def.settings);
  }
  return state.settings[appId];
}

function thresholdOf(ruleId) {
  if (!state.thresholds[ruleId]) {
    const base = RULE_THRESHOLDS[ruleId] || { value: 0, unit: "" };
    state.thresholds[ruleId] = { value: base.value, unit: base.unit };
  }
  return state.thresholds[ruleId];
}

function scopedRules() {
  const app = appDef();
  if (!app.ruleTargets) return HUB.rules;
  return HUB.rules.filter((r) => app.ruleTargets.includes(r.target));
}

function noise(seedStr, i) {
  let h = 0;
  for (let k = 0; k < seedStr.length; k++) h = (h * 31 + seedStr.charCodeAt(k)) % 9973;
  const r = Math.sin(h + i * 137.5) * 10000;
  return r - Math.floor(r) - 0.5;
}

function seriesFor(id) {
  const key = id + "|" + state.range + "|" + state.app;
  if (seriesCache.has(key)) return seriesCache.get(key);
  const def = METRICS.find((m) => m.id === id);
  const factor = appDef().factor[id] || 1;
  const rm = RANGE_META[state.range];
  const n = rm.points;
  const now = Date.now();
  const stepMs = (rm.minutes * 60000) / (n - 1);
  const values = [];
  const labels = [];
  for (let i = 0; i < n; i++) {
    const t = i / (n - 1);
    let v;
    if (id === "p99") {
      const bump = Math.exp(-Math.pow((t - 0.66) / 0.1, 2)) * 290;
      const tail = t > 0.7 ? 40 * (1 - ((t - 0.7) / 0.3) * 0.35) : 0;
      v = 186 + Math.sin(t * 9) * 12 + bump + tail + noise(id, i) * 14;
    } else if (id === "qps") {
      v = def.base + Math.sin(t * 5.4) * 420 + Math.sin(t * 14) * 180 + noise(id, i) * 240;
    } else if (id === "disk") {
      v = def.base + Math.sin(t * 3) * 4 + noise(id, i) * 3;
    } else {
      v = def.base + Math.sin(t * 5) * def.vol * 0.9 + noise(id, i) * def.vol;
    }
    values.push(clamp(v * factor, def.min, def.max));
    labels.push(timeHM(new Date(now - (n - 1 - i) * stepMs)));
  }
  const out = { values, labels };
  seriesCache.set(key, out);
  return out;
}

function fmtVal(v, def) {
  if (def.unit === "req/s") return v >= 1000 ? (v / 1000).toFixed(1) + "k" : String(Math.round(v));
  return String(Math.round(v));
}

function axisFmt(v) {
  if (v >= 10000) return (v / 1000).toFixed(0) + "k";
  if (v >= 1000) return (v / 1000).toFixed(1) + "k";
  return String(Math.round(v));
}

function pill(text, tone) {
  return '<span class="pill ' + tone + '"><span class="dot"></span>' + esc(text) + "</span>";
}

function sevTag(level) {
  return '<span class="sev ' + level.toLowerCase() + '">' + esc(level) + "</span>";
}

function activeSilence(ruleId) {
  return HUB.silences.find((s) => s.ruleId === ruleId && s.endsAt > Date.now()) || null;
}

function displayRuleState(rule) {
  if (!rule.enabled) return { label: "已停用", tone: "muted" };
  if (activeSilence(rule.id)) return { label: "静默中", tone: "warn" };
  if (rule.state === "firing") return { label: "触发中", tone: "crit" };
  return { label: "正常", tone: "ok" };
}

function renderNav() {
  const firing = HUB.rules.filter((r) => r.enabled && r.state === "firing" && !activeSilence(r.id)).length;
  const incidentOpen = HUB.incident.status !== "已恢复";
  const nav = $("#nav");
  if (!nav) return;
  nav.innerHTML = NAV_ITEMS.map((item) => {
    const active = item.id === state.view;
    let badge = "";
    if (item.id === "alerts" && firing > 0) badge = '<span class="nav-badge">' + firing + "</span>";
    if (item.id === "incident" && incidentOpen) badge = '<span class="nav-badge">1</span>';
    return (
      '<button type="button" class="tab' + (active ? " is-active" : "") + '" data-view="' + item.id + '"' +
      (active ? ' aria-current="page"' : "") + ">" +
      item.label + badge +
      "</button>"
    );
  }).join("");
}

function renderAppNav() {
  const host = $("#appNav");
  if (!host) return;
  host.innerHTML = APPS.map((a) => {
    const active = a.id === state.app;
    return (
      '<button type="button" class="app-btn' + (active ? " is-active" : "") + '" data-app="' + a.id + '"' +
      (active ? ' aria-current="true"' : "") + ">" +
      '<span class="app-name">' + a.name + "</span>" +
      '<span class="app-code">' + a.code + "</span>" +
      "</button>"
    );
  }).join("");
}

function updateChrome() {
  const meta = VIEW_META[state.view];
  if (!meta) return;
  const eyebrow = $("#viewEyebrow");
  const title = $("#viewTitle");
  const sub = $("#viewSub");
  const scope = $("#appScope");
  if (eyebrow) eyebrow.textContent = meta.eyebrow;
  if (title) title.textContent = meta.title;
  if (scope) scope.textContent = appDef().name;
  if (sub) {
    sub.textContent = state.view === "incident" && HUB.incident.status === "已恢复"
      ? "事件 INC-20261216-014 · 已恢复 · 复盘编写中"
      : meta.sub;
  }

  const pillEl = $("#incidentPill");
  if (pillEl) {
    if (HUB.incident.status === "已恢复") {
      pillEl.classList.add("is-clear");
      pillEl.innerHTML = '<span class="pill-tag clear">已恢复</span><span class="pill-text">当前无进行中事件</span>';
    } else {
      pillEl.classList.remove("is-clear");
      pillEl.innerHTML = '<span class="pill-tag crit">' + HUB.incident.severity + '</span><span class="pill-text">CBS P99 延迟突增</span>';
    }
  }
}

function renderDashboard() {
  const panel = $('.view[data-panel="dashboard"]');
  if (!panel) return;
  const avgAvail = HUB.systems.reduce((a, s) => a + s.avail, 0) / HUB.systems.length;
  const warnCount = HUB.systems.filter((s) => s.status === "warn").length;
  const incidentOpen = HUB.incident.status !== "已恢复" ? 1 : 0;
  const silenceCount = HUB.silences.length;

  panel.innerHTML = [
    '<div class="bezel band"><div class="bezel-inner band-inner">',
    '<div class="band-main">',
    '<p class="eyebrow">整链路健康度 · 生产环境</p>',
    '<div class="band-value"><span class="num">' + avgAvail.toFixed(3) + '</span><span class="unit">%</span></div>',
    '<p class="band-sub">近 15 分钟核心链路成功率 · 目标 99.950% · 当前视角：' + esc(appDef().name) + '</p>',
    '<div class="band-stats">',
    '<div class="od-stat"><span class="k">核心系统</span><span class="v">' + HUB.systems.length + '</span></div>',
    '<div class="od-stat"><span class="k">采集在线</span><span class="v">11 / 12</span></div>',
    '<div class="od-stat"><span class="k">容量预警</span><span class="v warn">' + warnCount + '</span></div>',
    '<div class="od-stat"><span class="k">进行中事件</span><span class="v ' + (incidentOpen ? "crit" : "") + '">' + incidentOpen + '</span></div>',
    "</div>",
    "</div>",
    radarSVG(),
    "</div></div>",

    '<div class="kpi-grid">',
    '<div class="bezel kpi"><div class="bezel-inner od-stat"><span class="k">核心系统可用率</span><span class="v">' + avgAvail.toFixed(3) + '<em>%</em></span><span class="n">较上周 +0.004 · 目标 99.95%</span></div></div>',
    '<div class="bezel kpi"><div class="bezel-inner od-stat"><span class="k">今日触发告警</span><span class="v">27<em>条</em></span><span class="n">P1 级 2 条 · P2 级 9 条</span></div></div>',
    '<div class="bezel kpi"><div class="bezel-inner od-stat"><span class="k">平均故障响应</span><span class="v">4<em>m</em>12<em>s</em></span><span class="n">目标 ≤ 5 分钟 · 本月中位数</span></div></div>',
    '<div class="bezel kpi"><div class="bezel-inner od-stat"><span class="k">生效中的静默</span><span class="v">' + silenceCount + '<em>个</em></span><span class="n">DW 磁盘扩容窗口</span></div></div>',
    "</div>",

    settingsPanel(),

    '<div class="panel-toolbar">',
    "<div><h2>核心指标趋势</h2><p class=\"sub\">" + esc(appDef().scope) + " · 每 15 秒抓取 · <span id=\"lastSync\">12 秒前刷新</span></p></div>",
    '<div class="segmented" role="group" aria-label="时间范围">',
    '<button type="button" data-range="1h" aria-pressed="' + (state.range === "1h") + '">1 小时</button>',
    '<button type="button" data-range="6h" aria-pressed="' + (state.range === "6h") + '">6 小时</button>',
    '<button type="button" data-range="24h" aria-pressed="' + (state.range === "24h") + '">24 小时</button>',
    "</div>",
    "</div>",
    '<div class="chart-grid" id="chartGrid"></div>',

    '<div class="grid-12 dashboard-split">',
    targetsPanel(),
    sloPanel(),
    "</div>"
  ].join("");

  renderCharts();
  bindChartHover();
}

function optionList(list, current) {
  return list.map(([v, l]) => '<option value="' + v + '"' + (v === current ? " selected" : "") + ">" + l + "</option>").join("");
}

function settingsPanel() {
  const app = appDef();
  const s = settingsOf(app.id);
  return [
    '<section class="bezel form-panel"><div class="bezel-inner">',
    '<header class="panel-head"><div><h3>采集与存储参数</h3><p>按应用维度配置 · 变更于下一采集周期生效</p></div>',
    '<span class="tag mono">' + app.code + ' · 参数表</span></header>',
    '<div class="form-grid">',
    '<label class="field"><span>应用范围</span><input type="text" value="' + esc(app.name) + '" readonly></label>',
    '<label class="field"><span>采集间隔</span><select data-setting="interval">' +
      optionList([["15s", "15 秒"], ["30s", "30 秒"], ["1m", "1 分钟"], ["5m", "5 分钟"]], s.interval) + "</select></label>",
    '<label class="field"><span>指标保留天数</span><input type="number" min="1" max="365" data-setting="retention" value="' + esc(s.retention) + '"></label>',
    '<label class="field"><span>日志保留天数</span><input type="number" min="1" max="365" data-setting="logDays" value="' + esc(s.logDays) + '"></label>',
    '<label class="field"><span>采样率</span><select data-setting="sample">' +
      optionList([["100%", "100% 全量"], ["50%", "50% 采样"], ["10%", "10% 采样"]], s.sample) + "</select></label>",
    '<label class="field"><span>数据源</span><input type="text" data-setting="source" value="' + esc(s.source) + '"></label>',
    "</div>",
    '<div class="form-actions">',
    '<button type="button" class="btn btn-primary" data-action="save-settings">保存参数</button>',
    '<button type="button" class="btn btn-ghost" data-action="reset-settings">恢复本应用默认</button>',
    '<span class="form-note">上一次变更：2026-12-10 14:20 · 变更单 CHG-20261210-021</span>',
    "</div>",
    "</div></section>"
  ].join("");
}

function radarSVG() {
  return [
    '<div class="radar" aria-hidden="true">',
    '<svg viewBox="0 0 220 220" role="presentation">',
    '<defs><radialGradient id="radarFade" cx="50%" cy="50%" r="50%">',
    '<stop offset="0%" stop-color="#A33B3C" stop-opacity=".16"/>',
    '<stop offset="100%" stop-color="#A33B3C" stop-opacity="0"/>',
    "</radialGradient></defs>",
    '<circle cx="110" cy="110" r="96" fill="rgba(163,59,60,.03)" stroke="rgba(80,80,80,.22)"/>',
    '<circle cx="110" cy="110" r="64" fill="none" stroke="rgba(80,80,80,.14)"/>',
    '<circle cx="110" cy="110" r="32" fill="none" stroke="rgba(80,80,80,.14)"/>',
    '<path d="M110 14v192M14 110h192" stroke="rgba(80,80,80,.10)"/>',
    '<g class="sweep">',
    '<path d="M110 110 L110 14 A96 96 0 0 1 178 47 Z" fill="url(#radarFade)"/>',
    '<line x1="110" y1="110" x2="110" y2="14" stroke="#A33B3C" stroke-opacity=".45"/>',
    "</g>",
    '<circle cx="152" cy="74" r="3" fill="#A33B3C"/>',
    '<circle cx="70" cy="132" r="3" fill="#A33B3C"/>',
    '<circle cx="86" cy="62" r="3" fill="#A33B3C"/>',
    '<circle cx="138" cy="150" r="3.4" fill="#B5651D"/>',
    '<circle cx="166" cy="118" r="3.4" fill="#C22F2F"/>',
    '<circle cx="110" cy="110" r="2" fill="rgba(60,60,60,.55)"/>',
    "</svg>",
    '<p class="radar-note">整链路扫描 · 每 15 秒</p>',
    "</div>"
  ].join("");
}

function renderCharts() {
  const grid = $("#chartGrid");
  if (!grid) return;
  grid.innerHTML = METRICS.map((def) => {
    const data = seriesFor(def.id);
    const last = data.values[data.values.length - 1];
    return [
      '<article class="bezel chart-card s' + def.span + '" data-chart="' + def.id + '" style="--tone:' + def.tone + '">',
      '<div class="bezel-inner">',
      '<header class="chart-head">',
      '<div class="chart-title"><p class="eyebrow">' + def.eyebrow + "</p><h3>" + def.title + "</h3></div>",
      '<div class="chart-value"><span class="num" data-chart-value="' + def.id + '">' + fmtVal(last, def) + '</span><span class="unit">' + def.unit + "</span></div>",
      "</header>",
      '<div class="chart-wrap"></div>',
      '<footer class="chart-foot"><span>' + RANGE_LABEL[state.range] + '</span><span data-chart-stats="' + def.id + '"></span></footer>',
      "</div></article>"
    ].join("");
  }).join("");
  drawAllCharts();
}

function drawAllCharts() {
  $$(".chart-card").forEach(drawChart);
}

function drawChart(card) {
  const wrap = card.querySelector(".chart-wrap");
  if (!wrap) return;
  const def = card._def || METRICS.find((m) => m.id === card.dataset.chart);
  if (!def) return;
  card._def = def;
  const w = Math.max(220, Math.floor(wrap.clientWidth));
  const h = def.id === "cpu" || def.id === "qps" ? 196 : 168;
  const data = seriesFor(def.id);
  const vals = data.values;
  const labels = data.labels;
  const padL = 38;
  const padR = 12;
  const padT = 14;
  const padB = 24;
  const iw = w - padL - padR;
  const ih = h - padT - padB;
  const X = (i) => padL + (i / (vals.length - 1)) * iw;
  const Y = (v) => padT + ih * (1 - (v - def.min) / (def.max - def.min));
  const pts = vals.map((v, i) => ({ x: X(i), y: Y(v), v, label: labels[i] }));
  const line = pts.map((p, i) => (i === 0 ? "M" : "L") + p.x.toFixed(1) + " " + p.y.toFixed(1)).join(" ");
  const baseY = padT + ih;
  const area = line + " L " + pts[pts.length - 1].x.toFixed(1) + " " + baseY + " L " + pts[0].x.toFixed(1) + " " + baseY + " Z";

  let gridMarkup = "";
  for (let k = 0; k < 4; k++) {
    const v = def.min + ((def.max - def.min) * k) / 3;
    const y = Y(v);
    gridMarkup +=
      '<line x1="' + padL + '" y1="' + y.toFixed(1) + '" x2="' + (w - padR) + '" y2="' + y.toFixed(1) +
      '" stroke="#e4e4e4" stroke-width="1"/>';
    gridMarkup +=
      '<text x="' + (padL - 8) + '" y="' + (y + 3).toFixed(1) + '" text-anchor="end" class="ax">' +
      axisFmt(v) + "</text>";
  }

  let xMarkup = "";
  [0, Math.floor((vals.length - 1) / 2), vals.length - 1].forEach((idx, order) => {
    const anchor = order === 0 ? "start" : order === 2 ? "end" : "middle";
    xMarkup +=
      '<text x="' + X(idx).toFixed(1) + '" y="' + (h - 6) + '" text-anchor="' + anchor + '" class="ax">' +
      labels[idx] + "</text>";
  });

  let thresholdMarkup = "";
  if (def.threshold != null) {
    const ty = Y(def.threshold);
    thresholdMarkup =
      '<line x1="' + padL + '" y1="' + ty.toFixed(1) + '" x2="' + (w - padR) + '" y2="' + ty.toFixed(1) +
      '" stroke="' + def.tone + '" stroke-opacity=".5" stroke-dasharray="4 4"/>' +
      '<text x="' + (w - padR) + '" y="' + (ty - 6).toFixed(1) + '" text-anchor="end" class="ax ax-warn">SLO ' +
      def.threshold + "ms</text>";
  }

  const fillId = "fill-" + def.id;
  const svg = [
    '<svg viewBox="0 0 ' + w + " " + h + '" width="100%" height="' + h + '" role="img" aria-label="' + def.title + '趋势图">',
    "<defs><linearGradient id=\"" + fillId + '" x1="0" y1="0" x2="0" y2="1">',
    '<stop offset="0%" stop-color="' + def.tone + '" stop-opacity=".20"/>',
    '<stop offset="100%" stop-color="' + def.tone + '" stop-opacity="0"/>',
    "</linearGradient></defs>",
    gridMarkup,
    thresholdMarkup,
    '<path d="' + area + '" fill="url(#' + fillId + ')"/>',
    '<path d="' + line + '" fill="none" stroke="' + def.tone + '" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round"/>',
    '<circle cx="' + pts[pts.length - 1].x.toFixed(1) + '" cy="' + pts[pts.length - 1].y.toFixed(1) + '" r="7" fill="' + def.tone + '" opacity=".16"/>',
    '<circle cx="' + pts[pts.length - 1].x.toFixed(1) + '" cy="' + pts[pts.length - 1].y.toFixed(1) + '" r="3.1" fill="' + def.tone + '"/>',
    xMarkup,
    "</svg>",
    '<div class="chart-cursor" hidden></div>',
    '<div class="chart-tip" hidden></div>'
  ].join("");

  wrap.innerHTML = svg;
  wrap._meta = { pts, w, h, def };

  const valueEl = card.querySelector("[data-chart-value]");
  if (valueEl) valueEl.textContent = fmtVal(vals[vals.length - 1], def);
  const statsEl = card.querySelector("[data-chart-stats]");
  if (statsEl) {
    const avg = vals.reduce((a, b) => a + b, 0) / vals.length;
    const peak = Math.max.apply(null, vals);
    statsEl.textContent = "均值 " + fmtVal(avg, def) + " · 峰值 " + fmtVal(peak, def);
  }
}

function bindChartHover() {
  const grid = $("#chartGrid");
  if (!grid) return;
  grid.addEventListener("pointermove", onChartMove);
  grid.addEventListener("pointerleave", hideChartTips);
}

function onChartMove(e) {
  const wrap = e.target.closest ? e.target.closest(".chart-wrap") : null;
  if (!wrap || !wrap._meta) return;
  const meta = wrap._meta;
  const rect = wrap.getBoundingClientRect();
  const x = e.clientX - rect.left;
  let idx = 0;
  let best = Infinity;
  meta.pts.forEach((p, i) => {
    const d = Math.abs(p.x - x);
    if (d < best) {
      best = d;
      idx = i;
    }
  });
  const p = meta.pts[idx];
  const cursor = wrap.querySelector(".chart-cursor");
  const tip = wrap.querySelector(".chart-tip");
  if (!cursor || !tip) return;
  cursor.hidden = false;
  tip.hidden = false;
  cursor.style.left = Math.round(p.x) + "px";
  cursor.style.top = "14px";
  cursor.style.height = Math.max(0, meta.h - 24) + "px";
  tip.style.left = clamp(p.x, 64, meta.w - 64) + "px";
  tip.innerHTML =
    '<span class="tip-v">' + esc(fmtVal(p.v, meta.def)) + " " + esc(meta.def.unit) + "</span>" +
    '<span class="tip-t">' + esc(p.label) + "</span>";
}

function hideChartTips() {
  $$(".chart-tip, .chart-cursor").forEach((el) => {
    el.hidden = true;
  });
}

function targetsPanel() {
  const shown = HUB.targets.filter((t) => state.targetFilter === "all" || t.health !== "up");
  const rows = shown.map((t) => {
    const tone = t.health === "up" ? "ok" : t.health === "down" ? "crit" : "muted";
    const label = t.health === "up" ? "正常" : t.health === "down" ? "异常" : "未知";
    return [
      "<tr>",
      "<td><div class=\"cell-main\">" + esc(t.job) + "</div><div class=\"cell-sub mono\">" + esc(t.instance) + "</div></td>",
      "<td>" + pill(label, tone) + "</td>",
      '<td class="mono">' + (t.dur == null ? "—" : t.dur + " ms") + "</td>",
      '<td class="mono-note">' + esc(t.last) + "</td>",
      "</tr>"
    ].join("");
  }).join("");

  return [
    '<section class="bezel panel targets-panel"><div class="bezel-inner">',
    '<header class="panel-head">',
    "<div><h3>Prometheus 抓取目标</h3><p>8 个作业 · 1 个抓取失败 · 1 个未知</p></div>",
    '<div class="segmented small" role="group" aria-label="目标过滤">',
    '<button type="button" data-target-filter="all" aria-pressed="' + (state.targetFilter === "all") + '">全部</button>',
    '<button type="button" data-target-filter="bad" aria-pressed="' + (state.targetFilter === "bad") + '">仅异常</button>',
    "</div>",
    "</header>",
    '<div class="table-wrap"><table class="data-table"><thead><tr><th>作业 / 实例</th><th>状态</th><th>抓取耗时</th><th>最近抓取</th></tr></thead><tbody>' +
      rows +
      "</tbody></table></div>",
    "</div></section>"
  ].join("");
}

function sloPanel() {
  const rows = HUB.systems.slice(0, 6).map((s) => {
    const tone = s.cpu > 78 ? "crit" : s.cpu > 68 ? "warn" : "ok";
    return [
      '<li class="slo-row">',
      '<div class="slo-head"><span class="slo-name">' + esc(s.name) + '</span><span class="mono-note">' + s.avail.toFixed(3) + "%</span></div>",
      '<div class="meter ' + tone + '"><i style="width:' + s.cpu + '%"></i></div>',
      '<div class="slo-foot"><span>CPU ' + s.cpu + "%</span><span>" + esc(s.lead) + " · " + esc(s.tier) + "</span></div>",
      "</li>"
    ].join("");
  }).join("");
  return [
    '<section class="bezel panel slo-panel"><div class="bezel-inner">',
    '<header class="panel-head"><div><h3>核心系统容量</h3><p>可用率与 CPU 水位 · 近 15 分钟</p></div></header>',
    '<ul class="slo-list">' + rows + "</ul>",
    "</div></section>"
  ].join("");
}

function renderLogs() {
  const panel = $('.view[data-panel="logs"]');
  if (!panel) return;
  const apps = Array.from(new Set(HUB.logs.map((l) => l.app))).sort();
  const levels = ["all", "ERROR", "WARN", "INFO"];
  panel.innerHTML = [
    '<div class="bezel log-toolbar"><div class="bezel-inner">',
    '<div class="log-filters">',
    '<label class="filter-field"><span>应用</span><select id="logApp">' +
      '<option value="all">全部应用</option>' +
      apps.map((a) => '<option value="' + a + '"' + (state.logApp === a ? " selected" : "") + ">" + a + "</option>").join("") +
      "</select></label>",
    '<div class="filter-field"><span>级别</span><div class="chips">' +
      levels.map((lv) => '<button type="button" class="chip" data-level="' + lv + '" aria-pressed="' + (state.logLevel === lv) + '">' + (lv === "all" ? "全部" : lv) + "</button>").join("") +
      "</div></div>",
    '<label class="filter-field grow"><span>关键字</span><input id="logSearch" type="search" placeholder="搜索日志内容或 Trace ID" value="' + esc(state.logQ) + '"></label>',
    "</div>",
    '<div class="log-toolbar-foot">',
    '<button type="button" class="btn btn-ghost" data-action="toggle-live" aria-pressed="' + state.live + '">' +
      '<span class="dot ' + (state.live ? "ok" : "muted") + '"></span>' + (state.live ? "实时接入中" : "已暂停") + "</button>",
    '<button type="button" class="btn btn-ghost" data-action="clear-log-filters">清空筛选</button>',
    '<p class="log-count" id="logCount"></p>',
    "</div>",
    "</div></div>",
    '<div class="bezel log-panel"><div class="bezel-inner">',
    '<div class="log-head"><span>时间</span><span>级别</span><span>应用</span><span>内容</span><span>Trace</span></div>',
    '<div class="log-list" id="logList" aria-label="日志流"></div>',
    "</div></div>"
  ].join("");
  renderLogList();
  const list = $("#logList");
  if (list) list.scrollTop = list.scrollHeight;
}

function visibleLogs() {
  const q = state.logQ.toLowerCase();
  return HUB.logs.filter((l) => {
    if (state.logApp !== "all" && l.app !== state.logApp) return false;
    if (state.logLevel !== "all" && l.level !== state.logLevel) return false;
    if (q && !(l.msg.toLowerCase().includes(q) || l.app.includes(q) || (l.trace || "").includes(q))) return false;
    return true;
  });
}

function logRowHTML(l) {
  const trace = l.trace ? l.trace.slice(0, 6) + "…" + l.trace.slice(-4) : "—";
  return [
    '<button type="button" class="log-row" data-log-id="' + l.id + '"' + (l.trace ? "" : ' data-notrace="1"') + ">",
    '<span class="log-time">' + timeHMS(l.ts) + "</span>",
    '<span class="log-level lv-' + l.level.toLowerCase() + '">' + l.level + "</span>",
    '<span class="log-app">' + esc(l.app) + "</span>",
    '<span class="log-msg od-truncate">' + esc(l.msg) + "</span>",
    '<span class="log-trace">' + trace + "</span>",
    "</button>"
  ].join("");
}

function renderLogList() {
  const list = $("#logList");
  if (!list) return;
  const rows = visibleLogs();
  if (!rows.length) {
    list.innerHTML = '<div class="log-empty"><strong>没有匹配的日志</strong><p>调整应用、级别或关键字，或点击「清空筛选」恢复全部日志。</p></div>';
  } else {
    list.innerHTML = rows.map(logRowHTML).join("");
  }
  const count = $("#logCount");
  if (count) {
    const errs = rows.filter((r) => r.level === "ERROR").length;
    count.textContent = "当前 " + rows.length + " 条 · ERROR " + errs + " 条 · 采样 100%";
  }
}

function toggleLive(trigger) {
  state.live = !state.live;
  renderLogs();
  const btn = $('[data-action="toggle-live"]');
  if (btn) btn.focus();
  toast(state.live ? "已恢复实时日志接入" : "日志流已暂停，可继续检索历史", state.live ? "ok" : "warn");
}

function liveLogTick() {
  if (!state.live || state.view !== "logs") return;
  const tpl = HUB.liveTemplates[Math.floor(Math.random() * HUB.liveTemplates.length)];
  const stamp = new Date();
  const entry = {
    id: "live-" + stamp.getTime(),
    ts: stamp,
    level: tpl[0],
    app: tpl[1],
    msg: tpl[2].replace("{id}", String(100 + Math.floor(Math.random() * 900))).replace("{ms}", String(90 + Math.floor(Math.random() * 700))),
    trace: null
  };
  HUB.logs.push(entry);
  if (HUB.logs.length > 160) HUB.logs.shift();
  if (!visibleLogs().some((l) => l.id === entry.id)) return;
  const list = $("#logList");
  if (!list) return;
  const empty = list.querySelector(".log-empty");
  if (empty) list.innerHTML = "";
  const nearBottom = list.scrollHeight - list.scrollTop - list.clientHeight < 90;
  list.insertAdjacentHTML("beforeend", logRowHTML(entry));
  while (list.children.length > 200) list.removeChild(list.firstElementChild);
  if (nearBottom) list.scrollTop = list.scrollHeight;
  renderLogListCount();
}

function renderLogListCount() {
  const count = $("#logCount");
  if (!count) return;
  const rows = visibleLogs();
  const errs = rows.filter((r) => r.level === "ERROR").length;
  count.textContent = "当前 " + rows.length + " 条 · ERROR " + errs + " 条 · 采样 100%";
}

function openTrace(id, trigger) {
  const tr = HUB.traces[id];
  if (!tr) return;
  state.traceId = id;
  const body = $("#traceBody");
  const title = $("#traceTitle");
  if (title) title.textContent = tr.root;
  if (!body) return;
  const statusText = tr.status === "ok" ? "正常" : tr.status === "warn" ? "偏慢" : "超时";
  const spans = tr.spans.map((s) => {
    const left = (s.start / tr.total) * 100;
    const width = Math.max(1.5, (s.dur / tr.total) * 100);
    return [
      '<div class="wf-row">',
      '<div class="wf-name" style="padding-left:' + s.depth * 14 + 'px"><span>' + esc(s.name) + '</span><small>' + esc(s.svc) + "</small></div>",
      '<div class="wf-track"><span class="wf-bar ' + s.status + '" style="left:' + left.toFixed(2) + "%;width:" + width.toFixed(2) + '%"></span></div>',
      '<div class="wf-dur mono">' + s.dur + " ms</div>",
      "</div>"
    ].join("");
  }).join("");

  body.innerHTML = [
    '<div class="trace-summary">',
    '<div class="ts-item"><span class="k">Trace ID</span><span class="v mono">' + tr.id + "</span></div>",
    '<div class="ts-item"><span class="k">总耗时</span><span class="v mono">' + tr.total + " ms</span></div>",
    '<div class="ts-item"><span class="k">状态</span><span class="v">' + pill(statusText, tr.status === "ok" ? "ok" : tr.status === "warn" ? "warn" : "crit") + "</span></div>",
    '<div class="ts-item"><span class="k">入口服务</span><span class="v mono">' + esc(tr.service) + "</span></div>",
    '<div class="ts-item"><span class="k">开始时间</span><span class="v mono">' + esc(tr.start) + "</span></div>",
    "</div>",
    '<div class="wf-head"><span>Span 名称</span><span>时间轴</span><span>耗时</span></div>',
    '<div class="waterfall">' + spans + "</div>",
    '<div class="drawer-actions">',
    '<button type="button" class="btn btn-ghost" data-action="trace-filter" data-id="' + tr.id + '">按该 Trace 过滤日志</button>',
    '<button type="button" class="btn" data-close="traceDialog">关闭</button>',
    "</div>"
  ].join("");

  const dlg = $("#traceDialog");
  if (dlg && !dlg.open) {
    dlg._trigger = trigger || document.activeElement;
    dlg.showModal();
    const closeBtn = dlg.querySelector("[data-close]");
    if (closeBtn) closeBtn.focus();
  }
}

function renderAlerts() {
  const panel = $('.view[data-panel="alerts"]');
  if (!panel) return;
  const firing = HUB.rules.filter((r) => r.enabled && r.state === "firing" && !activeSilence(r.id)).length;
  const silenced = HUB.silences.length;
  const total = HUB.rules.length;

  panel.innerHTML = [
    '<div class="stat-row">',
    miniStat("触发中规则", firing, "其中 P1 级 2 条", firing ? "crit" : "ok"),
    miniStat("生效静默", silenced, "到期后自动解除", "warn"),
    miniStat("规则总数", total, "1 条规则处于停用", "idle"),
    miniStat("今日通知送达", 38, "钉钉 / 企微 / Webhook", "ok"),
    "</div>",

    thresholdPanel(),

    '<div class="bezel rules-panel"><div class="bezel-inner">',
    '<header class="panel-head"><div><h3>告警规则（全量视图）</h3><p>PromQL 表达式 · 持续时长 · 分级与通知渠道</p></div>',
    '<span class="tag">每 15 秒评估</span></header>',
    '<div class="table-wrap"><table class="data-table rules-table"><thead><tr><th>规则 / 表达式</th><th>级别</th><th>状态</th><th>渠道</th><th>静默 / 最近触发</th><th class="ta-right">启用</th></tr></thead><tbody>',
    HUB.rules.map(ruleRow).join(""),
    "</tbody></table></div>",
    "</div></div>",

    '<div class="grid-12 alerts-split">',
    '<section class="bezel channels-panel col-7"><div class="bezel-inner">',
    '<header class="panel-head"><div><h3>通知渠道</h3><p>钉钉 / 企微加签 · Webhook 签名 · 短信仅 P0</p></div></header>',
    '<div class="channel-grid">' + HUB.channels.map(channelCard).join("") + "</div>",
    channelSignPanel(),
    "</div></section>",
    silencesPanel(),
    "</div>",

    '<div class="bezel history-panel"><div class="bezel-inner">',
    '<header class="panel-head"><div><h3>触发历史</h3><p>最近 24 小时 · 共 7 条记录</p></div>',
    '<div class="chips">' + ["all", "P1", "P2", "P3"].map((s) =>
      '<button type="button" class="chip" data-history-severity="' + s + '" aria-pressed="' + (state.historySeverity === s) + '">' + (s === "all" ? "全部" : s) + "</button>"
    ).join("") + "</div></header>",
    historyTable(),
    "</div></div>"
  ].join("");
}

function thresholdPanel() {
  const rules = scopedRules();
  const app = appDef();
  const rows = rules.map((r) => {
    const th = thresholdOf(r.id);
    return [
      "<tr>",
      '<td class="cell-main">' + esc(r.name) + "</td>",
      "<td>" + sevTag(r.severity) + "</td>",
      '<td><input class="param-input" type="number" step="any" min="0" data-threshold-id="' + r.id + '" value="' + th.value + '" aria-label="' + esc(r.name) + '阈值"></td>',
      '<td class="mono-note">' + esc(th.unit) + "</td>",
      '<td><select class="param-select" data-hold-id="' + r.id + '">' +
        optionList([["1m", "1 分钟"], ["2m", "2 分钟"], ["3m", "3 分钟"], ["5m", "5 分钟"], ["10m", "10 分钟"], ["15m", "15 分钟"]], r.hold) +
        "</select></td>",
      '<td class="rule-ch">' + r.channels.map((c) => '<span class="tag">' + c + "</span>").join("") + "</td>",
      "</tr>"
    ].join("");
  }).join("");

  return [
    '<section class="bezel form-panel"><div class="bezel-inner">',
    '<header class="panel-head"><div><h3>告警阈值参数</h3><p>' + esc(app.name) + ' · 共 ' + rules.length + ' 条关联规则 · 保存后于下一评估周期生效</p></div>',
    '<span class="tag">PromQL 判定阈值</span></header>',
    '<div class="table-wrap"><table class="data-table param-table"><thead><tr><th>规则名称</th><th>级别</th><th>阈值</th><th>单位</th><th>持续时长</th><th>通知渠道</th></tr></thead><tbody>',
    rows,
    "</tbody></table></div>",
    '<div class="form-actions">',
    '<button type="button" class="btn btn-primary" data-action="save-thresholds">保存阈值</button>',
    '<span class="form-note">P1 及以上规则的阈值变更需值班经理复核</span>',
    "</div>",
    "</div></section>"
  ].join("");
}

function channelSignPanel() {
  const chans = ["dingtalk", "wecom"].map((id) => HUB.channels.find((c) => c.id === id)).filter(Boolean);
  const fields = chans.map((ch) => [
    '<label class="field"><span>' + esc(ch.name) + ' Webhook 地址</span>' +
      '<input type="url" data-sign-target="' + ch.id + '" value="' + esc(ch.target) + '" aria-label="' + esc(ch.name) + 'Webhook 地址"></label>',
    '<label class="field"><span>加签密钥</span>' +
      '<input type="text" data-sign-secret="' + ch.id + '" value="' + esc(ch.secret) + '" aria-label="' + esc(ch.name) + '加签密钥"></label>'
  ].join("")).join("");

  return [
    '<div class="channel-sign">',
    "<h4>加签配置</h4>",
    '<div class="form-grid two">' + fields + "</div>",
    '<div class="form-actions">',
    '<button type="button" class="btn btn-primary btn-small" data-action="save-channels">保存加签配置</button>',
    '<span class="form-note">密钥修改后立即生效，并在审计日志中留痕</span>',
    "</div>",
    "</div>"
  ].join("");
}

function miniStat(label, value, note, tone) {
  return [
    '<div class="bezel mini-stat"><div class="bezel-inner od-stat">',
    '<span class="k">' + label + "</span>",
    '<span class="v ' + (tone === "crit" ? "crit" : tone === "warn" ? "warn" : "") + '">' + value + "</span>",
    '<span class="n">' + note + "</span>",
    "</div></div>"
  ].join("");
}

function ruleRow(rule) {
  const st = displayRuleState(rule);
  const sil = activeSilence(rule.id);
  const info = sil ? "静默至 " + timeHM(new Date(sil.endsAt)) : rule.last;
  return [
    '<tr class="' + (rule.enabled ? "" : "is-off") + '">',
    '<td class="rule-cell"><div class="cell-main">' + esc(rule.name) + '</div><code class="rule-expr od-truncate" title="' + esc(rule.expr) + '">' + esc(rule.expr) + "</code></td>",
    "<td>" + sevTag(rule.severity) + "</td>",
    "<td>" + pill(st.label, st.tone) + "</td>",
    '<td class="rule-ch">' + rule.channels.map((c) => '<span class="tag">' + c + "</span>").join("") + "</td>",
    '<td class="mono-note">' + esc(info) + ' · 持续 ' + rule.hold + "</td>",
    '<td class="ta-right"><button type="button" class="switch" role="switch" aria-checked="' + rule.enabled +
      '" aria-label="启用规则 ' + esc(rule.name) + '" data-action="toggle-rule" data-id="' + rule.id + '"></button></td>',
    "</tr>"
  ].join("");
}

function channelCard(ch) {
  const ico = ch.id === "dingtalk" ? "chat" : ch.id === "wecom" ? "users" : ch.id === "webhook" ? "code" : "phone";
  return [
    '<article class="channel-card' + (ch.enabled ? "" : " is-off") + '">',
    '<header class="channel-top">',
    '<span class="channel-icon">' + icon(ico, 18) + "</span>",
    '<div class="channel-name"><h4>' + esc(ch.name) + "</h4><p>" + esc(ch.type) + "</p></div>",
    pill(ch.enabled ? "已启用" : "已停用", ch.enabled ? "ok" : "muted"),
    "</header>",
    '<dl class="channel-meta">',
    "<div><dt>目标</dt><dd>" + esc(ch.target) + "</dd></div>",
    '<div><dt>签名</dt><dd class="secret">' + esc(ch.secret) + "</dd></div>",
    "<div><dt>今日送达</dt><dd>" + ch.sends + " 条</dd></div>",
    "</dl>",
    '<footer class="channel-foot">',
    '<button type="button" class="btn btn-small" data-action="test-channel" data-id="' + ch.id + '">测试发送</button>',
    '<button type="button" class="switch" role="switch" aria-checked="' + ch.enabled + '" aria-label="启用渠道 ' + esc(ch.name) +
      '" data-action="toggle-channel" data-id="' + ch.id + '"></button>',
    "</footer>",
    "</article>"
  ].join("");
}

function silencesPanel() {
  const items = HUB.silences.map((s) => {
    const rule = HUB.rules.find((r) => r.id === s.ruleId);
    return [
      '<li class="silence-item">',
      '<div class="si-head"><strong>' + esc(s.name) + "</strong>" + pill("生效中", "warn") + "</div>",
      '<p class="si-rule">规则 · ' + esc(rule ? rule.name : s.ruleId) + "</p>",
      '<p class="si-reason">' + esc(s.reason) + "</p>",
      '<div class="si-foot"><span class="mono-note" data-silence-end="' + s.endsAt + '">剩余 ' + fmtLeft(s.endsAt - Date.now()) + "</span>",
      "<span>" + esc(s.by) + "</span>",
      '<button type="button" class="link-btn" data-action="end-silence" data-id="' + s.id + '">立即结束</button></div>',
      "</li>"
    ].join("");
  }).join("");

  return [
    '<section class="bezel silences-panel col-5"><div class="bezel-inner">',
    '<header class="panel-head"><div><h3>静默窗口</h3><p>到期自动解除 · P0/P1 需审批</p></div>',
    '<button type="button" class="btn btn-small" data-action="open-silence">' + icon("plus", 14) + "新建</button></header>",
    HUB.silences.length
      ? '<ul class="silence-list">' + items + "</ul>"
      : '<div class="empty"><strong>没有生效中的静默</strong><p>变更窗口或演练期间可临时屏蔽非关键告警。</p></div>',
    "</div></section>"
  ].join("");
}

function fmtLeft(ms) {
  if (ms <= 0) return "0 分钟";
  const mins = Math.ceil(ms / 60000);
  if (mins <= 1) return "不足 1 分钟";
  if (mins >= 60) {
    const h = Math.floor(mins / 60);
    const m = mins % 60;
    return h + " 小时" + (m ? " " + m + " 分" : "");
  }
  return mins + " 分钟";
}

function historyTable() {
  const rows = HUB.history.filter((h) => state.historySeverity === "all" || h.severity === state.historySeverity);
  if (!rows.length) {
    return '<div class="empty"><strong>该级别暂无记录</strong><p>切换级别或选择「全部」查看其他告警。</p></div>';
  }
  return [
    '<div class="table-wrap"><table class="data-table"><thead><tr><th>时间</th><th>规则</th><th>级别</th><th>对象</th><th>状态</th><th>处理人</th><th>持续时间</th></tr></thead><tbody>',
    rows.map((h) => {
      const tone = h.status === "触发中" ? "crit" : h.status === "已静默" ? "warn" : "ok";
      return [
        "<tr>",
        '<td class="mono">' + esc(h.time) + "</td>",
        "<td>" + esc(h.rule) + "</td>",
        "<td>" + sevTag(h.severity) + "</td>",
        '<td class="cell-sub">' + esc(h.target) + "</td>",
        "<td>" + pill(h.status, tone) + "</td>",
        "<td>" + esc(h.owner) + "</td>",
        '<td class="mono-note">' + esc(h.duration) + "</td>",
        "</tr>"
      ].join("");
    }).join(""),
    "</tbody></table></div>"
  ].join("");
}

function renderIncident() {
  const panel = $('.view[data-panel="incident"]');
  if (!panel) return;
  const inc = HUB.incident;
  const resolved = inc.status === "已恢复";
  const acked = Boolean(inc.owner);
  const timerStart = inc.startedAt;
  const timerEnd = inc.endedAt || "";

  panel.innerHTML = [
    '<div class="grid-12 incident-grid">',
    '<article class="bezel incident-card col-8"><div class="bezel-inner">',
    '<header class="inc-head">',
    "<div>",
    '<p class="eyebrow">当前事件 · ' + esc(inc.id) + "</p>",
    '<h2 id="incidentTitle" tabindex="-1">' + esc(inc.title) + "</h2>",
    '<div class="badge-row">' + sevTag(inc.severity) + pill(inc.status, resolved ? "ok" : "crit") +
      '<span class="tag">处置指挥 ' + esc(inc.commander) + "</span>" +
      '<span class="tag">关联变更 ' + esc(inc.change) + "</span></div>",
    "</div>",
    '<div class="inc-timer"><span class="timer-label">' + (resolved ? "事件总时长" : "持续时长") + "</span>",
    '<span class="timer-value" id="incDuration" data-start="' + timerStart + '"' + (timerEnd ? ' data-end="' + timerEnd + '"' : "") + ">" +
      clockSpan((timerEnd || Date.now()) - timerStart) + "</span></div>",
    "</header>",
    '<p class="inc-summary">' + esc(inc.summary) + "</p>",
    '<dl class="inc-meta">',
    '<div><dt>影响系统</dt><dd class="chips">' + inc.systems.map((s) => '<span class="tag mono">' + s + "</span>").join("") + "</dd></div>",
    '<div><dt>影响业务</dt><dd class="chips">' + inc.impact.map((s) => '<span class="tag">' + esc(s) + "</span>").join("") + "</dd></div>",
    '<div><dt>认领人</dt><dd>' + esc(inc.owner || "未认领") + "</dd></div>",
    '<div><dt>告警来源</dt><dd class="mono-note">Prometheus · 规则「核心账务 P99 延迟」</dd></div>',
    "</dl>",
    '<div class="actions-row">',
    '<button type="button" class="btn btn-primary" data-action="ack-incident"' + (acked || resolved ? " disabled" : "") + ">认领事件" +
      (acked || resolved ? "" : '<span class="ico-wrap">' + icon("check", 13) + "</span>") + "</button>",
    '<button type="button" class="btn" data-action="escalate-incident"' + (resolved || inc.severity === "P0" ? " disabled" : "") + ">升级为 P0</button>",
    '<button type="button" class="btn btn-ghost" data-action="resolve-incident"' + (resolved ? " disabled" : "") + ">标记已恢复</button>",
    "</div>",
    "</div></article>",

    '<section class="bezel responders-panel col-4"><div class="bezel-inner">',
    '<header class="panel-head"><div><h3>响应状态</h3><p>5 人协同 · 已响应 3 人</p></div>',
    '<button type="button" class="btn btn-small" data-action="remind-pending"' + (resolved ? " disabled" : "") + ">提醒未响应</button></header>",
    '<ul class="responders">' + HUB.responders.map(responderRow).join("") + "</ul>",
    resolved
      ? '<div class="notice">事件已恢复，协同通道已归档。</div>'
      : [
        '<div class="composer">',
        '<div class="mention-chips">' + HUB.responders.map((r) => '<button type="button" class="chip" data-mention="' + esc(r.name) + '">@' + esc(r.name) + "</button>").join("") + "</div>",
        '<div class="composer-row">',
        '<label class="sr-only" for="composerInput">协同内容</label>',
        '<input id="composerInput" type="text" placeholder="输入协同信息，支持 @值班人 与 #变更单">',
        '<button type="button" class="btn btn-primary btn-icon" data-action="send-comms" aria-label="发送协同信息">' + icon("send", 16) + "</button>",
        "</div></div>"
      ].join(""),
    "</div></section>",

    '<section class="bezel timeline-panel col-7"><div class="bezel-inner">',
    '<header class="panel-head"><div><h3>故障时间线</h3><p>按时间倒序 · 已记录 7 个节点</p></div>',
    '<span class="tag mono">' + HUB.timeline.length + " 条记录</span></header>",
    '<ul class="timeline" id="timelineList">' + timelineHTML() + "</ul>",
    "</div></section>",

    '<section class="bezel oncall-panel col-5"><div class="bezel-inner">',
    '<header class="panel-head"><div><h3>本周 On-call 值班</h3><p>12 月 14 日 – 12 月 20 日 · 全天值守</p></div></header>',
    '<div class="table-wrap"><table class="data-table oncall-table"><thead><tr><th>日期</th><th>主值班</th><th>备值班</th><th>联系电话</th><th class="ta-right">调整</th></tr></thead><tbody>',
    HUB.oncall.map(oncallRow).join(""),
    "</tbody></table></div>",
    "</div></section>",

    postmortemForm(),
    "</div>"
  ].join("");
  tickTickers();
}

function postmortemForm() {
  const inc = HUB.incident;
  return [
    '<section class="bezel form-panel col-12"><div class="bezel-inner">',
    '<header class="panel-head"><div><h3>故障复盘登记</h3><p>事件恢复后 48 小时内提交 · 进入复盘库评审流程</p></div>',
    '<span class="tag mono">' + esc(inc.id) + "</span></header>",
    '<div class="form-grid">',
    '<label class="field"><span>事件编号</span><input type="text" value="' + esc(inc.id) + '" readonly></label>',
    '<label class="field"><span>根因分类</span><select id="pmCause"><option>容量不足</option><option>变更引发</option><option>依赖故障</option><option>配置错误</option></select></label>',
    '<label class="field"><span>责任团队</span><select id="pmTeam"><option>核心研发一组</option><option>支付研发组</option><option>基础架构组</option><option>渠道研发组</option></select></label>',
    '<label class="field span-2"><span>根因描述</span><textarea id="pmRoot" rows="2" placeholder="描述直接原因与根本原因，需附监控截图或变更单号"></textarea></label>',
    '<label class="field"><span>改进项（每行一条）</span><textarea id="pmAction" rows="2" placeholder="例：扩容账务库连接池 — 李维 — 12 月 24 日"></textarea></label>',
    '<label class="field"><span>评审人</span><input type="text" id="pmReviewer" value="王砚（值班经理）"></label>',
    "</div>",
    '<div class="form-actions">',
    '<button type="button" class="btn btn-primary" data-action="submit-postmortem">提交复盘草稿</button>',
    '<span class="form-note">提交后自动通知评审人，并同步至复盘知识库</span>',
    "</div>",
    "</div></section>"
  ].join("");
}

function responderRow(r) {
  const acked = r.state === "acked";
  return [
    '<li class="responder">',
    '<span class="avatar-sm">' + esc(r.name.slice(0, 1)) + "</span>",
    '<div class="responder-body"><strong>' + esc(r.name) + "</strong><small>" + esc(r.role) + " · " + esc(r.team) + "</small></div>",
    acked ? pill("已响应 " + r.at, "ok") : pill("待响应", "warn"),
    acked ? "" : '<button type="button" class="link-btn" data-action="remind-one" data-id="' + esc(r.name) + '">提醒</button>',
    "</li>"
  ].join("");
}

function timelineHTML() {
  return HUB.timeline.slice().reverse().map((e, i) => [
    '<li class="tl-item">',
    '<span class="tl-time mono">' + esc(e.t) + "</span>",
    '<span class="tl-dot ' + e.kind + '"></span>',
    '<div class="tl-body"><p class="tl-text">' + esc(e.text) + "</p>",
    '<p class="tl-meta">' + esc(e.actor) + " · " + KIND_LABEL[e.kind] + (i === 0 ? " · 最新" : "") + "</p></div>",
    "</li>"
  ].join("")).join("");
}

function oncallRow(row) {
  const today = row.day === "周三";
  return [
    '<tr class="' + (today ? "is-today" : "") + '">',
    '<td><div class="cell-main">' + esc(row.day) + '</div><div class="cell-sub mono">' + esc(row.date) + "</div></td>",
    "<td>" + esc(row.primary) + (row.changed ? ' <span class="tag">已换班</span>' : "") + "</td>",
    "<td>" + esc(row.secondary) + "</td>",
    '<td class="mono">' + esc(row.phone) + "</td>",
    '<td class="ta-right"><button type="button" class="link-btn" data-action="open-shift" data-id="' + esc(row.day) + '">换班</button></td>',
    "</tr>"
  ].join("");
}

function renderWiki() {
  const panel = $('.view[data-panel="wiki"]');
  if (!panel) return;
  const tabs = [
    '<div class="wiki-toolbar"><div class="segmented" role="group" aria-label="知识库分区">',
    '<button type="button" data-wiki-tab="docs" aria-pressed="' + (state.wikiTab === "docs") + '">知识文档</button>',
    '<button type="button" data-wiki-tab="pm" aria-pressed="' + (state.wikiTab === "pm") + '">Postmortem 复盘</button>',
    "</div>",
    '<p class="wiki-hint">' + (state.wikiTab === "docs"
      ? "共 " + HUB.docs.length + " 篇文档 · 按系统与场景检索"
      : "共 " + HUB.postmortems.length + " 篇复盘 · 改进项进度可追踪") + "</p>",
    "</div>"
  ].join("");

  if (state.wikiTab === "docs") {
    panel.innerHTML = tabs + [
      '<div class="wiki-grid">',
      '<div class="bezel doc-nav"><div class="bezel-inner">',
      '<label class="field search-field"><span>搜索文档</span>',
      '<div class="input-wrap">' + icon("search", 15) + '<input id="docSearch" type="search" placeholder="标题、标签或摘要" value="' + esc(state.docQuery) + '"></div></label>',
      '<div id="docList"></div>',
      "</div></div>",
      '<article class="bezel doc-article"><div class="bezel-inner" id="docArticle"></div></article>',
      "</div>"
    ].join("");
    renderDocList();
    renderDoc();
  } else {
    panel.innerHTML = tabs + [
      '<div class="wiki-grid pm-grid">',
      '<div class="bezel pm-nav"><div class="bezel-inner">',
      '<label class="field search-field"><span>搜索复盘</span>',
      '<div class="input-wrap">' + icon("search", 15) + '<input id="pmSearch" type="search" placeholder="标题、根因或系统" value="' + esc(state.pmQuery) + '"></div></label>',
      '<div class="pm-list" id="pmList"></div>',
      "</div></div>",
      '<article class="bezel pm-detail-panel"><div class="bezel-inner" id="pmDetail"></div></article>',
      "</div>"
    ].join("");
    renderPmList();
    renderPmDetail();
  }
}

function docMatches(doc) {
  const q = state.docQuery.toLowerCase();
  if (!q) return true;
  return (doc.title + doc.summary + doc.tags.join("")).toLowerCase().includes(q);
}

function renderDocList() {
  const host = $("#docList");
  if (!host) return;
  const groups = ["应急手册", "系统手册", "流程规范"];
  const filtered = HUB.docs.filter(docMatches);
  if (!filtered.length) {
    host.innerHTML = '<div class="empty"><strong>没有匹配的文档</strong><p>尝试更短的关键字，或清空搜索框。</p></div>';
    return;
  }
  host.innerHTML = groups.map((g) => {
    const items = filtered.filter((d) => d.group === g);
    if (!items.length) return "";
    return [
      '<div class="doc-group"><p class="doc-group-title">' + g + "</p>",
      items.map((d) => [
        '<button type="button" class="doc-item' + (d.id === state.docId ? " is-active" : "") + '" data-doc="' + d.id + '"' +
          (d.id === state.docId ? ' aria-current="true"' : "") + ">",
        "<strong>" + esc(d.title) + "</strong>",
        '<small>' + esc(d.owner) + " · " + esc(d.updated) + "</small>",
        "</button>"
      ].join("")).join(""),
      "</div>"
    ].join("");
  }).join("");
}

function renderDoc() {
  const host = $("#docArticle");
  if (!host) return;
  const doc = HUB.docs.find((d) => d.id === state.docId) || HUB.docs[0];
  if (!doc) return;
  const incidentOpen = HUB.incident.status !== "已恢复";
  host.innerHTML = [
    '<header class="doc-head">',
    '<p class="eyebrow">' + esc(doc.group) + "</p>",
    "<h2>" + esc(doc.title) + "</h2>",
    '<p class="doc-meta">' + esc(doc.owner) + " · 更新于 " + esc(doc.updated) + "</p>",
    "</header>",
    '<div class="doc-body">' + doc.body + "</div>",
    '<footer class="doc-foot">',
    '<div class="chips">' + doc.tags.map((t) => '<span class="tag">' + esc(t) + "</span>").join("") + "</div>",
    '<button type="button" class="btn btn-ghost" data-action="quote-doc" data-id="' + doc.id + '"' + (incidentOpen ? "" : " disabled") + ">引用到当前事件</button>",
    "</footer>"
  ].join("");
}

function pmMatches(pm) {
  const q = state.pmQuery.toLowerCase();
  if (!q) return true;
  return (pm.title + pm.rootCause + pm.systems.join("") + pm.id).toLowerCase().includes(q);
}

function pmProgressHTML(pm) {
  const done = pm.actions.filter((a) => a.done).length;
  const total = pm.actions.length;
  return [
    '<span class="pm-progress" data-pm-prog="' + pm.id + '">',
    '<span class="prog-head"><span class="prog-text">' + done + "/" + total + '</span><span>改进项</span></span>',
    '<span class="bar"><i style="width:' + Math.round((done / total) * 100) + '%"></i></span>',
    "</span>"
  ].join("");
}

function renderPmList() {
  const host = $("#pmList");
  if (!host) return;
  const list = HUB.postmortems.filter(pmMatches);
  if (!list.length) {
    host.innerHTML = '<div class="empty"><strong>没有匹配的复盘</strong><p>尝试系统代号或根因关键字。</p></div>';
    return;
  }
  host.innerHTML = list.map((pm) => [
    '<button type="button" class="pm-card' + (pm.id === state.pmId ? " is-active" : "") + '" data-pm="' + pm.id + '">',
    '<span class="pm-card-head"><span class="mono-note">' + esc(pm.id) + "</span>" + sevTag(pm.level) + "</span>",
    '<span class="pm-title">' + esc(pm.title) + "</span>",
    '<span class="pm-meta"><span>' + esc(pm.date) + "</span><span>" + esc(pm.duration) + "</span>" +
      pill(pm.status, pm.status === "已关闭" ? "ok" : "warn") + "</span>",
    pmProgressHTML(pm),
    "</button>"
  ].join("")).join("");
}

function renderPmDetail() {
  const host = $("#pmDetail");
  if (!host) return;
  const pm = HUB.postmortems.find((p) => p.id === state.pmId) || HUB.postmortems[0];
  if (!pm) return;
  const acts = pm.actions.map((a, i) => [
    '<label class="action-item' + (a.done ? " is-done" : "") + '">',
    '<input type="checkbox" data-pm-action="' + pm.id + ":" + i + '"' + (a.done ? " checked" : "") + ">",
    '<span class="action-text"><strong>' + esc(a.text) + "</strong><small>" + esc(a.owner) + " · 截止 " + esc(a.due) + "</small></span>",
    "</label>"
  ].join("")).join("");

  host.innerHTML = [
    '<header class="doc-head">',
    '<p class="eyebrow">' + esc(pm.id) + " · " + esc(pm.date) + "</p>",
    "<h2>" + esc(pm.title) + "</h2>",
    '<div class="badge-row">' + sevTag(pm.level) + pill(pm.status, pm.status === "已关闭" ? "ok" : "warn") +
      '<span class="tag">影响 ' + esc(pm.duration) + "</span>" +
      pm.systems.map((s) => '<span class="tag mono">' + s + "</span>").join("") + "</div>",
    "</header>",
    pmProgressHTML(pm),
    '<div class="pm-block"><h3>根因分析</h3><p>' + esc(pm.rootCause) + "</p></div>",
    '<div class="pm-block"><h3>业务影响</h3><p>' + esc(pm.impact) + "</p></div>",
    '<div class="pm-block"><h3>关键节点</h3><ul class="pm-timeline">' +
      pm.timeline.map((t) => "<li><span class=\"mono\">" + esc(t.t) + "</span><p>" + esc(t.text) + "</p></li>").join("") +
      "</ul></div>",
    '<div class="pm-block"><h3>改进项</h3><div class="pm-actions">' + acts + "</div></div>"
  ].join("");
}

function updatePmIndicators(pmId) {
  const pm = HUB.postmortems.find((p) => p.id === pmId);
  if (!pm) return;
  const done = pm.actions.filter((a) => a.done).length;
  const total = pm.actions.length;
  $$('[data-pm-prog="' + pmId + '"]').forEach((el) => {
    const text = el.querySelector(".prog-text");
    const bar = el.querySelector(".bar i");
    if (text) text.textContent = done + "/" + total;
    if (bar) bar.style.width = Math.round((done / total) * 100) + "%";
  });
}

function setView(name) {
  if (!VIEW_META[name]) return;
  state.view = name;
  $$(".view").forEach((v) => {
    v.hidden = v.dataset.panel !== name;
  });
  renderNav();
  updateChrome();
  renderCurrent();
  window.scrollTo(0, 0);
  const heading = $("#viewTitle");
  if (heading) heading.focus({ preventScroll: true });
}

function renderCurrent() {
  if (state.view === "dashboard") renderDashboard();
  else if (state.view === "logs") renderLogs();
  else if (state.view === "alerts") renderAlerts();
  else if (state.view === "incident") renderIncident();
  else if (state.view === "wiki") renderWiki();
}

function toast(message, tone) {
  const host = $("#toasts");
  if (!host) return;
  const el = document.createElement("div");
  el.className = "toast " + (tone || "ok");
  el.innerHTML = '<span class="toast-dot"></span><p>' + esc(message) + "</p>";
  host.appendChild(el);
  setTimeout(() => {
    el.classList.add("is-out");
    setTimeout(() => el.remove(), 300);
  }, 3200);
}

function openDialog(dlg, trigger) {
  if (!dlg) return;
  dlg._trigger = trigger || document.activeElement;
  if (typeof dlg.showModal === "function") {
    if (!dlg.open) dlg.showModal();
  } else {
    dlg.setAttribute("open", "");
  }
  const first = dlg.querySelector("input:not([type=hidden]), select, textarea");
  if (first) setTimeout(() => first.focus(), 60);
}

function fieldError(inputId, errorId, message) {
  const input = document.getElementById(inputId);
  const err = document.getElementById(errorId);
  if (input) input.setAttribute("aria-invalid", message ? "true" : "false");
  if (err) {
    err.textContent = message || "";
    err.hidden = !message;
  }
  if (message && input) input.focus();
}

function populateSilenceRules() {
  const sel = $("#silRule");
  if (!sel) return;
  sel.innerHTML = HUB.rules.map((r) => '<option value="' + r.id + '">' + esc(r.name) + " · " + r.severity + "</option>").join("");
}

function openSilence(trigger) {
  const form = $("#silenceForm");
  if (form) form.reset();
  populateSilenceRules();
  const dur = $("#silDuration");
  if (dur) dur.value = "60";
  fieldError("silName", "silNameErr", "");
  fieldError("silReason", "silReasonErr", "");
  openDialog($("#silenceDialog"), trigger);
}

function createSilence() {
  const nameEl = $("#silName");
  const ruleEl = $("#silRule");
  const durEl = $("#silDuration");
  const reasonEl = $("#silReason");
  if (!nameEl || !ruleEl || !durEl || !reasonEl) return;
  const name = nameEl.value.trim();
  const reason = reasonEl.value.trim();
  let firstBad = null;
  if (name.length < 2) {
    fieldError("silName", "silNameErr", "请填写至少 2 个字符的静默名称");
    firstBad = firstBad || "silName";
  } else {
    fieldError("silName", "silNameErr", "");
  }
  if (reason.length < 4) {
    fieldError("silReason", "silReasonErr", "请说明静默原因，便于复盘追溯");
    firstBad = firstBad || "silReason";
  } else {
    fieldError("silReason", "silReasonErr", "");
  }
  if (firstBad) {
    const el = document.getElementById(firstBad);
    if (el) el.focus();
    return;
  }
  const ruleId = ruleEl.value;
  const mins = Number(durEl.value);
  const rule = HUB.rules.find((r) => r.id === ruleId);
  HUB.silences = HUB.silences.filter((s) => s.ruleId !== ruleId);
  HUB.silences.push({
    id: "sil-" + Date.now(),
    name,
    ruleId,
    reason,
    by: "陈亦然",
    createdAt: Date.now(),
    endsAt: Date.now() + mins * 60000
  });
  const dlg = $("#silenceDialog");
  if (dlg) dlg.close();
  toast("静默窗口已创建：" + (rule ? rule.name : ruleId) + " · 至 " + timeHM(new Date(Date.now() + mins * 60000)));
  if (state.view === "alerts") renderAlerts();
  else if (state.view === "dashboard") renderDashboard();
  renderNav();
}

function populateShift() {
  const day = $("#shiftDay");
  const person = $("#shiftPerson");
  if (day) day.innerHTML = HUB.oncall.map((o) => '<option value="' + esc(o.day) + '">' + esc(o.day) + " · " + esc(o.date) + "</option>").join("");
  if (person) {
    const pool = ["王砚", "周珂", "陈亦然", "李维", "赵敏", "吴迪", "林默", "郑凯", "孙颖", "何川"];
    person.innerHTML = '<option value="">请选择替换人员</option>' + pool.map((p) => '<option value="' + p + '">' + p + "</option>").join("");
  }
}

function openShift(day, trigger) {
  populateShift();
  const dayEl = $("#shiftDay");
  if (dayEl) dayEl.value = day || "周三";
  const personEl = $("#shiftPerson");
  if (personEl) personEl.value = "";
  const noteEl = $("#shiftNote");
  if (noteEl) noteEl.value = "";
  fieldError("shiftPerson", "shiftErr", "");
  openDialog($("#shiftDialog"), trigger);
}

function createShift() {
  const dayEl = $("#shiftDay");
  const personEl = $("#shiftPerson");
  if (!dayEl || !personEl) return;
  const day = dayEl.value;
  const person = personEl.value;
  if (!person) {
    fieldError("shiftPerson", "shiftErr", "请选择替换的值班人员");
    return;
  }
  fieldError("shiftPerson", "shiftErr", "");
  const row = HUB.oncall.find((o) => o.day === day);
  if (!row) return;
  if (row.primary === person) {
    toast("该值班人已经在岗，无需换班", "warn");
    return;
  }
  const prev = row.primary;
  row.primary = person;
  row.changed = true;
  const noteEl = $("#shiftNote");
  const note = noteEl ? noteEl.value.trim() : "";
  const dlg = $("#shiftDialog");
  if (dlg) dlg.close();
  toast(day + " 主值班已由 " + prev + " 换为 " + person + (note ? "（备注：" + note + "）" : ""));
  if (state.view === "incident") renderIncident();
}

function addTimeline(kind, actor, text) {
  HUB.timeline.push({ t: nowHM(), kind, actor, text });
}

function saveSettings() {
  const app = appDef();
  const s = settingsOf(app.id);
  const values = {};
  $$('.view[data-panel="dashboard"] [data-setting]').forEach((el) => {
    values[el.dataset.setting] = el.value;
  });
  const retention = Number(values.retention);
  const logDays = Number(values.logDays);
  if (!Number.isFinite(retention) || retention < 1 || retention > 365) {
    toast("指标保留天数需在 1 到 365 天之间", "warn");
    return;
  }
  if (!Number.isFinite(logDays) || logDays < 1 || logDays > 365) {
    toast("日志保留天数需在 1 到 365 天之间", "warn");
    return;
  }
  Object.assign(s, values, { retention: String(retention), logDays: String(logDays) });
  toast("已保存「" + app.name + "」采集参数：间隔 " + s.interval + " · 指标保留 " + s.retention + " 天");
}

function resetSettings() {
  const app = appDef();
  state.settings[app.id] = Object.assign({}, app.settings);
  renderDashboard();
  toast("已恢复「" + app.name + "」默认采集参数");
}

function saveThresholds() {
  const app = appDef();
  $$("[data-threshold-id]").forEach((el) => {
    const id = el.dataset.thresholdId;
    const value = Number(el.value);
    if (Number.isFinite(value) && value >= 0) thresholdOf(id).value = value;
  });
  $$("[data-hold-id]").forEach((el) => {
    const rule = HUB.rules.find((r) => r.id === el.dataset.holdId);
    if (rule) rule.hold = el.value;
  });
  toast("已保存「" + app.name + "」告警阈值参数，下一评估周期生效");
}

function saveChannels() {
  $$("[data-sign-target]").forEach((el) => {
    const ch = HUB.channels.find((c) => c.id === el.dataset.signTarget);
    const value = el.value.trim();
    if (ch && value) ch.target = value;
  });
  $$("[data-sign-secret]").forEach((el) => {
    const ch = HUB.channels.find((c) => c.id === el.dataset.signSecret);
    const value = el.value.trim();
    if (ch && value) ch.secret = value;
  });
  renderAlerts();
  toast("钉钉 / 企微加签配置已保存，下一次通知生效");
}

function submitPostmortem() {
  const rootEl = $("#pmRoot");
  const actionEl = $("#pmAction");
  const causeEl = $("#pmCause");
  const teamEl = $("#pmTeam");
  const root = rootEl ? rootEl.value.trim() : "";
  if (root.length < 6) {
    toast("请填写至少 6 个字符的根因描述", "warn");
    if (rootEl) rootEl.focus();
    return;
  }
  const id = "PM-2026-015";
  if (HUB.postmortems.some((p) => p.id === id)) {
    toast("复盘草稿已存在，请到复盘知识库继续编辑", "warn");
    return;
  }
  const inc = HUB.incident;
  const d = new Date();
  const dateStr = d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate());
  const lines = (actionEl ? actionEl.value : "").split(/\n/).map((t) => t.trim()).filter(Boolean);
  const actions = lines.length
    ? lines.map((text) => ({ text, owner: "待指派", due: "待定", done: false }))
    : [{ text: "补充容量评估与扩容方案", owner: "李维", due: "12 月 24 日", done: false }];
  HUB.postmortems.unshift({
    id,
    title: inc.title + " · 复盘",
    date: dateStr,
    duration: clockSpan((inc.endedAt || Date.now()) - inc.startedAt),
    level: inc.severity,
    systems: inc.systems.slice(),
    status: "待评审",
    rootCause: "【" + (causeEl ? causeEl.value : "根因待定") + "】" + root,
    impact: inc.summary,
    timeline: HUB.timeline.slice(-4).map((t) => ({ t: t.t, text: t.text })),
    actions: actions,
    team: teamEl ? teamEl.value : ""
  });
  state.pmId = id;
  toast("复盘草稿已提交至复盘知识库，编号 " + id);
}

function sendComms() {
  if (HUB.incident.status === "已恢复") {
    toast("事件已恢复，协同通道已归档", "warn");
    return;
  }
  const input = $("#composerInput");
  if (!input) return;
  const text = input.value.trim();
  if (!text) {
    input.focus();
    toast("请输入协同内容后再发送", "warn");
    return;
  }
  addTimeline("comms", "陈亦然（我）", text);
  const list = $("#timelineList");
  if (list) list.innerHTML = timelineHTML();
  input.value = "";
  input.focus();
  toast("已同步至事件时间线与钉钉群");
}

function remindPending() {
  if (HUB.incident.status === "已恢复") return;
  const pending = HUB.responders.filter((r) => r.state !== "acked").map((r) => r.name);
  if (!pending.length) {
    toast("所有值班人已响应，无需提醒");
    return;
  }
  addTimeline("notify", "通知网关", "已向 " + pending.join("、") + " 发送钉钉响应提醒");
  const list = $("#timelineList");
  if (list) list.innerHTML = timelineHTML();
  toast("已向 " + pending.join("、") + " 发送响应提醒");
}

function tickClock() {
  const now = new Date();
  const timeEl = $("#clockTime");
  const dateEl = $("#clockDate");
  if (timeEl) timeEl.textContent = timeHMS(now);
  if (dateEl) dateEl.textContent = now.getFullYear() + "-" + pad(now.getMonth() + 1) + "-" + pad(now.getDate()) + " " + WEEK[now.getDay()];
}

function tickTickers() {
  const timer = $("#incDuration");
  if (timer) {
    const start = Number(timer.dataset.start);
    const end = timer.dataset.end ? Number(timer.dataset.end) : Date.now();
    timer.textContent = clockSpan(end - start);
  }
  let expired = false;
  if (HUB.silences.some((s) => s.endsAt <= Date.now())) {
    HUB.silences = HUB.silences.filter((s) => s.endsAt > Date.now());
    expired = true;
  }
  $$("[data-silence-end]").forEach((el) => {
    const left = Number(el.dataset.silenceEnd) - Date.now();
    el.textContent = left <= 0 ? "已结束" : "剩余 " + fmtLeft(left);
  });
  if (expired && state.view === "alerts") {
    renderAlerts();
    renderNav();
  }
}

function tickMetrics() {
  if (state.view !== "dashboard") return;
  METRICS.forEach((def) => {
    const data = seriesFor(def.id);
    const n = data.values.length;
    const jitter = (Math.random() - 0.5) * def.vol * 0.6;
    data.values[n - 1] = clamp(data.values[n - 1] + jitter, def.min, def.max);
  });
  $$(".chart-card").forEach(drawChart);
  const sync = $("#lastSync");
  if (sync) sync.textContent = "刚刚刷新";
}

function handleAction(action, id, el) {
  switch (action) {
    case "toggle-user-menu": {
      const menu = $("#userMenu");
      if (!menu) return;
      const open = menu.hidden;
      menu.hidden = !open;
      const btn = $('[data-action="toggle-user-menu"]');
      if (btn) btn.setAttribute("aria-expanded", String(open));
      break;
    }
    case "menu-item": {
      const menu = $("#userMenu");
      if (menu) menu.hidden = true;
      const btn = $('[data-action="toggle-user-menu"]');
      if (btn) btn.setAttribute("aria-expanded", "false");
      if (id === "account") toast("账户信息由统一身份平台维护，本系统仅展示");
      else if (id === "password") toast("请通过统一身份平台修改密码");
      else toast("演示环境不执行真实退出");
      break;
    }
    case "save-settings":
      saveSettings();
      break;
    case "reset-settings":
      resetSettings();
      break;
    case "save-thresholds":
      saveThresholds();
      break;
    case "save-channels":
      saveChannels();
      break;
    case "submit-postmortem":
      submitPostmortem();
      break;
    case "open-silence":
      openSilence(el);
      break;
    case "clear-log-filters":
      state.logApp = "all";
      state.logLevel = "all";
      state.logQ = "";
      renderLogs();
      toast("已清空日志筛选条件");
      break;
    case "toggle-live":
      toggleLive(el);
      break;
    case "toggle-rule": {
      const rule = HUB.rules.find((r) => r.id === id);
      if (!rule) return;
      rule.enabled = !rule.enabled;
      renderAlerts();
      renderNav();
      const next = $('[data-action="toggle-rule"][data-id="' + id + '"]');
      if (next) next.focus();
      toast("规则「" + rule.name + "」已" + (rule.enabled ? "启用" : "停用"), rule.enabled ? "ok" : "warn");
      break;
    }
    case "test-channel": {
      const ch = HUB.channels.find((c) => c.id === id);
      if (!ch) return;
      if (!ch.enabled) {
        toast("「" + ch.name + "」当前已停用，请先启用再测试", "warn");
        return;
      }
      toast("已向「" + ch.name + "」发送测试消息，签名校验通过");
      break;
    }
    case "toggle-channel": {
      const ch = HUB.channels.find((c) => c.id === id);
      if (!ch) return;
      ch.enabled = !ch.enabled;
      renderAlerts();
      const next = $('[data-action="toggle-channel"][data-id="' + id + '"]');
      if (next) next.focus();
      toast("渠道「" + ch.name + "」已" + (ch.enabled ? "启用" : "停用"), ch.enabled ? "ok" : "warn");
      break;
    }
    case "end-silence": {
      HUB.silences = HUB.silences.filter((s) => s.id !== id);
      renderAlerts();
      renderNav();
      toast("静默窗口已结束，相关规则恢复告警");
      const next = $('[data-action="open-silence"]');
      if (next) next.focus();
      break;
    }
    case "ack-incident":
      if (HUB.incident.status === "已恢复" || HUB.incident.owner) return;
      HUB.incident.owner = "陈亦然";
      addTimeline("human", "陈亦然（我）", "认领事件，接手处置并更新值班通报");
      renderIncident();
      updateChrome();
      const head = $("#incidentTitle");
      if (head) head.focus();
      toast("已认领事件，你已成为处置人");
      break;
    case "escalate-incident":
      if (HUB.incident.status === "已恢复" || HUB.incident.severity === "P0") return;
      HUB.incident.severity = "P0";
      addTimeline("human", "陈亦然（我）", "事件升级为 P0，触发电话与短信通知");
      renderIncident();
      updateChrome();
      toast("事件已升级为 P0，已触发电话与短信通知", "warn");
      break;
    case "resolve-incident":
      if (HUB.incident.status === "已恢复") return;
      openDialog($("#resolveDialog"), el);
      break;
    case "confirm-resolve": {
      HUB.incident.status = "已恢复";
      HUB.incident.endedAt = Date.now();
      addTimeline("system", "处置指挥", "确认指标恢复稳定，事件标记为已恢复");
      const dlg = $("#resolveDialog");
      if (dlg) dlg.close();
      renderIncident();
      renderNav();
      updateChrome();
      toast("事件已标记为恢复，将同步至复盘库");
      break;
    }
    case "remind-pending":
      remindPending();
      break;
    case "remind-one": {
      const person = HUB.responders.find((r) => r.name === id);
      if (!person) return;
      addTimeline("notify", "通知网关", "已向 " + person.name + " 发送钉钉响应提醒");
      const list = $("#timelineList");
      if (list) list.innerHTML = timelineHTML();
      toast("已向 " + person.name + " 发送响应提醒");
      break;
    }
    case "send-comms":
      sendComms();
      break;
    case "trace-filter":
      if (id) {
        state.logQ = id;
        const dlg = $("#traceDialog");
        if (dlg) dlg.close();
        if (state.view !== "logs") setView("logs");
        const search = $("#logSearch");
        if (search) search.value = id;
        renderLogList();
        toast("已按 Trace " + id.slice(0, 8) + " 过滤日志");
      }
      break;
    case "quote-doc": {
      const doc = HUB.docs.find((d) => d.id === id);
      if (!doc) return;
      if (HUB.incident.status === "已恢复") {
        toast("事件已恢复，无法再引用文档", "warn");
        return;
      }
      addTimeline("comms", "陈亦然（我）", "引用知识库文档《" + doc.title + "》作为处置依据");
      toast("《" + doc.title + "》已引用到事件时间线");
      break;
    }
    case "open-shift":
      openShift(id, el);
      break;
    case "confirm-shift":
      createShift();
      break;
    case "create-silence":
      createSilence();
      break;
    default:
      break;
  }
}

function bindEvents() {
  document.addEventListener("click", (e) => {
    const t = e.target;
    if (!t.closest(".user-box")) {
      const menu = $("#userMenu");
      if (menu && !menu.hidden) {
        menu.hidden = true;
        const ub = $('[data-action="toggle-user-menu"]');
        if (ub) ub.setAttribute("aria-expanded", "false");
      }
    }
    const navBtn = t.closest("#nav [data-view]");
    if (navBtn) {
      setView(navBtn.dataset.view);
      return;
    }
    const appBtn = t.closest("[data-app]");
    if (appBtn) {
      if (state.app === appBtn.dataset.app) return;
      state.app = appBtn.dataset.app;
      renderAppNav();
      updateChrome();
      renderCurrent();
      toast("已切换至「" + appDef().name + "」监控与告警参数");
      return;
    }
    const goto = t.closest("[data-goto]");
    if (goto) {
      setView(goto.dataset.goto);
      return;
    }
    const closeBtn = t.closest("[data-close]");
    if (closeBtn) {
      const dlg = document.getElementById(closeBtn.dataset.close);
      if (dlg) dlg.close();
      return;
    }
    const rangeBtn = t.closest("[data-range]");
    if (rangeBtn) {
      state.range = rangeBtn.dataset.range;
      renderDashboard();
      const btn = $('[data-range="' + state.range + '"]');
      if (btn) btn.focus();
      return;
    }
    const levelBtn = t.closest("[data-level]");
    if (levelBtn) {
      state.logLevel = levelBtn.dataset.level;
      $$("[data-level]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.level === state.logLevel)));
      renderLogList();
      return;
    }
    const targetBtn = t.closest("[data-target-filter]");
    if (targetBtn) {
      state.targetFilter = targetBtn.dataset.targetFilter;
      const parent = targetBtn.closest(".targets-panel");
      if (parent) parent.outerHTML = targetsPanel();
      return;
    }
    const histBtn = t.closest("[data-history-severity]");
    if (histBtn) {
      state.historySeverity = histBtn.dataset.historySeverity;
      renderAlerts();
      const btn = $('[data-history-severity="' + state.historySeverity + '"]');
      if (btn) btn.focus();
      return;
    }
    const wikiTab = t.closest("[data-wiki-tab]");
    if (wikiTab) {
      state.wikiTab = wikiTab.dataset.wikiTab;
      renderWiki();
      const btn = $('[data-wiki-tab="' + state.wikiTab + '"]');
      if (btn) btn.focus();
      return;
    }
    const docBtn = t.closest("[data-doc]");
    if (docBtn) {
      state.docId = docBtn.dataset.doc;
      renderDocList();
      renderDoc();
      const next = $('[data-doc="' + state.docId + '"]');
      if (next) next.focus();
      return;
    }
    const pmBtn = t.closest("[data-pm]");
    if (pmBtn) {
      state.pmId = pmBtn.dataset.pm;
      renderPmList();
      renderPmDetail();
      const next = $('[data-pm="' + state.pmId + '"]');
      if (next) next.focus();
      return;
    }
    const logRow = t.closest("[data-log-id]");
    if (logRow) {
      const log = HUB.logs.find((l) => l.id === logRow.dataset.logId);
      if (logRow.dataset.notrace === "1" || !log || !log.trace) {
        toast("该日志没有关联 Trace，可尝试筛选 ERROR 级别", "warn");
        return;
      }
      openTrace(log.trace, logRow);
      return;
    }
    const mention = t.closest("[data-mention]");
    if (mention) {
      const input = $("#composerInput");
      if (input) {
        const name = "@" + mention.dataset.mention + " ";
        input.value = input.value + (input.value ? " " : "") + name;
        input.focus();
      }
      return;
    }
    const act = t.closest("[data-action]");
    if (act) {
      handleAction(act.dataset.action, act.dataset.id, act);
    }
  });

  document.addEventListener("input", (e) => {
    if (e.target.id === "logSearch") {
      state.logQ = e.target.value.trim();
      renderLogList();
    } else if (e.target.id === "docSearch") {
      state.docQuery = e.target.value.trim();
      renderDocList();
    } else if (e.target.id === "pmSearch") {
      state.pmQuery = e.target.value.trim();
      renderPmList();
    }
  });

  document.addEventListener("change", (e) => {
    if (e.target.id === "logApp") {
      state.logApp = e.target.value;
      renderLogList();
    }
    if (e.target.matches("[data-pm-action]")) {
      const parts = e.target.dataset.pmAction.split(":");
      const pm = HUB.postmortems.find((p) => p.id === parts[0]);
      const idx = Number(parts[1]);
      if (pm && pm.actions[idx]) {
        pm.actions[idx].done = e.target.checked;
        const label = e.target.closest(".action-item");
        if (label) label.classList.toggle("is-done", e.target.checked);
        updatePmIndicators(pm.id);
      }
    }
  });

  document.addEventListener("keydown", (e) => {
    if (e.target.id === "composerInput" && e.key === "Enter") {
      e.preventDefault();
      sendComms();
    }
    if (e.key === "Enter" && $("#silenceDialog") && $("#silenceDialog").open && e.target.tagName !== "TEXTAREA" && e.target.tagName !== "BUTTON") {
      e.preventDefault();
      createSilence();
    }
    if (e.key === "Enter" && $("#shiftDialog") && $("#shiftDialog").open && e.target.tagName !== "TEXTAREA" && e.target.tagName !== "BUTTON") {
      e.preventDefault();
      createShift();
    }
  });

  ["traceDialog", "silenceDialog", "shiftDialog", "resolveDialog"].forEach((id) => {
    const dlg = document.getElementById(id);
    if (!dlg) return;
    if (!dlg.dataset.fallback) dlg.dataset.fallback = "viewTitle";
    dlg.addEventListener("click", (e) => {
      if (e.target === dlg) dlg.close();
    });
    dlg.addEventListener("close", () => {
      const trigger = dlg._trigger;
      if (trigger && document.contains(trigger) && !trigger.hasAttribute("disabled")) {
        trigger.focus();
        return;
      }
      const fallback = dlg.dataset.fallback ? document.getElementById(dlg.dataset.fallback) : null;
      if (fallback) fallback.focus();
    });
  });

  window.addEventListener("resize", () => {
    clearTimeout(window._chartResize);
    window._chartResize = setTimeout(() => {
      if (state.view === "dashboard") drawAllCharts();
    }, 140);
  });
}

function init() {
  renderNav();
  renderAppNav();
  updateChrome();
  tickClock();
  renderDashboard();
  bindEvents();
  setInterval(tickClock, 1000);
  setInterval(tickTickers, 1000);
  setInterval(tickMetrics, 9000);
  setInterval(liveLogTick, 3400);
}

init();
