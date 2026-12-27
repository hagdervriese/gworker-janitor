"""Core data models, command helpers, and configuration for gworker-janitor."""

from gworker_janitor.core.command import (
    CommandResult,
    format_bytes,
    parse_size_to_bytes,
    run_readonly,
)
from gworker_janitor.core.config import JanitorConfig, load_config, save_config
from gworker_janitor.core.i18n import (
    SUPPORTED_LANGUAGES,
    VALID_LANGUAGE_PREFS,
    detect_system_language,
    get_language,
    resolve_language,
    set_language,
    tr,
    tr_category,
    tr_check,
    tr_severity,
)
from gworker_janitor.core.models import (
    CategorySummary,
    CheckResult,
    HealthReport,
    RemediationAction,
    Severity,
)
from gworker_janitor.core.runtime_env import (
    RUNTIME_ENV_PATH,
    is_feature_disabled,
    is_feature_enabled,
    is_unit_missing,
    load_runtime_env,
    parse_runtime_env,
    unit_load_state,
)

__all__ = [
    "CategorySummary",
    "CheckResult",
    "CommandResult",
    "HealthReport",
    "JanitorConfig",
    "RemediationAction",
    "Severity",
    "format_bytes",
    "load_config",
    "parse_size_to_bytes",
    "run_readonly",
    "save_config",
]
