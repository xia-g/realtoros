"""D08 Workflow domain: A-16 ProcessDefinition, A-17 WorkflowTemplate, A-18 AutomationRule."""
from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional
from uuid import UUID
from backend.domains.shared.models import AggregateRoot, Entity
from backend.domains.shared.repository import Repository


@dataclass
class StageDefinition(Entity):
    process_definition_id: UUID = field(default=None)
    stage_slug: str = ""
    order_index: int = 0


@dataclass
class SLADefinition(Entity):
    process_definition_id: UUID = field(default=None)
    max_duration_hours: int = 48


@dataclass
class ProcessDefinition(AggregateRoot):
    """A-16 ProcessDefinition aggregate root (app.process_definitions)."""
    name: str = ""
    version_tag: str = "v1"
    stages: List[StageDefinition] = field(default_factory=list)
    sla: Optional[SLADefinition] = None


@dataclass
class WorkflowTemplate(AggregateRoot):
    """A-17 WorkflowTemplate aggregate root (app.workflow_templates)."""
    title: str = ""
    category: str = "sale"  # 'sale' | 'lease' | 'mortgage'
    template_graph: Dict[str, Any] = field(default_factory=dict)


@dataclass
class AutomationRule(AggregateRoot):
    """A-18 AutomationRule aggregate root (app.automation_rules)."""
    rule_name: str = ""
    trigger_event_type: str = ""
    condition_expression: str = ""
    action_type: str = ""
    action_payload: Dict[str, Any] = field(default_factory=dict)
    is_enabled: bool = True


class ProcessDefinitionRepository(Repository[ProcessDefinition]): ...
class WorkflowTemplateRepository(Repository[WorkflowTemplate]): ...
class AutomationRuleRepository(Repository[AutomationRule]): ...
