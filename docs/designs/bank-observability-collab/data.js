"use strict";

const HUB = (() => {
  const NOW = Date.now();
  const MIN = 60 * 1000;

  const systems = [
    {
      id: "cbs", name: "核心账务系统", code: "CBS", tier: "P0",
      owner: "核心研发一组", lead: "李维", dc: "上海 / 北京 双活",
      cpu: 74, mem: 78, disk: 58, qps: 3840, p99: 246, avail: 99.982, status: "warn"
    },
    {
      id: "pcc", name: "支付清算平台", code: "PCC", tier: "P0",
      owner: "支付研发组", lead: "周珂", dc: "上海 / 北京 双活",
      cpu: 66, mem: 71, disk: 63, qps: 2860, p99: 312, avail: 99.951, status: "warn"
    },
    {
      id: "mb", name: "手机银行", code: "MB", tier: "P0",
      owner: "渠道研发组", lead: "陈亦然", dc: "上海 / 北京 双活",
      cpu: 52, mem: 64, disk: 47, qps: 5210, p99: 188, avail: 99.996, status: "ok"
    },
    {
      id: "risk", name: "反欺诈引擎", code: "RISK", tier: "P0",
      owner: "风控研发组", lead: "孙颖", dc: "上海主 / 北京备",
      cpu: 81, mem: 83, disk: 44, qps: 4120, p99: 268, avail: 99.974, status: "warn"
    },
    {
      id: "mq", name: "消息中台", code: "MQ", tier: "P0",
      owner: "基础架构组", lead: "何川", dc: "上海 / 北京 双活",
      cpu: 58, mem: 69, disk: 74, qps: 12400, p99: 36, avail: 99.999, status: "ok"
    },
    {
      id: "iam", name: "统一认证", code: "IAM", tier: "P0",
      owner: "安全研发组", lead: "林默", dc: "上海 / 北京 双活",
      cpu: 33, mem: 47, disk: 29, qps: 6800, p99: 64, avail: 99.999, status: "ok"
    },
    {
      id: "ecif", name: "客户主数据", code: "ECIF", tier: "P1",
      owner: "数据研发组", lead: "吴迪", dc: "上海主 / 北京备",
      cpu: 41, mem: 56, disk: 66, qps: 880, p99: 142, avail: 99.998, status: "ok"
    },
    {
      id: "teller", name: "柜面系统", code: "TELLER", tier: "P1",
      owner: "渠道研发组", lead: "赵敏", dc: "上海主 / 北京备",
      cpu: 36, mem: 49, disk: 38, qps: 520, p99: 158, avail: 99.997, status: "ok"
    },
    {
      id: "eb", name: "网上银行", code: "EB", tier: "P1",
      owner: "渠道研发组", lead: "赵敏", dc: "上海 / 北京 双活",
      cpu: 44, mem: 58, disk: 52, qps: 1980, p99: 166, avail: 99.993, status: "ok"
    },
    {
      id: "los", name: "信贷审批", code: "LOS", tier: "P1",
      owner: "信贷研发组", lead: "郑凯", dc: "上海主 / 北京备",
      cpu: 38, mem: 61, disk: 72, qps: 640, p99: 402, avail: 99.988, status: "ok"
    },
    {
      id: "openapi", name: "开放银行网关", code: "OPENAPI", tier: "P1",
      owner: "生态研发组", lead: "许宁", dc: "上海 / 北京 双活",
      cpu: 47, mem: 59, disk: 51, qps: 1560, p99: 212, avail: 99.962, status: "ok"
    },
    {
      id: "dw", name: "数据仓库", code: "DW", tier: "P2",
      owner: "数据平台组", lead: "吴迪", dc: "上海主",
      cpu: 62, mem: 72, disk: 81, qps: 340, p99: 880, avail: 99.941, status: "warn"
    }
  ];

  const targets = [
    { job: "cbs-app", instance: "10.24.8.11:9100", health: "up", dur: 11, last: "12 秒前" },
    { job: "pcc-gateway", instance: "10.24.9.23:9100", health: "down", dur: null, last: "4 分 12 秒前" },
    { job: "mb-bff", instance: "10.24.12.31:9100", health: "up", dur: 14, last: "5 秒前" },
    { job: "risk-engine", instance: "10.24.15.8:9100", health: "unknown", dur: null, last: "未知" },
    { job: "mq-broker", instance: "10.24.6.44:9100", health: "up", dur: 9, last: "9 秒前" },
    { job: "ecif-api", instance: "10.24.18.7:9100", health: "up", dur: 13, last: "11 秒前" },
    { job: "dw-etl", instance: "10.24.20.19:9100", health: "up", dur: 214, last: "2 秒前" },
    { job: "iam-core", instance: "10.24.5.2:9100", health: "up", dur: 7, last: "6 秒前" }
  ];

  const rules = [
    {
      id: "r1", name: "核心账务 P99 延迟", severity: "P1", state: "firing", enabled: true,
      expr: 'histogram_quantile(0.99, sum(rate(http_request_duration_seconds_bucket{app="cbs"}[5m])) by (le)) > 0.3',
      hold: "5m", channels: ["钉钉", "企微"], last: "今天 10:42", target: "CBS"
    },
    {
      id: "r2", name: "支付清算错误率", severity: "P1", state: "firing", enabled: true,
      expr: 'sum(rate(http_requests_total{app="pcc",code=~"5.."}[3m])) / sum(rate(http_requests_total{app="pcc"}[3m])) > 0.005',
      hold: "3m", channels: ["钉钉", "短信"], last: "今天 08:55", target: "PCC"
    },
    {
      id: "r3", name: "风控决策耗时", severity: "P2", state: "firing", enabled: true,
      expr: 'histogram_quantile(0.95, sum(rate(risk_decision_seconds_bucket[5m])) by (le)) > 0.8',
      hold: "5m", channels: ["企微"], last: "今天 11:58", target: "RISK"
    },
    {
      id: "r4", name: "数据仓库磁盘水位", severity: "P2", state: "firing", enabled: true,
      expr: 'node_filesystem_avail_bytes{mountpoint="/data"} / node_filesystem_size_bytes{mountpoint="/data"} < 0.2',
      hold: "10m", channels: ["企微"], last: "今天 07:40", target: "DW"
    },
    {
      id: "r5", name: "消息队列积压", severity: "P1", state: "ok", enabled: true,
      expr: 'kafka_consumergroup_lag{group="cbs-tx"} > 100000',
      hold: "2m", channels: ["钉钉", "企微"], last: "今天 06:12", target: "MQ"
    },
    {
      id: "r6", name: "手机银行 5xx 比例", severity: "P1", state: "ok", enabled: true,
      expr: 'sum(rate(http_requests_total{app="mb",code=~"5.."}[5m])) / sum(rate(http_requests_total{app="mb"}[5m])) > 0.01',
      hold: "3m", channels: ["钉钉"], last: "昨天 21:34", target: "MB"
    },
    {
      id: "r7", name: "JVM Full GC 频次", severity: "P2", state: "ok", enabled: true,
      expr: 'increase(jvm_gc_collection_seconds_count{gc="G1 Old Generation"}[5m]) > 10',
      hold: "5m", channels: ["企微"], last: "12 月 12 日 03:18", target: "CBS"
    },
    {
      id: "r8", name: "对账文件落盘延迟", severity: "P3", state: "ok", enabled: false,
      expr: 'time() - reconciliation_file_mtime_seconds > 3600',
      hold: "15m", channels: ["企微"], last: "12 月 10 日 23:50", target: "PCC"
    }
  ];

  const channels = [
    {
      id: "dingtalk", name: "钉钉群机器人", type: "加签 · HMAC-SHA256",
      target: "核心告警群 / 值班响应群", secret: "SEC••••••••7f2a", enabled: true, sends: 1842
    },
    {
      id: "wecom", name: "企业微信群机器人", type: "加签 · HMAC-SHA256",
      target: "运维应急群", secret: "KEY••••••••c91d", enabled: true, sends: 931
    },
    {
      id: "webhook", name: "SRE 平台 Webhook", type: "POST · JSON · HMAC",
      target: "https://sre.internal/api/hooks/obs", secret: "Bearer ••••••••3a0e", enabled: true, sends: 412
    },
    {
      id: "sms", name: "短信网关", type: "仅 P0 事件",
      target: "值班手机 × 6", secret: "签名模板未启用", enabled: false, sends: 0
    }
  ];

  const silences = [
    {
      id: "sil-1", name: "DW 磁盘扩容窗口", ruleId: "r4",
      reason: "数据仓库扩容与历史分区清理进行中，磁盘水位告警暂不推送",
      by: "吴迪", createdAt: NOW - 82 * MIN, endsAt: NOW + 38 * MIN
    }
  ];

  const history = [
    { time: "10:42", rule: "核心账务 P99 延迟", severity: "P1", target: "CBS · 核心账务系统", status: "触发中", owner: "王砚", duration: "46 分钟" },
    { time: "09:18", rule: "信贷审批 P99 延迟", severity: "P2", target: "LOS · 信贷审批", status: "已恢复", owner: "郑凯", duration: "12 分钟" },
    { time: "08:55", rule: "支付清算错误率", severity: "P1", target: "PCC · 支付清算平台", status: "已恢复", owner: "周珂", duration: "21 分钟" },
    { time: "07:40", rule: "数据仓库磁盘水位", severity: "P2", target: "DW · 数据仓库", status: "已静默", owner: "吴迪", duration: "静默 2 小时" },
    { time: "06:12", rule: "消息队列积压", severity: "P1", target: "MQ · 消息中台", status: "已恢复", owner: "何川", duration: "8 分钟" },
    { time: "02:30", rule: "对账文件落盘延迟", severity: "P3", target: "PCC · 支付清算平台", status: "已恢复", owner: "夜间值守", duration: "34 分钟" },
    { time: "昨天 23:50", rule: "统一认证 5xx 比例", severity: "P1", target: "IAM · 统一认证", status: "已恢复", owner: "林默", duration: "6 分钟" }
  ];

  const incident = {
    id: "INC-20261216-014",
    title: "核心账务系统交易 P99 延迟突增",
    severity: "P1",
    status: "处理中",
    startedAt: NOW - 52 * MIN,
    owner: "",
    commander: "王砚",
    change: "CHG-20418",
    summary: "核心账务转账链路 P99 由 180ms 升至 520ms，交易超时率峰值 0.8%。已定位为连接池参数变更，11:03 完成回滚，当前处于 15 分钟观察窗口。",
    impact: ["手机银行转账", "柜面开户", "支付清算对账"],
    systems: ["CBS", "PCC", "MB"]
  };

  const timeline = [
    { t: "10:42", kind: "system", actor: "Prometheus", text: "规则「核心账务 P99 延迟」触发：P99 = 520ms，持续 5 分钟" },
    { t: "10:43", kind: "notify", actor: "通知网关", text: "向钉钉「核心告警群」「值班响应群」推送 P1 告警，已加签送达 6 人" },
    { t: "10:45", kind: "human", actor: "王砚", text: "认领事件并担任处置指挥，拉起义警电话会议" },
    { t: "10:48", kind: "human", actor: "陈亦然", text: "关联变更单 CHG-20418：CBS 连接池 maxActive 由 50 调整为 80" },
    { t: "10:52", kind: "comms", actor: "王砚", text: "@周珂 协助确认支付清算侧超时是否同源" },
    { t: "11:03", kind: "human", actor: "周珂", text: "回滚连接池配置，观察 P99 与错误率" },
    { t: "11:12", kind: "system", actor: "Prometheus", text: "P99 回落至 246ms，告警转入观察窗口" }
  ];

  const responders = [
    { name: "王砚", role: "处置指挥", team: "SRE", state: "acked", at: "10:45" },
    { name: "周珂", role: "支付清算", team: "支付研发组", state: "acked", at: "10:46" },
    { name: "陈亦然", role: "数据库", team: "数据库组", state: "acked", at: "10:47" },
    { name: "李维", role: "核心账务", team: "核心研发一组", state: "pending", at: null },
    { name: "赵敏", role: "网络", team: "网络组", state: "pending", at: null }
  ];

  const oncall = [
    { day: "周一", date: "12-14", primary: "郑凯", secondary: "许宁", phone: "138****2210", shift: "09:00 – 次日 09:00", changed: false },
    { day: "周二", date: "12-15", primary: "孙颖", secondary: "何川", phone: "139****6612", shift: "09:00 – 次日 09:00", changed: false },
    { day: "周三", date: "12-16", primary: "王砚", secondary: "吴迪", phone: "137****4098", shift: "09:00 – 次日 09:00", changed: false },
    { day: "周四", date: "12-17", primary: "周珂", secondary: "林默", phone: "136****7731", shift: "09:00 – 次日 09:00", changed: false },
    { day: "周五", date: "12-18", primary: "陈亦然", secondary: "赵敏", phone: "135****9022", shift: "09:00 – 次日 09:00", changed: false },
    { day: "周六", date: "12-19", primary: "李维", secondary: "郑凯", phone: "133****1187", shift: "09:00 – 次日 09:00", changed: false },
    { day: "周日", date: "12-20", primary: "吴迪", secondary: "孙颖", phone: "132****5540", shift: "09:00 – 次日 09:00", changed: false }
  ];

  const docs = [
    {
      id: "doc-cbs-sop", group: "应急手册", title: "核心账务系统应急手册（SOP）",
      owner: "核心研发一组 · 李维", updated: "2026-12-05", tags: ["CBS", "P1", "交易超时"],
      summary: "覆盖交易超时、错误率升高、P99 延迟突增与连接池耗尽四类高频场景的处置路径。",
      body: `
        <p>本手册适用于核心账务系统（CBS）在生产环境出现交易超时、错误率升高、P99 延迟突增或连接池耗尽等场景的值守处置。所有操作须在变更单或事件记录下留痕。</p>
        <h3>快速判断</h3>
        <ul>
          <li>查看 <code>cbs_tx_success_rate</code> 是否低于 99.9%，确认影响面是单交易码还是全链路。</li>
          <li>对比 P99 与错误率曲线：延迟先行上升多为下游依赖或连接池争用，错误率先行上升多为发布或证书问题。</li>
          <li>核对最近 2 小时变更单，优先怀疑同窗口内的参数与配置调整。</li>
        </ul>
        <h3>处置步骤</h3>
        <ol>
          <li>在应急协同中认领事件，指定处置指挥，10 分钟内完成首次进展同步。</li>
          <li>若为连接池耗尽，先将 <code>maxActive</code> 与慢 SQL 数据同时采集，禁止直接二次扩容。</li>
          <li>确认变更关联后执行回滚，回滚后观察 P99 与错误率至少 15 分钟。</li>
          <li>影响客户交易时，按分级要求通报业务与客服条线。</li>
        </ol>
        <h3>升级与通报</h3>
        <table class="doc-table">
          <thead><tr><th>阶段</th><th>时限</th><th>责任人</th><th>动作</th></tr></thead>
          <tbody>
            <tr><td>发现</td><td>≤ 5 分钟</td><td>当班值班</td><td>确认告警真实性，认领事件</td></tr>
            <tr><td>定级</td><td>≤ 10 分钟</td><td>处置指挥</td><td>确定 P 级与影响系统</td></tr>
            <tr><td>通报</td><td>≤ 15 分钟</td><td>值班经理</td><td>同步业务、客服与科技管理层</td></tr>
            <tr><td>复盘</td><td>≤ 3 个工作日</td><td>系统负责人</td><td>提交 Postmortem 与改进项</td></tr>
          </tbody>
        </table>
        <h3>常用命令</h3>
        <pre><code>promtool query instant http://prom.internal:9090 \\
  'histogram_quantile(0.99, sum(rate(http_request_duration_seconds_bucket{app="cbs"}[5m])) by (le))'

kubectl -n cbs rollout undo deploy/cbs-app --to-revision=42
kubectl -n cbs get pods -l app=cbs-app -o wide</code></pre>
        <p>回滚完成后确认 <code>cbs_pool_active</code> 低于 <code>maxActive</code> 的 70%，并保持观察窗口直至 P99 连续 15 分钟低于 300ms。</p>
      `
    },
    {
      id: "doc-pcc-plan", group: "应急手册", title: "支付清算降级与熔断预案",
      owner: "支付研发组 · 周珂", updated: "2026-11-22", tags: ["PCC", "降级", "熔断"],
      summary: "清算链路超时与下游不可用时的分级降级策略、熔断阈值与恢复顺序。",
      body: `
        <p>支付清算平台承担日间实时清算与日终对账，降级必须保证账务一致性与可追溯性，禁止跳过流水登记。</p>
        <h3>分级策略</h3>
        <table class="doc-table">
          <thead><tr><th>级别</th><th>触发条件</th><th>动作</th></tr></thead>
          <tbody>
            <tr><td>L1</td><td>下游超时率 &gt; 1%</td><td>开启本地结果缓存，缩短读超时到 800ms</td></tr>
            <tr><td>L2</td><td>下游超时率 &gt; 5% 持续 3 分钟</td><td>熔断非关键查询，仅保留清算入账</td></tr>
            <tr><td>L3</td><td>清算前置整体不可用</td><td>切换北京备集群，登记人工补录队列</td></tr>
          </tbody>
        </table>
        <h3>执行要点</h3>
        <ul>
          <li>降级开关由处置指挥统一操作，值班不得并发修改。</li>
          <li>每次降级记录批次号，恢复后执行差异比对并生成损益清单。</li>
          <li>熔断恢复须按 10% → 30% → 100% 的流量比例逐步放量。</li>
        </ul>
        <h3>验证</h3>
        <pre><code>curl -s http://pcc-gateway.internal/actuator/circuitbreakers
promtool query instant http://prom.internal:9090 'sum(rate(pcc_settle_total{result="fail"}[5m]))'</code></pre>
      `
    },
    {
      id: "doc-db-switch", group: "应急手册", title: "数据库主从切换操作手册",
      owner: "数据库组 · 陈亦然", updated: "2026-10-30", tags: ["Oracle", "切换", "P0"],
      summary: "主库故障时的切换前置检查、执行步骤、应用侧配合与回切条件。",
      body: `
        <p>数据库主从切换属于 P0 级操作，须由处置指挥与 DBA 双人确认后执行。</p>
        <h3>前置检查</h3>
        <ul>
          <li>确认备库延迟小于 5 秒，归档日志连续无缺口。</li>
          <li>确认应用连接串支持动态切换，令牌与连接池参数已预热。</li>
          <li>通知支付清算暂停批量任务，避免切换期间产生跨库事务。</li>
        </ul>
        <h3>执行步骤</h3>
        <ol>
          <li>冻结写入：将应用侧数据源置为只读模式。</li>
          <li>确认备库追平后执行 <code>switchover</code>，记录切换时间点。</li>
          <li>更新探活配置并逐批恢复应用连接，观察 10 分钟。</li>
          <li>核对核心账务笔数与金额合计，确认无差异后解除只读。</li>
        </ol>
        <h3>回切条件</h3>
        <p>原主库修复并通过一致性校验后，方可在下一个变更窗口执行回切，禁止在业务高峰回切。</p>
      `
    },
    {
      id: "doc-cbs-arch", group: "系统手册", title: "CBS 架构与依赖拓扑",
      owner: "核心研发一组 · 李维", updated: "2026-12-01", tags: ["CBS", "架构", "依赖"],
      summary: "核心账务的分区部署、依赖组件清单与容量水位基线。",
      body: `
        <p>核心账务系统采用两地三中心部署，交易入口经统一网关接入，账务写入按客户号分片。</p>
        <h3>组件清单</h3>
        <table class="doc-table">
          <thead><tr><th>组件</th><th>部署</th><th>依赖</th><th>容量基线</th></tr></thead>
          <tbody>
            <tr><td>cbs-app</td><td>上海 / 北京 各 8 实例</td><td>Oracle、IAM、MQ</td><td>CPU &lt; 70%</td></tr>
            <tr><td>cbs-batch</td><td>上海 4 实例</td><td>Oracle、DW</td><td>窗口 02:00 – 05:00</td></tr>
            <tr><td>oracle-cbs</td><td>主备 + 只读副本</td><td>共享存储</td><td>连接数 &lt; 85%</td></tr>
          </tbody>
        </table>
        <h3>关键链路</h3>
        <p>转账：MB / TELLER → 统一网关 → cbs-app → 风控 → 账务写入 → 消息投递。任一环节超时都会放大 P99，排查时先看入口 QPS 与连接池活跃数。</p>
        <h3>容量提示</h3>
        <ul>
          <li>日间峰值 QPS 约 4,200，大促日预估上浮 30%。</li>
          <li>连接池 maxActive 变更须同步评估数据库侧会话上限。</li>
        </ul>
      `
    },
    {
      id: "doc-alert-policy", group: "流程规范", title: "告警分级与响应时效",
      owner: "SRE · 王砚", updated: "2026-11-15", tags: ["告警", "分级", "SLA"],
      summary: "P0–P3 告警定义、通知渠道策略、升级路径与静默窗口使用规范。",
      body: `
        <p>告警分级决定通知渠道、响应时限与升级路径，所有规则必须标注级别与归属系统。</p>
        <table class="doc-table">
          <thead><tr><th>级别</th><th>定义</th><th>响应时限</th><th>通知渠道</th></tr></thead>
          <tbody>
            <tr><td>P0</td><td>核心系统整体不可用或资金差错</td><td>5 分钟</td><td>电话 + 短信 + 钉钉 + 企微</td></tr>
            <tr><td>P1</td><td>核心功能受损，客户可感知</td><td>10 分钟</td><td>钉钉 + 企微 + 短信</td></tr>
            <tr><td>P2</td><td>局部性能下降，暂不影响客户</td><td>30 分钟</td><td>企微</td></tr>
            <tr><td>P3</td><td>容量与趋势类提示</td><td>工作日处理</td><td>企微</td></tr>
          </tbody>
        </table>
        <h3>静默规范</h3>
        <ul>
          <li>静默必须填写原因与结束时间，最长不超过 12 小时。</li>
          <li>P0 / P1 规则静默需处置指挥审批，静默期间仍需人工巡检。</li>
          <li>静默到期由平台自动解除，不会自动延期。</li>
        </ul>
      `
    },
    {
      id: "doc-change", group: "流程规范", title: "生产变更管理规范",
      owner: "科技管理部 · 李维", updated: "2026-09-18", tags: ["变更", "审批", "回滚"],
      summary: "变更窗口、审批链路、回滚要求与变更单与事件的关联方式。",
      body: `
        <p>生产变更须在变更单中登记影响范围、回滚方案与验证步骤，未登记变更不得进入生产环境。</p>
        <h3>窗口与审批</h3>
        <ul>
          <li>常规变更窗口：工作日 20:00 – 23:00；核心系统变更需双人复核。</li>
          <li>紧急变更须事后 24 小时内补录，并说明越权原因。</li>
          <li>涉及连接数、线程池、超时参数的调整，必须附容量评估结论。</li>
        </ul>
        <h3>回滚要求</h3>
        <ol>
          <li>变更前保存当前配置快照，回滚脚本随变更单一并提交。</li>
          <li>回滚后在事件时间线中关联变更单号，便于复盘追溯。</li>
          <li>回滚失败立即升级至系统负责人，并启动应急预案。</li>
        </ol>
      `
    }
  ];

  const postmortems = [
    {
      id: "PM-2026-014", title: "核心账务系统交易 P99 延迟突增",
      date: "2026-12-16", level: "P1", duration: "进行中", status: "编写中",
      systems: ["CBS", "PCC", "MB"],
      impact: "手机银行转账与柜面开户出现超时，超时率峰值 0.8%，未发生资金差错。",
      rootCause: "连接池 maxActive 由 50 调整为 80 后，数据库侧会话争用加剧，慢 SQL 进一步放大响应时间。",
      timeline: [
        { t: "10:42", text: "P99 升至 520ms，规则触发" },
        { t: "10:48", text: "关联变更单 CHG-20418" },
        { t: "11:03", text: "回滚连接池配置" },
        { t: "11:12", text: "P99 回落至 246ms，进入观察窗口" }
      ],
      actions: [
        { text: "回滚连接池配置并固化参数基线", owner: "王砚", due: "12-16", done: true },
        { text: "补充连接池使用率二级告警（>80% 持续 3 分钟）", owner: "陈亦然", due: "12-18", done: true },
        { text: "对核心慢 SQL 增加执行计划巡检任务", owner: "吴迪", due: "12-20", done: true },
        { text: "变更评审增加数据库连接数影响评估项", owner: "周珂", due: "12-22", done: false },
        { text: "演练该场景的 5 分钟发现能力", owner: "王砚", due: "12-25", done: false }
      ]
    },
    {
      id: "PM-2026-011", title: "手机银行登录 5xx 比例升高",
      date: "2026-11-28", level: "P1", duration: "19 分钟", status: "已关闭",
      systems: ["MB", "IAM"],
      impact: "部分安卓客户端登录失败，影响约 3.2% 登录请求，19 分钟内恢复。",
      rootCause: "网关证书链更新遗漏中间证书，客户端校验失败导致 502。",
      timeline: [
        { t: "19:12", text: "登录 5xx 比例超过 1%，告警触发" },
        { t: "19:20", text: "定位到网关证书链不完整" },
        { t: "19:31", text: "补发中间证书并重载网关，恢复" }
      ],
      actions: [
        { text: "证书上线流程增加链完整性校验", owner: "林默", due: "12-02", done: true },
        { text: "网关增加证书到期与链校验探针", owner: "赵敏", due: "12-05", done: true },
        { text: "客户端灰度加入登录冒烟用例", owner: "陈亦然", due: "12-08", done: true },
        { text: "更新证书变更检查清单", owner: "林默", due: "12-10", done: true }
      ]
    },
    {
      id: "PM-2026-008", title: "支付清算日终对账延迟",
      date: "2026-11-09", level: "P2", duration: "32 分钟", status: "已关闭",
      systems: ["PCC", "DW"],
      impact: "日终对账完成时间推迟 32 分钟，未影响次日开门营业。",
      rootCause: "对账文件落盘延迟与调度任务重叠，单批次处理并发超限。",
      timeline: [
        { t: "23:40", text: "对账批次超时告警" },
        { t: "23:52", text: "定位文件落盘延迟" },
        { t: "00:12", text: "调整批次并发并重跑，完成对账" }
      ],
      actions: [
        { text: "调度任务增加前序依赖检查", owner: "周珂", due: "11-15", done: true },
        { text: "对账文件落盘增加延迟告警", owner: "吴迪", due: "11-20", done: true },
        { text: "评估日终批次并发上限", owner: "周珂", due: "12-30", done: false }
      ]
    },
    {
      id: "PM-2025-042", title: "数据仓库 ETL 窗口超时",
      date: "2025-12-30", level: "P3", duration: "无客户影响", status: "已关闭",
      systems: ["DW"],
      impact: "ETL 窗口延长 48 分钟，报表产出延后，无客户侧影响。",
      rootCause: "分区裁剪缺失导致全表扫描，单任务读取数据量放大 12 倍。",
      timeline: [
        { t: "02:10", text: "ETL 任务超时预警" },
        { t: "02:40", text: "定位全表扫描" },
        { t: "02:58", text: "补充分区条件并重跑成功" }
      ],
      actions: [
        { text: "ETL 任务增加分区裁剪检查", owner: "吴迪", due: "2026-01-10", done: true },
        { text: "建立大表扫描行数基线告警", owner: "吴迪", due: "2026-01-31", done: false }
      ]
    }
  ];

  const traces = {
    "7f3a91c2e8b40d51": {
      id: "7f3a91c2e8b40d51",
      root: "POST /cbs/transfer",
      service: "cbs-app",
      total: 1284,
      status: "warn",
      start: "11:58:02.884",
      spans: [
        { name: "POST /cbs/transfer", svc: "cbs-app", depth: 0, start: 0, dur: 1284, status: "warn" },
        { name: "认证校验", svc: "iam-core", depth: 1, start: 14, dur: 86, status: "ok" },
        { name: "账户加锁", svc: "cbs-app", depth: 1, start: 104, dur: 640, status: "warn" },
        { name: "DB 更新 cbs_account", svc: "oracle-cbs", depth: 2, start: 128, dur: 604, status: "warn" },
        { name: "风控决策", svc: "risk-engine", depth: 1, start: 762, dur: 302, status: "warn" },
        { name: "消息投递", svc: "mq-broker", depth: 1, start: 1082, dur: 48, status: "ok" },
        { name: "响应封装", svc: "cbs-app", depth: 1, start: 1140, dur: 132, status: "ok" }
      ]
    },
    "b28e5d0f4a7c1930": {
      id: "b28e5d0f4a7c1930",
      root: "POST /pcc/settle",
      service: "pcc-gateway",
      total: 3120,
      status: "crit",
      start: "11:22:41.207",
      spans: [
        { name: "POST /pcc/settle", svc: "pcc-gateway", depth: 0, start: 0, dur: 3120, status: "crit" },
        { name: "路由查询", svc: "pcc-router", depth: 1, start: 8, dur: 42, status: "ok" },
        { name: "调用清算前置", svc: "clearing-adaptor", depth: 1, start: 60, dur: 2960, status: "crit" },
        { name: "TCP 建连", svc: "network", depth: 2, start: 62, dur: 2980, status: "crit" },
        { name: "超时熔断", svc: "pcc-gateway", depth: 1, start: 3020, dur: 96, status: "warn" }
      ]
    }
  };

  const logSpecs = [
    ["INFO", "iam-core", "签发访问令牌成功 userId=U88213 渠道=手机银行", null],
    ["INFO", "mb-bff", "首页聚合查询完成 耗时 84ms", null],
    ["INFO", "cbs-app", "交易受理成功 txId=8823104 耗时 118ms", null],
    ["INFO", "mq-broker", "Kafka 消费位点提交 partition=3 offset=992101", null],
    ["WARN", "risk-engine", "风控决策耗时 812ms，超过预警线 800ms", null],
    ["INFO", "pcc-gateway", "清算批次 B20261216-03 预处理完成", null],
    ["ERROR", "cbs-app", "数据库连接获取失败：pool exhausted (active=50, max=50)", "7f3a91c2e8b40d51"],
    ["WARN", "cbs-app", "连接池使用率 96%，等待队列 18", null],
    ["ERROR", "cbs-app", "交易处理超时 txId=8823418 耗时 1284ms，超过 SLO 800ms", "7f3a91c2e8b40d51"],
    ["WARN", "mb-bff", "下游 cbs-app 响应缓慢，启用本地缓存降级", null],
    ["INFO", "ecif-api", "客户信息查询命中缓存 命中率 92%", null],
    ["ERROR", "pcc-gateway", "调用清算前置超时 3000ms，触发熔断", "b28e5d0f4a7c1930"],
    ["INFO", "cbs-app", "连接池回滚完成 maxActive=50，当前活跃 41", null],
    ["WARN", "cbs-app", "GC 暂停 412ms（G1 Young），堆使用 78%", null],
    ["INFO", "risk-engine", "规则集热加载完成，版本 r2026.12.16-2", null],
    ["INFO", "mb-bff", "健康检查通过 /actuator/health 200", null],
    ["WARN", "mq-broker", "队列 cbs.tx.notify 积压 42,180 条，消费速率下降", null],
    ["INFO", "cbs-app", "P99 回落至 246ms，进入 15 分钟观察窗口", null],
    ["INFO", "teller", "柜面会话心跳正常 会话数 1,284", null],
    ["ERROR", "cbs-app", "慢 SQL 告警：UPDATE cbs_account 耗时 604ms", "7f3a91c2e8b40d51"],
    ["INFO", "dw-etl", "分区 dw_txn_d 写入完成 行数 1,204,882", null],
    ["WARN", "iam-core", "令牌校验平均耗时 86ms，超过基线 40ms", null],
    ["INFO", "pcc-gateway", "对账文件 B20261216-02 落盘完成 大小 1.8GB", null],
    ["INFO", "cbs-app", "定时任务 结息试算 执行成功 耗时 12.4s", null],
    ["INFO", "mb-bff", "转账交易提交成功 txId=8823902", null],
    ["WARN", "los", "信贷审批 影像下载重试 1 次", null],
    ["INFO", "ecif-api", "主数据同步完成 变更 218 条", null],
    ["ERROR", "cbs-app", "交易处理超时 txId=8822801 耗时 1102ms", "7f3a91c2e8b40d51"],
    ["INFO", "mq-broker", "Broker 磁盘写入延迟 8ms", null],
    ["WARN", "risk-engine", "规则 R-2048 命中率异常升高 32%", null],
    ["INFO", "iam-core", "短信验证码发送成功 手机号 138****2210", null],
    ["INFO", "cbs-app", "日间批量 账户余额校验 完成 1,882,410 户", null],
    ["INFO", "openapi", "开放银行接口调用量 1,560 QPS", null],
    ["INFO", "cbs-app", "健康检查通过 /actuator/health 200", null]
  ];

  const logs = logSpecs.map((spec, i) => {
    const ts = new Date(NOW - (logSpecs.length - i) * 47000);
    const id = "log-" + (i + 1);
    return {
      id,
      ts,
      level: spec[0],
      app: spec[1],
      msg: spec[2],
      trace: spec[3]
    };
  });

  const liveTemplates = [
    ["INFO", "cbs-app", "交易受理成功 txId=8824{id} 耗时 {ms}ms"],
    ["INFO", "mb-bff", "账户总览查询完成 耗时 {ms}ms"],
    ["INFO", "pcc-gateway", "清算批次 B20261216-{id} 处理完成"],
    ["INFO", "iam-core", "令牌刷新成功 会话存活 28 分钟"],
    ["WARN", "risk-engine", "风控决策耗时 {ms}ms，接近预警线 800ms"],
    ["INFO", "mq-broker", "消费位点提交 partition={id} offset=99{id}"],
    ["INFO", "ecif-api", "客户画像查询完成 命中缓存"],
    ["WARN", "cbs-app", "连接池使用率 {ms}%，低于预警阈值"],
    ["INFO", "teller", "柜面会话心跳正常 会话数 1,2{id}"],
    ["INFO", "dw-etl", "增量同步完成 变更 {id} 条"],
    ["INFO", "openapi", "开放银行接口 平均响应 212ms"],
    ["INFO", "los", "信贷审批流程实例推进 节点 授信审批"]
  ];

  return {
    startedAt: NOW,
    systems,
    targets,
    rules,
    channels,
    silences,
    history,
    incident,
    timeline,
    responders,
    oncall,
    docs,
    postmortems,
    traces,
    logs,
    liveTemplates
  };
})();
