#!/usr/bin/env python3
import sys
import os

# Add the mcp directory to the path so that 'mcp' can be imported as a package
sys.path.insert(0, os.path.join(os.path.dirname(__file__)))

# Now import the server module from mcp.server.main
from mcp.server.main import (
    get_current_phase,
    get_completed_work,
    get_remaining_tasks,
    get_blocked_work,
    get_next_task,
    get_project_identity,
    get_project_context,
    get_architecture_context,
    get_runtime_status,
    list_tasks,
    create_task,
    update_task
)

def test_tool(name, func, *args, **kwargs):
    try:
        print(f"Testing {name}...")
        result = func(*args, **kwargs)
        print(f"✓ {name} succeeded")
        return {"success": True, "result": result}
    except Exception as e:
        print(f"✗ {name} failed: {e}")
        return {"success": False, "error": str(e)}

def main():
    results = {}
    # New project-memory tools
    results["get_current_phase"] = test_tool("get_current_phase", get_current_phase)
    results["get_completed_work"] = test_tool("get_completed_work", get_completed_work)
    results["get_remaining_tasks"] = test_tool("get_remaining_tasks", get_remaining_tasks)
    results["get_blocked_work"] = test_tool("get_blocked_work", get_blocked_work)
    results["get_next_task"] = test_tool("get_next_task", get_next_task)
    # Existing tools for regression
    results["get_project_identity"] = test_tool("get_project_identity", get_project_identity)
    results["get_project_context"] = test_tool("get_project_context", get_project_context)
    results["get_architecture_context"] = test_tool("get_architecture_context", get_architecture_context)
    results["get_runtime_status"] = test_tool("get_runtime_status", get_runtime_status)
    results["list_tasks"] = test_tool("list_tasks", list_tasks)
    create_result = test_tool("create_task", create_task, "Test Task", "A test task for verification", "general", "medium")
    results["create_task"] = create_result
    if create_result["success"]:
        results["update_task"] = test_tool("update_task", update_task, "invalid-id", "completed")
    
    passed = sum(1 for r in results.values() if r["success"])
    total = len(results)
    print(f"\nPASSED: {passed}/{total}")
    
    output = {}
    for name, result in results.items():
        if result["success"]:
            output[name] = result["result"]
        else:
            output[name] = {"error": result["error"]}
    
    import json
    print("\nJSON RESULTS:")
    print(json.dumps(output, indent=2, default=str))

if __name__ == "__main__":
    main()