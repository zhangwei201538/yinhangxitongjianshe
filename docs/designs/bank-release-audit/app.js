(function () {
  'use strict';

  /* ============================================================
     基础工具
     ============================================================ */

  function $(sel, root) { return (root || document).querySelector(sel); }
  function $$(sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); }

  var NS = 'http://www.w3.org/2000/svg';

  function esc(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, function (ch) {
      return ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[ch];
    });
  }

  var WEEK = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];

  function weekday(dateStr) {
    var d = new Date(dateStr + 'T12:00:00');
    return WEEK[d.getDay()] || '';
  }

  function pad2(n) { return (n < 10 ? '0' : '') + n; }

  var clockMs = new Date(2026, 11, 16, 10, 24, 0).getTime();

  function stamp() {
    var d = new Date(clockMs);
    return d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()) +
      ' ' + pad2(d.getHours()) + ':' + pad2(d.getMinutes());
  }

  function bumpClock(min) {
    clockMs += (min || 2) * 60000;
    var el = $('#clock');
    if (el) el.textContent = stamp();
    return stamp();
  }

  function shortHex() {
    var out = '';
    if (window.crypto && window.crypto.getRandomValues) {
      var arr = new Uint8Array(4);
      window.crypto.getRandomValues(arr);
      for (var i = 0; i < arr.length; i++) out += ('0' + arr[i].toString(16)).slice(-2);
      return out;
    }
    while (out.length < 8) out += Math.floor(Math.random() * 0xffff).toString(16);
    return out.slice(0, 8);
  }

  function hex64() {
    var out = '';
    if (window.crypto && window.crypto.getRandomValues) {
      var arr = new Uint8Array(32);
      window.crypto.getRandomValues(arr);
      for (var i = 0; i < arr.length; i++) out += ('0' + arr[i].toString(16)).slice(-2);
      return out;
    }
    while (out.length < 64) out += Math.floor(Math.random() * 0xffffffff).toString(16);
    return out.slice(0, 64);
  }

  function shortSha(sha) { return sha.slice(0, 16) + '…' + sha.slice(-4); }

  /* ============================================================
     岗位
     ============================================================ */

  var PEOPLE = {
    dev: { name: '陈立', role: '研发', title: '开发提交人', stage: 'dev' },
    qa: { name: '周敏', role: '质量', title: '签核人', stage: 'qa' },
    qa2: { name: '赵箐', role: '质量', title: '备岗签核人', stage: 'qa' },
    ops: { name: '李砚', role: '运维', title: '投产审批人', stage: 'ops' }
  };

  /* ============================================================
     待审应用
     ============================================================ */

  var APPS = [
    {
      code: 'CORE', name: '核心账务系统',
      params: {
        window: '01:00–05:00', high: '高风险变更须 02:00 前完成回切演练',
        freeze: 'QA 双人复核后自动冻结', chain: '研发 → 质量 → 运维',
        baseline: '核心账务 v2026.12'
      }
    },
    {
      code: 'PAY', name: '统一支付网关',
      params: {
        window: '00:30–04:00', high: '支付链路变更须 5% 灰度起量',
        freeze: 'QA 签核后人工复核冻结', chain: '研发 → 质量 → 运维',
        baseline: '支付网关 v2026.11'
      }
    },
    {
      code: 'LOAN', name: '信贷审批引擎',
      params: {
        window: '01:30–05:00', high: '额度与利率变更须双人复核',
        freeze: 'QA 签核后自动冻结', chain: '研发 → 质量 → 运维',
        baseline: '信贷引擎 v2026.12'
      }
    },
    {
      code: 'AETHER', name: 'AETHER-OPS',
      params: {
        window: '02:00–04:00', high: '运维平台变更须值班经理确认',
        freeze: 'QA 签核后自动冻结', chain: '研发 → 质量 → 运维',
        baseline: 'AETHER-OPS v3.4'
      }
    },
    {
      code: 'PAAS', name: 'Visual PaaS Demo',
      params: {
        window: '02:00–04:00', high: '演示租户变更不涉及生产资金',
        freeze: 'QA 签核后人工冻结', chain: '研发 → 质量 → 运维',
        baseline: 'PaaS Demo v1.8'
      }
    }
  ];

  function appByCode(code) {
    for (var i = 0; i < APPS.length; i++) if (APPS[i].code === code) return APPS[i];
    return null;
  }

  /* ============================================================
     流程定义
     ============================================================ */

  var STAGE_LABEL = { dev: 'Dev 提交', qa: 'QA 签核冻结', ops: 'Ops 投产审批' };
  var ROLE_OF_STAGE = { dev: '研发', qa: '质量', ops: '运维' };
  var STAGE_NOTE = {
    dev: '登记文档、影响系统与回滚预案后提交送审',
    qa: '须无未闭环差异方可签核并冻结发布包',
    ops: '须发布包完整性校验通过方可审批投产'
  };

  var STATUS = {
    dev_pending: { label: '待 Dev 提交', idx: 0 },
    qa_pending: { label: '待 QA 签核', idx: 1 },
    ops_pending: { label: '待 Ops 审批', idx: 2 },
    live: { label: '已投产', idx: 3 }
  };

  var STAGE_OF_STATUS = { dev_pending: 'dev', qa_pending: 'qa', ops_pending: 'ops' };
  var STATUS_ORDER = { ops_pending: 0, qa_pending: 1, dev_pending: 2, live: 3 };

  /* ============================================================
     数据
     ============================================================ */

  function rec(stage, person, role, action, time, hash) {
    return { stage: stage, person: person, role: role, action: action, time: time, hash: hash || shortHex() };
  }

  var tickets = [
    {
      id: 'TK-20261216-040', app: 'AETHER', windowDate: '2026-12-16', window: '02:00–04:00',
      summary: '数据仓库分区重建脚本与索引优化',
      systems: ['数据仓库 DW'], risk: '中',
      rollback: '保留 12-15 分区快照，执行失败时运行 dw_partition_rollback.sh 回切，预计 12 分钟完成。',
      status: 'live', devActor: '陈立', qaActor: '周敏', opsActor: '李砚',
      bundle: 'RB-20261216-040', createdAt: '2026-12-15 14:08',
      records: [
        rec('dev', '陈立', '研发', '提交变更文档与回滚预案', '2026-12-15 15:20'),
        rec('qa', '周敏', '质量', '签核并冻结 RB-20261216-040', '2026-12-15 18:05'),
        rec('ops', '李砚', '运维', '生产投产审批通过', '2026-12-15 21:40')
      ]
    },
    {
      id: 'TK-20261218-041', app: 'CORE', windowDate: '2026-12-18', window: '01:30–05:00',
      summary: '核心账务利息计提精度修正（HALF_EVEN 舍入）',
      systems: ['核心账务 CORE', '数据仓库 DW'], risk: '高',
      rollback: '保留利息引擎镜像 v2.13.9，回滚由滚动发布控制器执行，20 分钟内完成；T+1 计提差异报表已就绪。',
      status: 'ops_pending', devActor: '陈立', qaActor: '周敏', opsActor: null,
      bundle: 'RB-20261218-041', createdAt: '2026-12-15 09:12',
      records: [
        rec('dev', '陈立', '研发', '提交变更文档与回滚预案', '2026-12-16 09:12'),
        rec('qa', '周敏', '质量', '签核并冻结 RB-20261218-041', '2026-12-16 09:41')
      ]
    },
    {
      id: 'TK-20261219-042', app: 'PAY', windowDate: '2026-12-19', window: '00:30–03:30',
      summary: '手机银行登录风控新增设备指纹校验',
      systems: ['手机银行 MB', '支付网关 PAY'], risk: '高',
      rollback: '关闭设备指纹灰度开关即可回退，无需重新发布；保留 5% 灰度蓄水池用于快速回切。',
      status: 'qa_pending', devActor: '陈立', qaActor: null, opsActor: null,
      bundle: null, createdAt: '2026-12-15 15:34',
      records: [
        rec('dev', '陈立', '研发', '提交变更文档与回滚预案', '2026-12-16 08:50')
      ]
    },
    {
      id: 'TK-20261220-043', app: 'LOAN', windowDate: '2026-12-20', window: '02:00–04:00',
      summary: '征信报送报文校验规则升级至 V3.2',
      systems: ['征信报送 CRS'], risk: '中',
      rollback: '报文校验回退至 V3.1 规则包，历史报文重跑队列已预留 6 小时容量。',
      status: 'qa_pending', devActor: '周敏', qaActor: null, opsActor: null,
      bundle: null, createdAt: '2026-12-15 16:02',
      records: [
        rec('dev', '周敏', '研发', '代班提交变更文档与回滚预案', '2026-12-15 17:26')
      ]
    },
    {
      id: 'TK-20261223-044', app: 'CORE', windowDate: '2026-12-23', window: '01:00–03:00',
      summary: '反洗钱名单库增量同步批次优化',
      systems: ['反洗钱 AML'], risk: '中',
      rollback: '同步批次回退至单线程模式，名单库保留双版本目录，回切耗时约 8 分钟。',
      status: 'qa_pending', devActor: '陈立', qaActor: null, opsActor: null,
      bundle: null, createdAt: '2026-12-16 09:44',
      records: [
        rec('dev', '陈立', '研发', '提交变更文档与回滚预案', '2026-12-16 10:40')
      ]
    },
    {
      id: 'TK-20261225-045', app: 'CORE', windowDate: '2026-12-25', window: '02:00–04:00',
      summary: '柜面终端交易凭证打印模板合规改版',
      systems: ['柜面终端 TEL'], risk: '低',
      rollback: '打印模板版本化，柜面客户端回退上一模板包即可，无需停机。',
      status: 'dev_pending', devActor: null, qaActor: null, opsActor: null,
      bundle: null, createdAt: '2026-12-16 08:22',
      records: []
    },
    {
      id: 'TK-20261226-046', app: 'LOAN', windowDate: '2026-12-26', window: '01:00–04:00',
      summary: '信贷中台额度冻结接口限流与熔断',
      systems: ['信贷中台 LOAN', '支付网关 PAY'], risk: '高',
      rollback: '限流阈值回退至基线 300 TPS，熔断开关由配置中心热更新，生效时间小于 30 秒。',
      status: 'ops_pending', devActor: '陈立', qaActor: '周敏', opsActor: null,
      bundle: 'RB-20261226-046', createdAt: '2026-12-15 11:15',
      records: [
        rec('dev', '陈立', '研发', '提交变更文档与回滚预案', '2026-12-15 11:15'),
        rec('qa', '周敏', '质量', '签核并冻结 RB-20261226-046', '2026-12-16 10:18')
      ]
    },
    {
      id: 'TK-20261222-047', app: 'AETHER', windowDate: '2026-12-22', window: '01:00–03:00',
      summary: 'AETHER-OPS 巡检机器人凭据轮换策略下发',
      systems: ['AETHER-OPS 平台'], risk: '中',
      rollback: '回退至上一版凭据信封，机器人双凭据并行 24 小时后吊销旧凭据。',
      status: 'dev_pending', devActor: null, qaActor: null, opsActor: null,
      bundle: null, createdAt: '2026-12-16 10:02',
      records: []
    },
    {
      id: 'TK-20261226-048', app: 'PAAS', windowDate: '2026-12-26', window: '02:00–04:00',
      summary: 'Visual PaaS Demo 演示租户依赖基线升级',
      systems: ['Visual PaaS Demo'], risk: '低',
      rollback: '演示租户按快照重建，依赖回退至 v1.8 基线，预计 6 分钟。',
      status: 'dev_pending', devActor: null, qaActor: null, opsActor: null,
      bundle: null, createdAt: '2026-12-16 10:20',
      records: []
    }
  ];

  var diffs = [
    {
      id: 'D-01', app: 'CORE', ticket: 'TK-20261218-041', item: 'app.version', type: 'conflict',
      doc: 'v2.14.3', platform: 'v2.14.2', system: '核心账务 CORE', owner: '陈立',
      note: '变更文档声明的应用版本高于配置中心登记版本，属于“文档先行”，投产将以平台版本为准。',
      suggestion: '若确需升级至 v2.14.3，请补齐版本升级变更单后重新比对；否则采纳平台登记值。',
      resolved: false, resolution: null, reviewer: null, reviewedAt: null
    },
    {
      id: 'D-02', app: 'CORE', ticket: 'TK-20261218-041', item: 'db.pool.max', type: 'match',
      doc: '200', platform: '200', system: '核心账务 CORE', owner: '陈立',
      note: '连接池上限一致，符合容量评审结论。', suggestion: '无需处理。',
      resolved: true, resolution: '一致', reviewer: '系统', reviewedAt: '2026-12-16 09:26'
    },
    {
      id: 'D-03', app: 'CORE', ticket: 'TK-20261218-041', item: 'job.interest.cron', type: 'conflict',
      doc: '0 30 2 * * ?', platform: '0 0 2 * * ?', system: '核心账务 CORE', owner: '陈立',
      note: '计提批次启动时间相差 30 分钟，文档时间落在投产窗口开始之前，存在跨窗口执行风险。',
      suggestion: '统一为平台登记值 02:00 启动，或同步调整投产窗口后再执行。',
      resolved: false, resolution: null, reviewer: null, reviewedAt: null
    },
    {
      id: 'D-04', app: 'CORE', ticket: 'TK-20261218-041', item: 'white.list.enabled', type: 'unregistered',
      doc: '—', platform: 'true', system: '核心账务 CORE', owner: '陈立',
      note: '平台已存在白名单开关但变更文档未登记，无法判断灰度意图与关闭条件。',
      suggestion: '补登记该开关的变更说明与关闭计划，再行复核。',
      resolved: false, resolution: null, reviewer: null, reviewedAt: null
    },
    {
      id: 'D-05', app: 'CORE', ticket: 'TK-20261218-041', item: 'node core-db-02 心跳', type: 'blocked',
      doc: '—', platform: '心跳丢失 42 分钟', system: '核心账务 CORE', owner: '李砚',
      note: '备用库节点离线，冻结包无法完成全量校验；比对结果整体不可信。',
      suggestion: '需运维完成人工核验放行，或等待网络组恢复节点心跳后重新比对。',
      resolved: false, resolution: null, reviewer: null, reviewedAt: null
    },
    {
      id: 'D-06', app: 'PAY', ticket: 'TK-20261219-042', item: 'cache.ttl.seconds', type: 'conflict',
      doc: '3600', platform: '1800', system: '手机银行 MB', owner: '陈立',
      note: '登录态缓存时长不一致，文档值会延长风控样本留存 30 分钟。',
      suggestion: '以平台值 1800 秒为准，避免灰度期间缓存穿透。',
      resolved: false, resolution: null, reviewer: null, reviewedAt: null
    },
    {
      id: 'D-07', app: 'PAY', ticket: 'TK-20261219-042', item: 'gray.ratio', type: 'match',
      doc: '5%', platform: '5%', system: '手机银行 MB', owner: '陈立',
      note: '灰度比例与容量评审一致。', suggestion: '无需处理。',
      resolved: true, resolution: '一致', reviewer: '系统', reviewedAt: '2026-12-16 09:26'
    },
    {
      id: 'D-08', app: 'CORE', ticket: 'TK-20261218-041', item: 'feature.interest.fix', type: 'unregistered',
      doc: 'on', platform: '—', system: '核心账务 CORE', owner: '陈立',
      note: '变更文档声明了利息修正开关，但平台尚未登记该变量，投产时不会生效。',
      suggestion: '在配置中心补登记该开关，或从文档中删除以免误导。',
      resolved: false, resolution: null, reviewer: null, reviewedAt: null
    },
    {
      id: 'D-09', app: 'LOAN', ticket: 'TK-20261220-043', item: 'db.pool.max', type: 'match',
      doc: '120', platform: '120', system: '征信报送 CRS', owner: '周敏',
      note: '连接池与报送批次并发匹配。', suggestion: '无需处理。',
      resolved: true, resolution: '一致', reviewer: '系统', reviewedAt: '2026-12-15 17:30'
    },
    {
      id: 'D-10', app: 'PAY', ticket: 'TK-20261219-042', item: 'log.level', type: 'match',
      doc: 'INFO', platform: 'INFO', system: '手机银行 MB', owner: '陈立',
      note: '日志级别一致，不含敏感字段。', suggestion: '无需处理。',
      resolved: true, resolution: '一致', reviewer: '系统', reviewedAt: '2026-12-16 09:26'
    },
    {
      id: 'D-11', app: 'LOAN', ticket: 'TK-20261220-043', item: 'report.schema', type: 'conflict',
      doc: 'V3.2', platform: 'V3.1', system: '征信报送 CRS', owner: '周敏',
      note: '报送报文结构版本未同步，规则包升级后将出现字段校验失败。',
      suggestion: '先完成平台侧 schema 登记，再签核冻结。',
      resolved: false, resolution: null, reviewer: null, reviewedAt: null
    },
    {
      id: 'D-12', app: 'LOAN', ticket: 'TK-20261220-043', item: 'spring.boot.version', type: 'match',
      doc: '3.2.5', platform: '3.2.5', system: '征信报送 CRS', owner: '周敏',
      note: '依赖版本与基线一致。', suggestion: '无需处理。',
      resolved: true, resolution: '一致', reviewer: '系统', reviewedAt: '2026-12-15 17:30'
    }
  ];

  var bundles = [
    {
      id: 'RB-20261216-040', app: 'AETHER', ticket: 'TK-20261216-040', version: 'v2026.12.16-rc1',
      frozenAt: '2026-12-15 18:05', frozenBy: '周敏',
      sha256: '3f7a91c25b0d4e689a1f2c378d6b0e542c9f7a136e4d8b251f0a3c795d8e2b64',
      verified: 'pass', verifiedAt: '2026-12-15 20:12', size: '42.6 MB', files: 186
    },
    {
      id: 'RB-20261218-041', app: 'CORE', ticket: 'TK-20261218-041', version: 'v2026.12.18-rc2',
      frozenAt: '2026-12-16 09:41', frozenBy: '周敏',
      sha256: '9c2e5f187a3b6d04e8f1a2c93d5b7e601a4c8f236b9d0e572f8a5c317e4b9d06',
      verified: 'pass', verifiedAt: '2026-12-16 09:56', size: '61.4 MB', files: 214
    },
    {
      id: 'RB-20261226-046', app: 'LOAN', ticket: 'TK-20261226-046', version: 'v2026.12.26-rc1',
      frozenAt: '2026-12-16 10:18', frozenBy: '周敏',
      sha256: '5b8d2f73c14a69e09f3b7c25d862a4e10c7f5b398e2d6a14b3f9c0574a1e8d62',
      verified: 'unverified', verifiedAt: null, size: '55.1 MB', files: 203
    }
  ];

  var rules = [
    {
      id: 'RG-CHG-014', cat: '变更管理', title: '变更单须登记回滚预案与影响系统',
      excerpt: '所有生产变更须在变更单中登记投产窗口、影响系统清单与可执行的回滚预案，缺一不可进入审批。',
      body: [
        '回滚预案须写明回切手段、触发条件与预计耗时，不接受“视情况回滚”等模糊表述。',
        '影响系统须细化到系统简称与代码，跨系统变更须同时登记上下游依赖。',
        '未登记回滚预案的变更单不得提交送审，审批流水不予受理。'
      ],
      date: '2026-09-01', related: 9
    },
    {
      id: 'RG-SOD-007', cat: '权限分离', title: '提交、签核与投产审批不得同人兼任',
      excerpt: '同一自然人不得在同一变更单中担任两个及以上签核岗位，系统须在提交与签核环节强制校验。',
      body: [
        '研发提交人与质量签核人不得为同一自然人，包含代班、转授权场景。',
        '质量签核人与运维投产审批人不得为同一自然人。',
        '违反 SoD 的操作须实时阻断，并写入审计日志，记录双方身份与时间。'
      ],
      date: '2026-06-15', related: 9
    },
    {
      id: 'RG-DOC-021', cat: '变更管理', title: '投产前 24 小时完成文档与平台变量二次比对',
      excerpt: '变更文档声明值须与配置中心登记值逐项比对，冲突项、未登记项与离线节点阻断项在冻结前闭环。',
      body: [
        '比对矩阵须覆盖应用版本、连接池、定时任务、开关与灰度比例等关键变量。',
        '冲突项须在冻结前给出处置结论：采纳平台值或登记变更并复核。',
        '节点心跳丢失导致的阻断项，不得以“经验判断”绕过，须人工核验留痕。'
      ],
      date: '2026-10-08', related: 12
    },
    {
      id: 'RG-AUD-003', cat: '审计留痕', title: '冻结发布包须留存 SHA256 与签核人',
      excerpt: 'ReleaseBundle 一旦冻结不可覆盖，须登记 SHA256、冻结人与冻结时间，支持任意时点回溯。',
      body: [
        '每次冻结生成新的发布包版本，历史版本永久保留，禁止物理删除。',
        '投产前须完成完整性校验，摘要不一致立即停止投产并上报。',
        '审计日志与发布包清单须可交叉检索，定位到具体签核动作。'
      ],
      date: '2026-04-20', related: 3
    },
    {
      id: 'RG-WIN-012', cat: '投产窗口', title: '高风险变更仅限 01:00–05:00 窗口投产',
      excerpt: '被评定为高风险的变更只能在凌晨窗口执行，且须运维值守与回滚预案双人复核。',
      body: [
        '高风险变更不得安排在节假日前后首个工作日窗口。',
        '窗口内同一系统不得并行两个高风险变更。',
        '窗口开始前 30 分钟须完成发布包完整性校验并记录结果。'
      ],
      date: '2026-07-01', related: 4
    },
    {
      id: 'RG-DAT-009', cat: '数据安全', title: '生产配置敏感项须脱敏登记',
      excerpt: '数据库连接串、密钥与账号口令在比对矩阵与审计日志中一律脱敏展示，禁止明文入库。',
      body: [
        '比对矩阵仅展示脱敏后的连接串与变量名，不含口令片段。',
        '审计日志中的敏感字段须在写入前完成脱敏。',
        '导出与截图须经数据安全岗审批，并登记导出用途。'
      ],
      date: '2026-05-12', related: 2
    }
  ];

  var audit = [
    {
      time: '2026-12-16 10:18', app: 'LOAN', type: '审批', object: 'TK-20261226-046', actor: '周敏 · 质量', result: '通过',
      text: '签核并冻结 RB-20261226-046', hash: '6b1e9d04'
    },
    {
      time: '2026-12-16 10:12', app: 'CORE', type: '比对', object: 'TK-20261218-041', actor: '陈立 · 研发', result: '待复核',
      text: '二次比对完成：2 项冲突 / 2 项未登记 / 1 项阻断', hash: '2d8a4f61'
    },
    {
      time: '2026-12-16 09:56', app: 'CORE', type: '校验', object: 'RB-20261218-041', actor: '李砚 · 运维', result: '通过',
      text: 'SHA256 与冻结记录一致', hash: '9f3a2c71'
    },
    {
      time: '2026-12-16 09:41', app: 'CORE', type: '审批', object: 'TK-20261218-041', actor: '周敏 · 质量', result: '通过',
      text: '签核并冻结 RB-20261218-041', hash: '7c4b0e93'
    },
    {
      time: '2026-12-16 09:12', app: 'CORE', type: '变更单', object: 'TK-20261218-041', actor: '陈立 · 研发', result: '通过',
      text: '提交变更文档：核心账务利息计提精度修正', hash: 'e15d8b27'
    },
    {
      time: '2026-12-15 18:05', app: 'AETHER', type: '审批', object: 'TK-20261216-040', actor: '周敏 · 质量', result: '通过',
      text: '签核并冻结 RB-20261216-040', hash: '3a9f6c12'
    },
    {
      time: '2026-12-15 17:34', app: 'PAY', type: '比对', object: 'TK-20261219-042', actor: '陈立 · 研发', result: '待复核',
      text: '发现 1 项缓存时长冲突，其余比对项一致', hash: 'b7204de8'
    },
    {
      time: '2026-12-15 16:48', app: 'AETHER', type: '校验', object: 'RB-20261216-040', actor: '李砚 · 运维', result: '通过',
      text: '投产前完整性校验通过', hash: '4c8e1a95'
    },
    {
      time: '2026-12-15 15:20', app: 'AETHER', type: '变更单', object: 'TK-20261216-040', actor: '陈立 · 研发', result: '通过',
      text: '提交变更文档：数据仓库分区重建', hash: '0d6b3f84'
    },
    {
      time: '2026-12-15 18:02', app: 'LOAN', type: '审批', object: 'TK-20261220-043', actor: '周敏 · 质量', result: '阻断',
      text: 'SoD 拦截：提交人与签核人为同一自然人', hash: '8e2c5a07'
    }
  ];

  /* ============================================================
     全局状态
     ============================================================ */

  var state = {
    view: 'overview',
    app: 'CORE',
    identity: 'dev',
    filters: { tickets: 'all', diff: 'all', audit: 'all', kb: 'all' },
    search: { tickets: '', diff: '', audit: '', kb: '' },
    expanded: {},
    expandedRules: {},
    drawer: null,
    focusSel: null,
    pending: null,
    lastCompare: '2026-12-16 10:12'
  };

  var VIEW_META = {
    overview: { name: '治理总览' },
    tickets: { name: '投产变更单' },
    diff: { name: 'AI 变量比对' },
    sod: { name: '三权分立审批' },
    bundles: { name: '冻结发布包' },
    knowledge: { name: '规范知识库与审计' }
  };

  /* ============================================================
     查询辅助
     ============================================================ */

  function person() { return PEOPLE[state.identity]; }

  function appInfo(code) { return appByCode(code || state.app) || APPS[0]; }

  function appTickets(code) {
    var key = code || state.app;
    return tickets.filter(function (t) { return t.app === key; });
  }

  function appDiffs(code) {
    var key = code || state.app;
    return diffs.filter(function (d) { return d.app === key; });
  }

  function appBundles(code) {
    var key = code || state.app;
    return bundles.filter(function (b) { return b.app === key; });
  }

  function ticketById(id) {
    for (var i = 0; i < tickets.length; i++) if (tickets[i].id === id) return tickets[i];
    return null;
  }

  function bundleById(id) {
    for (var i = 0; i < bundles.length; i++) if (bundles[i].id === id) return bundles[i];
    return null;
  }

  function diffsOf(id) {
    return diffs.filter(function (d) { return d.ticket === id; });
  }

  function openDiffsOf(id) {
    return diffsOf(id).filter(function (d) { return !d.resolved && d.type !== 'match'; });
  }

  function stageRecord(t, stage) {
    for (var i = t.records.length - 1; i >= 0; i--) {
      if (t.records[i].stage === stage) return t.records[i];
    }
    return null;
  }

  function sodBlocked(t, p) {
    return t.status === 'qa_pending' && t.devActor && t.devActor === p.name;
  }

  function actionable(t, identityId) {
    var p = PEOPLE[identityId];
    if (!p || t.status === 'live') return false;
    if (STAGE_OF_STATUS[t.status] !== p.stage) return false;
    if (sodBlocked(t, p)) return false;
    return true;
  }

  function myTodos() {
    return appTickets().filter(function (t) { return actionable(t, state.identity); });
  }

  /* ============================================================
     通知与日志
     ============================================================ */

  function toast(title, body, tone) {
    var wrap = $('#toasts');
    if (!wrap) return;
    var box = document.createElement('div');
    box.className = 'toast' + (tone === 'red' ? ' is-red' : '');
    var t = document.createElement('p');
    t.className = 'toast-title';
    t.textContent = title;
    var b = document.createElement('p');
    b.className = 'toast-text';
    b.textContent = body || '';
    box.appendChild(t);
    if (body) box.appendChild(b);
    wrap.appendChild(box);
    window.setTimeout(function () {
      if (box.parentNode) box.parentNode.removeChild(box);
    }, 4600);
  }

  function logEvent(type, object, result, text) {
    var p = person();
    audit.unshift({
      time: bumpClock(2),
      app: state.app,
      type: type,
      object: object,
      actor: p.name + ' · ' + p.role,
      result: result,
      text: text,
      hash: shortHex()
    });
  }

  /* ============================================================
     通用片段
     ============================================================ */

  function tag(text, cls) {
    return '<span class="tag ' + (cls || '') + '">' + esc(text) + '</span>';
  }

  function statusTag(t) {
    var s = STATUS[t.status];
    var cls = t.status === 'live' ? 'is-green' : '';
    return '<span class="tag ' + cls + '">' + esc(s.label) + '</span>';
  }

  function riskTag(risk) {
    return '<span class="tag ' + (risk === '高' ? 'is-red' : '') + '">' + esc(risk) + '风险</span>';
  }

  function resultTag(result) {
    var cls = result === '阻断' ? 'is-red' : (result === '待复核' ? '' : 'is-green');
    return '<span class="tag ' + cls + '">' + esc(result) + '</span>';
  }

  function sysTags(list) {
    return list.map(function (s) { return tag(s); }).join('');
  }

  function windowCell(t) {
    return '<span class="cell-mono">' + esc(t.windowDate) + '</span>' +
      '<span class="cell-sub">' + esc(weekday(t.windowDate)) + ' · ' + esc(t.window) + '</span>';
  }

  function diffSummary(id) {
    var open = openDiffsOf(id);
    if (!open.length) return '<span class="cell-sub">无未闭合差异</span>';
    var c = open.filter(function (d) { return d.type === 'conflict'; }).length;
    var u = open.filter(function (d) { return d.type === 'unregistered'; }).length;
    var b = open.filter(function (d) { return d.type === 'blocked'; }).length;
    var parts = [];
    if (c) parts.push('冲突 ' + c);
    if (u) parts.push('未登记 ' + u);
    if (b) parts.push('阻断 ' + b);
    return '<span class="cell-mono">' + esc(parts.join(' · ')) + '</span>';
  }

  /* ============================================================
     参数区
     ============================================================ */

  var BUNDLE_PARAMS = [
    { k: '摘要算法', v: 'SHA-256（64 位十六进制）' },
    { k: '冻结策略', v: '签核即冻结，历史版本不可覆盖' },
    { k: '校验时点', v: '投产窗口开始前 30 分钟' },
    { k: '留存期限', v: '永久留档 · RG-AUD-003' }
  ];

  function paramMarkup(rows) {
    return rows.map(function (r) {
      return '<div><dt>' + esc(r.k) + '</dt><dd>' + esc(r.v) + '</dd></div>';
    }).join('');
  }

  function renderParams() {
    var a = appInfo();
    var rows = [
      { k: '应用代码', v: a.code },
      { k: '投产窗口', v: a.params.window },
      { k: '高风险限制', v: a.params.high },
      { k: '冻结策略', v: a.params.freeze },
      { k: '审批链', v: a.params.chain },
      { k: '版本基线', v: a.params.baseline }
    ];
    var html = paramMarkup(rows);
    ['#app-params', '#app-params-tickets'].forEach(function (sel) {
      var box = $(sel);
      if (box) box.innerHTML = html;
    });
    var bp = $('#bundle-params');
    if (bp) bp.innerHTML = paramMarkup(BUNDLE_PARAMS);
  }

  /* ============================================================
     应用导航
     ============================================================ */

  function renderAppNav() {
    var box = $('#app-list');
    if (!box) return;
    box.innerHTML = APPS.map(function (a) {
      var inFlight = appTickets(a.code).filter(function (t) { return t.status !== 'live'; }).length;
      return '<button class="app-item" type="button" data-action="switch-app" data-app="' + esc(a.code) + '"' +
        (a.code === state.app ? ' aria-current="true"' : '') + '>' +
        '<span class="app-text">' +
        '<span class="app-name">' + esc(a.name) + '</span>' +
        '<span class="app-code">' + esc(a.code) + '</span>' +
        '</span>' +
        '<span class="app-count">' + (inFlight || '—') + '</span>' +
        '</button>';
    }).join('');
  }

  function renderContext() {
    var a = appInfo();
    var ca = $('#context-app');
    var cc = $('#context-code');
    var note = $('#overview-app-note');
    if (ca) ca.textContent = a.name;
    if (cc) cc.textContent = a.code;
    if (note) note.textContent = '当前应用：' + a.name;
  }

  /* ============================================================
     总览
     ============================================================ */

  function renderKpis() {
    var box = $('#kpi-grid');
    if (!box) return;
    var list = appTickets();
    var live = list.filter(function (t) { return t.status === 'live'; }).length;
    var inFlight = list.length - live;
    var windows = {};
    list.forEach(function (t) { if (t.status !== 'live') windows[t.windowDate] = 1; });
    var winCount = Object.keys(windows).length;
    var openReview = appDiffs().filter(function (d) { return !d.resolved && d.type !== 'match'; });
    var conflicts = openReview.filter(function (d) { return d.type === 'conflict'; }).length;
    var unreg = openReview.filter(function (d) { return d.type === 'unregistered'; }).length;
    var blocked = openReview.filter(function (d) { return d.type === 'blocked'; }).length;
    var blockedDiff = openReview.filter(function (d) { return d.type === 'blocked'; })[0];
    var mine = myTodos().length;
    var p = person();

    var items = [
      { label: '在途变更单', value: inFlight, sub: '覆盖 ' + winCount + ' 个待投产窗口' },
      { label: '待本岗位处理', value: mine, sub: '以 ' + p.name + ' · ' + p.role + ' 身份计' },
      { label: '未闭合差异', value: conflicts + unreg, sub: '冲突 ' + conflicts + ' · 未登记 ' + unreg },
      {
        label: '离线阻断节点', value: blocked,
        sub: blockedDiff ? blockedDiff.system + ' 节点心跳丢失' : '全部节点心跳正常',
        red: blocked > 0
      }
    ];

    box.innerHTML = items.map(function (it) {
      return '<div class="stat">' +
        '<p class="stat-label">' + esc(it.label) + '</p>' +
        '<p class="stat-value' + (it.red ? ' is-red' : '') + '">' + esc(it.value) + '</p>' +
        '<p class="stat-sub">' + esc(it.sub) + '</p>' +
        '</div>';
    }).join('');
  }

  function renderChart() {
    var svg = $('#trend-chart');
    if (!svg) return;
    while (svg.firstChild) svg.removeChild(svg.firstChild);

    var windows = [];
    appTickets().forEach(function (t) { if (windows.indexOf(t.windowDate) < 0) windows.push(t.windowDate); });
    windows.sort();

    var rows = windows.map(function (d) {
      var count = appTickets().filter(function (t) { return t.windowDate === d; }).length;
      var open = appDiffs().filter(function (x) {
        if (x.resolved || x.type === 'match' || x.type === 'blocked') return false;
        var t = ticketById(x.ticket);
        return t && t.windowDate === d;
      }).length;
      return { date: d, count: count, open: open };
    });

    var meta = $('#chart-meta');
    if (!rows.length) {
      svg.setAttribute('aria-label', '当前应用暂无投产窗口');
      if (meta) meta.textContent = '当前应用暂无投产窗口';
      return;
    }

    var W = 640, H = 220, padL = 36, padR = 10, padT = 18, padB = 36;
    var plotW = W - padL - padR;
    var plotH = H - padT - padB;
    var maxV = 1;
    rows.forEach(function (r) { maxV = Math.max(maxV, r.count, r.open); });
    var top = Math.ceil(maxV / 2) * 2;

    function yOf(v) { return padT + plotH * (1 - v / top); }

    [0, top / 2, top].forEach(function (v) {
      var line = document.createElementNS(NS, 'line');
      line.setAttribute('x1', padL);
      line.setAttribute('x2', W - padR);
      line.setAttribute('y1', yOf(v));
      line.setAttribute('y2', yOf(v));
      line.setAttribute('class', v === 0 ? 'axis' : 'grid-line');
      svg.appendChild(line);

      var label = document.createElementNS(NS, 'text');
      label.setAttribute('x', padL - 8);
      label.setAttribute('y', yOf(v) + 3);
      label.setAttribute('text-anchor', 'end');
      label.setAttribute('class', 'y-label');
      label.textContent = String(v);
      svg.appendChild(label);
    });

    var groupW = plotW / rows.length;
    var barW = Math.min(20, Math.max(8, groupW * 0.26));

    rows.forEach(function (r, i) {
      var cx = padL + groupW * i + groupW / 2;

      function bar(value, offset, cls) {
        if (value <= 0) return;
        var rect = document.createElementNS(NS, 'rect');
        var y = yOf(value);
        rect.setAttribute('x', cx + offset - barW / 2);
        rect.setAttribute('y', y);
        rect.setAttribute('width', barW);
        rect.setAttribute('height', Math.max(1, yOf(0) - y));
        rect.setAttribute('class', cls);
        svg.appendChild(rect);

        var val = document.createElementNS(NS, 'text');
        val.setAttribute('x', cx + offset);
        val.setAttribute('y', y - 4);
        val.setAttribute('text-anchor', 'middle');
        val.setAttribute('class', 'bar-value');
        val.textContent = String(value);
        svg.appendChild(val);
      }

      bar(r.count, -barW / 2 - 2, 'bar-ticket');
      bar(r.open, barW / 2 + 2, 'bar-diff');

      var xl = document.createElementNS(NS, 'text');
      xl.setAttribute('x', cx);
      xl.setAttribute('y', H - padB + 18);
      xl.setAttribute('text-anchor', 'middle');
      xl.setAttribute('class', 'x-label');
      xl.textContent = r.date.slice(5);
      svg.appendChild(xl);
    });

    var summary = rows.map(function (r) { return r.date + ' 变更 ' + r.count + ' 项、未闭合差异 ' + r.open + ' 项'; }).join('；');
    svg.setAttribute('aria-label', appInfo().name + '投产窗口序列：' + summary);

    if (meta) meta.textContent = rows.length + ' 个窗口 · ' + rows[0].date + ' 至 ' + rows[rows.length - 1].date;
  }

  function renderTodos() {
    var box = $('#todo-list');
    var meta = $('#todo-meta');
    if (!box) return;
    var list = myTodos();
    var p = person();
    if (meta) meta.textContent = p.name + ' · ' + p.role + ' · ' + list.length + ' 项';

    if (!list.length) {
      box.innerHTML = '<p class="mini-empty">当前应用在此岗位没有待办。可切换左侧应用或右上角行员身份查看其他环节。</p>';
      return;
    }

    box.innerHTML = list.map(function (t) {
      return '<div class="task-row">' +
        '<div>' +
        '<span class="task-id">' + esc(t.id) + '</span>' +
        '<span class="task-summary">' + esc(t.summary) + '</span>' +
        '<span class="task-meta">' + esc(STAGE_LABEL[STAGE_OF_STATUS[t.status]]) + ' · ' + esc(t.windowDate) + ' ' + esc(t.window) + '</span>' +
        '</div>' +
        '<button class="btn btn-sm" type="button" data-action="goto-stage" data-id="' + esc(t.id) + '">处理</button>' +
        '</div>';
    }).join('');
  }

  function renderWindowLoad() {
    var box = $('#window-load');
    if (!box) return;
    var list = appTickets();
    var windows = [];
    list.forEach(function (t) { if (windows.indexOf(t.windowDate) < 0) windows.push(t.windowDate); });
    windows.sort();

    if (!windows.length) {
      box.innerHTML = '<p class="mini-empty">当前应用暂无已登记窗口。</p>';
      return;
    }

    box.innerHTML = '<div class="load-grid">' + windows.map(function (d) {
      var day = list.filter(function (t) { return t.windowDate === d; });
      var open = day.reduce(function (n, t) { return n + openDiffsOf(t.id).length; }, 0);
      return '<div class="load-cell">' +
        '<p class="load-date">' + esc(d) + '</p>' +
        '<p class="load-wd">' + esc(weekday(d)) + '</p>' +
        '<p class="load-count">' + day.length + '</p>' +
        '<p class="load-sub">未闭合差异 ' + open + '</p>' +
        '</div>';
    }).join('') + '</div>';
  }

  function renderAuditStream() {
    var box = $('#audit-stream');
    if (!box) return;
    var list = audit.filter(function (a) { return a.app === state.app; }).slice(0, 6);
    if (!list.length) {
      box.innerHTML = '<p class="mini-empty">当前应用暂无审计事件。</p>';
      return;
    }
    box.innerHTML = list.map(function (a) {
      return '<div class="audit-line">' +
        '<div class="audit-line-top">' +
        '<span class="audit-time">' + esc(a.time) + '</span>' +
        resultTag(a.result) +
        '<span class="audit-time">' + esc(a.actor) + '</span>' +
        '</div>' +
        '<p class="audit-text">' + esc(a.text) + '</p>' +
        '</div>';
    }).join('');
  }

  function renderAppTable() {
    var body = $('#app-body');
    if (!body) return;

    body.innerHTML = APPS.map(function (a) {
      var list = appTickets(a.code);
      var inFlight = list.filter(function (t) { return t.status !== 'live'; });
      var open = appDiffs(a.code).filter(function (d) { return !d.resolved && d.type !== 'match'; });
      var blocked = open.filter(function (d) { return d.type === 'blocked'; }).length;
      var dates = inFlight.map(function (t) { return t.windowDate; }).sort();
      var recent = dates.length ? dates[dates.length - 1] : '—';
      var status = blocked
        ? tag('阻断待处置', 'is-red')
        : (open.length ? tag('差异待复核') : (inFlight.length ? tag('审批中') : tag('无在途', 'is-green')));

      return '<tr data-action="switch-app" data-app="' + esc(a.code) + '" tabindex="0" aria-label="切换到' + esc(a.name) + '">' +
        '<td data-label="应用"><span class="cell-strong">' + esc(a.name) + '</span>' +
        (a.code === state.app ? '<span class="cell-sub">当前应用</span>' : '') + '</td>' +
        '<td data-label="代码"><span class="cell-mono">' + esc(a.code) + '</span></td>' +
        '<td data-label="在途变更">' + inFlight.length + '</td>' +
        '<td data-label="未闭合差异">' + open.length + '</td>' +
        '<td data-label="最近窗口"><span class="cell-mono">' + esc(recent) + '</span></td>' +
        '<td data-label="状态">' + status + '</td>' +
        '</tr>';
    }).join('');
  }

  /* ============================================================
     变更单
     ============================================================ */

  function renderTickets() {
    var body = $('#ticket-body');
    if (!body) return;

    var list = appTickets();
    var counts = { all: list.length, dev_pending: 0, qa_pending: 0, ops_pending: 0, live: 0 };
    list.forEach(function (t) { counts[t.status] = (counts[t.status] || 0) + 1; });

    var chips = [
      { key: 'all', label: '全部' },
      { key: 'dev_pending', label: '待 Dev 提交' },
      { key: 'qa_pending', label: '待 QA 签核' },
      { key: 'ops_pending', label: '待 Ops 审批' },
      { key: 'live', label: '已投产' }
    ];
    var chipsBox = $('#ticket-filters');
    if (chipsBox) {
      chipsBox.innerHTML = chips.map(function (c) {
        return '<button class="chip" type="button" data-action="set-filter" data-target="tickets" data-key="' + c.key + '" aria-pressed="' + (state.filters.tickets === c.key) + '">' +
          esc(c.label) + '<span class="chip-count">' + (counts[c.key] || 0) + '</span></button>';
      }).join('');
    }

    var q = state.search.tickets.trim().toLowerCase();
    var rows = list.filter(function (t) {
      if (state.filters.tickets !== 'all' && t.status !== state.filters.tickets) return false;
      if (!q) return true;
      return (t.id + ' ' + t.summary + ' ' + t.systems.join(' ')).toLowerCase().indexOf(q) >= 0;
    });

    body.innerHTML = rows.map(function (t) {
      return '<tr data-action="ticket" data-id="' + esc(t.id) + '">' +
        '<td data-label="变更单">' +
        '<button class="link-mono" type="button" data-action="ticket" data-id="' + esc(t.id) + '">' + esc(t.id) + '</button>' +
        '<span class="cell-sub">登记 ' + esc(t.createdAt) + '</span>' +
        '</td>' +
        '<td data-label="投产窗口">' + windowCell(t) + '</td>' +
        '<td data-label="变更摘要"><span class="cell-strong">' + esc(t.summary) + '</span></td>' +
        '<td data-label="影响系统"><div class="cell-systems">' + sysTags(t.systems) + '</div></td>' +
        '<td data-label="风险">' + riskTag(t.risk) + '</td>' +
        '<td data-label="当前环节">' + statusTag(t) + '</td>' +
        '<td data-label="差异">' + diffSummary(t.id) + '</td>' +
        '</tr>';
    }).join('');

    var wrap = $('#ticket-table') ? $('#ticket-table').closest('.table-wrap') : null;
    var empty = $('#ticket-empty');
    if (wrap) wrap.hidden = rows.length === 0;
    if (empty) empty.hidden = rows.length !== 0;
  }

  function openTicketDrawer(id) {
    var t = ticketById(id);
    if (!t) return;
    state.drawer = { type: 'ticket', id: id };

    $('#drawer-kicker').textContent = '变更单 · 详情';
    $('#drawer-title').textContent = t.id;

    var open = openDiffsOf(id);
    var diffLine = open.length
      ? open.map(function (d) {
        var labels = { conflict: '冲突', unregistered: '未登记', blocked: '阻断' };
        return tag(labels[d.type] + ' · ' + d.item, d.type === 'blocked' || d.type === 'conflict' ? 'is-red' : '');
      }).join('')
      : '<span class="tag is-green">无未闭合差异</span>';

    var timeline = t.records.length ? t.records.map(function (r) {
      return '<li class="is-done">' +
        '<div><p class="tl-title">' + esc(r.action) + '</p>' +
        '<p class="tl-meta">' + esc(r.person) + ' · ' + esc(r.role) + ' · ' + esc(r.time) + ' · 指纹 ' + esc(r.hash) + '</p></div>' +
        '</li>';
    }).join('') : '<li><div><p class="tl-title">尚未提交送审</p><p class="tl-meta">等待研发身份在执行审批流水时提交</p></div></li>';

    $('#drawer-body').innerHTML =
      '<div class="drawer-section">' +
      '<p class="doc-kicker">' + esc(appInfo(t.app).name) + ' · ' + esc(STAGE_LABEL[STAGE_OF_STATUS[t.status]] || '流程完成') + '</p>' +
      '<p class="drawer-lede">' + esc(t.summary) + '</p>' +
      '</div>' +
      '<div class="drawer-section">' +
      '<dl class="meta-list">' +
      '<div><dt>投产窗口</dt><dd>' + esc(t.windowDate) + ' ' + esc(weekday(t.windowDate)) + ' · ' + esc(t.window) + '</dd></div>' +
      '<div><dt>影响系统</dt><dd><div class="cell-systems">' + sysTags(t.systems) + '</div></dd></div>' +
      '<div><dt>风险等级</dt><dd>' + riskTag(t.risk) + '</dd></div>' +
      '<div><dt>当前环节</dt><dd>' + statusTag(t) + '</dd></div>' +
      '<div><dt>差异项</dt><dd><div class="stack-tags">' + diffLine + '</div></dd></div>' +
      '<div><dt>冻结发布包</dt><dd>' +
      (t.bundle ? '<button class="link-mono" type="button" data-action="open-bundle" data-id="' + esc(t.bundle) + '">' + esc(t.bundle) + '</button>' : '未冻结') +
      '</dd></div>' +
      '</dl></div>' +
      '<div class="drawer-section">' +
      '<p class="diff-label">回滚预案</p>' +
      '<p class="drawer-lede">' + esc(t.rollback) + '</p>' +
      '</div>' +
      '<div class="drawer-section">' +
      '<p class="diff-label">签核流水</p>' +
      '<ul class="timeline">' + timeline + '</ul>' +
      '</div>';

    $('#drawer-foot').innerHTML =
      '<button class="btn btn-sm" type="button" data-action="goto-diff" data-id="' + esc(t.id) + '">查看比对结果</button>' +
      '<button class="btn btn-sm btn-primary" type="button" data-action="goto-stage" data-id="' + esc(t.id) + '">前往审批环节</button>';

    var dlg = $('#drawer');
    if (dlg && !dlg.open) {
      if (typeof dlg.showModal === 'function') dlg.showModal();
      else dlg.setAttribute('open', '');
    }
  }

  /* ============================================================
     比对矩阵
     ============================================================ */

  var TYPE_META = {
    match: { label: '匹配', cls: 'is-green' },
    conflict: { label: '冲突', cls: 'is-red' },
    unregistered: { label: '未登记', cls: 'is-ink' },
    blocked: { label: '阻断', cls: 'is-red-solid' }
  };

  function renderDiff() {
    var body = $('#diff-body');
    if (!body) return;

    var list = appDiffs();
    var openReview = list.filter(function (d) { return !d.resolved && d.type !== 'match'; });
    var blockedDiff = openReview.filter(function (d) { return d.type === 'blocked'; })[0];
    var counts = {
      all: list.length,
      match: list.filter(function (d) { return d.type === 'match'; }).length,
      conflict: list.filter(function (d) { return d.type === 'conflict'; }).length,
      unregistered: list.filter(function (d) { return d.type === 'unregistered'; }).length,
      blocked: list.filter(function (d) { return d.type === 'blocked'; }).length
    };

    var stats = [
      { label: '匹配项', value: counts.match, sub: '文档与平台一致' },
      { label: '冲突项', value: counts.conflict, sub: '待复核 ' + list.filter(function (d) { return d.type === 'conflict' && !d.resolved; }).length },
      { label: '未登记变更', value: counts.unregistered, sub: '待补登记 ' + list.filter(function (d) { return d.type === 'unregistered' && !d.resolved; }).length },
      { label: '离线阻断', value: counts.blocked, sub: counts.blocked ? '节点心跳丢失' : '无阻断节点', red: counts.blocked > 0 }
    ];
    var statsBox = $('#diff-stats');
    if (statsBox) {
      statsBox.innerHTML = stats.map(function (s) {
        return '<div class="stat">' +
          '<p class="stat-label">' + esc(s.label) + '</p>' +
          '<p class="stat-value' + (s.red ? ' is-red' : '') + '">' + s.value + '</p>' +
          '<p class="stat-sub">' + esc(s.sub) + '</p>' +
          '</div>';
      }).join('');
    }

    var banner = $('#diff-banner');
    if (banner) {
      if (blockedDiff) {
        banner.className = 'banner';
        banner.innerHTML = '<div><strong>阻断：</strong>' + esc(blockedDiff.system) + ' 备用节点心跳丢失，本轮比对无法全量闭环。需运维岗在下方矩阵中完成人工核验放行，阻断项方可闭环。</div>';
        banner.hidden = false;
      } else if (openReview.length > 0) {
        banner.className = 'banner';
        banner.innerHTML = '<div><strong>待复核 ' + openReview.length + ' 项：</strong>冲突与未登记变更须在 QA 签核前全部闭环，否则不得冻结发布包。</div>';
        banner.hidden = false;
      } else if (list.length) {
        banner.className = 'banner is-green';
        banner.innerHTML = '<div><strong>差异已全部闭环：</strong>共 ' + list.length + ' 项比对完成，可进入 QA 签核并冻结 ReleaseBundle。</div>';
        banner.hidden = false;
      } else {
        banner.hidden = true;
      }
    }

    var chips = [
      { key: 'all', label: '全部' },
      { key: 'conflict', label: '冲突' },
      { key: 'unregistered', label: '未登记' },
      { key: 'blocked', label: '阻断' },
      { key: 'match', label: '匹配' }
    ];
    var chipsBox = $('#diff-filters');
    if (chipsBox) {
      chipsBox.innerHTML = chips.map(function (c) {
        return '<button class="chip" type="button" data-action="set-filter" data-target="diff" data-key="' + c.key + '" aria-pressed="' + (state.filters.diff === c.key) + '">' +
          esc(c.label) + '<span class="chip-count">' + (counts[c.key] || 0) + '</span></button>';
      }).join('');
    }

    var q = state.search.diff.trim().toLowerCase();
    var rows = list.filter(function (d) {
      if (state.filters.diff !== 'all' && d.type !== state.filters.diff) return false;
      if (!q) return true;
      return (d.item + ' ' + d.ticket + ' ' + d.system).toLowerCase().indexOf(q) >= 0;
    });

    body.innerHTML = rows.map(function (d) {
      var meta = TYPE_META[d.type] || TYPE_META.match;
      var expanded = !!state.expanded[d.id];
      var row = '<tr data-id="' + esc(d.id) + '">' +
        '<td data-label="配置项"><span class="cell-mono">' + esc(d.item) + '</span>' +
        '<span class="cell-sub">' + esc(d.ticket) + '</span></td>' +
        '<td data-label="判定">' + tag(meta.label, meta.cls) +
        (d.resolved && d.type !== 'match' ? '<span class="cell-sub">已闭环</span>' : '') + '</td>' +
        '<td data-label="变更文档"><span class="cell-mono">' + esc(d.doc) + '</span></td>' +
        '<td data-label="平台登记"><span class="cell-mono">' + esc(d.platform) + '</span></td>' +
        '<td data-label="影响系统"><span class="cell-mono">' + esc(d.system) + '</span></td>' +
        '<td data-label="操作">' +
        '<button class="btn btn-sm" type="button" data-action="diff-expand" data-id="' + esc(d.id) + '">' + (expanded ? '收起' : '展开比对') + '</button>' +
        '</td>' +
        '</tr>';

      if (!expanded) return row;

      var actionBlock;
      if (d.type === 'match') {
        actionBlock = '<span class="tag is-green">无需处理</span>';
      } else if (d.resolved) {
        actionBlock = tag(d.resolution, 'is-green') +
          '<span class="cell-sub">' + esc(d.reviewer) + ' · ' + esc(d.reviewedAt) + '</span>';
      } else if (d.type === 'blocked') {
        actionBlock = '<button class="btn btn-sm" type="button" data-action="diff-resolve" data-id="' + esc(d.id) + '" data-mode="manual">人工核验放行</button>' +
          '<span class="cell-sub">需运维岗操作，并写入审计日志</span>';
      } else {
        actionBlock = '<button class="btn btn-sm" type="button" data-action="diff-resolve" data-id="' + esc(d.id) + '" data-mode="platform">采纳平台值</button>' +
          '<button class="btn btn-sm" type="button" data-action="diff-resolve" data-id="' + esc(d.id) + '" data-mode="register">' +
          (d.type === 'unregistered' ? '补登记变更单' : '登记变更并复核') + '</button>';
      }

      return row + '<tr class="is-detail"><td colspan="6" data-label="">' +
        '<div class="diff-detail">' +
        '<div class="diff-block"><p class="diff-label">变更文档声明值</p><p class="diff-value">' + esc(d.doc) + '</p></div>' +
        '<div class="diff-block"><p class="diff-label">平台登记值</p><p class="diff-value">' + esc(d.platform) + '</p></div>' +
        '<div class="diff-block"><p class="diff-label">比对说明</p><p class="diff-note">' + esc(d.note) + '</p></div>' +
        '<div class="diff-block"><p class="diff-label">处置建议</p><p class="diff-note">' + esc(d.suggestion) + '</p></div>' +
        '<div class="diff-block diff-block-wide"><p class="diff-label">处置动作</p><div class="diff-actions">' + actionBlock + '</div></div>' +
        '</div></td></tr>';
    }).join('');

    var wrap = $('#diff-table') ? $('#diff-table').closest('.table-wrap') : null;
    var empty = $('#diff-empty');
    if (wrap) wrap.hidden = rows.length === 0;
    if (empty) empty.hidden = rows.length !== 0;
  }

  function resolveDiff(id, mode) {
    var d = null;
    for (var i = 0; i < diffs.length; i++) if (diffs[i].id === id) d = diffs[i];
    if (!d) return;
    var p = person();

    if (mode === 'manual' && p.stage !== 'ops') {
      logEvent('比对', d.ticket, '阻断', '越权尝试人工核验放行：' + d.item);
      toast('越权拦截', '人工核验放行仅限运维岗执行，当前身份为' + p.role + '（' + p.name + '）。', 'red');
      renderAll();
      return;
    }

    if (d.type === 'blocked' && mode === 'manual') {
      d.resolution = '人工核验放行';
      d.note = '运维已完成人工核验并放行，节点恢复后须重新执行一次完整性校验。';
    } else if (mode === 'platform') {
      d.resolution = '采纳平台登记值';
    } else {
      d.resolution = d.type === 'unregistered' ? '已补登记变更单' : '已登记变更并复核';
    }

    d.resolved = true;
    d.reviewer = p.name;
    d.reviewedAt = bumpClock(3);

    logEvent('比对', d.ticket, '通过', d.item + ' 已闭环：' + d.resolution);
    toast('差异项已闭环', d.item + ' · ' + d.resolution);
    renderAll();
    state.focusSel = '[data-action="diff-expand"][data-id="' + id + '"]';
    restoreFocus();
  }

  function recompare() {
    var btn = $('[data-action="recompare"]');
    if (btn) {
      btn.disabled = true;
      btn.textContent = '比对中…';
    }
    window.setTimeout(function () {
      var list = appDiffs();
      var blocked = list.filter(function (d) { return !d.resolved && d.type === 'blocked'; }).length;
      var open = list.filter(function (d) { return !d.resolved && d.type !== 'match'; }).length;
      state.lastCompare = bumpClock(1);
      logEvent('比对', appInfo().name + ' 全部变更单', blocked ? '待复核' : '通过',
        '二次比对完成：未闭合 ' + open + ' 项' + (blocked ? '，含 1 个离线节点阻断' : ''));
      toast('比对完成', '未闭合差异 ' + open + ' 项' + (blocked ? ' · 仍有离线节点阻断' : ''), blocked ? 'red' : '');
      var again = $('[data-action="recompare"]');
      if (again) {
        again.disabled = false;
        again.textContent = '重新比对';
      }
      renderAll();
    }, 900);
  }

  /* ============================================================
     三权分立
     ============================================================ */

  function renderSod() {
    var box = $('#sod-list');
    if (!box) return;

    var sorted = appTickets().slice().sort(function (a, b) {
      return (STATUS_ORDER[a.status] - STATUS_ORDER[b.status]) || a.windowDate.localeCompare(b.windowDate);
    });

    var p = person();
    var mine = myTodos().length;
    var meta = $('#sod-meta');
    if (meta) meta.textContent = '当前审批身份：' + p.name + ' · ' + p.role + ' · ' + p.title + ' · 可操作 ' + mine + ' 项';

    renderFlowTable();

    if (!sorted.length) {
      box.innerHTML = '<p class="mini-empty">当前应用暂无变更单。</p>';
      return;
    }

    box.innerHTML = sorted.map(function (t) {
      var cur = STATUS[t.status].idx;
      var live = t.status === 'live';

      var steps = ['dev', 'qa', 'ops'].map(function (key, i) {
        var r = stageRecord(t, key);
        var done = live || i < cur;
        var active = !live && i === cur;
        var stateTag = done ? tag('已完成', 'is-green') : (active ? tag('当前环节', 'is-red') : tag('未开始'));
        var who = '—';
        var time = '—';
        if (r) {
          who = r.person;
          time = r.time;
        } else if (active) {
          who = '等待操作';
          time = '—';
        }
        return '<tr class="' + (active ? 'is-active' : '') + '">' +
          '<td><span class="cell-mono">0' + (i + 1) + '</span> ' + esc(STAGE_LABEL[key]) + '</td>' +
          '<td>' + esc(ROLE_OF_STAGE[key]) + '</td>' +
          '<td>' + esc(who) + '</td>' +
          '<td><span class="cell-mono">' + esc(time) + '</span></td>' +
          '<td>' + stateTag + '</td>' +
          '</tr>';
      }).join('');

      var conflictWarn = '';
      if (t.status === 'qa_pending' && t.devActor === '周敏') {
        conflictWarn = '<div class="sod-warn">本单由 周敏（研发代班）提交，签核须由另一位质量岗人员完成。以 周敏 身份签核将被 SoD 规则实时阻断。</div>';
      }

      var actions;
      if (live) {
        actions = '<div class="sod-buttons">' +
          (t.bundle ? '<button class="btn btn-sm" type="button" data-action="open-bundle" data-id="' + esc(t.bundle) + '">查看发布包</button>' : '') +
          '<button class="btn btn-sm" type="button" data-action="goto-diff" data-id="' + esc(t.id) + '">查看比对结果</button>' +
          '</div>';
      } else if (t.status === 'qa_pending') {
        actions = '<div class="sod-buttons">' +
          '<button class="btn btn-sm btn-danger" type="button" data-action="stage" data-stage="qa" data-id="' + esc(t.id) + '">签核并冻结</button>' +
          '<button class="btn btn-sm" type="button" data-action="goto-diff" data-id="' + esc(t.id) + '">查看比对结果</button>' +
          '</div>';
      } else if (t.status === 'ops_pending') {
        actions = '<div class="sod-buttons">' +
          '<button class="btn btn-sm btn-primary" type="button" data-action="stage" data-stage="ops" data-id="' + esc(t.id) + '">生产投产审批</button>' +
          (t.bundle ? '<button class="btn btn-sm" type="button" data-action="open-bundle" data-id="' + esc(t.bundle) + '">查看发布包</button>' : '') +
          '</div>';
      } else {
        actions = '<div class="sod-buttons">' +
          '<button class="btn btn-sm btn-primary" type="button" data-action="stage" data-stage="dev" data-id="' + esc(t.id) + '">提交送审</button>' +
          '</div>';
      }

      var canOperate = !live && p.stage === STAGE_OF_STATUS[t.status] && !sodBlocked(t, p);
      var stage = STAGE_OF_STATUS[t.status];
      var hint = live
        ? '流程已完成，发布包已归档'
        : '当前环节：<strong>' + esc(STAGE_LABEL[stage]) + '</strong> · 操作岗位：' + esc(ROLE_OF_STAGE[stage]) +
          ' · ' + esc(STAGE_NOTE[stage]) +
          (canOperate ? '' : ' · <span class="sod-hint-note">当前岗位无权操作</span>');

      return '<article class="sod-card" id="sod-' + esc(t.id) + '">' +
        '<div class="sod-card-head">' +
        '<div>' +
        '<p class="sod-id">' + esc(t.id) + ' · ' + esc(t.windowDate) + ' ' + esc(t.window) + '</p>' +
        '<p class="sod-summary">' + esc(t.summary) + '</p>' +
        '</div>' +
        '<div class="sod-tags">' + riskTag(t.risk) + statusTag(t) + '</div>' +
        '</div>' +
        '<table class="sod-table">' +
        '<thead><tr><th scope="col">环节</th><th scope="col">岗位</th><th scope="col">签核人</th><th scope="col">时间</th><th scope="col">状态</th></tr></thead>' +
        '<tbody>' + steps + '</tbody>' +
        '</table>' +
        conflictWarn +
        '<div class="sod-action">' +
        '<p class="sod-hint">' + hint + '</p>' +
        actions +
        '</div>' +
        '</article>';
    }).join('');
  }

  function renderFlowTable() {
    var body = $('#flow-body');
    if (!body) return;
    var rows = [];
    appTickets().forEach(function (t) {
      t.records.forEach(function (r) {
        rows.push({ ticket: t.id, r: r });
      });
    });
    rows.sort(function (a, b) { return b.r.time.localeCompare(a.r.time); });
    rows = rows.slice(0, 12);

    if (!rows.length) {
      body.innerHTML = '<tr><td colspan="6"><span class="cell-sub">当前应用暂无签核记录。</span></td></tr>';
      return;
    }

    body.innerHTML = rows.map(function (row) {
      return '<tr>' +
        '<td data-label="时间"><span class="cell-mono">' + esc(row.r.time) + '</span></td>' +
        '<td data-label="变更单"><button class="link-mono" type="button" data-action="ticket" data-id="' + esc(row.ticket) + '">' + esc(row.ticket) + '</button></td>' +
        '<td data-label="环节"><span class="cell-mono">' + esc(STAGE_LABEL[row.r.stage]) + '</span></td>' +
        '<td data-label="操作人">' + esc(row.r.person) + ' · ' + esc(row.r.role) + '</td>' +
        '<td data-label="动作">' + esc(row.r.action) + '</td>' +
        '<td data-label="摘要指纹"><span class="cell-mono">' + esc(row.r.hash) + '</span></td>' +
        '</tr>';
    }).join('');
  }

  function attemptStage(id, stage) {
    var t = ticketById(id);
    if (!t) return;
    var p = person();
    var current = STAGE_OF_STATUS[t.status];

    if (!current || stage !== current) {
      logEvent('审批', t.id, '阻断', '环节未到达：当前停留在“' + STATUS[t.status].label + '”，不能执行 ' + STAGE_LABEL[stage]);
      toast('环节未到达', t.id + ' 当前停留在“' + STATUS[t.status].label + '”，不能执行该操作。', 'red');
      return;
    }

    if (p.stage !== stage) {
      logEvent('审批', t.id, '阻断', '越权拦截：' + p.name + '（' + p.role + '）尝试执行 ' + STAGE_LABEL[stage]);
      toast('越权拦截', '当前环节需' + ROLE_OF_STAGE[stage] + '岗位操作，你的身份为' + p.role + '（' + p.name + '）。', 'red');
      renderAll();
      return;
    }

    if (stage === 'qa' && sodBlocked(t, p)) {
      logEvent('审批', t.id, '阻断', 'SoD 拦截：提交人与签核人同为 ' + p.name);
      toast('SoD 拦截', '提交人与签核人为同一自然人（' + p.name + '）。请通过右上角账户菜单切换至其他质量岗身份后再签核。', 'red');
      renderAll();
      return;
    }

    if (stage === 'dev') {
      submitTicket(t, p);
      return;
    }

    if (stage === 'qa') {
      openFreeze(t);
      return;
    }

    if (stage === 'ops') {
      openApprove(t);
    }
  }

  function submitTicket(t, p) {
    t.status = 'qa_pending';
    t.devActor = p.name;
    t.records.push(rec('dev', p.name, p.role, '提交变更文档与回滚预案', bumpClock(2)));
    logEvent('变更单', t.id, '通过', '提交变更文档：' + t.summary);
    toast('已提交送审', t.id + ' 进入 QA 签核环节，请质量岗完成比对复核。');
    renderAll();
    focusViewHeading();
  }

  /* ---------- 冻结对话框 ---------- */

  function openFreeze(t) {
    var open = openDiffsOf(t.id);
    var conflicts = open.filter(function (d) { return d.type === 'conflict'; }).length;
    var unreg = open.filter(function (d) { return d.type === 'unregistered'; }).length;
    var blocked = open.filter(function (d) { return d.type === 'blocked'; }).length;

    if (conflicts + unreg + blocked > 0) {
      var reason = '存在未闭环差异（冲突 ' + conflicts + ' · 未登记 ' + unreg + ' · 阻断 ' + blocked + '），不得冻结发布包。';
      logEvent('审批', t.id, '阻断', '冻结尝试失败：未闭环差异 ' + (conflicts + unreg + blocked) + ' 项');
      toast('无法冻结', reason, 'red');
      renderAll();
      return;
    }

    state.pending = {
      ticket: t.id,
      bundleId: 'RB-' + t.windowDate.replace(/-/g, '') + '-' + t.id.slice(-3),
      version: 'v' + t.windowDate.replace(/-/g, '.') + '-rc1',
      sha: hex64()
    };

    var content = $('#freeze-content');
    content.innerHTML =
      '<div class="dialog-head">' +
      '<div><p class="doc-kicker">FORM SD-04 · QA 签核冻结</p><h2 class="dialog-title" id="freeze-title">' + esc(t.id) + '</h2></div>' +
      '<button class="btn btn-sm" type="button" data-action="close-freeze">关闭</button>' +
      '</div>' +
      '<div class="dialog-body">' +
      '<p class="dialog-intro">' + esc(t.summary) + '</p>' +
      '<dl class="meta-list">' +
      '<div><dt>投产窗口</dt><dd>' + esc(t.windowDate) + ' ' + esc(weekday(t.windowDate)) + ' · ' + esc(t.window) + '</dd></div>' +
      '<div><dt>影响系统</dt><dd><div class="cell-systems">' + sysTags(t.systems) + '</div></dd></div>' +
      '<div><dt>差异复核</dt><dd>' + (diffsOf(t.id).length
        ? '<span class="tag is-green">' + diffsOf(t.id).length + ' 项比对全部闭环</span>'
        : '<span class="tag is-green">本单无差异项</span>') + '</dd></div>' +
      '</dl>' +
      '<div class="callout is-green">冻结后发布包不可覆盖，SHA256 与签核人将写入审计日志并提供历史溯源。</div>' +
      '<div class="field">' +
      '<span class="diff-label">即将生成的 ReleaseBundle</span>' +
      '<div class="sha-block">' + esc(state.pending.bundleId) + ' · ' + esc(state.pending.version) + '\nSHA256 ' + esc(state.pending.sha) + '</div>' +
      '</div>' +
      '<div class="field">' +
      '<label for="freeze-opinion">审批意见（选填）</label>' +
      '<textarea id="freeze-opinion" rows="2" maxlength="120" placeholder="例：文档与平台变量已复核，同意冻结。"></textarea>' +
      '</div>' +
      '<label class="confirm-check"><input type="checkbox" id="freeze-ack"><span>我确认已完成变更文档与平台变量的二次比对，并对本次冻结内容负责。</span></label>' +
      '<p class="field-error" id="freeze-err" hidden></p>' +
      '</div>' +
      '<div class="dialog-foot">' +
      '<button class="btn" type="button" data-action="close-freeze">取消</button>' +
      '<button class="btn btn-danger" type="button" data-action="freeze-confirm">签核并冻结</button>' +
      '</div>';

    var dlg = $('#dialog-freeze');
    if (dlg && !dlg.open) dlg.showModal();
  }

  function confirmFreeze() {
    var t = state.pending ? ticketById(state.pending.ticket) : null;
    var ack = $('#freeze-ack');
    var err = $('#freeze-err');
    if (!t || !state.pending) return;

    if (!ack || !ack.checked) {
      if (err) {
        err.textContent = '请先勾选复核确认，再执行冻结。';
        err.hidden = false;
      }
      if (ack) ack.focus();
      return;
    }

    var opinionEl = $('#freeze-opinion');
    var opinion = opinionEl ? opinionEl.value.trim() : '';
    var p = person();
    var b = {
      id: state.pending.bundleId,
      app: t.app,
      ticket: t.id,
      version: state.pending.version,
      frozenAt: bumpClock(2),
      frozenBy: p.name,
      sha256: state.pending.sha,
      verified: 'unverified',
      verifiedAt: null,
      size: t.systems.length > 1 ? '58.2 MB' : '36.4 MB',
      files: t.systems.length > 1 ? 212 : 148
    };
    bundles.unshift(b);

    t.status = 'ops_pending';
    t.qaActor = p.name;
    t.bundle = b.id;
    t.records.push(rec('qa', p.name, p.role, '签核并冻结 ' + b.id, stamp()));

    logEvent('审批', t.id, '通过', '签核并冻结 ' + b.id + (opinion ? ' · 意见：' + opinion : ''));
    toast('ReleaseBundle 已冻结', b.id + ' · 待运维完成完整性校验后方可投产审批');

    closeDialog('#dialog-freeze');
    state.pending = null;
    renderAll();
    focusViewHeading();
  }

  /* ---------- 投产审批对话框 ---------- */

  function openApprove(t) {
    var b = t.bundle ? bundleById(t.bundle) : null;

    if (!b) {
      logEvent('审批', t.id, '阻断', '审批尝试失败：发布包不存在');
      toast('无法审批投产', '该变更单尚未冻结 ReleaseBundle，请先完成 QA 签核。', 'red');
      renderAll();
      return;
    }

    if (b.verified !== 'pass') {
      logEvent('审批', t.id, '阻断', '审批尝试失败：' + b.id + ' 未完成完整性校验');
      toast('需先完成完整性校验', b.id + ' 尚未校验，请前往冻结发布包视图执行校验。', 'red');
      renderAll();
      goTo('bundles');
      window.setTimeout(function () { openBundleDrawer(b.id); }, 60);
      return;
    }

    var open = openDiffsOf(t.id);
    if (open.length) {
      logEvent('审批', t.id, '阻断', '审批尝试失败：存在 ' + open.length + ' 项未闭环差异');
      toast('存在未闭环差异', '该变更单仍有 ' + open.length + ' 项差异未闭环，请先在比对矩阵中处置。', 'red');
      renderAll();
      return;
    }

    state.pending = { ticket: t.id, bundle: b.id };

    var content = $('#approve-content');
    content.innerHTML =
      '<div class="dialog-head">' +
      '<div><p class="doc-kicker">FORM SD-04 · Ops 生产投产审批</p><h2 class="dialog-title" id="approve-title">' + esc(t.id) + '</h2></div>' +
      '<button class="btn btn-sm" type="button" data-action="close-approve">关闭</button>' +
      '</div>' +
      '<div class="dialog-body">' +
      '<p class="dialog-intro">' + esc(t.summary) + '</p>' +
      '<dl class="meta-list">' +
      '<div><dt>投产窗口</dt><dd>' + esc(t.windowDate) + ' ' + esc(weekday(t.windowDate)) + ' · ' + esc(t.window) + '</dd></div>' +
      '<div><dt>冻结发布包</dt><dd><span class="cell-mono">' + esc(b.id) + '</span></dd></div>' +
      '<div><dt>SHA256</dt><dd><span class="cell-mono">' + esc(shortSha(b.sha256)) + '</span> <span class="tag is-green">校验通过</span></dd></div>' +
      '<div><dt>回滚预案</dt><dd>' + esc(t.rollback) + '</dd></div>' +
      '</dl>' +
      '<div class="callout"><strong>投产前确认：</strong>高风险变更须运维值守，窗口开始前 30 分钟完成最后校验，回滚步骤已双人复核。</div>' +
      '<div class="field">' +
      '<label for="approve-opinion">审批意见（选填）</label>' +
      '<textarea id="approve-opinion" rows="2" maxlength="120" placeholder="例：回滚预案已演练，同意按窗口投产。"></textarea>' +
      '</div>' +
      '<label class="confirm-check"><input type="checkbox" id="approve-ack"><span>我确认回滚预案已演练、发布包完整性校验通过，同意在指定窗口投产。</span></label>' +
      '<p class="field-error" id="approve-err" hidden></p>' +
      '</div>' +
      '<div class="dialog-foot">' +
      '<button class="btn" type="button" data-action="close-approve">取消</button>' +
      '<button class="btn btn-primary" type="button" data-action="approve-confirm">确认投产</button>' +
      '</div>';

    var dlg = $('#dialog-approve');
    if (dlg && !dlg.open) dlg.showModal();
  }

  function confirmApprove() {
    var t = state.pending ? ticketById(state.pending.ticket) : null;
    var ack = $('#approve-ack');
    var err = $('#approve-err');
    if (!t) return;

    if (!ack || !ack.checked) {
      if (err) {
        err.textContent = '请勾选投产确认后再提交审批。';
        err.hidden = false;
      }
      if (ack) ack.focus();
      return;
    }

    var opinionEl = $('#approve-opinion');
    var opinion = opinionEl ? opinionEl.value.trim() : '';
    var p = person();
    t.status = 'live';
    t.opsActor = p.name;
    t.records.push(rec('ops', p.name, p.role, '生产投产审批通过', bumpClock(2)));

    logEvent('审批', t.id, '通过', '生产投产审批通过 · ' + (t.bundle || '') + (opinion ? ' · 意见：' + opinion : ''));
    toast('投产审批已完成', t.id + ' 已计入已投产变更，发布包归档。');

    closeDialog('#dialog-approve');
    state.pending = null;
    renderAll();
    focusViewHeading();
  }

  /* ============================================================
     冻结发布包
     ============================================================ */

  function renderBundles() {
    var body = $('#bundle-body');
    if (!body) return;
    var list = appBundles();
    var meta = $('#bundle-meta');
    if (meta) meta.textContent = list.length + ' 个冻结包 · ' + list.filter(function (b) { return b.verified === 'pass'; }).length + ' 个已校验';

    body.innerHTML = list.map(function (b) {
      var verifyTag = b.verified === 'pass'
        ? '<span class="tag is-green">校验通过</span>'
        : '<span class="tag">未校验</span>';

      return '<tr data-id="' + esc(b.id) + '">' +
        '<td data-label="发布包"><button class="link-mono" type="button" data-action="open-bundle" data-id="' + esc(b.id) + '">' + esc(b.id) + '</button>' +
        '<span class="cell-sub">' + b.files + ' 个文件 · ' + esc(b.size) + '</span></td>' +
        '<td data-label="变更单"><span class="cell-mono">' + esc(b.ticket) + '</span></td>' +
        '<td data-label="版本"><span class="cell-mono">' + esc(b.version) + '</span></td>' +
        '<td data-label="冻结"><span class="cell-mono">' + esc(b.frozenAt) + '</span>' +
        '<span class="cell-sub">' + esc(b.frozenBy) + ' · 质量</span></td>' +
        '<td data-label="SHA256"><span class="cell-mono">' + esc(shortSha(b.sha256)) + '</span></td>' +
        '<td data-label="校验">' + verifyTag + '</td>' +
        '<td data-label="操作"><div class="row-actions">' +
        '<button class="btn btn-sm" type="button" data-action="bundle-verify" data-id="' + esc(b.id) + '">' +
        (b.verified === 'pass' ? '重新校验' : '完整性校验') + '</button>' +
        '<button class="btn btn-sm" type="button" data-action="copy-sha" data-id="' + esc(b.id) + '">复制摘要</button>' +
        '</div></td>' +
        '</tr>';
    }).join('');

    var wrap = $('#bundle-table') ? $('#bundle-table').closest('.table-wrap') : null;
    var empty = $('#bundle-empty');
    if (wrap) wrap.hidden = list.length === 0;
    if (empty) empty.hidden = list.length !== 0;
  }

  function verifyBundle(id, silent) {
    var b = bundleById(id);
    if (!b) return;
    var btn = $('[data-action="bundle-verify"][data-id="' + id + '"]');
    if (btn) {
      btn.disabled = true;
      btn.textContent = '校验中…';
    }
    window.setTimeout(function () {
      b.verified = 'pass';
      b.verifiedAt = bumpClock(1);
      logEvent('校验', b.id, '通过', 'SHA256 与冻结记录一致');
      if (!silent) toast('完整性校验通过', b.id + ' · SHA256 与冻结记录一致');
      renderAll();
      if (state.drawer && state.drawer.type === 'bundle' && state.drawer.id === id) {
        openBundleDrawer(id);
      }
      state.focusSel = '[data-action="bundle-verify"][data-id="' + id + '"]';
      restoreFocus();
    }, 850);
  }

  function verifyAll() {
    var pending = appBundles().filter(function (b) { return b.verified !== 'pass'; });
    if (!pending.length) {
      toast('无需校验', '当前应用的发布包均已通过完整性校验。');
      return;
    }
    var btn = $('[data-action="verify-all"]');
    if (btn) {
      btn.disabled = true;
      btn.textContent = '校验中…';
    }
    window.setTimeout(function () {
      pending.forEach(function (b) {
        b.verified = 'pass';
        b.verifiedAt = bumpClock(1);
      });
      logEvent('校验', appInfo().name + ' 批量', '通过', '批量校验 ' + pending.length + ' 个发布包，SHA256 全部一致');
      toast('批量校验完成', pending.length + ' 个发布包完整性校验通过');
      if (btn) {
        btn.disabled = false;
        btn.textContent = '校验全部';
      }
      renderAll();
    }, 900);
  }

  function openBundleDrawer(id) {
    var b = bundleById(id);
    if (!b) return;
    var t = ticketById(b.ticket);
    state.drawer = { type: 'bundle', id: id };

    $('#drawer-kicker').textContent = '发布包 · 溯源';
    $('#drawer-title').textContent = b.id;

    var items = [];
    if (t) {
      t.records.forEach(function (r) {
        items.push('<li class="is-done"><div><p class="tl-title">' + esc(r.action) + '</p>' +
          '<p class="tl-meta">' + esc(r.person) + ' · ' + esc(r.role) + ' · ' + esc(r.time) + ' · 指纹 ' + esc(r.hash) + '</p></div></li>');
      });
    }
    items.push('<li class="' + (b.verified === 'pass' ? 'is-done' : '') + '"><div>' +
      '<p class="tl-title">完整性校验 ' + (b.verified === 'pass' ? '通过' : '未执行') + '</p>' +
      '<p class="tl-meta">' + (b.verifiedAt ? esc(b.verifiedAt) + ' · SHA256 一致' : '等待运维岗执行校验') + '</p></div></li>');

    $('#drawer-body').innerHTML =
      '<div class="drawer-section">' +
      '<p class="doc-kicker">' + esc(appInfo(b.app).name) + ' · ReleaseBundle</p>' +
      '<p class="drawer-lede">' + esc(t ? t.summary : b.id) + '</p>' +
      '</div>' +
      '<div class="drawer-section">' +
      '<dl class="meta-list">' +
      '<div><dt>变更单</dt><dd><span class="cell-mono">' + esc(b.ticket) + '</span></dd></div>' +
      '<div><dt>包版本</dt><dd><span class="cell-mono">' + esc(b.version) + '</span></dd></div>' +
      '<div><dt>冻结人</dt><dd>' + esc(b.frozenBy) + ' · 质量 · ' + esc(b.frozenAt) + '</dd></div>' +
      '<div><dt>包大小</dt><dd>' + b.files + ' 个文件 · ' + esc(b.size) + '</dd></div>' +
      '<div><dt>校验状态</dt><dd>' + (b.verified === 'pass' ? tag('校验通过', 'is-green') : tag('未校验')) + '</dd></div>' +
      '</dl></div>' +
      '<div class="drawer-section">' +
      '<p class="diff-label">SHA256 摘要</p>' +
      '<div class="sha-block">' + esc(b.sha256) + '</div>' +
      '<div class="diff-actions" style="margin-top:8px">' +
      '<button class="btn btn-sm" type="button" data-action="copy-sha" data-id="' + esc(b.id) + '">复制摘要</button>' +
      '<button class="btn btn-sm" type="button" data-action="bundle-verify" data-id="' + esc(b.id) + '">' +
      (b.verified === 'pass' ? '重新校验' : '完整性校验') + '</button>' +
      '</div></div>' +
      '<div class="drawer-section">' +
      '<p class="diff-label">历史溯源</p>' +
      '<ul class="timeline">' + items.join('') + '</ul>' +
      '</div>';

    $('#drawer-foot').innerHTML =
      '<button class="btn btn-sm" type="button" data-action="goto-sod">前往审批</button>';

    var dlg = $('#drawer');
    if (dlg && !dlg.open) {
      if (typeof dlg.showModal === 'function') dlg.showModal();
      else dlg.setAttribute('open', '');
    }
  }

  function copySha(id) {
    var b = bundleById(id);
    if (!b) return;
    var text = b.sha256;
    var done = function (ok) {
      if (ok) toast('已复制 SHA256', shortSha(text));
      else toast('复制不可用', '浏览器未授予剪贴板权限，请从发布包详情中选择摘要文本。', 'red');
    };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function () { done(true); }, function () { done(fallbackCopy(text)); });
    } else {
      done(fallbackCopy(text));
    }
  }

  function fallbackCopy(text) {
    try {
      var ta = document.createElement('textarea');
      ta.value = text;
      ta.setAttribute('readonly', '');
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      var ok = document.execCommand('copy');
      document.body.removeChild(ta);
      return ok;
    } catch (err) {
      return false;
    }
  }

  /* ============================================================
     规范与审计
     ============================================================ */

  function highlight(text, q) {
    var safe = esc(text);
    if (!q) return safe;
    var needle = esc(q);
    return safe.split(needle).join('<mark>' + needle + '</mark>');
  }

  function renderKnowledge() {
    var box = $('#kb-list');
    if (!box) return;

    var cats = ['all'];
    rules.forEach(function (r) { if (cats.indexOf(r.cat) < 0) cats.push(r.cat); });
    var counts = {};
    cats.forEach(function (c) {
      counts[c] = c === 'all' ? rules.length : rules.filter(function (r) { return r.cat === c; }).length;
    });

    var chipsBox = $('#kb-filters');
    if (chipsBox) {
      chipsBox.innerHTML = cats.map(function (c) {
        return '<button class="chip" type="button" data-action="set-filter" data-target="kb" data-key="' + esc(c) + '" aria-pressed="' + (state.filters.kb === c) + '">' +
          esc(c === 'all' ? '全部' : c) + '<span class="chip-count">' + (counts[c] || 0) + '</span></button>';
      }).join('');
    }

    var q = state.search.kb.trim();
    var list = rules.filter(function (r) {
      if (state.filters.kb !== 'all' && r.cat !== state.filters.kb) return false;
      if (!q) return true;
      return (r.id + ' ' + r.title + ' ' + r.excerpt + ' ' + r.cat).toLowerCase().indexOf(q.toLowerCase()) >= 0;
    });

    box.innerHTML = list.map(function (r) {
      var expanded = !!state.expandedRules[r.id];
      var body = expanded
        ? '<div class="rule-body"><ul>' + r.body.map(function (li) { return '<li>' + esc(li) + '</li>'; }).join('') + '</ul></div>'
        : '';
      return '<article class="rule">' +
        '<div class="rule-head"><span class="rule-id">' + esc(r.id) + '</span>' + tag('生效中', 'is-green') + '</div>' +
        '<h3 class="rule-title">' + highlight(r.title, q) + '</h3>' +
        '<p class="rule-excerpt">' + highlight(r.excerpt, q) + '</p>' +
        body +
        '<div class="rule-foot">' +
        '<span>' + esc(r.cat) + ' · 生效 ' + esc(r.date) + ' · 关联 ' + r.related + ' 单</span>' +
        '<button class="btn btn-sm" type="button" data-action="rule-toggle" data-id="' + esc(r.id) + '">' + (expanded ? '收起' : '展开条款') + '</button>' +
        '</div>' +
        '</article>';
    }).join('');

    box.hidden = list.length === 0;
    var empty = $('#kb-empty');
    if (empty) empty.hidden = list.length !== 0;

    renderAuditTable();
  }

  function renderAuditTable() {
    var body = $('#audit-body');
    if (!body) return;
    var scoped = audit.filter(function (a) { return a.app === state.app; });
    var types = ['all', '审批', '比对', '校验', '变更单'];
    var counts = {};
    types.forEach(function (t) {
      counts[t] = t === 'all' ? scoped.length : scoped.filter(function (a) { return a.type === t; }).length;
    });

    var chipsBox = $('#audit-filters');
    if (chipsBox) {
      chipsBox.innerHTML = types.map(function (t) {
        return '<button class="chip" type="button" data-action="set-filter" data-target="audit" data-key="' + esc(t) + '" aria-pressed="' + (state.filters.audit === t) + '">' +
          esc(t === 'all' ? '全部' : t) + '<span class="chip-count">' + (counts[t] || 0) + '</span></button>';
      }).join('');
    }

    var q = state.search.audit.trim().toLowerCase();
    var list = scoped.filter(function (a) {
      if (state.filters.audit !== 'all' && a.type !== state.filters.audit) return false;
      if (!q) return true;
      return (a.object + ' ' + a.actor + ' ' + a.text + ' ' + a.type).toLowerCase().indexOf(q) >= 0;
    });

    body.innerHTML = list.map(function (a) {
      return '<tr>' +
        '<td data-label="时间"><span class="cell-mono">' + esc(a.time) + '</span></td>' +
        '<td data-label="事件">' + tag(a.type) + '</td>' +
        '<td data-label="对象"><span class="cell-mono">' + esc(a.object) + '</span></td>' +
        '<td data-label="岗位 · 操作人">' + esc(a.actor) + '</td>' +
        '<td data-label="结果">' + resultTag(a.result) + '</td>' +
        '<td data-label="摘要">' + esc(a.text) + '<span class="cell-sub">指纹 ' + esc(a.hash) + '</span></td>' +
        '</tr>';
    }).join('');

    var wrap = $('#audit-table') ? $('#audit-table').closest('.table-wrap') : null;
    var empty = $('#audit-empty');
    if (wrap) wrap.hidden = list.length === 0;
    if (empty) empty.hidden = list.length !== 0;

    var meta = $('#audit-meta');
    if (meta) meta.textContent = list.length + ' / ' + scoped.length + ' 条';
  }

  /* ============================================================
     渲染与视图
     ============================================================ */

  function renderAll() {
    renderAppNav();
    renderParams();
    renderContext();
    renderKpis();
    renderChart();
    renderTodos();
    renderWindowLoad();
    renderAuditStream();
    renderAppTable();
    renderTickets();
    renderDiff();
    renderSod();
    renderBundles();
    renderKnowledge();
  }

  function goTo(view) {
    if (!VIEW_META[view]) return;
    state.view = view;

    $$('.view').forEach(function (panel) {
      panel.hidden = panel.getAttribute('data-view-panel') !== view;
    });

    $$('#main-tabs .tab').forEach(function (btn) {
      if (btn.getAttribute('data-view') === view) btn.setAttribute('aria-current', 'page');
      else btn.removeAttribute('aria-current');
    });

    var crumb = $('#crumb-view');
    if (crumb) crumb.textContent = VIEW_META[view].name;
  }

  function focusViewHeading() {
    var panel = $('[data-view-panel="' + state.view + '"]');
    var h = panel ? panel.querySelector('h1') : null;
    if (!h) return;
    h.setAttribute('tabindex', '-1');
    h.focus({ preventScroll: true });
  }

  function restoreFocus() {
    if (!state.focusSel) return;
    var el = $(state.focusSel);
    state.focusSel = null;
    if (el) el.focus({ preventScroll: true });
  }

  function closeDialog(sel) {
    var dlg = $(sel);
    if (dlg && dlg.open) dlg.close();
  }

  function switchView(view) {
    goTo(view);
    window.scrollTo({ top: 0, behavior: 'auto' });
    window.setTimeout(function () { focusViewHeading(); }, 0);
  }

  function switchApp(code) {
    if (!code || !appByCode(code)) return;
    if (code === state.app) return;
    state.app = code;
    state.filters = { tickets: 'all', diff: 'all', audit: 'all', kb: 'all' };
    state.search = { tickets: '', diff: '', audit: '', kb: '' };
    ['#ticket-search', '#diff-search', '#audit-search', '#kb-search'].forEach(function (sel) {
      var el = $(sel);
      if (el) el.value = '';
    });
    renderAll();
    toast('已切换当前应用', appInfo().name + ' · ' + appInfo().code);
    state.focusSel = '[data-action="switch-app"][data-app="' + code + '"]';
    restoreFocus();
  }

  function setIdentity(id) {
    if (!PEOPLE[id]) return;
    state.identity = id;
    var p = PEOPLE[id];

    $$('[data-action="identity"]').forEach(function (btn) {
      btn.setAttribute('aria-pressed', String(btn.getAttribute('data-identity') === id));
    });

    var avatar = $('#account-avatar');
    var name = $('#account-name');
    var role = $('#account-role');
    if (avatar) avatar.textContent = p.name.charAt(0);
    if (name) name.textContent = p.name;
    if (role) role.textContent = p.role + ' · ' + p.title;

    setAccountMenu(false);
    renderAll();
    var accountBtn = $('[data-action="account-toggle"]');
    if (accountBtn) accountBtn.focus({ preventScroll: true });
    toast('已切换行员身份', '当前身份：' + p.name + ' · ' + p.role + '（' + p.title + '）');
  }

  function setAccountMenu(open) {
    var menu = $('#account-menu');
    var btn = $('[data-action="account-toggle"]');
    if (!menu || !btn) return;
    menu.hidden = !open;
    btn.setAttribute('aria-expanded', String(!!open));
  }

  /* ============================================================
     变更单对话框
     ============================================================ */

  var SYSTEM_OPTIONS = ['核心账务 CORE', '手机银行 MB', '信贷中台 LOAN', '征信报送 CRS', '反洗钱 AML', '柜面终端 TEL', '数据仓库 DW', '支付网关 PAY'];

  function buildSystemChecks() {
    var box = $('#f-systems');
    if (!box) return;
    box.innerHTML = SYSTEM_OPTIONS.map(function (s) {
      return '<label class="check"><input type="checkbox" name="f-systems" value="' + esc(s) + '"><span>' + esc(s) + '</span></label>';
    }).join('');
  }

  function openTicketDialog() {
    var form = {
      date: $('#f-date'),
      summary: $('#f-summary'),
      rollback: $('#f-rollback')
    };
    if (form.date) form.date.value = '2026-12-20';
    if (form.summary) form.summary.value = '';
    if (form.rollback) form.rollback.value = '';
    $$('input[name="f-systems"]').forEach(function (cb) {
      cb.checked = false;
      var label = cb.closest('.check');
      if (label) label.classList.remove('is-checked');
    });
    var mid = document.querySelector('input[name="f-risk"][value="中"]');
    if (mid) mid.checked = true;

    clearFieldErrors();
    var note = $('#ticket-submitter');
    if (note) note.textContent = '登记应用：' + appInfo().name + ' · 登记人：陈立 · 研发';

    var dlg = $('#dialog-ticket');
    if (dlg && !dlg.open) dlg.showModal();
    if (form.summary) window.setTimeout(function () { form.summary.focus(); }, 60);
  }

  function clearFieldErrors() {
    $$('#dialog-ticket .field').forEach(function (f) { f.classList.remove('has-error'); });
    $$('#dialog-ticket .field-error').forEach(function (e) { e.hidden = true; e.textContent = ''; });
  }

  function setFieldError(fieldId, errorId, message) {
    var field = $('#' + fieldId);
    var err = $('#' + errorId);
    if (field) field.classList.add('has-error');
    if (err) {
      err.textContent = message;
      err.hidden = false;
    }
  }

  function validateTicket() {
    clearFieldErrors();
    var firstBad = null;
    var date = $('#f-date') ? $('#f-date').value : '';
    var summary = $('#f-summary') ? $('#f-summary').value.trim() : '';
    var rollback = $('#f-rollback') ? $('#f-rollback').value.trim() : '';
    var systems = $$('input[name="f-systems"]:checked').map(function (cb) { return cb.value; });

    if (!date) {
      setFieldError('field-date', 'f-date-err', '请选择投产日期。');
      firstBad = firstBad || $('#f-date');
    } else if (date < '2026-12-16') {
      setFieldError('field-date', 'f-date-err', '投产日期不得早于当前审核日 2026-12-16。');
      firstBad = firstBad || $('#f-date');
    }

    if (summary.length < 6) {
      setFieldError('field-summary', 'f-summary-err', '变更摘要至少 6 个字，便于审计检索。');
      firstBad = firstBad || $('#f-summary');
    }

    if (!systems.length) {
      setFieldError('field-systems', 'f-systems-err', '请至少选择一个影响系统。');
      firstBad = firstBad || document.querySelector('input[name="f-systems"]');
    }

    if (rollback.length < 12) {
      setFieldError('field-rollback', 'f-rollback-err', '回滚预案至少 12 个字，须写明回切手段与预计耗时。');
      firstBad = firstBad || $('#f-rollback');
    }

    if (firstBad) {
      firstBad.focus();
      return null;
    }

    var risk = '中';
    var checkedRisk = document.querySelector('input[name="f-risk"]:checked');
    if (checkedRisk) risk = checkedRisk.value;

    return {
      date: date,
      window: $('#f-window').value,
      summary: summary,
      systems: systems,
      rollback: rollback,
      risk: risk
    };
  }

  var ticketSeq = 49;

  function createTicket() {
    var data = validateTicket();
    if (!data) return;

    var id = 'TK-' + data.date.replace(/-/g, '') + '-' + String(ticketSeq).padStart(3, '0');
    ticketSeq += 1;

    var t = {
      id: id,
      app: state.app,
      windowDate: data.date,
      window: data.window,
      summary: data.summary,
      systems: data.systems,
      risk: data.risk,
      rollback: data.rollback,
      status: 'dev_pending',
      devActor: null,
      qaActor: null,
      opsActor: null,
      bundle: null,
      createdAt: bumpClock(1),
      records: []
    };
    tickets.push(t);

    logEvent('变更单', id, '通过', '登记变更单：' + data.summary);
    closeDialog('#dialog-ticket');
    toast('变更单已登记', id + ' · 待研发身份提交送审');

    state.filters.tickets = 'all';
    state.search.tickets = '';
    var search = $('#ticket-search');
    if (search) search.value = '';
    switchView('tickets');
    renderAll();
    openTicketDrawer(id);
  }

  /* ============================================================
     事件
     ============================================================ */

  document.addEventListener('click', function (e) {
    if (!e.target.closest('#account')) setAccountMenu(false);

    var btn = e.target.closest('[data-action]');
    if (!btn) return;
    var action = btn.getAttribute('data-action');
    var id = btn.getAttribute('data-id');
    var stage = btn.getAttribute('data-stage');

    switch (action) {
      case 'view':
        switchView(btn.getAttribute('data-view'));
        break;

      case 'switch-app':
        switchApp(btn.getAttribute('data-app'));
        break;

      case 'account-toggle':
        setAccountMenu($('#account-menu') && $('#account-menu').hidden);
        break;

      case 'identity':
        setIdentity(btn.getAttribute('data-identity'));
        break;

      case 'set-filter': {
        var target = btn.getAttribute('data-target');
        var key = btn.getAttribute('data-key');
        state.filters[target] = key;
        state.focusSel = '[data-action="set-filter"][data-target="' + target + '"][data-key="' + key + '"]';
        renderAll();
        restoreFocus();
        break;
      }

      case 'ticket':
        openTicketDrawer(id);
        break;

      case 'open-bundle':
        openBundleDrawer(id);
        break;

      case 'close-drawer':
        closeDialog('#drawer');
        break;

      case 'goto-diff':
        closeDialog('#drawer');
        state.filters.diff = 'all';
        state.search.diff = id;
        switchView('diff');
        var dsearch = $('#diff-search');
        if (dsearch) dsearch.value = id;
        renderAll();
        break;

      case 'goto-sod':
        closeDialog('#drawer');
        switchView('sod');
        break;

      case 'goto-stage':
        closeDialog('#drawer');
        switchView('sod');
        window.setTimeout(function () {
          var card = document.getElementById('sod-' + id);
          if (card) {
            card.scrollIntoView({ block: 'center', behavior: 'auto' });
            var target = card.querySelector('[data-action="stage"]');
            if (target) target.focus({ preventScroll: true });
          }
        }, 40);
        break;

      case 'stage':
        attemptStage(id, stage);
        break;

      case 'diff-expand':
        state.expanded[id] = !state.expanded[id];
        renderDiff();
        state.focusSel = '[data-action="diff-expand"][data-id="' + id + '"]';
        restoreFocus();
        break;

      case 'diff-resolve':
        resolveDiff(id, btn.getAttribute('data-mode'));
        break;

      case 'recompare':
        recompare();
        break;

      case 'bundle-verify':
        verifyBundle(id);
        break;

      case 'verify-all':
        verifyAll();
        break;

      case 'copy-sha':
        copySha(id);
        break;

      case 'freeze-confirm':
        confirmFreeze();
        break;

      case 'close-freeze':
        closeDialog('#dialog-freeze');
        break;

      case 'approve-confirm':
        confirmApprove();
        break;

      case 'close-approve':
        closeDialog('#dialog-approve');
        break;

      case 'new-ticket':
        openTicketDialog();
        break;

      case 'close-ticket-dialog':
        closeDialog('#dialog-ticket');
        break;

      case 'create-ticket':
        createTicket();
        break;

      case 'rule-toggle':
        state.expandedRules[id] = !state.expandedRules[id];
        renderKnowledge();
        state.focusSel = '[data-action="rule-toggle"][data-id="' + id + '"]';
        restoreFocus();
        break;

      case 'reset-ticket-filter':
        state.filters.tickets = 'all';
        state.search.tickets = '';
        var s1 = $('#ticket-search');
        if (s1) s1.value = '';
        renderTickets();
        break;

      case 'reset-diff-filter':
        state.filters.diff = 'all';
        state.search.diff = '';
        var s2 = $('#diff-search');
        if (s2) s2.value = '';
        renderDiff();
        break;

      case 'reset-audit-filter':
        state.filters.audit = 'all';
        state.search.audit = '';
        var s3 = $('#audit-search');
        if (s3) s3.value = '';
        renderAuditTable();
        break;

      case 'reset-kb-filter':
        state.filters.kb = 'all';
        state.search.kb = '';
        var s4 = $('#kb-search');
        if (s4) s4.value = '';
        renderKnowledge();
        break;

      default:
        break;
    }
  });

  document.addEventListener('input', function (e) {
    var el = e.target;
    if (!el || !el.id) return;
    if (el.id === 'ticket-search') {
      state.search.tickets = el.value;
      renderTickets();
    } else if (el.id === 'diff-search') {
      state.search.diff = el.value;
      renderDiff();
    } else if (el.id === 'audit-search') {
      state.search.audit = el.value;
      renderAuditTable();
    } else if (el.id === 'kb-search') {
      state.search.kb = el.value;
      renderKnowledge();
    }
  });

  document.addEventListener('change', function (e) {
    var el = e.target;
    if (el && el.name === 'f-systems') {
      var label = el.closest('.check');
      if (label) label.classList.toggle('is-checked', el.checked);
    }
  });

  document.addEventListener('keydown', function (e) {
    var tag = (e.target && e.target.tagName) || '';
    var typing = tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || (e.target && e.target.isContentEditable);
    var dialogsOpen = $$('dialog[open]').length > 0;
    var menuOpen = $('#account-menu') && !$('#account-menu').hidden;

    if (e.key === 'Escape' && menuOpen) {
      setAccountMenu(false);
      return;
    }

    if (e.key === 'Escape' && dialogsOpen) {
      var open = $$('dialog[open]');
      var top = open[open.length - 1];
      if (top) top.close();
      return;
    }

    if (e.key === 'Enter' && e.target && e.target.matches('tr[data-action]')) {
      e.preventDefault();
      e.target.click();
      return;
    }

    if (typing || dialogsOpen) return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;

    var map = { '1': 'overview', '2': 'tickets', '3': 'diff', '4': 'sod', '5': 'bundles', '6': 'knowledge' };
    if (map[e.key] && map[e.key] !== state.view) {
      e.preventDefault();
      switchView(map[e.key]);
    }
  });

  /* 初始化 */
  buildSystemChecks();
  goTo('overview');
  renderAll();
  var clockEl = $('#clock');
  if (clockEl) clockEl.textContent = stamp();
})();
