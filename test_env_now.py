import os
import sys
sys.path.insert(0, 'backend')

# Import after setting env
from backend.config import settings

print("=== Environment test ===")
print(f"SCHEDULER_ENABLED: {settings.AUTOMATION_SCHEDULER_ENABLED}")
print(f"LEADER_ELECTION_ENABLED: {settings.AUTOMATION_SCHEDULER_LEADER_ELECTION_ENABLED}")
print(f"RECONCILIATION_ENABLED: {settings.AUTOMATION_SCHEDULER_RECONCILIATION_ENABLED}")
print(f"EXECUTION_ENABLED: {settings.AUTOMATION_EXECUTION_ENABLED}")
print(f"CLAIMING_ENABLED: {settings.AUTOMATION_CLAIMING_ENABLED}")
