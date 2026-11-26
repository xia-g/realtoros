"""D19 Integration domain: A-25 IntegrationAdapter and A-26 FeatureFlag."""
from dataclasses import dataclass, field
from typing import Optional, Dict, Any
from uuid import UUID
from backend.domains.shared.models import AggregateRoot
from backend.domains.shared.repository import Repository


@dataclass
class IntegrationAdapter(AggregateRoot):
    """A-25 IntegrationAdapter aggregate root (app.integration_adapters)."""
    adapter_name: str = "avito"  # 'avito' | 'domclick' | 'sber_escrow' | 'rosreestr'
    is_enabled: bool = True
    credentials_encrypted: Optional[str] = None
    config_params: Dict[str, Any] = field(default_factory=dict)


@dataclass
class FeatureFlag(AggregateRoot):
    """A-26 FeatureFlag aggregate root (app.feature_flags)."""
    flag_key: str = "enable_ai_doc_review"
    is_enabled: bool = False
    rollout_percentage: int = 100


class IntegrationAdapterRepository(Repository[IntegrationAdapter]): ...
class FeatureFlagRepository(Repository[FeatureFlag]): ...
