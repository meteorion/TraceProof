"""配置加载：`config.toml` + 环境变量覆盖。

默认值对齐执行计划 v2.0 §3.5（`config.toml` 可被环境变量覆盖）。

环境变量规则：
- 一般覆盖：`TRACEPROOF_<SECTION>__<FIELD>`，如 `TRACEPROOF_SERVER__PORT=9000`、
  `TRACEPROOF_EVIDENCE__RECORD_VIDEO=true`、`TRACEPROOF_BUDGET__TASK_USD=0.5`。
- 快捷别名：`TRACEPROOF_PORT` → `server.port`，`TRACEPROOF_HOST` → `server.host`
  （别名优先于 `TRACEPROOF_SERVER__*`）。
- `TRACEPROOF_CONFIG`：显式指定配置文件路径。
- 模型密钥不写入配置：`model.api_key_env` 只保存环境变量名（默认 `TRACEPROOF_MODEL_API_KEY`）。

配置查找顺序：显式传入路径 → `TRACEPROOF_CONFIG` → `./config.toml` → 仓库根 `config.toml` → 仅用代码默认值。
显式指定的路径不存在、TOML 语法错误、未知键、类型或约束不满足时抛 `ConfigError`。
"""

from __future__ import annotations

import os
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

PREFIX = "TRACEPROOF_"
_IGNORED_ENV = {"TRACEPROOF_CONFIG", "TRACEPROOF_TRACE_ID"}
_PORT_ALIASES = {"TRACEPROOF_PORT": ("server", "port"), "TRACEPROOF_HOST": ("server", "host")}


class ConfigError(Exception):
    """配置读取或校验失败（消息直接面向用户，不含密钥）。"""


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ServerConfig(_Section):
    host: str = "127.0.0.1"
    port: int = Field(default=8765, ge=1, le=65535)


class WorkerConfig(_Section):
    concurrency: int = Field(default=1, ge=1, le=16)


class RunnerConfig(_Section):
    parallel: int = Field(default=2, ge=1, le=8)
    case_timeout_s: int = Field(default=120, ge=1, le=3600)
    max_retries: int = Field(default=1, ge=0, le=5, description="仅瞬时错误自动重试次数；断言失败不重试")
    allow_real_env: bool = False
    cases_dir: str = Field(
        default="examples/cases",
        min_length=1,
        description="手写 / 编译用例目录（相对路径先按 cwd，再按仓库根）",
    )
    demo_base_url: str = Field(
        default="http://127.0.0.1:8790", min_length=1, description="Phase 0 唯一允许运行的 demo SUT 地址"
    )
    explore_allowed_domains: str = Field(
        default="",
        description=(
            "UI 自动化探索额外允许访问的域名白名单（逗号分隔，支持子域，如 baidu.com）；"
            "留空时仅允许 demo_base_url 同源"
        ),
    )


class SandboxConfig(_Section):
    """每任务 runner 容器沙箱参数（G5-1 / T5-1）；真实环境总开关仍是 `runner.allow_real_env=False`。"""

    enabled: bool = Field(
        default=False,
        description=(
            "生产执行是否经每任务 Docker 沙箱（默认 false 保持宿主进程执行；allow_real_env=true 时强制沙箱）"
        ),
    )
    image: str = Field(default="traceproof-runner:local", min_length=1)
    read_only_root: bool = True
    tmpfs: str = Field(default="/tmp:rw,noexec,nosuid,size=64m", min_length=1)
    cpus: float = Field(default=1.0, gt=0, le=8)
    memory_mb: int = Field(default=512, ge=64, le=8192)
    timeout_s: int = Field(default=300, ge=1, le=3600)
    egress_allowlist: str = Field(
        default="demo-sut", min_length=1, description="出网白名单（逗号分隔的 host 或 host:port）"
    )


class BudgetConfig(_Section):
    task_usd: float = Field(default=1.0, gt=0)
    day_usd: float = Field(default=10.0, gt=0)

    @model_validator(mode="after")
    def _day_not_below_task(self) -> BudgetConfig:
        if self.day_usd < self.task_usd:
            raise ValueError("budget.day_usd 不能小于 budget.task_usd")
        return self


class EvidenceConfig(_Section):
    root: str = Field(
        default="data/evidence", min_length=1, description="证据内容寻址目录 data/evidence/<sha256>"
    )
    body_max_kb: int = Field(default=256, ge=1, le=10240)
    full_retention_days: int = Field(default=30, ge=1, le=3650)
    summary_retention_days: int = Field(default=180, ge=1, le=3650)
    hash_retention_days: int = Field(
        default=0, ge=0, le=36500, description="哈希 / 审计保留天数；0 表示长期保留（不清理）"
    )
    record_video: bool = False

    @model_validator(mode="after")
    def _summary_not_shorter_than_full(self) -> EvidenceConfig:
        if self.summary_retention_days < self.full_retention_days:
            raise ValueError("evidence.summary_retention_days 不能小于 evidence.full_retention_days")
        return self


class DryRunConfig(_Section):
    attempts: int = Field(default=2, ge=0, le=5)


class ModelConfig(_Section):
    """进程内 ModelGateway 配置（OpenAI 兼容提供方；密钥只存环境变量/keychain）。"""

    provider: Literal["openai_compatible"] = "openai_compatible"
    base_url: str = ""
    model: str = ""
    api_key_env: str = Field(default="TRACEPROOF_MODEL_API_KEY", min_length=1)
    timeout_s: float = Field(default=60.0, gt=0, le=600)
    max_retries: int = Field(default=2, ge=0, le=2)
    max_output_tokens: int = Field(default=4096, ge=64, le=128000)
    input_price_per_mtok_usd: float = Field(default=0.15, ge=0)
    output_price_per_mtok_usd: float = Field(default=0.60, ge=0)
    retain_prompts: bool = False


class SecretsConfig(_Section):
    """密钥保险箱配置（OS keychain；API 只写不读回）。"""

    provider: Literal["keyring"] = "keyring"
    service_name: str = Field(default="traceproof", min_length=1, max_length=120)
    model_key_name: str = Field(default="model.default.api_key", min_length=1, max_length=120)


class StorageConfig(_Section):
    """SQLite 状态库路径（相对路径按当前工作目录解析）。"""

    db_path: str = Field(default="data/traceproof.db", min_length=1)


class AppConfig(_Section):
    server: ServerConfig = Field(default_factory=ServerConfig)
    worker: WorkerConfig = Field(default_factory=WorkerConfig)
    runner: RunnerConfig = Field(default_factory=RunnerConfig)
    sandbox: SandboxConfig = Field(default_factory=SandboxConfig)
    budget: BudgetConfig = Field(default_factory=BudgetConfig)
    evidence: EvidenceConfig = Field(default_factory=EvidenceConfig)
    dry_run: DryRunConfig = Field(default_factory=DryRunConfig)
    model: ModelConfig = Field(default_factory=ModelConfig)
    secrets: SecretsConfig = Field(default_factory=SecretsConfig)
    storage: StorageConfig = Field(default_factory=StorageConfig)


def resolve_db_path(config: AppConfig, override: str | Path | None = None) -> Path:
    """解析 SQLite 状态库路径（相对路径按当前工作目录解析）。"""
    raw = override if override is not None else config.storage.db_path
    return Path(raw).expanduser().resolve()


def resolve_evidence_root(config: AppConfig, override: str | Path | None = None) -> Path:
    """解析证据内容寻址目录（相对路径按当前工作目录解析）。"""
    raw = override if override is not None else config.evidence.root
    return Path(raw).expanduser().resolve()


def resolve_cases_dir(config: AppConfig, override: str | Path | None = None) -> Path:
    """解析用例目录：相对路径先按 cwd，不存在再按仓库根（默认 examples/cases）。"""
    raw = override if override is not None else config.runner.cases_dir
    candidate = Path(raw).expanduser()
    if candidate.is_absolute():
        return candidate.resolve()
    cwd_candidate = (Path.cwd() / candidate).resolve()
    if cwd_candidate.is_dir():
        return cwd_candidate
    repo_candidate = (_repo_root() / candidate).resolve()
    if repo_candidate.is_dir():
        return repo_candidate
    return cwd_candidate


def _repo_root() -> Path:
    # backend/traceproof/config.py -> backend/traceproof -> backend -> repo root
    return Path(__file__).resolve().parents[2]


def resolve_config_path(
    explicit: str | Path | None = None, env: Mapping[str, str] | None = None
) -> Path | None:
    """按优先级找到配置文件；显式路径不存在时报错。"""
    env_map = os.environ if env is None else env
    if explicit is not None:
        path = Path(explicit)
        if not path.is_file():
            raise ConfigError(f"配置文件不存在：{path}")
        return path
    from_env = env_map.get("TRACEPROOF_CONFIG")
    if from_env:
        path = Path(from_env)
        if not path.is_file():
            raise ConfigError(f"TRACEPROOF_CONFIG 指向的配置文件不存在：{path}")
        return path
    cwd_file = Path.cwd() / "config.toml"
    if cwd_file.is_file():
        return cwd_file
    repo_file = _repo_root() / "config.toml"
    if repo_file.is_file():
        return repo_file
    return None


def _deep_set(target: dict[str, Any], parts: tuple[str, ...], value: Any) -> None:
    node = target
    for depth, key in enumerate(parts[:-1]):
        existing = node.get(key)
        if existing is None:
            existing = {}
            node[key] = existing
        if not isinstance(existing, dict):
            raise ConfigError(f"环境变量覆盖冲突：{'.'.join(parts[: depth + 1])} 不是配置表")
        node = existing
    node[parts[-1]] = value


def env_overrides(env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """把 `TRACEPROOF_*__*` 环境变量解析成嵌套 dict（值为原始字符串，交给 Pydantic 校验转换）。"""
    env_map = os.environ if env is None else env
    data: dict[str, Any] = {}
    # 先处理通用覆盖，再应用快捷别名（别名优先级更高）
    for key, value in env_map.items():
        if not key.startswith(PREFIX) or key in _IGNORED_ENV or key in _PORT_ALIASES:
            continue
        rest = key[len(PREFIX) :]
        if "__" not in rest:
            continue
        parts = tuple(part.strip().lower() for part in rest.split("__"))
        if len(parts) != 2 or not all(parts):
            raise ConfigError(f"环境变量名不合法：{key}（应为 TRACEPROOF_<SECTION>__<FIELD>）")
        _deep_set(data, parts, value)
    for key, parts in _PORT_ALIASES.items():
        if key in env_map:
            _deep_set(data, parts, env_map[key])
    return data


def _format_validation_error(exc: ValidationError, source: str) -> str:
    lines = [f"配置校验失败（{source}）："]
    for err in exc.errors():
        loc = ".".join(str(p) for p in err.get("loc", ())) or "<root>"
        lines.append(f"  - {loc}: {err.get('msg', 'invalid')}")
    return "\n".join(lines)


def _merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def load_config(
    path: str | Path | None = None,
    *,
    env: Mapping[str, str] | None = None,
    discover: bool = True,
) -> AppConfig:
    """加载配置：文件 → 环境变量覆盖 → 校验。

    `discover=False` 时忽略默认查找（仅使用显式 `path` / `TRACEPROOF_CONFIG`），测试用。
    """
    env_map = os.environ if env is None else env
    source_path: Path | None
    if path is not None:
        source_path = Path(path)
        if not source_path.is_file():
            raise ConfigError(f"配置文件不存在：{source_path}")
    elif discover:
        source_path = resolve_config_path(env=env_map)
    else:
        from_env = env_map.get("TRACEPROOF_CONFIG")
        source_path = Path(from_env) if from_env else None
        if source_path is not None and not source_path.is_file():
            raise ConfigError(f"TRACEPROOF_CONFIG 指向的配置文件不存在：{source_path}")

    from_file: dict[str, Any] = {}
    if source_path is not None:
        try:
            with source_path.open("rb") as fh:
                from_file = tomllib.load(fh)
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError(f"TOML 语法错误（{source_path}）：{exc}") from exc
        except OSError as exc:
            raise ConfigError(f"无法读取配置文件（{source_path}）：{exc}") from exc

    try:
        merged = _merge(from_file, env_overrides(env_map))
        return AppConfig.model_validate(merged)
    except ConfigError as exc:
        raise ConfigError(str(exc)) from exc
    except ValidationError as exc:
        source = str(source_path) if source_path is not None else "环境变量/默认值"
        raise ConfigError(_format_validation_error(exc, source)) from exc
