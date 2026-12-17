(function () {
  'use strict';

  /* ───────────────────────── helpers ───────────────────────── */
  function $(sel, root) { return (root || document).querySelector(sel); }
  function $$(sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); }

  function esc(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, function (ch) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch];
    });
  }

  function pad2(n) { return n < 10 ? '0' + n : String(n); }

  function nowTime() {
    var d = new Date();
    return pad2(d.getHours()) + ':' + pad2(d.getMinutes()) + ':' + pad2(d.getSeconds());
  }

  function nowStamp() {
    var d = new Date();
    return pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()) + ' ' + pad2(d.getHours()) + ':' + pad2(d.getMinutes());
  }

  function hashCode(str) {
    var h = 2166136261;
    for (var i = 0; i < str.length; i += 1) {
      h ^= str.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    return h >>> 0;
  }

  function pseudoDigest(seed) {
    var s = hashCode(seed);
    var out = '';
    for (var i = 0; i < 64; i += 1) {
      s = (Math.imul(s, 1664525) + 1013904223) >>> 0;
      out += ((s >>> 24) & 0xf).toString(16);
    }
    return 'sha256:' + out;
  }

  function shortDigest(digest) {
    return digest.replace('sha256:', '').slice(0, 12) + '…';
  }

  function toast(message, tone) {
    var host = $('#toastHost');
    if (!host) return;
    var el = document.createElement('div');
    el.className = 'toast toast-' + (tone || 'info');
    var dot = document.createElement('i');
    dot.className = 'dot';
    dot.setAttribute('aria-hidden', 'true');
    var text = document.createElement('span');
    text.textContent = message;
    el.appendChild(dot);
    el.appendChild(text);
    host.appendChild(el);
    window.setTimeout(function () {
      el.classList.add('is-out');
      window.setTimeout(function () { if (el.parentNode) el.parentNode.removeChild(el); }, 220);
    }, 3800);
  }

  function copyText(text, okMessage) {
    var fallback = function () {
      var area = document.createElement('textarea');
      area.value = text;
      area.setAttribute('readonly', '');
      area.style.position = 'fixed';
      area.style.top = '-1000px';
      area.style.opacity = '0';
      document.body.appendChild(area);
      area.select();
      var done = false;
      try { done = document.execCommand('copy'); } catch (err) { done = false; }
      document.body.removeChild(area);
      toast(done ? okMessage : '当前预览环境禁止写入剪贴板，请手动选择文本复制。', done ? 'ok' : 'warn');
    };
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(function () { toast(okMessage, 'ok'); }, fallback);
    } else {
      fallback();
    }
  }

  /* ───────────────────────── data ───────────────────────── */
  var APPS = [
    {
      id: 'pay-gateway', name: '统一支付网关', slug: 'pay-gateway',
      cmdb: 'CI-APP-10231', tier: 'Tier1', team: '支付平台组', owner: '陈屿',
      repo: 'gitea.bank.internal/core/pay-gateway',
      domain: 'pay-gw.bank.internal',
      coolify: 'coolify.bank.internal/apps/pay-gw',
      stack: ['Java 21', 'Spring Boot 3.2', 'PostgreSQL 15', 'Redis 7'],
      runtime: 'OpenJDK 21.0.4（基线 2026-05）',
      db: 'PostgreSQL 15 主备集群', cache: 'Redis 7 哨兵集群',
      instances: 12, health: 'ok', deploy: '2026-06-12 22:14',
      errorRate: '0.02%', p95: '118 ms', releases24h: 3
    },
    {
      id: 'loan-approval', name: '信贷审批引擎', slug: 'loan-approval',
      cmdb: 'CI-APP-10288', tier: 'Tier1', team: '信贷科技组', owner: '林薇',
      repo: 'gitea.bank.internal/credit/loan-approval',
      domain: 'loan-approval.bank.internal',
      coolify: 'coolify.bank.internal/apps/loan-approval',
      stack: ['Java 21', 'Spring Boot 3.1', 'Oracle 19c', 'Kafka 3.6'],
      runtime: 'OpenJDK 21.0.4（基线 2026-05）',
      db: 'Oracle 19c 双活集群', cache: 'Redis 7 哨兵集群',
      instances: 8, health: 'ok', deploy: '2026-06-11 20:36',
      errorRate: '0.05%', p95: '146 ms', releases24h: 1
    },
    {
      id: 'fraud-detect', name: '实时反欺诈决策', slug: 'fraud-detect',
      cmdb: 'CI-APP-10302', tier: 'Tier1', team: '风控平台组', owner: '周衍',
      repo: 'gitea.bank.internal/risk/fraud-detect',
      domain: 'fraud-detect.bank.internal',
      coolify: 'coolify.bank.internal/apps/fraud-detect',
      stack: ['Go 1.22', 'Kafka 3.6', 'Redis 7', 'Flink 1.19'],
      runtime: 'Go 1.22.5（静态编译）',
      db: 'ClickHouse 24.3 集群', cache: 'Redis 7 集群模式',
      instances: 16, health: 'warn', deploy: '2026-06-13 19:02',
      errorRate: '0.31%', p95: '64 ms', releases24h: 4
    },
    {
      id: 'settlement', name: '日终清算批处理', slug: 'settlement',
      cmdb: 'CI-APP-10176', tier: 'Tier2', team: '核心系统组', owner: '黄敏',
      repo: 'gitea.bank.internal/core/settlement',
      domain: 'settlement.bank.internal',
      coolify: 'coolify.bank.internal/apps/settlement',
      stack: ['Java 17', 'Spring Batch 5', 'Oracle 19c', 'Kafka 3.6'],
      runtime: 'OpenJDK 17.0.12（基线 2026-04）',
      db: 'Oracle 19c 单主多备', cache: 'Redis 7 主从',
      instances: 4, health: 'ok', deploy: '2026-06-12 23:40',
      errorRate: '0.01%', p95: '—', releases24h: 2
    },
    {
      id: 'mobile-gateway', name: '移动端接入网关', slug: 'mobile-gateway',
      cmdb: 'CI-APP-10415', tier: 'Tier2', team: '渠道研发组', owner: '苏航',
      repo: 'gitea.bank.internal/channel/mobile-gateway',
      domain: 'm-gw.bank.internal',
      coolify: 'coolify.bank.internal/apps/m-gw',
      stack: ['Node 20', 'Nginx 1.26', 'Redis 7'],
      runtime: 'Node.js 20.16.0（基线 2026-05）',
      db: '无（调用下游服务）', cache: 'Redis 7 哨兵集群',
      instances: 6, health: 'ok', deploy: '2026-06-10 11:28',
      errorRate: '0.09%', p95: '42 ms', releases24h: 1
    },
    {
      id: 'report-center', name: '监管报送中心', slug: 'report-center',
      cmdb: 'CI-APP-10360', tier: 'Tier3', team: '数据治理组', owner: '何敬',
      repo: 'gitea.bank.internal/data/report-center',
      domain: 'report.bank.internal',
      coolify: 'coolify.bank.internal/apps/report-center',
      stack: ['Python 3.11', 'ClickHouse 24.3', 'Redis 7'],
      runtime: 'Python 3.11.9（venv 基线）',
      db: 'ClickHouse 24.3 集群', cache: 'Redis 7 主从',
      instances: 3, health: 'ok', deploy: '2026-06-08 16:12',
      errorRate: '0.00%', p95: '320 ms', releases24h: 0
    }
  ];

  var BRANCHES = [
    { name: 'main', protectedBranch: true, note: '受保护 · 需 2 人评审' },
    { name: 'release/2026.06', protectedBranch: true, note: '发布分支 · 冻结于 06-12' },
    { name: 'feature/fee-rule', protectedBranch: false, note: '费率规则重构' },
    { name: 'hotfix/settle-timeout', protectedBranch: false, note: '清算超时修复' }
  ];

  var COMMITS = {
    'main': [
      { sha: '9f3c1a7', msg: 'Merge branch "release/2026.06" into main', author: '林薇', when: '今天 09:36' },
      { sha: 'c41e8d2', msg: 'fix(settle): 修正跨日批量对账的时区偏移', author: '黄敏', when: '今天 08:58' },
      { sha: '6a0b3f9', msg: 'chore(deps): 升级运行时到行内 OpenJDK 21 基线', author: 'ci-bot', when: '昨天 20:14' }
    ],
    'release/2026.06': [
      { sha: 'b82d4e1', msg: 'chore(release): 冻结 2026.06 发布分支版本号', author: '陈屿', when: '06-12 21:04' },
      { sha: 'e70c9a5', msg: 'perf(gateway): 路由缓存改为分段预热', author: '苏航', when: '06-12 18:22' },
      { sha: '1d5f7b3', msg: 'test: 补充幂等回调的契约测试', author: '林薇', when: '06-12 15:41' }
    ],
    'feature/fee-rule': [
      { sha: '3c8a1f0', msg: 'feat(fee): 支持阶梯费率与封顶规则', author: '周衍', when: '今天 10:12' },
      { sha: '8e2b6d4', msg: 'feat(fee): 规则引擎接入配置中心灰度开关', author: '周衍', when: '昨天 17:35' },
      { sha: 'a91c0e6', msg: 'test(fee): 覆盖 32 组阶梯边界用例', author: '周衍', when: '昨天 15:08' }
    ],
    'hotfix/settle-timeout': [
      { sha: 'f4b7d21', msg: 'fix(settle): 批量分片超时阈值调整为 90s', author: '黄敏', when: '昨天 21:02' },
      { sha: 'c0e3a85', msg: 'chore: 增加重试退避日志', author: '黄敏', when: '昨天 20:48' }
    ]
  };

  var STAGE_NAMES = ['依赖解析', '单元测试', '构建镜像', '推送仓库', '部署到 DEV'];

  var ARTIFACTS = [
    { file: 'jdk-21.0.4-baseline-linux-x64.tar.gz', name: 'OpenJDK 21 运行时', desc: 'LTS 基线 · 含行内 JCE 补丁', cat: 'Runtime', version: '21.0.4+7-LTS', arch: 'linux/amd64', size: '189.4 MB', cve: '修复 12 项', date: '2026-05-18' },
    { file: 'node-20.16.0-baseline-linux-x64.tar.xz', name: 'Node.js 20 运行时', desc: '渠道网关通用基线', cat: 'Runtime', version: '20.16.0', arch: 'linux/amd64', size: '42.7 MB', cve: '修复 5 项', date: '2026-05-26' },
    { file: 'nginx-1.26.2-hardened-bank.3.tar.gz', name: 'Nginx 加固基线', desc: '关闭默认页 · 统一 TLS 套件', cat: '中间件', version: '1.26.2-bank.3', arch: 'linux/amd64', size: '16.2 MB', cve: '修复 9 项', date: '2026-06-02' },
    { file: 'redis-7.2.5-hardened-bank.2.tar.gz', name: 'Redis 加固基线', desc: 'ACL 模板 · 禁用危险命令', cat: '中间件', version: '7.2.5-bank.2', arch: 'linux/amd64', size: '12.8 MB', cve: '修复 4 项', date: '2026-05-30' },
    { file: 'kafka-client-3.6.2-baseline.jar', name: 'Kafka 客户端基线', desc: '含统一序列化与追踪插件', cat: '中间件', version: '3.6.2', arch: 'any', size: '8.9 MB', cve: '修复 3 项', date: '2026-04-22' },
    { file: 'postgresql-15.8-patch-baseline.tar.gz', name: 'PostgreSQL 补丁基线', desc: '逻辑复制优化 · 审计扩展', cat: '数据库', version: '15.8-bank.1', arch: 'linux/amd64', size: '118.5 MB', cve: '修复 7 项', date: '2026-05-12' },
    { file: 'otel-javaagent-2.6.0-bank.1.jar', name: 'OpenTelemetry Java Agent', desc: '统一埋点与采样策略', cat: '中间件', version: '2.6.0-bank.1', arch: 'any', size: '24.1 MB', cve: '修复 2 项', date: '2026-06-05' },
    { file: 'bank-root-ca-2026q2.pem', name: '行内根证书包 2026Q2', desc: '含 3 张新增中间证书', cat: '安全组件', version: '2026Q2', arch: 'any', size: '36 KB', cve: '不适用', date: '2026-06-10' }
  ];

  ARTIFACTS.forEach(function (item) { item.sha = pseudoDigest(item.file); });

  var VIEW_META = {
    apps: { heading: 'appsHeading' },
    pipelines: { heading: 'pipeHeading' },
    config: { heading: 'configHeading' },
    images: { heading: 'imagesHeading' },
    artifacts: { heading: 'artifactsHeading' }
  };

  var ENV_LABELS = { dev: 'DEV', preprod: 'PREPROD', prod: 'PROD' };
  var NEXT_ENV = { dev: 'preprod', preprod: 'prod', prod: null };

  /* ───────────────────────── state ───────────────────────── */
  var state = {
    view: 'apps',
    appId: 'pay-gateway',
    tier: 'all',
    search: '',
    artifactSearch: '',
    branch: 'main',
    diffOnly: false,
    revealed: {},
    selection: null,
    activeRun: null,
    artifactCat: 'all',
    runSeq: 1297,
    timers: {},
    apps: APPS.slice(),
    runs: {},
    builds: {},
    records: {}
  };

  function currentApp() {
    return state.apps.filter(function (a) { return a.id === state.appId; })[0] || state.apps[0];
  }

  /* ───────────────────────── seeds ───────────────────────── */
  function makeBuild(appId, tag, size, when, by) {
    return { tag: tag, digest: pseudoDigest(appId + tag), size: size, when: when, by: by };
  }

  function ensureApp(appId) {
    if (!state.builds[appId]) {
      state.builds[appId] = {
        dev: [
          makeBuild(appId, '2026.06.14-2', '414 MB', '今天 09:41', '#1296'),
          makeBuild(appId, '2026.06.14-1', '414 MB', '今天 08:12', '#1294'),
          makeBuild(appId, '2026.06.13-4', '413 MB', '昨天 21:03', '#1291')
        ],
        preprod: [
          makeBuild(appId, '2026.06.12-1', '412 MB', '06-12 22:08', '#1284'),
          makeBuild(appId, '2026.06.09-2', '409 MB', '06-09 19:46', '#1271')
        ],
        prod: [
          makeBuild(appId, '2026.06.12-1', '412 MB', '06-12 22:14', '#1284'),
          makeBuild(appId, '2026.06.09-2', '409 MB', '06-09 20:02', '#1271')
        ]
      };
      state.records[appId] = [
        { time: '06-12 22:20', tag: '2026.06.12-1', path: 'PREPROD → PROD', digest: pseudoDigest(appId + '2026.06.12-1'), by: '陈屿' },
        { time: '06-12 21:40', tag: '2026.06.12-1', path: 'DEV → PREPROD', digest: pseudoDigest(appId + '2026.06.12-1'), by: '陈屿' },
        { time: '06-09 20:02', tag: '2026.06.09-2', path: 'PREPROD → PROD', digest: pseudoDigest(appId + '2026.06.09-2'), by: '林薇' },
        { time: '06-09 19:58', tag: '2026.06.09-2', path: 'DEV → PREPROD', digest: pseudoDigest(appId + '2026.06.09-2'), by: 'ci-bot' }
      ];
    }
    if (!state.runs[appId]) {
      state.runs[appId] = [
        {
          id: '#1284', branch: 'main', commit: '9f3c1a7', status: 'success',
          time: '今天 08:41', duration: '4m12s',
          stages: [
            { name: '依赖解析', status: 'done', meta: '22s' },
            { name: '单元测试', status: 'done', meta: '1m24s' },
            { name: '构建镜像', status: 'done', meta: '2m06s' },
            { name: '推送仓库', status: 'done', meta: '12s' },
            { name: '部署到 DEV', status: 'done', meta: '8s' }
          ],
          logs: [
            { text: '[08:37:02] gitea-actions · runner bank-runner-07 picked up job #1284', tone: 'dim' },
            { text: '[08:37:24] ✓ 依赖解析完成 · nexus.bank.internal 命中本地缓存', tone: 'ok' },
            { text: '[08:38:48] ✓ 单元测试 412 passed / 0 failed · 覆盖率 86.4%', tone: 'ok' },
            { text: '[08:40:54] ✓ 镜像构建完成 · core/' + appId + ':2026.06.12-1', tone: 'ok' },
            { text: '[08:41:06] ✓ 推送 layer 7/7 · digest 校验通过', tone: 'ok' },
            { text: '[08:41:14] ✓ 部署到 DEV 完成 · 健康检查通过', tone: 'ok' }
          ]
        },
        {
          id: '#1283', branch: 'release/2026.06', commit: 'b82d4e1', status: 'success',
          time: '今天 07:55', duration: '3m48s',
          stages: [
            { name: '依赖解析', status: 'done', meta: '18s' },
            { name: '单元测试', status: 'done', meta: '1m32s' },
            { name: '构建镜像', status: 'done', meta: '1m48s' },
            { name: '推送仓库', status: 'done', meta: '10s' },
            { name: '部署到 DEV', status: 'done', meta: '9s' }
          ],
          logs: [
            { text: '[07:51:12] gitea-actions · runner bank-runner-02 picked up job #1283', tone: 'dim' },
            { text: '[07:53:02] ✓ 单元测试 412 passed / 0 failed', tone: 'ok' },
            { text: '[07:55:00] ✓ 部署到 DEV 完成 · 版本 2026.06.12-1', tone: 'ok' }
          ]
        },
        {
          id: '#1279', branch: 'feature/fee-rule', commit: '3c8a1f0', status: 'failed',
          time: '昨天 21:12', duration: '1m36s',
          stages: [
            { name: '依赖解析', status: 'done', meta: '19s' },
            { name: '单元测试', status: 'failed', meta: '1m02s' },
            { name: '构建镜像', status: 'queued', meta: '未执行' },
            { name: '推送仓库', status: 'queued', meta: '未执行' },
            { name: '部署到 DEV', status: 'queued', meta: '未执行' }
          ],
          logs: [
            { text: '[21:10:44] gitea-actions · runner bank-runner-03 picked up job #1279', tone: 'dim' },
            { text: '[21:11:03] ✓ 依赖解析完成', tone: 'ok' },
            { text: '[21:12:05] ✗ 单元测试失败：FeeRuleServiceTest#shouldCapAtTierBoundary 断言失败', tone: 'err' },
            { text: '[21:12:06] 失败用例 3 / 428 · 报告已归档至 artifact 服务', tone: 'err' },
            { text: '[21:12:08] 流水线已终止，后续阶段未执行', tone: 'dim' }
          ]
        }
      ];
    }
    if (!state.activeRun) {
      state.activeRun = state.runs[appId][0].id;
    }
  }

  function configRows(app) {
    var h = app.slug;
    return [
      { key: 'DB_HOST', source: '配置中心', dev: 'dev-pg-' + h + '.bank.internal', pre: 'pre-pg-' + h + '.bank.internal', prod: 'pg-' + h + '.bank.internal' },
      { key: 'DB_PORT', source: '环境变量', dev: '5432', pre: '5432', prod: '5432' },
      { key: 'DB_POOL_MAX', source: '配置中心', dev: '20', pre: '40', prod: '80' },
      { key: 'DB_PASSWORD', source: '密钥管理', sensitive: true, dev: 'demo-dev-pg-2026', pre: 'demo-pre-pg-2026', prod: 'demo-prod-pg-2026' },
      { key: 'REDIS_ENDPOINT', source: '配置中心', dev: 'redis-dev.bank.internal:6379', pre: 'redis-pre.bank.internal:6379', prod: 'redis-prod-sentinel.bank.internal:26379' },
      { key: 'KAFKA_BROKERS', source: '配置中心', dev: 'kafka-dev-1:9092,kafka-dev-2:9092', pre: 'kafka-pre-1:9092,kafka-pre-2:9092,kafka-pre-3:9092', prod: 'kafka-prod-1:9092,kafka-prod-2:9092,kafka-prod-3:9092' },
      { key: 'SIGNING_KEY', source: '密钥管理', sensitive: true, dev: 'demo-sign-dev-8f21', pre: 'demo-sign-pre-3c77', prod: 'demo-sign-prod-91ad' },
      { key: 'LOG_LEVEL', source: '环境变量', dev: 'DEBUG', pre: 'INFO', prod: 'WARN' },
      { key: 'RATE_LIMIT_QPS', source: '配置中心', dev: '200', pre: '1200', prod: '3000' },
      { key: 'FEATURE_NEW_SETTLE', source: '配置中心', dev: 'true', pre: 'true', prod: 'false' },
      { key: 'OTEL_SAMPLE_RATE', source: '配置中心', dev: '1.0', pre: '0.2', prod: '0.05' }
    ];
  }

  /* ───────────────────────── navigation ───────────────────────── */
  function setView(view, options) {
    state.view = view;
    $$('.view').forEach(function (section) {
      section.hidden = section.id !== 'view-' + view;
    });
    $$('.tab').forEach(function (btn) {
      var on = btn.getAttribute('data-view') === view;
      btn.classList.toggle('is-active', on);
      if (on) btn.setAttribute('aria-current', 'page');
      else btn.removeAttribute('aria-current');
    });
    if (options && options.focusHeading) {
      var heading = $('#' + VIEW_META[view].heading);
      if (heading) heading.focus();
    }
    renderView();
  }

  function renderView() {
    if (state.view === 'apps') { renderApps(); renderDetail(); }
    else if (state.view === 'pipelines') { renderPipelines(); }
    else if (state.view === 'config') { renderConfig(); }
    else if (state.view === 'images') { renderImages(); }
    else if (state.view === 'artifacts') { renderArtifacts(); }
  }

  /* ───────────────────────── shared bits ───────────────────────── */
  function tierLabel(tier) {
    return tier === 'Tier1' ? 'Tier 1' : tier === 'Tier2' ? 'Tier 2' : 'Tier 3';
  }

  function tierName(tier) {
    return tier === 'Tier1' ? '核心交易' : tier === 'Tier2' ? '重要业务' : '支撑系统';
  }

  function field(label, valueHTML, full) {
    return '<div class="field' + (full ? ' full' : '') + '">' +
      '<dt>' + esc(label) + '</dt>' +
      '<dd>' + valueHTML + '</dd>' +
    '</div>';
  }

  function statusBadge(run) {
    if (run.status === 'success') return '<span class="tag tag-ok"><i class="state-sq ok"></i>成功</span>';
    if (run.status === 'failed') return '<span class="tag tag-danger"><i class="state-sq danger"></i>失败</span>';
    if (run.status === 'running') return '<span class="tag tag-info">运行中</span>';
    return '<span class="tag tag-plain">排队中</span>';
  }

  function stageStatus(stage) {
    if (stage.status === 'done') return '<span class="tag tag-ok"><i class="state-sq ok"></i>完成</span>';
    if (stage.status === 'failed') return '<span class="tag tag-danger"><i class="state-sq danger"></i>失败</span>';
    if (stage.status === 'running') return '<span class="tag tag-info">进行中</span>';
    return '<span class="tag tag-plain">未执行</span>';
  }

  /* ───────────────────────── apps view ───────────────────────── */
  function appItemHTML(app) {
    var active = app.id === state.appId;
    var health = app.health === 'ok'
      ? '<i class="state-sq ok"></i>运行健康'
      : '<i class="state-sq warn"></i>注意';
    return '<li>' +
      '<button class="app-item' + (active ? ' is-active' : '') + '" type="button" data-app="' + esc(app.id) + '"' + (active ? ' aria-current="true"' : '') + '>' +
        '<span class="app-name">' + esc(app.name) + '</span>' +
        '<span class="app-item-meta"><span class="mono">' + esc(app.cmdb) + '</span> · ' + esc(app.team) + '</span>' +
        '<span class="app-item-state">' + health + ' · ' + app.instances + ' 实例 · ' + esc(app.owner) + '</span>' +
      '</button>' +
    '</li>';
  }

  function renderApps() {
    var list = $('#appList');
    var query = state.search.trim().toLowerCase();
    var filtered = state.apps.filter(function (app) {
      var tierOk = state.tier === 'all' || app.tier === state.tier;
      var haystack = (app.name + ' ' + app.cmdb + ' ' + app.team + ' ' + app.repo).toLowerCase();
      var queryOk = !query || haystack.indexOf(query) !== -1;
      return tierOk && queryOk;
    });

    $('#appCount').textContent = String(state.apps.length);

    if (!filtered.length) {
      list.innerHTML = '<li class="app-list-empty">没有匹配的应用。<br>请调整业务等级筛选，或清空检索关键词。</li>';
      return;
    }
    list.innerHTML = filtered.map(appItemHTML).join('');
  }

  function archBands(app) {
    return [
      {
        label: '接入层',
        nodes: [
          { name: '统一接入网关 · Nginx', meta: 'TLS 1.3 · WAF 策略组 A', ok: true },
          { name: 'Coolify 边缘路由', meta: app.domain, ok: true }
        ]
      },
      {
        label: '应用层',
        nodes: [
          { name: app.name, meta: app.stack[0] + ' · ' + app.instances + ' 实例 · ' + app.stack[1], ok: app.health === 'ok' },
          { name: '服务网格 Sidecar', meta: 'Envoy 1.30 · mTLS · 限流 3 级', ok: true }
        ]
      },
      {
        label: '数据与中间件',
        nodes: [
          { name: app.db, meta: '主备同步 · 每日冷备 · 变更走工单', ok: true },
          { name: app.cache, meta: '持久化 AOF · 内存水位 65%', ok: true }
        ]
      }
    ];
  }

  function archHTML(app) {
    var rows = archBands(app).map(function (band) {
      var nodes = band.nodes.map(function (node) {
        return '<div class="arch-node">' +
          '<i class="state-sq ' + (node.ok ? 'ok' : 'warn') + '"></i>' +
          '<div class="arch-node-text">' +
            '<span class="node-name">' + esc(node.name) + '</span>' +
            '<span class="node-meta">' + esc(node.meta) + '</span>' +
          '</div>' +
        '</div>';
      }).join('');
      return '<tr>' +
        '<td class="arch-band-cell">' + esc(band.label) + '</td>' +
        '<td class="arch-node-cell">' + nodes + '</td>' +
      '</tr>';
    }).join('');

    return '<section class="group">' +
      '<div class="group-head">' +
        '<h2>运行架构</h2>' +
        '<span class="group-note">按调用方向自上而下排列，节点状态取自 CMDB 与健康检查</span>' +
      '</div>' +
      '<div class="table-wrap"><table class="data-table arch-table">' +
        '<thead><tr><th scope="col">层级</th><th scope="col">节点与说明</th></tr></thead>' +
        '<tbody>' + rows + '</tbody>' +
      '</table></div>' +
    '</section>';
  }

  function metricsHTML(app) {
    return '<section class="group">' +
      '<div class="group-head">' +
        '<h2>运行指标</h2>' +
        '<span class="group-note">数据来自 CMDB 与监控中心的最近一次同步</span>' +
      '</div>' +
      '<table class="metric-table">' +
        '<thead><tr>' +
          '<th scope="col">运行实例</th>' +
          '<th scope="col">近 24 小时发布</th>' +
          '<th scope="col">近 24 小时错误率</th>' +
          '<th scope="col">P95 响应时间</th>' +
        '</tr></thead>' +
        '<tbody><tr>' +
          '<td>' + app.instances + '</td>' +
          '<td>' + app.releases24h + '<span class="unit"> 次</span></td>' +
          '<td>' + esc(app.errorRate) + '</td>' +
          '<td>' + esc(app.p95) + '</td>' +
        '</tr></tbody>' +
      '</table>' +
    '</section>';
  }

  function detailHTML(app) {
    ensureApp(app.id);
    var builds = state.builds[app.id];
    var deployedVersion = builds && builds.prod.length ? builds.prod[0].tag : '—';
    var deployMeta = app.deploy === '未部署'
      ? '未部署 · 等待首次流水线'
      : app.deploy + ' · 版本 ' + deployedVersion;
    var health = app.health === 'ok'
      ? '<span class="tag tag-ok"><i class="state-sq ok"></i>运行健康</span>'
      : '<span class="tag tag-warn"><i class="state-sq warn"></i>1 个节点异常</span>';

    return '' +
      '<section class="group">' +
        '<div class="group-head">' +
          '<h2>' + esc(app.name) + ' · 基本信息</h2>' +
          '<div class="group-actions">' +
            '<span class="tag tag-plain">' + tierLabel(app.tier) + ' · ' + tierName(app.tier) + '</span>' +
            health +
            '<button class="btn btn-sm btn-line" type="button" data-action="copy-repo">复制仓库地址</button>' +
            '<button class="btn btn-sm btn-line" type="button" data-action="open-pipeline">查看流水线</button>' +
          '</div>' +
        '</div>' +
        '<div class="field-grid">' +
          field('CMDB 归属', '<span class="mono">' + esc(app.cmdb) + '</span> · ' + esc(app.team)) +
          field('业务等级', '<span class="tag tag-plain">' + tierLabel(app.tier) + '</span>') +
          field('Git 仓库', '<span class="mono">' + esc(app.repo) + '</span>') +
          field('域名绑定', '<span class="mono">' + esc(app.domain) + '</span>') +
          field('部署通道', 'Gitea Actions → Coolify · 自动部署至 DEV') +
          field('最近部署', esc(deployMeta)) +
          field('运行时基线', esc(app.runtime), true) +
          field('技术栈', esc(app.stack.join(' · ')), true) +
        '</div>' +
      '</section>' +
      metricsHTML(app) +
      archHTML(app);
  }

  function renderDetail() {
    var host = $('#appDetail');
    host.innerHTML = detailHTML(currentApp());
  }

  /* ───────────────────────── pipelines ───────────────────────── */
  function runsOf(appId) {
    ensureApp(appId);
    return state.runs[appId];
  }

  function findRun(appId, id) {
    return runsOf(appId).filter(function (run) { return run.id === id; })[0] || null;
  }

  function renderBranchList(app) {
    var select = $('#branchSelect');
    select.innerHTML = BRANCHES.map(function (branch) {
      return '<option value="' + esc(branch.name) + '">' + esc(branch.name) + (branch.protectedBranch ? '（受保护）' : '') + '</option>';
    }).join('');
    select.value = state.branch;
    var current = BRANCHES.filter(function (branch) { return branch.name === state.branch; })[0];
    $('#branchHint').textContent = current ? current.note : '—';
    $('#pipeRepo').textContent = app.repo;
  }

  function renderCommits() {
    var commits = COMMITS[state.branch] || [];
    var host = $('#commitList');
    $('#commitHint').textContent = state.branch + ' · ' + commits.length + ' 条提交';
    if (!commits.length) {
      host.innerHTML = '<tr><td colspan="4" class="empty">该分支暂无提交记录。</td></tr>';
      return;
    }
    host.innerHTML = commits.map(function (commit) {
      return '<tr>' +
        '<td data-label="提交号" class="cell-mono">' + esc(commit.sha) + '</td>' +
        '<td data-label="提交说明">' + esc(commit.msg) + '</td>' +
        '<td data-label="提交人">' + esc(commit.author) + '</td>' +
        '<td data-label="提交时间" class="cell-mono">' + esc(commit.when) + '</td>' +
      '</tr>';
    }).join('');
  }

  function renderRuns() {
    var app = currentApp();
    var runs = runsOf(app.id);
    var host = $('#runList');
    var branchRuns = runs.filter(function (run) { return run.branch === state.branch; });
    $('#runHint').textContent = state.branch + ' · ' + branchRuns.length + ' 条运行';

    if (!branchRuns.length) {
      host.innerHTML = '<tr><td colspan="7" class="empty">该分支还没有流水线运行，使用右上角「触发流水线」开始第一次构建。</td></tr>';
      return;
    }

    host.innerHTML = branchRuns.map(function (run) {
      var active = run.id === state.activeRun;
      return '<tr class="' + (active ? 'is-selected' : '') + '">' +
        '<td data-label="运行编号" class="cell-mono cell-strong">' + esc(run.id) + '</td>' +
        '<td data-label="分支">' + esc(run.branch) + '</td>' +
        '<td data-label="提交" class="cell-mono">' + esc(run.commit) + '</td>' +
        '<td data-label="状态">' + statusBadge(run) + '</td>' +
        '<td data-label="开始时间" class="cell-mono">' + esc(run.time) + '</td>' +
        '<td data-label="耗时" class="cell-mono">' + esc(run.duration) + '</td>' +
        '<td data-label="操作" class="cell-actions"><button class="btn btn-sm btn-line" type="button" data-run="' + esc(run.id) + '">查看日志</button></td>' +
      '</tr>';
    }).join('');
  }

  function renderStages() {
    var app = currentApp();
    var body = $('#stageBody');
    var run = state.activeRun ? findRun(app.id, state.activeRun) : null;
    if (!run) {
      body.innerHTML = '<tr><td colspan="3" class="empty">选择一个运行以查看阶段详情。</td></tr>';
      return;
    }
    body.innerHTML = run.stages.map(function (stage) {
      var meta = stage.status === 'done'
        ? '完成 · ' + (stage.meta || '—')
        : stage.status === 'failed'
          ? '失败 · ' + (stage.meta || '—')
          : stage.status === 'running'
            ? (stage.meta || '进行中')
            : '未执行';
      return '<tr>' +
        '<td data-label="阶段" class="cell-strong">' + esc(stage.name) + '</td>' +
        '<td data-label="状态">' + stageStatus(stage) + '</td>' +
        '<td data-label="耗时" class="cell-mono">' + esc(meta) + '</td>' +
      '</tr>';
    }).join('');
  }

  function renderLog() {
    var app = currentApp();
    var out = $('#logOut');
    out.textContent = '';
    var run = state.activeRun ? findRun(app.id, state.activeRun) : null;
    if (!run) {
      out.textContent = '选择一个运行以查看实时日志。';
      $('#logTarget').textContent = '等待运行';
      return;
    }
    $('#logTarget').textContent = run.id + ' · ' + run.branch + ' · ' + run.commit;
    run.logs.forEach(function (line) {
      var span = document.createElement('span');
      span.className = 'log-line' + (line.tone ? ' log-' + line.tone : '');
      span.textContent = line.text;
      out.appendChild(span);
    });
    out.scrollTop = out.scrollHeight;
  }

  function renderRunSummary() {
    var app = currentApp();
    var runs = runsOf(app.id);
    var finished = runs.filter(function (run) { return run.status === 'success' || run.status === 'failed'; });
    var success = finished.filter(function (run) { return run.status === 'success'; }).length;
    var running = runs.filter(function (run) { return run.status === 'running'; }).length;
    var rate = finished.length ? Math.round((success / finished.length) * 100) : 0;
    $('#runSummary').textContent = '今日 ' + runs.length + ' 次运行 · 成功率 ' + rate + '%' + (running ? ' · ' + running + ' 个运行中' : '');
    var trigger = $('#triggerRunBtn');
    if (state.timers[app.id]) {
      trigger.disabled = true;
      trigger.textContent = '运行中…';
    } else {
      trigger.disabled = false;
      trigger.textContent = '触发流水线';
    }
  }

  function renderPipelines() {
    var app = currentApp();
    ensureApp(app.id);
    var runs = runsOf(app.id);
    var branchRuns = runs.filter(function (run) { return run.branch === state.branch; });
    var activeVisible = branchRuns.some(function (run) { return run.id === state.activeRun; });
    if (!activeVisible) {
      state.activeRun = branchRuns.length ? branchRuns[0].id : null;
    }
    renderBranchList(app);
    renderCommits();
    renderRuns();
    renderStages();
    renderLog();
    renderRunSummary();
  }

  function stageLogs(stageName, run, app) {
    var time = nowTime();
    var prefix = '[' + time + '] ';
    if (stageName === '依赖解析') {
      return [
        { text: prefix + '▶ 依赖解析 · maven 读取 nexus.bank.internal 私服', tone: 'dim' },
        { text: prefix + '✓ 依赖树已锁定 · SBOM 生成完成', tone: 'ok' }
      ];
    }
    if (stageName === '单元测试') {
      return [
        { text: prefix + '▶ 单元测试 · 412 个用例并行执行', tone: 'dim' },
        { text: prefix + '✓ 单元测试通过 · 0 失败 · 覆盖率 86.4%', tone: 'ok' }
      ];
    }
    if (stageName === '构建镜像') {
      return [
        { text: prefix + '▶ docker build -t registry.bank.internal/core/' + app.slug + ':' + run.tag, tone: 'dim' },
        { text: prefix + '✓ 镜像构建完成 · 7 层 · 414 MB', tone: 'ok' }
      ];
    }
    if (stageName === '推送仓库') {
      return [
        { text: prefix + '▶ 推送镜像至 registry.bank.internal（内网，不经公网）', tone: 'dim' },
        { text: prefix + '✓ 已推送 ' + shortDigest(run.digest) + ' · Digest 与构建产物一致', tone: 'ok' }
      ];
    }
    return [
      { text: prefix + '▶ Coolify 部署到 DEV 环境', tone: 'dim' },
      { text: prefix + '✓ 滚动重启完成 · 健康检查 3/3 通过', tone: 'ok' }
    ];
  }

  function triggerRun() {
    var app = currentApp();
    if (state.timers[app.id]) return;
    var commits = COMMITS[state.branch] || [];
    var sha = commits.length ? commits[0].sha : '0000000';
    var run = {
      id: '#' + state.runSeq,
      branch: state.branch,
      commit: sha,
      status: 'running',
      time: '刚刚',
      duration: '进行中',
      tag: '2026.06.14-' + (9 + state.runSeq % 7),
      digest: pseudoDigest(app.id + 'run' + state.runSeq),
      stages: STAGE_NAMES.map(function (name, index) {
        return { name: name, status: index === 0 ? 'running' : 'queued', meta: index === 0 ? '进行中' : '—' };
      }),
      logs: [
        { text: '[' + nowTime() + '] gitea-actions · runner bank-runner-0' + (1 + state.runSeq % 8) + ' picked up job ' + '#' + state.runSeq, tone: 'dim' },
        { text: '[' + nowTime() + '] 分支 ' + state.branch + ' · 提交 ' + sha + ' · 触发人 陈屿', tone: 'dim' }
      ]
    };
    state.runSeq += 1;
    state.runs[app.id].unshift(run);
    state.activeRun = run.id;
    state.timers[app.id] = window.setInterval(function () { advanceRun(app.id, run); }, 1300);
    renderPipelines();
    toast('流水线 ' + run.id + ' 已开始运行 · ' + state.branch, 'info');
  }

  function advanceRun(appId, run) {
    var app = state.apps.filter(function (item) { return item.id === appId; })[0];
    if (!app) return;
    var activeIndex = -1;
    run.stages.forEach(function (stage, index) {
      if (stage.status === 'running') activeIndex = index;
    });
    if (activeIndex < 0) {
      window.clearInterval(state.timers[appId]);
      delete state.timers[appId];
      return;
    }
    var stage = run.stages[activeIndex];
    stage.status = 'done';
    stage.meta = (14 + activeIndex * 11) + 's';
    stageLogs(stage.name, run, app).forEach(function (line) { run.logs.push(line); });

    var next = run.stages[activeIndex + 1];
    if (next) {
      next.status = 'running';
      next.meta = '进行中';
      if (state.view === 'pipelines' && state.appId === appId) { renderRuns(); renderStages(); renderLog(); }
      return;
    }

    run.status = 'success';
    run.duration = '1m' + (12 + activeIndex * 9) + 's';
    run.logs.push({ text: '[' + nowTime() + '] ✓ 流水线 ' + run.id + ' 全部阶段通过 · 用时 ' + run.duration, tone: 'ok' });
    window.clearInterval(state.timers[appId]);
    delete state.timers[appId];
    if (state.view === 'pipelines' && state.appId === appId) {
      renderPipelines();
    } else if (state.view === 'pipelines') {
      renderRunSummary();
    }
    toast('流水线 ' + run.id + ' 运行成功 · ' + run.duration, 'ok');
  }

  /* ───────────────────────── config ───────────────────────── */
  function configValueCell(row, envKey, isDiff) {
    var label = envKey === 'pre' ? 'PREPROD' : ENV_LABELS[envKey];
    var value = row[envKey];
    var changed = isDiff && value !== row.dev;
    var inner;

    if (row.sensitive) {
      var revealKey = envKey + ':' + row.key;
      var shown = !!state.revealed[revealKey];
      inner = '<span class="cfg-val-text' + (shown ? '' : ' mask') + '">' + (shown ? esc(value) : '••••••••') + '</span>' +
        '<button class="btn btn-sm btn-line cfg-reveal" type="button" data-reveal="' + esc(revealKey) + '" aria-pressed="' + (shown ? 'true' : 'false') + '" aria-label="' + (shown ? '隐藏' : '显示') + ' ' + label + ' 环境变量 ' + esc(row.key) + ' 明文">' +
          (shown ? '隐藏' : '显示') +
        '</button>';
    } else {
      inner = '<span class="cfg-val-text">' + esc(value) + '</span>';
    }

    return '<td data-label="' + label + '"><div class="cfg-val' + (changed ? ' is-changed' : '') + '">' + inner + '</div></td>';
  }

  function renderConfig() {
    var app = currentApp();
    var rows = configRows(app);
    var host = $('#configMatrix');
    var visible = state.diffOnly
      ? rows.filter(function (row) { return !(row.dev === row.pre && row.pre === row.prod); })
      : rows;

    if (!visible.length) {
      host.innerHTML = '<div class="table-empty">三套环境的变量取值完全一致，没有需要比对的差异项。</div>';
      return;
    }

    var head = '<table class="cfg-table"><thead><tr>' +
      '<th scope="col">变量</th>' +
      '<th scope="col">DEV<span class="env-note">开发 · 自动刷新</span></th>' +
      '<th scope="col">PREPROD<span class="env-note">预发 · 手动晋级</span></th>' +
      '<th scope="col">PROD<span class="env-note">生产 · 双人复核</span></th>' +
    '</tr></thead><tbody>';

    var body = visible.map(function (row) {
      var isDiff = !(row.dev === row.pre && row.pre === row.prod);
      return '<tr class="' + (isDiff ? 'is-diff' : '') + '">' +
        '<td class="cfg-key-cell"><div class="cfg-key">' +
          '<span class="cfg-key-name">' + esc(row.key) + '</span>' +
          '<span class="cfg-key-meta">' +
            '<span class="tag tag-plain">' + esc(row.source) + '</span>' +
            (row.sensitive ? '<span class="tag tag-danger">敏感</span>' : '') +
            (isDiff ? '<span class="tag tag-warn">差异</span>' : '') +
          '</span>' +
        '</div></td>' +
        configValueCell(row, 'dev', isDiff) +
        configValueCell(row, 'pre', isDiff) +
        configValueCell(row, 'prod', isDiff) +
      '</tr>';
    }).join('');

    host.innerHTML = head + body + '</tbody></table>';
  }

  /* ───────────────────────── images ───────────────────────── */
  function imageRowHTML(env, build) {
    var selected = state.selection && state.selection.env === env && state.selection.tag === build.tag;
    var target = NEXT_ENV[env];
    var stateTag;
    if (env === 'prod') {
      stateTag = '<span class="tag tag-ok"><i class="state-sq ok"></i>生产中</span>';
    } else {
      stateTag = '<span class="tag ' + (env === 'dev' ? 'tag-info' : 'tag-warn') + '">可晋级 ' + ENV_LABELS[target] + '</span>';
    }
    return '<tr class="' + (selected ? 'is-selected' : '') + '">' +
      '<td data-label="镜像">' +
        '<span class="img-tag">' + esc(build.tag) + '</span>' +
        '<span class="img-digest" title="' + esc(build.digest) + '">' + esc(shortDigest(build.digest)) + '</span>' +
        '<span class="img-meta"><span>' + esc(build.size) + '</span><span>' + esc(build.when) + '</span><span>' + esc(build.by) + '</span></span>' +
      '</td>' +
      '<td data-label="状态">' + stateTag + '</td>' +
      '<td data-label="操作" class="cell-actions">' +
        '<button class="btn btn-sm ' + (selected ? 'btn-primary' : 'btn-line') + ' image-btn" type="button" data-env="' + env + '" data-tag="' + esc(build.tag) + '" aria-pressed="' + (selected ? 'true' : 'false') + '">' + (selected ? '已选择' : '选择') + '</button>' +
      '</td>' +
    '</tr>';
  }

  function renderImages() {
    var app = currentApp();
    ensureApp(app.id);
    var builds = state.builds[app.id];
    var host = $('#imageEnvs');
    var defs = [
      { key: 'dev', tone: 'info', note: '开发环境 · 流水线自动部署' },
      { key: 'preprod', tone: 'warn', note: '预发环境 · 手动晋级' },
      { key: 'prod', tone: 'ok', note: '生产环境 · 双人复核后晋级' }
    ];

    host.innerHTML = defs.map(function (def) {
      var list = builds[def.key];
      var rows = list.length
        ? list.map(function (build) { return imageRowHTML(def.key, build); }).join('')
        : '<tr><td colspan="3" class="image-empty">该环境暂无镜像。<br>从上游环境晋级后这里会出现新版本。</td></tr>';
      return '<section class="env-col" aria-label="' + ENV_LABELS[def.key] + ' 环境镜像">' +
        '<header class="env-head">' +
          '<div>' +
            '<span class="env-name"><i class="state-sq ' + def.tone + '"></i>' + ENV_LABELS[def.key] + '</span>' +
            '<span class="env-note">' + esc(def.note) + '</span>' +
          '</div>' +
          '<span class="env-count">' + list.length + ' 个镜像</span>' +
        '</header>' +
        '<table class="env-table">' +
          '<thead><tr><th scope="col">镜像 Tag / Digest</th><th scope="col">状态</th><th scope="col" class="cell-actions">操作</th></tr></thead>' +
          '<tbody>' + rows + '</tbody>' +
        '</table>' +
      '</section>';
    }).join('');

    renderPromoteBar();
    renderRecords();
  }

  function selectedBuildInfo() {
    if (!state.selection) return null;
    var app = currentApp();
    var list = state.builds[app.id][state.selection.env] || [];
    var build = list.filter(function (item) { return item.tag === state.selection.tag; })[0];
    if (!build) return null;
    return { env: state.selection.env, build: build };
  }

  function renderPromoteBar() {
    var info = $('#promoteInfo');
    var action = $('#promoteAction');
    var selected = selectedBuildInfo();
    if (!selected) {
      info.innerHTML = field('当前选择', '<span class="hint">在上方环境列中选择一个镜像，系统会校验 Digest 后将其晋级到下一个环境。</span>', true);
      action.disabled = true;
      action.textContent = '晋级镜像';
      return;
    }
    var target = NEXT_ENV[selected.env];
    var path = ENV_LABELS[selected.env] + ' → ' + (target ? ENV_LABELS[target] : '已到生产');
    var targetNote = target === 'prod' ? '需要值班运维二次确认' : '自动校验 Digest 后推送';
    info.innerHTML =
      field('晋级路径', esc(path)) +
      field('镜像 Tag', '<span class="mono">' + esc(selected.build.tag) + '</span>') +
      field('源 Digest', '<span class="mono">' + esc(shortDigest(selected.build.digest)) + '</span>') +
      field('校验策略', target ? esc(targetNote) + ' · 镜像内容不做任何修改' : '该镜像已在生产环境运行，无需再次晋级。', true);

    if (target) {
      action.disabled = false;
      action.textContent = '晋级至 ' + ENV_LABELS[target];
    } else {
      action.disabled = true;
      action.textContent = '已处于生产';
    }
  }

  function renderRecords() {
    var app = currentApp();
    ensureApp(app.id);
    var body = $('#promoteRecordsBody');
    var records = state.records[app.id];
    if (!records.length) {
      body.innerHTML = '<tr><td colspan="6" class="empty">还没有晋级记录。</td></tr>';
      return;
    }
    body.innerHTML = records.slice(0, 6).map(function (record) {
      return '<tr>' +
        '<td data-label="时间" class="cell-mono">' + esc(record.time) + '</td>' +
        '<td data-label="镜像 Tag" class="cell-strong cell-mono">' + esc(record.tag) + '</td>' +
        '<td data-label="路径">' + esc(record.path) + '</td>' +
        '<td data-label="Digest" class="cell-digest" title="' + esc(record.digest) + '">' + esc(shortDigest(record.digest)) + '</td>' +
        '<td data-label="校验"><span class="tag tag-ok"><i class="state-sq ok"></i>一致</span></td>' +
        '<td data-label="操作人">' + esc(record.by) + '</td>' +
      '</tr>';
    }).join('');
  }

  function openPromoteDialog() {
    var selected = selectedBuildInfo();
    if (!selected) return;
    var target = NEXT_ENV[selected.env];
    if (!target) return;
    var app = currentApp();
    var dialog = $('#promoteDialog');
    var body = $('#promoteBody');
    var ack = $('#promoteAck');
    var confirm = $('#promoteConfirm');

    body.innerHTML =
      '<table class="digest-table">' +
        '<tr><th scope="row">镜像</th><td>registry.bank.internal/core/' + esc(app.slug) + ':' + esc(selected.build.tag) + '</td></tr>' +
        '<tr><th scope="row">源 Digest</th><td>' + esc(selected.build.digest) + '</td></tr>' +
        '<tr><th scope="row">目标 Digest</th><td>' + esc(selected.build.digest) + '</td></tr>' +
        '<tr><th scope="row">校验结果</th><td><span class="tag tag-ok"><i class="state-sq ok"></i>一致 · 未重新构建</span></td></tr>' +
        '<tr><th scope="row">晋级路径</th><td>' + ENV_LABELS[selected.env] + ' → ' + ENV_LABELS[target] + '</td></tr>' +
        '<tr><th scope="row">镜像大小</th><td>' + esc(selected.build.size) + '</td></tr>' +
        '<tr><th scope="row">晋级批次</th><td>BATCH-' + new Date().toISOString().slice(0, 10).replace(/-/g, '') + '-0' + (state.records[app.id].length + 1) + '</td></tr>' +
      '</table>';

    ack.checked = false;
    confirm.disabled = true;
    dialog.showModal();
    ack.focus();
  }

  function confirmPromote() {
    var selected = selectedBuildInfo();
    if (!selected) return;
    var app = currentApp();
    var target = NEXT_ENV[selected.env];
    if (!target) return;
    var builds = state.builds[app.id];
    var exists = builds[target].some(function (item) { return item.tag === selected.build.tag; });

    if (!exists) {
      builds[target].unshift({
        tag: selected.build.tag,
        digest: selected.build.digest,
        size: selected.build.size,
        when: '刚刚',
        by: '陈屿'
      });
      state.records[app.id].unshift({
        time: nowStamp(),
        tag: selected.build.tag,
        path: ENV_LABELS[selected.env] + ' → ' + ENV_LABELS[target],
        digest: selected.build.digest,
        by: '陈屿'
      });
    }

    $('#promoteDialog').close();
    state.selection = null;
    renderImages();
    var focusTarget = $('.image-btn[data-env="' + target + '"]') || $('#promoteAction');
    if (focusTarget && focusTarget.focus) focusTarget.focus();
    toast(
      exists
        ? '目标环境已存在 ' + selected.build.tag + '，Digest 一致，无需重复推送。'
        : '已晋级 ' + selected.build.tag + ' 至 ' + ENV_LABELS[target] + ' · Digest 校验一致',
      exists ? 'info' : 'ok'
    );
  }

  /* ───────────────────────── artifacts ───────────────────────── */
  function renderArtifacts() {
    var query = state.artifactSearch.trim().toLowerCase();
    var rows = ARTIFACTS.filter(function (item) {
      var catOk = state.artifactCat === 'all' || item.cat === state.artifactCat;
      var queryOk = !query || (item.name + ' ' + item.file + ' ' + item.version).toLowerCase().indexOf(query) !== -1;
      return catOk && queryOk;
    });
    var body = $('#artifactBody');
    $('#artifactCount').textContent = rows.length + ' / ' + ARTIFACTS.length + ' 个基线制品 · 仅限内网下载';

    if (!rows.length) {
      body.innerHTML = '<tr><td colspan="9" class="empty">没有匹配的制品。<br>请调整类型筛选或清空检索关键词。</td></tr>';
      return;
    }

    body.innerHTML = rows.map(function (item) {
      return '<tr>' +
        '<td data-label="制品名称"><span class="artifact-name">' +
          '<strong>' + esc(item.name) + '</strong>' +
          '<span class="mono">' + esc(item.file) + '</span>' +
        '</span></td>' +
        '<td data-label="类型"><span class="tag tag-plain">' + esc(item.cat) + '</span></td>' +
        '<td data-label="基线版本" class="mono cell-strong">' + esc(item.version) + '</td>' +
        '<td data-label="架构" class="mono">' + esc(item.arch) + '</td>' +
        '<td data-label="大小" class="num">' + esc(item.size) + '</td>' +
        '<td data-label="已修复 CVE"><span class="tag tag-ok"><i class="state-sq ok"></i>' + esc(item.cve) + '</span></td>' +
        '<td data-label="发布日期" class="mono">' + esc(item.date) + '</td>' +
        '<td data-label="SHA256" class="cell-digest" title="' + esc(item.sha) + '">' + esc(shortDigest(item.sha)) + '</td>' +
        '<td data-label="操作" class="cell-actions">' +
          '<button class="btn btn-sm btn-line" type="button" data-download="' + esc(item.file) + '">下载</button>' +
          '<button class="btn btn-sm btn-line" type="button" data-copy-sha="' + esc(item.file) + '">复制校验值</button>' +
        '</td>' +
      '</tr>';
    }).join('');
  }

  /* ───────────────────────── app form ───────────────────────── */
  function setFieldError(fieldId, message) {
    var field = $('#' + fieldId);
    var error = $('#' + fieldId + 'Error');
    if (!field || !error) return;
    if (message) {
      field.setAttribute('aria-invalid', 'true');
      error.textContent = message;
      error.hidden = false;
    } else {
      field.removeAttribute('aria-invalid');
      error.textContent = '';
      error.hidden = true;
    }
  }

  function validateName() {
    var field = $('#newAppName');
    var value = field.value.trim();
    if (!value) {
      setFieldError('newAppName', '请填写应用名称，用于 CMDB 与仓库命名空间。');
      return false;
    }
    if (value.length > 24) {
      setFieldError('newAppName', '应用名称最多 24 个字符，建议使用行内简称。');
      return false;
    }
    var duplicate = state.apps.some(function (app) { return app.name === value; });
    if (duplicate) {
      setFieldError('newAppName', '已存在同名应用，请改用区分度更高的名称。');
      return false;
    }
    setFieldError('newAppName', '');
    return true;
  }

  function validateCmdb() {
    var field = $('#newAppCmdb');
    var value = field.value.trim().toUpperCase();
    if (!value) {
      setFieldError('newAppCmdb', '请填写 CMDB 编号，可在配置管理平台查询。');
      return false;
    }
    if (!/^CI-APP-\d{5}$/.test(value)) {
      setFieldError('newAppCmdb', 'CMDB 编号格式应为 CI-APP- 加 5 位数字，例如 CI-APP-10520。');
      return false;
    }
    var duplicate = state.apps.some(function (app) { return app.cmdb === value; });
    if (duplicate) {
      setFieldError('newAppCmdb', '该 CMDB 编号已登记，请直接切换到现有应用。');
      return false;
    }
    setFieldError('newAppCmdb', '');
    return true;
  }

  function openNewAppDialog() {
    var dialog = $('#newAppDialog');
    $('#newAppForm').reset();
    setFieldError('newAppName', '');
    setFieldError('newAppCmdb', '');
    dialog.showModal();
    $('#newAppName').focus();
  }

  function saveNewApp() {
    var nameOk = validateName();
    var cmdbOk = validateCmdb();
    if (!nameOk || !cmdbOk) {
      if (!nameOk) $('#newAppName').focus();
      else $('#newAppCmdb').focus();
      return;
    }
    var name = $('#newAppName').value.trim();
    var cmdb = $('#newAppCmdb').value.trim().toUpperCase();
    var tier = $('#newAppTier').value;
    var team = $('#newAppOwner').value.trim() || '待分配团队';
    var slug = 'app-' + cmdb.slice(-5);
    var repo = $('#newAppRepo').value.trim() || ('gitea.bank.internal/core/' + slug);

    var app = {
      id: 'custom-' + cmdb.slice(-5),
      name: name,
      slug: slug,
      cmdb: cmdb,
      tier: tier,
      team: team,
      owner: '待补充',
      repo: repo,
      domain: slug + '.bank.internal',
      coolify: 'coolify.bank.internal/apps/' + slug,
      stack: ['Java 21', 'Spring Boot 3.2', 'PostgreSQL 15', 'Redis 7'],
      runtime: 'OpenJDK 21.0.4（基线 2026-05）',
      db: 'PostgreSQL 15（待纳管）', cache: 'Redis 7（待纳管）',
      instances: 0, health: 'ok', deploy: '未部署',
      errorRate: '—', p95: '—', releases24h: 0
    };

    state.apps.push(app);
    ensureApp(app.id);
    state.builds[app.id] = {
      dev: [makeBuild(app.id, '2026.06.14-1', '409 MB', '刚刚', '#1297')],
      preprod: [],
      prod: []
    };
    state.records[app.id] = [];
    state.appId = app.id;
    state.branch = 'main';
    state.selection = null;
    state.activeRun = null;
    state.search = '';
    state.tier = 'all';
    $('#tierFilter').value = 'all';
    $('#globalSearch').value = '';
    $('#newAppDialog').close();
    renderApps();
    setView('apps');
    var active = $('.app-item[data-app="' + app.id + '"]');
    if (active) active.focus();
    toast('应用 ' + name + ' 已登记，三环境命名空间创建中，预计 1 分钟内完成。', 'ok');
  }

  /* ───────────────────────── wiring ───────────────────────── */
  function init() {
    ensureApp(state.appId);

    $$('.tab').forEach(function (btn) {
      btn.addEventListener('click', function () {
        setView(btn.getAttribute('data-view'), { focusHeading: true });
      });
    });

    $('#appList').addEventListener('click', function (event) {
      var btn = event.target.closest('.app-item');
      if (!btn) return;
      var id = btn.getAttribute('data-app');
      if (!id || id === state.appId) return;
      state.appId = id;
      state.selection = null;
      state.activeRun = null;
      state.branch = 'main';
      state.revealed = {};
      ensureApp(id);
      renderApps();
      renderView();
    });

    $('#tierFilter').addEventListener('change', function () {
      state.tier = $('#tierFilter').value;
      renderApps();
    });

    $('#globalSearch').addEventListener('input', function () {
      state.search = $('#globalSearch').value;
      renderApps();
    });

    $('#appDetail').addEventListener('click', function (event) {
      var btn = event.target.closest('[data-action]');
      if (!btn) return;
      var action = btn.getAttribute('data-action');
      var app = currentApp();
      if (action === 'copy-repo') {
        copyText(app.repo, '已复制仓库地址：' + app.repo);
      } else if (action === 'open-pipeline') {
        setView('pipelines', { focusHeading: true });
      }
    });

    /* account menu */
    var accountBtn = $('#accountBtn');
    var accountMenu = $('#accountMenu');
    function closeAccount() {
      accountMenu.hidden = true;
      accountBtn.setAttribute('aria-expanded', 'false');
    }
    accountBtn.addEventListener('click', function (event) {
      event.stopPropagation();
      var willOpen = accountMenu.hidden;
      accountMenu.hidden = !willOpen;
      accountBtn.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
    });
    accountMenu.addEventListener('click', function (event) {
      var link = event.target.closest('[data-account-action]');
      if (!link) return;
      var action = link.getAttribute('data-account-action');
      closeAccount();
      if (action === 'profile') {
        toast('个人信息：陈屿 · 总行金融科技部 · 平台管理员 · 工号 U-204118', 'info');
      } else if (action === 'password') {
        toast('修改密码需通过行内统一身份认证门户（IAM）操作。', 'warn');
      } else {
        toast('退出登录须通过统一身份认证门户操作。', 'info');
      }
    });
    document.addEventListener('click', function (event) {
      if (!accountMenu.hidden && !event.target.closest('.account')) closeAccount();
    });
    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape' && !accountMenu.hidden) closeAccount();
    });

    /* new app */
    $('#newAppBtn').addEventListener('click', openNewAppDialog);
    $('#newAppSave').addEventListener('click', saveNewApp);
    $('#newAppForm').addEventListener('submit', function (event) {
      event.preventDefault();
      saveNewApp();
    });
    $('#newAppName').addEventListener('blur', function () { if ($('#newAppName').value.trim()) validateName(); });
    $('#newAppCmdb').addEventListener('blur', function () { if ($('#newAppCmdb').value.trim()) validateCmdb(); });

    $$('#promoteDialog [data-close], #newAppDialog [data-close]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var dialog = btn.closest('dialog');
        if (dialog) dialog.close();
      });
    });

    /* pipelines */
    $('#branchSelect').addEventListener('change', function () {
      state.branch = $('#branchSelect').value;
      renderPipelines();
    });

    $('#runList').addEventListener('click', function (event) {
      var btn = event.target.closest('[data-run]');
      if (!btn) return;
      state.activeRun = btn.getAttribute('data-run');
      renderRuns();
      renderStages();
      renderLog();
      var log = $('#logOut');
      if (log) log.focus();
    });

    $('#triggerRunBtn').addEventListener('click', triggerRun);

    /* config */
    $('#diffToggle').addEventListener('change', function () {
      state.diffOnly = $('#diffToggle').checked;
      renderConfig();
    });

    $('#configMatrix').addEventListener('click', function (event) {
      var btn = event.target.closest('[data-reveal]');
      if (!btn) return;
      var key = btn.getAttribute('data-reveal');
      var parts = key.split(':');
      var env = parts[0];
      var varName = parts.slice(1).join(':');
      if (state.revealed[key]) {
        delete state.revealed[key];
      } else {
        state.revealed[key] = true;
        if (env === 'prod') {
          toast('已记录审计：查看 PROD · ' + varName + ' 明文 · 陈屿 · ' + nowTime(), 'warn');
        }
      }
      renderConfig();
      var next = $('[data-reveal="' + key + '"]');
      if (next) next.focus();
    });

    /* images */
    $('#imageEnvs').addEventListener('click', function (event) {
      var btn = event.target.closest('.image-btn');
      if (!btn) return;
      state.selection = { env: btn.getAttribute('data-env'), tag: btn.getAttribute('data-tag') };
      renderImages();
      var next = $('.image-btn[data-env="' + state.selection.env + '"][data-tag="' + state.selection.tag + '"]');
      if (next) next.focus();
    });

    $('#promoteAction').addEventListener('click', openPromoteDialog);
    $('#promoteAck').addEventListener('change', function () {
      $('#promoteConfirm').disabled = !$('#promoteAck').checked;
    });
    $('#promoteConfirm').addEventListener('click', confirmPromote);

    /* artifacts */
    $('#artifactFilters').addEventListener('click', function (event) {
      var chip = event.target.closest('[data-cat]');
      if (!chip) return;
      state.artifactCat = chip.getAttribute('data-cat');
      $$('#artifactFilters [data-cat]').forEach(function (item) {
        var active = item === chip;
        item.classList.toggle('is-active', active);
        item.setAttribute('aria-pressed', active ? 'true' : 'false');
      });
      renderArtifacts();
    });

    $('#artifactSearch').addEventListener('input', function () {
      state.artifactSearch = $('#artifactSearch').value;
      renderArtifacts();
    });

    $('#artifactBody').addEventListener('click', function (event) {
      var download = event.target.closest('[data-download]');
      if (download) {
        var file = download.getAttribute('data-download');
        toast('已加入内网下载队列：' + file + '（限速 20 MB/s，仅内网可达）', 'ok');
        return;
      }
      var copyBtn = event.target.closest('[data-copy-sha]');
      if (copyBtn) {
        var target = ARTIFACTS.filter(function (item) { return item.file === copyBtn.getAttribute('data-copy-sha'); })[0];
        if (target) copyText(target.sha, '已复制 SHA256 校验值：' + shortDigest(target.sha));
      }
    });

    setView('apps');
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
}());
