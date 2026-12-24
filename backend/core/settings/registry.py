"""Typed registry of platform settings — the contract for the settings table.

Every key the application may read from ``public.system_settings`` (with an
optional per-tenant override in ``public.tenant_configurations.settings``) is
declared here exactly once: name, type, default, category and valid range.
The registry is the single source of truth; the seed migration
``backend/migrations/ddl/093_settings_registry.sql`` mirrors it and a unit test
keeps the two in sync.

Unknown keys are rejected on write and ignored on read (fail-closed: a typo in
the table never silently changes behaviour).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

VALUE_TYPES: frozenset[str] = frozenset({"string", "int", "bool", "json"})


class UnknownSettingError(KeyError):
    """Raised when a key is not declared in the registry."""


class SettingValueError(ValueError):
    """Raised when a value does not fit its declared type or range."""


@dataclass(frozen=True)
class SettingSpec:
    """One configurable parameter."""

    key: str
    value_type: str
    default: Any
    category: str
    description: str
    minimum: int | float | None = None
    maximum: int | float | None = None
    #: Tenant-scoped overrides are allowed in ``tenant_configurations.settings``.
    tenant_overridable: bool = True
    #: Secret values are never returned by the API.
    secret: bool = False
    #: Allowed values for a closed string set (empty tuple = free-form string).
    choices: tuple[str, ...] = ()

    def coerce(self, raw: Any) -> Any:
        """Validate and normalise a stored/API value; raises ``SettingValueError``."""
        if self.value_type == "bool":
            if isinstance(raw, bool):
                return raw
            if isinstance(raw, str) and raw.strip().lower() in {"true", "false"}:
                return raw.strip().lower() == "true"
            if isinstance(raw, int) and raw in (0, 1):
                return bool(raw)
            raise SettingValueError(f"{self.key}: expected bool, got {raw!r}")

        if self.value_type == "int":
            if isinstance(raw, bool):
                raise SettingValueError(f"{self.key}: expected int, got {raw!r}")
            if isinstance(raw, int):
                value = raw
            elif isinstance(raw, str) and raw.strip().lstrip("-").isdigit():
                value = int(raw.strip())
            else:
                raise SettingValueError(f"{self.key}: expected int, got {raw!r}")
            if self.minimum is not None and value < self.minimum:
                raise SettingValueError(
                    f"{self.key}: {value} is below the minimum {self.minimum}"
                )
            if self.maximum is not None and value > self.maximum:
                raise SettingValueError(
                    f"{self.key}: {value} is above the maximum {self.maximum}"
                )
            return value

        if self.value_type == "string":
            if not isinstance(raw, str):
                raise SettingValueError(f"{self.key}: expected string, got {raw!r}")
            if self.choices and raw not in self.choices:
                raise SettingValueError(
                    f"{self.key}: {raw!r} is not one of {', '.join(self.choices)}"
                )
            return raw

        if self.value_type == "json":
            if isinstance(raw, (dict, list, str, int, float, bool)) or raw is None:
                return raw
            raise SettingValueError(f"{self.key}: value is not JSON-serialisable")

        raise SettingValueError(f"{self.key}: unknown value type {self.value_type}")


def _spec(
    key: str,
    value_type: str,
    default: Any,
    category: str,
    description: str,
    *,
    minimum: int | float | None = None,
    maximum: int | float | None = None,
    tenant_overridable: bool = True,
    secret: bool = False,
    choices: tuple[str, ...] = (),
) -> SettingSpec:
    return SettingSpec(
        key=key,
        value_type=value_type,
        default=default,
        category=category,
        description=description,
        minimum=minimum,
        maximum=maximum,
        tenant_overridable=tenant_overridable,
        secret=secret,
        choices=choices,
    )


_SPECS: tuple[SettingSpec, ...] = (
    # ── retention: how long data is kept ────────────────────────────────────
    _spec(
        "retention.outbox_partition_months",
        "int",
        12,
        "retention",
        "Months of outbox_events partitions kept before the old ones are dropped",
        minimum=1,
        maximum=120,
        tenant_overridable=False,
    ),
    _spec(
        "retention.outbox_dedup_days",
        "int",
        90,
        "retention",
        "Days a consumer dedup row in app.consumer_dedup_log is kept",
        minimum=1,
        maximum=3650,
        tenant_overridable=False,
    ),
    _spec(
        "retention.audit_log_days",
        "int",
        1095,
        "retention",
        "Days audit records are kept (3 years by default)",
        minimum=30,
        maximum=36500,
        tenant_overridable=False,
    ),
    _spec(
        "retention.access_log_days",
        "int",
        365,
        "retention",
        "Days an access-log record (API call, panel navigation, channel event) is kept",
        minimum=30,
        maximum=36500,
        tenant_overridable=False,
    ),
    _spec(
        "retention.document_years",
        "int",
        5,
        "retention",
        "Years deal documents are kept (tax and 152-ФЗ storage term)",
        minimum=1,
        maximum=50,
    ),
    _spec(
        "retention.orphan_storage_days",
        "int",
        7,
        "retention",
        "Age after which an unreferenced storage object is eligible for deletion",
        minimum=1,
        maximum=365,
        tenant_overridable=False,
    ),
    _spec(
        "retention.orphan_grace_hours",
        "int",
        24,
        "retention",
        "Age an unreferenced storage object must reach before it is even a candidate",
        minimum=1,
        maximum=720,
        tenant_overridable=False,
    ),
    _spec(
        "retention.lead_expiry_days",
        "int",
        30,
        "retention",
        "Days an unworked lead stays active before it is marked expired",
        minimum=1,
        maximum=365,
    ),
    # ── sla ─────────────────────────────────────────────────────────────────
    _spec(
        "sla.default_stage_days",
        "int",
        14,
        "sla",
        "Default number of days a deal may stay on one stage before SLA breach",
        minimum=1,
        maximum=180,
    ),
    # ── limits ──────────────────────────────────────────────────────────────
    _spec(
        "limits.max_upload_size_mb",
        "int",
        50,
        "limits",
        "Maximum size of an uploaded document in megabytes",
        minimum=1,
        maximum=10240,
    ),
    _spec(
        "limits.page_size_default",
        "int",
        50,
        "limits",
        "Default page size of list endpoints",
        minimum=1,
        maximum=1000,
    ),
    _spec(
        "limits.page_size_max",
        "int",
        200,
        "limits",
        "Maximum page size a client may request",
        minimum=1,
        maximum=5000,
    ),
    # ── security ────────────────────────────────────────────────────────────
    _spec(
        "security.session_ttl_hours",
        "int",
        8,
        "security",
        "Hours a user session stays valid",
        minimum=1,
        maximum=720,
        tenant_overridable=False,
    ),
    _spec(
        "security.rate_limit_per_minute",
        "int",
        100,
        "security",
        "Default number of API requests allowed per minute",
        minimum=1,
        maximum=100000,
        tenant_overridable=False,
    ),
    # ── accounting ──────────────────────────────────────────────────────────
    _spec(
        "accounting.reconciliation_date_window_days",
        "int",
        3,
        "accounting",
        "Days of tolerance when matching a bank operation to a posting by date",
        minimum=0,
        maximum=31,
    ),
    # ── regional / branding ─────────────────────────────────────────────────
    _spec(
        "regional.timezone",
        "string",
        "Europe/Moscow",
        "regional",
        "Default timezone of the organization",
    ),
    _spec(
        "regional.locale",
        "string",
        "ru",
        "regional",
        "Default interface locale",
    ),
    _spec(
        "branding.site_title",
        "string",
        "RealtorOS",
        "branding",
        "Product title shown in the interface",
    ),
    _spec(
        "branding.logo_url",
        "string",
        "",
        "branding",
        "Logo URL; empty means the built-in logo",
    ),
    _spec(
        "domain.primary",
        "string",
        "realtoros.local",
        "domains",
        "Primary domain the installation is served from",
        tenant_overridable=False,
    ),
    _spec(
        "domain.ssl_enabled",
        "bool",
        True,
        "domains",
        "Whether the installation is served over HTTPS",
        tenant_overridable=False,
    ),
    _spec("domain.api_subdomain", "string", "api", "domains", "API subdomain prefix"),
    _spec("domain.crm_subdomain", "string", "crm", "domains", "CRM subdomain prefix"),
    _spec("domain.admin_subdomain", "string", "admin", "domains", "Admin subdomain prefix"),
    _spec(
        "domain.executive_subdomain",
        "string",
        "executive",
        "domains",
        "Executive dashboard subdomain prefix",
    ),
    _spec(
        "domain.analytics_subdomain",
        "string",
        "analytics",
        "domains",
        "Analytics subdomain prefix",
    ),
    # ── ai: LLM call parameters per task profile ────────────────────────────
    # post_ocr — document analysis right after OCR (intake pipeline).
    # business — all other model work (chat, classification, extraction, RAG).
    # provider: "qwen" = OpenAI-compatible endpoint (local llama.cpp/vLLM or any
    # online one — endpoint/model/api_key below apply); "deepseek"/"openai" use
    # their own env credentials and ignore endpoint/model/api_key here.
    _spec(
        "ai.post_ocr.enabled",
        "bool",
        True,
        "ai",
        "Run the LLM stage of post-OCR document analysis",
        tenant_overridable=False,
    ),
    _spec(
        "ai.post_ocr.provider",
        "string",
        "qwen",
        "ai",
        "LLM provider for post-OCR analysis: qwen (local/OpenAI-compatible), deepseek or openai",
        tenant_overridable=False,
    ),
    _spec(
        "ai.post_ocr.model",
        "string",
        "qwen4",
        "ai",
        "Model name sent to the endpoint (qwen provider only)",
        tenant_overridable=False,
    ),
    _spec(
        "ai.post_ocr.endpoint",
        "string",
        "",
        "ai",
        "OpenAI-compatible base URL; empty means the env-configured endpoint",
        tenant_overridable=False,
    ),
    _spec(
        "ai.post_ocr.api_key",
        "string",
        "",
        "ai",
        "API key for the endpoint; empty means no key or env-configured key",
        tenant_overridable=False,
        secret=True,
    ),
    _spec(
        "ai.post_ocr.max_tokens",
        "int",
        4096,
        "ai",
        "Completion token cap per post-OCR analysis call",
        minimum=128,
        maximum=65536,
        tenant_overridable=False,
    ),
    _spec(
        "ai.post_ocr.temperature",
        "json",
        0.0,
        "ai",
        "Sampling temperature for post-OCR analysis (JSON number 0..2)",
        tenant_overridable=False,
    ),
    _spec(
        "ai.post_ocr.timeout_s",
        "int",
        120,
        "ai",
        "Per-call timeout in seconds for post-OCR analysis",
        minimum=5,
        maximum=1800,
        tenant_overridable=False,
    ),
    _spec(
        "ai.post_ocr.apply.mode",
        "string",
        "apply",
        "ai",
        "What to do with an analysed document: off, dry_run (plan only) or apply (create/attach a deal)",
    ),
    _spec(
        "ai.post_ocr.apply.min_confidence",
        "json",
        0.85,
        "ai",
        "Minimum overall confidence for an automatic deal write (JSON number 0..1)",
    ),
    _spec(
        "ai.post_ocr.apply.attach_min_score",
        "json",
        95.0,
        "ai",
        "Minimum resolution score for attaching to an existing deal (JSON number 0..100)",
    ),
    _spec(
        "ai.post_ocr.apply.auto_create_deal",
        "bool",
        False,
        "ai",
        "Create a deal automatically after recognition; false = only propose it to the user",
    ),
    _spec(
        "ai.post_ocr.apply.auto_attach_deal",
        "bool",
        False,
        "ai",
        "Attach a recognised document to a matched deal automatically; false = only propose it",
    ),
    _spec(
        "ai.post_ocr.obligations.auto_create",
        "bool",
        False,
        "ai",
        "Create the obligations of a recognised contract (payment, registration, handover…) in the calendar automatically",
    ),
    _spec(
        "ai.post_ocr.calendar.auto_create",
        "bool",
        False,
        "ai",
        "Create the contract's key dates (signing, payment, transfer, registration) as calendar events automatically",
    ),
    _spec(
        "ai.post_ocr.calendar.reminder_days",
        "int",
        3,
        "ai",
        "How many days before the due date a calendar entry is announced",
        minimum=0,
        maximum=30,
    ),
    _spec(
        "ai.post_ocr.taxes.auto_post",
        "bool",
        True,
        "ai",
        "Accrue the deal's УСН and НДС as obligations and ledger entries after post-OCR apply",
        tenant_overridable=False,
    ),
    _spec(
        "ai.post_ocr.taxes.reminder_days",
        "int",
        7,
        "ai",
        "How many days before a tax payment due date it is announced",
        minimum=0,
        maximum=30,
    ),
    _spec(
        "ai.bank_statement.enabled",
        "bool",
        True,
        "ai",
        "Post ledger entries and deal links for an uploaded bank statement",
    ),
    _spec(
        "ai.bank_statement.draft_deals.enabled",
        "bool",
        True,
        "ai",
        "Create a draft deal for a statement payment that matches no existing deal",
    ),
    _spec(
        "ai.business.enabled",
        "bool",
        True,
        "ai",
        "Enable LLM calls for business tasks (chat, extraction, RAG)",
    ),
    _spec(
        "ai.business.provider",
        "string",
        "qwen",
        "ai",
        "LLM provider for business tasks: qwen (local/OpenAI-compatible), deepseek or openai",
    ),
    _spec(
        "ai.business.model",
        "string",
        "qwen4",
        "ai",
        "Model name sent to the endpoint (qwen provider only)",
    ),
    _spec(
        "ai.business.endpoint",
        "string",
        "",
        "ai",
        "OpenAI-compatible base URL; empty means the env-configured endpoint",
    ),
    _spec(
        "ai.business.api_key",
        "string",
        "",
        "ai",
        "API key for the endpoint; empty means no key or env-configured key",
        secret=True,
    ),
    _spec(
        "ai.business.max_tokens",
        "int",
        4096,
        "ai",
        "Completion token cap per business call",
        minimum=128,
        maximum=65536,
    ),
    _spec(
        "ai.business.temperature",
        "json",
        0.3,
        "ai",
        "Sampling temperature for business calls (JSON number 0..2)",
    ),
    _spec(
        "ai.business.timeout_s",
        "int",
        65,
        "ai",
        "Per-call timeout in seconds for business calls",
        minimum=5,
        maximum=1800,
    ),
    # ── ai.llm: local llama.cpp server launched with the backend ────────────
    _spec(
        "ai.llm.launch_mode",
        "string",
        "managed",
        "ai",
        "Who runs the LLM server: managed = backend starts it, external = already running (systemd), off = do not launch or check",
        tenant_overridable=False,
        choices=("managed", "external", "off"),
    ),
    _spec(
        "ai.llm.engine",
        "string",
        "llama.cpp",
        "ai",
        "Inference engine used for the managed server",
        tenant_overridable=False,
        choices=("llama.cpp",),
    ),
    _spec(
        "ai.llm.binary_path",
        "string",
        "/home/xiag/llama.cpp/build/bin/llama-server",
        "ai",
        "Path to the llama-server binary",
        tenant_overridable=False,
    ),
    _spec(
        "ai.llm.model_path",
        "string",
        "/home/xiag/models/Qwen4-35B-A3B-UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf",
        "ai",
        "Path to the GGUF model file (first shard for a split model)",
        tenant_overridable=False,
    ),
    _spec(
        "ai.llm.host",
        "string",
        "127.0.0.1",
        "ai",
        "Interface the LLM server listens on (keep 127.0.0.1 while the API calls it locally)",
        tenant_overridable=False,
    ),
    _spec(
        "ai.llm.port",
        "int",
        8088,
        "ai",
        "Port the LLM server listens on; an empty task endpoint uses it too",
        minimum=1,
        maximum=65535,
        tenant_overridable=False,
    ),
    _spec(
        "ai.llm.threads",
        "int",
        0,
        "ai",
        "CPU threads for generation (-t); 0 = llama.cpp picks physical cores",
        minimum=0,
        maximum=1024,
        tenant_overridable=False,
    ),
    _spec(
        "ai.llm.context_size",
        "int",
        32768,
        "ai",
        "Context window in tokens (-c)",
        minimum=256,
        maximum=2097152,
        tenant_overridable=False,
    ),
    _spec(
        "ai.llm.parallel",
        "int",
        1,
        "ai",
        "Parallel request slots (-np); every extra slot multiplies the KV cache size",
        minimum=1,
        maximum=64,
        tenant_overridable=False,
    ),
    _spec(
        "ai.llm.batch_size",
        "int",
        2048,
        "ai",
        "Logical prompt batch size (-b)",
        minimum=32,
        maximum=65536,
        tenant_overridable=False,
    ),
    _spec(
        "ai.llm.ubatch_size",
        "int",
        1024,
        "ai",
        "Physical micro-batch size (-ub)",
        minimum=32,
        maximum=65536,
        tenant_overridable=False,
    ),
    _spec(
        "ai.llm.gpu_layers",
        "int",
        0,
        "ai",
        "Layers offloaded to GPU (-ngl); 0 = CPU only, -1 = all layers",
        minimum=-1,
        maximum=1000,
        tenant_overridable=False,
    ),
    _spec(
        "ai.llm.numa",
        "string",
        "numactl",
        "ai",
        "NUMA placement: off, numactl (bind to cpu_node), interleave (all nodes), distribute (llama.cpp native)",
        tenant_overridable=False,
        choices=("off", "numactl", "interleave", "distribute"),
    ),
    _spec(
        "ai.llm.cpu_node",
        "int",
        0,
        "ai",
        "NUMA node used by numa=numactl (--cpunodebind/--membind); -1 = do not bind",
        minimum=-1,
        maximum=1023,
        tenant_overridable=False,
    ),
    _spec(
        "ai.llm.cache_type_k",
        "string",
        "q8_0",
        "ai",
        "KV cache type for keys (--cache-type-k); f16 = no quantisation",
        tenant_overridable=False,
    ),
    _spec(
        "ai.llm.cache_type_v",
        "string",
        "q8_0",
        "ai",
        "KV cache type for values (--cache-type-v); f16 = no quantisation",
        tenant_overridable=False,
    ),
    _spec(
        "ai.llm.jinja",
        "bool",
        True,
        "ai",
        "Use the chat template from the model metadata (--jinja)",
        tenant_overridable=False,
    ),
    _spec(
        "ai.llm.warm_mmap",
        "bool",
        True,
        "ai",
        "Read the model files into page cache before start so the first prompt is not disk-bound",
        tenant_overridable=False,
    ),
    _spec(
        "ai.llm.extra_args",
        "string",
        "--spec-type draft-mtp --spec-draft-n-max 4",
        "ai",
        "Extra llama-server arguments (split like a shell line, no shell). Remove the MTP draft flags for models without MTP heads",
        tenant_overridable=False,
    ),
    _spec(
        "ai.llm.startup_timeout_s",
        "int",
        300,
        "ai",
        "Seconds the launcher waits for /health after starting the server",
        minimum=5,
        maximum=3600,
        tenant_overridable=False,
    ),
)

REGISTRY: Mapping[str, SettingSpec] = {spec.key: spec for spec in _SPECS}

#: Registry keys grouped by category, in declaration order (for the UI).
CATEGORIES: Mapping[str, tuple[str, ...]] = {
    category: tuple(spec.key for spec in _SPECS if spec.category == category)
    for category in dict.fromkeys(spec.category for spec in _SPECS)
}


def get_spec(key: str) -> SettingSpec:
    """Return the declaration for ``key``; raises ``UnknownSettingError``."""
    try:
        return REGISTRY[key]
    except KeyError:
        raise UnknownSettingError(key) from None


def coerce_value(key: str, raw: Any) -> Any:
    """Validate ``raw`` against the registry entry for ``key``."""
    return get_spec(key).coerce(raw)


def coerce_mapping(values: Mapping[str, Any]) -> dict[str, Any]:
    """Validate a whole ``{key: value}`` mapping before anything is written."""
    return {key: coerce_value(key, raw) for key, raw in values.items()}
