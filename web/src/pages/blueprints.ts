import type { PageBlueprint } from '../components/PagePlaceholder'

/** 6 个业务页的占位蓝图：内容来自 PRD v0.6 §5 页面地图与执行计划 v2.0 §6.2 / §6.3。 */
export const BLUEPRINTS = {
  workbench: {
    summary: '入口 → AI 拆解 → 确认点 → 候选池 → 草稿 → 评审 / 编译 / dry-run / 入库',
    capabilities: [
      {
        title: '入口选择与原文输入',
        detail: 'PRD 粘贴 / 上传，解析章节、行号与原句锚点；Phase 0 只验收 PRD 入口。',
      },
      {
        title: 'AI 拆解卡与确认点',
        detail: '类型、权威级、原文引用、建议 expected、去向下拉；确认点以带选项的 chip 汇总确认。',
      },
      {
        title: '草稿编辑与空断言守卫',
        detail: '步骤 / 断言 / 元信息编辑；空断言可保存，但评审、编译、dry-run、入库四道守卫阻断并给出原因。',
      },
      {
        title: '阶段条与流水线操作',
        detail: '评审 → 编译 → dry-run（最多 2 次自动修复）→ 入库；“开始执行”与任务状态一致。',
      },
      {
        title: '探索结果与 AI 预审',
        detail: 'Phase 1 接入 browser-use 探索与预审；Phase 0 任务类型仅 generate。',
      },
    ],
    endpoints: [
      'POST /api/tasks',
      'POST /api/tasks/{id}/sources',
      'GET /api/tasks/{id}/candidates',
      'GET/PUT /api/tasks/{id}/spec',
      'POST /api/tasks/{id}/review',
      'POST /api/tasks/{id}/commit',
    ],
    note: 'Phase 0 只验收 PRD 入口与 generate 任务；口述 / PR 线索 / 用例文档 / CI 失败入口，以及 diagnose / reconcile / explore 任务在 Phase 1 接入。',
  },
  library: {
    summary: '测试集（集合）组织用例资产：静态集引用用例版本，动态集保存规则运行时求值，用例可复用、版本不可变',
    capabilities: [
      {
        title: '测试集树与集合头部',
        detail: '动态集（规则）/ 静态集（手工）/ 归档；解析方式、引用条数、通过率、覆盖、基线清单与差异。',
      },
      {
        title: '集合规则与成员',
        detail: '并 / 差 / 嵌套规则的查看与运行时求值；成员编辑与引用反查（用例被哪些集合引用）。',
      },
      {
        title: '用例列表与 4 Tab 详情',
        detail: 'Case Spec、断言（库）、运行历史、所属集合；版本 diff 与来源追踪。',
      },
      {
        title: '断言库与定位器',
        detail: '断言定义、定位器复用与来源追溯（L1 / L2 来源或人工确认）。',
      },
      {
        title: '按集运行与基线',
        detail: '从集合直接发起运行；每次运行生成清单并钉住用例版本。',
      },
    ],
    endpoints: [
      'GET /api/sets',
      'POST /api/sets',
      'GET /api/sets/{id}/resolve',
      'GET /api/cases',
      'GET /api/cases/{id}/sets',
      'GET/POST /api/assertions',
    ],
    note: '集合求值、引用反查与基线模型在 MS4 接入（G4-1 / G4-3 / G4-4 / G4-6）；用例版本不可变，改用例生成 v2 自动对所有集合当前视图生效。',
  },
  exec: {
    summary: '运行队列、并行与重试、SSE 实时进度、运行清单与成本；每次运行都钉住用例版本',
    capabilities: [
      {
        title: '运行创建',
        detail: '选择集合 / 清单 / 用例列表 + 环境；启动即生成运行清单（run_manifest）。',
      },
      {
        title: '队列与并行',
        detail: '排队 / 运行中 / 已完成；并行度、用例超时与取消；失败分类重试。',
      },
      {
        title: 'SSE 实时阶段与日志',
        detail: '订阅 /api/events/stream，按任务 / 运行过滤；断线指数退避重连。',
      },
      {
        title: '运行行与清单',
        detail: '集合、运行清单号、钉住版本数、成本与耗时；运行详情始终绑定清单。',
      },
      {
        title: '环境就绪',
        detail: 'Runner 容器状态、Docker 与 demo / 真实环境开关（runner.allow_real_env 默认 false）。',
      },
    ],
    endpoints: [
      'POST /api/runs',
      'GET /api/runs/{id}',
      'GET /api/manifests/{id}',
      'GET /api/events/stream',
    ],
    note: '运行与清单在 MS4 接入；下方探针用于验证壳内 EventSource 连接与失败处理（后端事件流由 MS1 提供）。',
  },
  report: {
    summary: '报告总览、失败与缺证用例、断言 expected / actual、证据查看器与人工确认记录',
    capabilities: [
      {
        title: '报告总览',
        detail: '按运行清单汇总 Verdict 五态（pass / fail / blocked / cannot_verify / error）与 flaky 标签。',
      },
      {
        title: '失败与缺证用例',
        detail: '失败、缺证、阻断、错误分类查看；断言 expected / actual 对照。',
      },
      {
        title: '证据查看器',
        detail: '截图 / Network / Console / trace 文件；证据内容寻址（sha256）与保留策略。',
      },
      {
        title: '人工确认与改判',
        detail: '确认 / 否决 / 备注并写审计；Verdict 不可改，改判追加新记录。',
      },
      {
        title: '基线差异',
        detail: '当前运行相对基线的判定差异与新增失败。',
      },
    ],
    endpoints: [
      'GET /api/runs/{id}/report',
      'GET /api/runs/{id}/baseline-diff',
      'GET /api/evidence/{sha256}',
      'POST /api/human-tasks/{id}/resolve',
    ],
    note: '报告与最小 UI 在 G2-4 交付；Verdict 五态（flaky 仅标签）与人工确认记录随 G0-4 契约 v0 冻结。',
  },
  sources: {
    summary: '项目 / 应用 / 环境、账号与密钥保险箱、脱敏规则与出网白名单',
    capabilities: [
      {
        title: '项目 / 应用 / 环境',
        detail: 'CRUD 与健康检查；环境 URL、就绪状态与真实环境标记。',
      },
      {
        title: '账号与密钥保险箱',
        detail: '密钥进 OS keychain（keyring），只写不读回；仅 gateway / 工具层读取。',
      },
      {
        title: '数据源配置',
        detail: '代码仓库、日志、数据库（只读）；日志与数据库证据在 Phase 1 扩展。',
      },
      {
        title: '脱敏与白名单',
        detail: '字段脱敏规则；出网仅测试环境域名；生产 PII 不进模型。',
      },
      {
        title: '真实环境执行开关',
        detail: 'runner.allow_real_env 默认 false，仅在 V8 演练通过后可开启。',
      },
    ],
    endpoints: [
      'GET/POST /api/projects',
      'POST /api/projects/{id}/applications',
      'POST /api/applications/{id}/environments',
      'POST /api/environments/{id}/health',
    ],
    note: '项目 / 应用 / 环境与密钥保险箱在 G3-2 接入；日志 / 数据库证据适配与白名单代理在 Phase 1。',
  },
  eval: {
    summary: '种子缺陷基准、评测指标、模型与版本信息、本地审计日志校验',
    capabilities: [
      {
        title: '基准与最近评测',
        detail: '种子缺陷集、检出率 / 误报率 / 证据完整率、历次评测趋势。',
      },
      {
        title: '触发评测',
        detail: '选择基准与环境触发 eval；结果按运行与运行清单追溯。',
      },
      {
        title: '模型与版本信息',
        detail: 'ModelGateway 模型、browser-use 精确版本、Playwright 与 Runner 镜像 digest。',
      },
      {
        title: '审计与预算',
        detail: '审计日志查看与 hash 链校验（audit verify）；每任务与每日模型预算。',
      },
    ],
    endpoints: [
      'POST /api/evals',
      'GET /api/evals/{id}',
      'GET /api/health',
      'GET /api/tasks/{id}/events',
    ],
    note: '评测后端在 MS5 接入，评测与设置页最小版在 G5-4；审计 hash 链随 MS1 建立。',
  },
} satisfies Record<string, PageBlueprint>
