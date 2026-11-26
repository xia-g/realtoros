"""AI autonomy levels (L0-L5) and policy evaluation."""
from enum import Enum
from backend.platform.errors.base import AutonomyPolicyViolationError


class AutonomyLevel(str, Enum):
    """Autonomy classification model per D10 §2."""
    L0 = "L0"  # Read-Only / Information Retrieval (Pure Search)
    L1 = "L1"  # Suggestion / Drafting (No side effects)
    L2 = "L2"  # Reversible Routine Tasks (Auto-tagging, formatting)
    L3 = "L3"  # Semi-Autonomous with Tenant Policy (Viewing booking)
    L4 = "L4"  # High Autonomy with Post-Audit (OCR structuring)
    L5 = "L5"  # Fully Autonomous Unsupervised (PROHIBITED for sensitive/consequential actions)


class AutonomyEvaluator:
    """Enforces autonomy policies and prohibits L5 operations."""

    @staticmethod
    def is_permitted(tool_level: AutonomyLevel, max_permitted: AutonomyLevel = AutonomyLevel.L4) -> bool:
        """Check whether tool autonomy level is permitted under active policy."""
        if tool_level == AutonomyLevel.L5:
            return False
        level_order = [AutonomyLevel.L0, AutonomyLevel.L1, AutonomyLevel.L2, AutonomyLevel.L3, AutonomyLevel.L4]
        try:
            return level_order.index(tool_level) <= level_order.index(max_permitted)
        except ValueError:
            return False

    @staticmethod
    def assert_permitted(tool_level: AutonomyLevel, max_permitted: AutonomyLevel = AutonomyLevel.L4) -> None:
        """Assert tool autonomy level is permitted under active policy."""
        # L5 is strictly forbidden for all consequential operations
        if tool_level == AutonomyLevel.L5:
            raise AutonomyPolicyViolationError(
                "Autonomy level L5 (unsupervised autonomous action) is strictly prohibited by platform policy."
            )

        level_order = [AutonomyLevel.L0, AutonomyLevel.L1, AutonomyLevel.L2, AutonomyLevel.L3, AutonomyLevel.L4]
        if level_order.index(tool_level) > level_order.index(max_permitted):
            raise AutonomyPolicyViolationError(
                f"Tool requires autonomy level {tool_level.value}, but tenant policy allows maximum {max_permitted.value}."
            )
