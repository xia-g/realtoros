"""D15 AI Agents domain: A-19 AIAgent and A-20 AIPolicy aggregates."""
from dataclasses import dataclass, field
from typing import List, Dict, Any
from uuid import UUID
from backend.domains.shared.models import AggregateRoot, Entity
from backend.domains.shared.repository import Repository
from backend.platform.ai_gateway.autonomy import AutonomyLevel


@dataclass
class AIAction(Entity):
    agent_id: UUID = field(default=None)
    action_type: str = ""
    parameters: Dict[str, Any] = field(default_factory=dict)
    executed_autonomously: bool = True


@dataclass
class AIAgent(AggregateRoot):
    """A-19 AIAgent aggregate root (app.ai_agents)."""
    name: str = "DocumentAnalysisAgent"
    model_identifier: str = "gemini-1.5-pro"
    max_autonomy_level: AutonomyLevel = AutonomyLevel.L3
    is_active: bool = True
    actions: List[AIAction] = field(default_factory=list)


@dataclass
class AIPolicy(AggregateRoot):
    """A-20 AIPolicy aggregate root (app.ai_policies)."""
    policy_name: str = "DefaultTenantPolicy"
    enforce_legal_gates: bool = True
    allowed_domains: List[str] = field(default_factory=lambda: ["D03", "D05", "D07", "D09"])
    disallowed_autonomy_levels: List[str] = field(default_factory=lambda: ["L5"])


class AIAgentRepository(Repository[AIAgent]): ...
class AIPolicyRepository(Repository[AIPolicy]): ...
