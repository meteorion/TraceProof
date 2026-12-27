"""契约 v0 的枚举定义（对齐 PRD v0.6、任务编排方案与执行计划 v2.0）。

所有枚举值即 JSON 中的取值；`VerdictOutcome` 固定 5 态，`flaky` 只作为
`VerdictLabel` 独立标签，不进入 Verdict 枚举（I5）。
"""

from __future__ import annotations

from enum import StrEnum

# ---------------------------------------------------------------- 权威级 / 依据


class AuthorityLevel(StrEnum):
    """权威级：L1 权威（PRD/AC、不变量、权限矩阵、契约）、L2 事实证据、L3 推断、L4 人工。"""

    L1 = "L1"
    L2 = "L2"
    L3 = "L3"
    L4 = "L4"


class ExpectedBasis(StrEnum):
    """expected 的唯一两种合法依据（I1）。"""

    L1_SOURCE = "l1_source"
    HUMAN_CONFIRMED = "human_confirmed"


class SourceType(StrEnum):
    """来源类型（五入口 + 探索 + 人工），用于引用锚点与 CaseOrigin。"""

    PRD = "prd"
    DICTATION = "dictation"
    PR_ISSUE = "pr_issue"
    CASE_DOC = "case_doc"
    CI_FAILURE = "ci_failure"
    EXPLORE = "explore"
    MANUAL = "manual"


# ---------------------------------------------------------------- 用例


class ScenarioType(StrEnum):
    """12 类场景类型（PRD §0.3）；默认只给 normal。"""

    NORMAL = "normal"
    BOUNDARY = "boundary"
    STATE = "state"
    COMBINATION = "combination"
    VALIDATION = "validation"
    EXCEPTION = "exception"
    PERMISSION = "permission"
    DATA_STATE = "data_state"
    IDEMPOTENCY = "idempotency"
    SESSION = "session"
    DISPLAY = "display"
    A11Y = "a11y"


class CaseStatus(StrEnum):
    """用例生命周期；只有 draft 允许存在空断言（空断言草稿）。"""

    DRAFT = "draft"
    REVIEWED = "reviewed"
    ACTIVE = "active"
    DEPRECATED = "deprecated"


class CaseExecutionApiStatus(StrEnum):
    """`case_executions[].status` / `case_results[].status` 的 API 输出状态枚举。"""

    QUEUED = "queued"
    RUNNING = "running"
    PASSED = "passed"
    FAILED = "failed"
    ERROR = "error"
    BLOCKED = "blocked"
    CANNOT_VERIFY = "cannot_verify"


#: `CaseExecutionRow.status` 内部值 → API 契约状态值。
_CASE_EXECUTION_STATUS_TO_API: dict[str, str] = {
    "pending": CaseExecutionApiStatus.QUEUED.value,
    "pass": CaseExecutionApiStatus.PASSED.value,
    "fail": CaseExecutionApiStatus.FAILED.value,
}


def to_api_case_execution_status(status: str | None) -> str | None:
    """把 DB 内部用例执行状态规范为 API 契约状态；`None` 与未知值保持原样。"""
    if status is None:
        return None
    return _CASE_EXECUTION_STATUS_TO_API.get(status, status)


class AssertionKind(StrEnum):
    """断言类型。"""

    UI_TEXT = "ui_text"
    UI_STATE = "ui_state"
    NETWORK = "network"
    API_JSON = "api_json"
    DB = "db"
    LOG = "log"
    VISUAL = "visual"


class Comparator(StrEnum):
    """expected / actual 的比较算子（求值在 G2-3）。"""

    EQ = "eq"
    NEQ = "neq"
    CONTAINS = "contains"
    NOT_CONTAINS = "not_contains"
    REGEX = "regex"
    GTE = "gte"
    LTE = "lte"
    EXISTS = "exists"


class GuardStage(StrEnum):
    """空断言四道后继守卫（评审 / 编译 / dry-run / 入库，I1）。"""

    REVIEW = "review"
    COMPILE = "compile"
    DRY_RUN = "dry_run"
    COMMIT = "commit"


# ---------------------------------------------------------------- 编译产物 / 证据


class ArtifactStatus(StrEnum):
    """编译产物状态：生成 → 提交 Git → 被编辑重置为 stale。"""

    GENERATED = "generated"
    COMMITTED = "committed"
    STALE = "stale"


class EvidenceKind(StrEnum):
    """证据项类型。"""

    SCREENSHOT = "screenshot"
    DOM_SNAPSHOT = "dom_snapshot"
    NETWORK = "network"
    CONSOLE = "console"
    TRACE = "trace"
    VIDEO = "video"
    DB_SNAPSHOT = "db_snapshot"
    LOG = "log"


# ---------------------------------------------------------------- 判定


class VerdictOutcome(StrEnum):
    """Verdict 判定结果：恰 5 态（I5；flaky 是独立标签，不在此枚举）。"""

    PASS = "pass"
    FAIL = "fail"
    BLOCKED = "blocked"
    CANNOT_VERIFY = "cannot_verify"
    ERROR = "error"


class VerdictLabel(StrEnum):
    """Verdict 独立属性标签，与 outcome 正交。"""

    FLAKY = "flaky"


# ---------------------------------------------------------------- 运行清单 / 测试集


class ManifestMode(StrEnum):
    """运行清单来源：按集合求值 / 显式选例 / 种子缺陷基准 / 历史清单重放。"""

    SET = "set"
    CASES = "cases"
    BENCHMARK = "benchmark"
    REPLAY = "replay"


class TestSetKind(StrEnum):
    """测试集形态：静态集只存引用，动态集只存规则（I2）。"""

    STATIC = "static"
    DYNAMIC = "dynamic"


class TestSetStatus(StrEnum):
    """测试集生命周期：草稿 → 启用 → 归档（归档仅停用，不删引用）。"""

    DRAFT = "draft"
    ENABLED = "enabled"
    ARCHIVED = "archived"


class SetField(StrEnum):
    """动态集规则可筛选的用例字段。"""

    PRIORITY = "priority"
    STATUS = "status"
    TAG = "tag"
    JOURNEY = "journey"
    SCENARIO_TYPE = "scenario_type"


class SetOperator(StrEnum):
    """动态集筛选算子。"""

    IN = "in"
    NOT_IN = "not_in"
    EQ = "eq"
    NEQ = "neq"
    CONTAINS = "contains"


class RuleOp(StrEnum):
    """集合规则运算：筛选 / 引用（嵌套）/ 并 / 差。"""

    FILTER = "filter"
    REF = "ref"
    UNION = "union"
    DIFF = "diff"


# ---------------------------------------------------------------- 任务编排


class TaskType(StrEnum):
    """任务类型（六类；Phase 0 仅启用 generate / regression / eval）。"""

    GENERATE = "generate"
    DIAGNOSE = "diagnose"
    RECONCILE = "reconcile"
    EXPLORE = "explore"
    REGRESSION = "regression"
    EVAL = "eval"


class Entry(StrEnum):
    """任务入口。"""

    PRD = "prd"
    DICTATION = "dictation"
    PR_ISSUE = "pr_issue"
    CI_FAILURE = "ci_failure"
    CASE_DOC = "case_doc"
    EXPLORE = "explore"
    TEST_SET = "test_set"
    EVAL = "eval"


ALLOWED_ENTRIES: dict[TaskType, frozenset[Entry]] = {
    TaskType.GENERATE: frozenset({Entry.PRD, Entry.DICTATION}),
    TaskType.DIAGNOSE: frozenset({Entry.PR_ISSUE, Entry.CI_FAILURE}),
    TaskType.RECONCILE: frozenset({Entry.CASE_DOC}),
    TaskType.EXPLORE: frozenset({Entry.EXPLORE}),
    TaskType.REGRESSION: frozenset({Entry.TEST_SET}),
    TaskType.EVAL: frozenset({Entry.EVAL}),
}

ENTRY_REQUIRED_TASK_TYPES: frozenset[TaskType] = frozenset(
    {TaskType.GENERATE, TaskType.DIAGNOSE, TaskType.RECONCILE}
)

PHASE0_TASK_TYPES: frozenset[TaskType] = frozenset({TaskType.GENERATE, TaskType.REGRESSION, TaskType.EVAL})


class TaskStatus(StrEnum):
    """Task 9 态（编排方案 §3.1）。"""

    DRAFT = "draft"
    PENDING_EXECUTION = "pending_execution"
    WAITING_HUMAN = "waiting_human"
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    ARCHIVED = "archived"


TERMINAL_TASK_STATUSES: frozenset[TaskStatus] = frozenset(
    {TaskStatus.SUCCEEDED, TaskStatus.FAILED, TaskStatus.CANCELLED, TaskStatus.ARCHIVED}
)


class StageStatus(StrEnum):
    """TaskStage 7 态。"""

    PENDING = "pending"
    RUNNING = "running"
    WAITING_HUMAN = "waiting_human"
    DONE = "done"
    SKIPPED = "skipped"
    FAILED = "failed"
    CANCELLED = "cancelled"


TERMINAL_STAGE_STATUSES: frozenset[StageStatus] = frozenset(
    {StageStatus.DONE, StageStatus.SKIPPED, StageStatus.FAILED, StageStatus.CANCELLED}
)


class StageKind(StrEnum):
    """阶段执行者种类。"""

    AI = "ai"
    RUN = "run"
    VERIFY = "verify"
    COMPILE = "compile"
    HUMAN = "human"
    CONTROL = "control"


class HumanTaskStatus(StrEnum):
    """HumanTask 4 态。"""

    PENDING = "pending"
    RESOLVED = "resolved"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


class HumanTaskKind(StrEnum):
    """人工节点种类（编排方案 §6）。"""

    CONFIRM_CARDS = "confirm_cards"
    REVIEW_SPEC = "review_spec"
    CONFIRM_VERDICT = "confirm_verdict"
    TRIAGE = "triage"
    ASSERTION_DIFF = "assertion_diff"
    RECONCILE_REVIEW = "reconcile_review"
    TO_DRAFT = "to_draft"
    EVAL_REVIEW = "eval_review"


class EventType(StrEnum):
    """18 个核心事件（执行计划 §6.4）。"""

    TASK_CREATED = "task.created"
    TASK_CONFIRMED = "task.confirmed"
    TASK_START_REQUESTED = "task.start_requested"
    TASK_QUEUED = "task.queued"
    STAGE_STARTED = "stage.started"
    STAGE_COMPLETED = "stage.completed"
    STAGE_FAILED = "stage.failed"
    STAGE_WAITING_HUMAN = "stage.waiting_human"
    HUMAN_REQUESTED = "human.requested"
    HUMAN_RESOLVED = "human.resolved"
    RUN_MANIFEST_CREATED = "run.manifest.created"
    RUN_STARTED = "run.started"
    RUN_COMPLETED = "run.completed"
    VERDICT_COMPUTED = "verdict.computed"
    ARTIFACT_PRODUCED = "artifact.produced"
    TASK_SUCCEEDED = "task.succeeded"
    TASK_FAILED = "task.failed"
    TASK_CANCELLED = "task.cancelled"
