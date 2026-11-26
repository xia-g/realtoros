import os
import sys
sys.path.insert(0, 'backend')

# Set environment before importing
os.environ['AUTOMATION_SCHEDULER_ENABLED'] = '1'
os.environ['AUTOMATION_SCHEDULER_LEADER_ELECTION_ENABLED'] = '1'
os.environ['AUTOMATION_SCHEDULER_RECONCILIATION_ENABLED'] = '1'

from backend.config import settings

print("=== Direct config test ===")
print(f"SCHEDULER_ENABLED: {settings.AUTOMATION_SCHEDULER_ENABLED}")
print(f"LEADER_ELECTION_ENABLED: {settings.AUTOMATION_SCHEDULER_LEADER_ELECTION_ENABLED}")
print(f"RECONCILIATION_ENABLED: {settings.AUTOMATION_SCHEDULER_RECONCILIATION_ENABLED}")
print(f"EXECUTION_ENABLED: {settings.AUTOMATION_EXECUTION_ENABLED}")
print(f"CLAIMING_ENABLED: {settings.AUTOMATION_CLAIMING_ENABLED}")
