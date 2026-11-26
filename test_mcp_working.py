#!/usr/bin/env python3
"""Test the newly implemented MCP project-memory tools and ensure existing tools still work."""

import sys
import os

# We are in the real-estate-os directory.
# We need to make sure that the mcp/server/tools directory is a package (has __init__.py)
# so that the relative imports work when we import mcp.server.main.

tools_dir = os.path.join(os.path.dirname(__file__), 'mcp', 'server', 'tools')
init_py = os.path.join(tools_dir, '__init__.py')

# Create a temporary __init__.py if it doesn't exist
created_init = False
if not os.path.exists(init_py):
    # Create an empty __init__.py
    open(init_py, 'a').close()
    created_init = True

try:
    # Now import mcp.server.main
    import mcp.server.main as main
except Exception as e:
    print(f"Failed to import mcp.server.main: {e}")
    sys.exit(1)

def test_tool(name, func, *args, **kwargs):
    """Test a tool and return the result."""
    try:
        print(f"Testing {name}...")
        result = func(*args, **kwargs)
        print(f"✓ {name} succeeded")
        return {"success": True, "result": result}
    except Exception as e:
        print(f"✗ {name} failed: {e}")
        return {"success": False, "error": str(e)}

def main_test():
    """Run all tests."""
    print("Testing MCP project-memory tools...\n")
    
    # Test the new project-memory tools
    results = {}
    
    # New tools
    results["get_current_phase"] = test_tool("get_current_phase", main.get_current_phase)
    results["get_completed_work"] = test_tool("get_completed_work", main.get_completed_work)
    results["get_remaining_tasks"] = test_tool("get_remaining_tasks", main.get_remaining_tasks)
    results["get_blocked_work"] = test_tool("get_blocked_work", main.get_blocked_work)
    results["get_next_task"] = test_tool("get_next_task", main.get_next_task)
    
    # Existing tools (regression test)
    print("\nTesting existing tools for regression...")
    results["get_project_identity"] = test_tool("get_project_identity", main.get_project_identity)
    results["get_project_context"] = test_tool("get_project_context", main.get_project_context)
    results["get_architecture_context"] = test_tool("get_architecture_context", main.get_architecture_context)
    results["get_runtime_status"] = test_tool("get_runtime_status", main.get_runtime_status)
    
    # Test backlog tools
    results["list_tasks"] = test_tool("list_tasks", main.list_tasks)
    # Create a test task
    create_result = test_tool("create_task", main.create_task, "Test Task", "A test task for verification", "general", "medium")
    results["create_task"] = create_result
    if create_result["success"]:
        # Try to update the task (we'd need the task ID from the result)
        # For now, just test that update_task doesn't crash with invalid ID
        results["update_task"] = test_tool("update_task", main.update_task, "invalid-id", "completed")
    
    # Summary
    print("\n" + "="*50)
    print("TEST SUMMARY")
    print("="*50)
    
    passed = 0
    total = len(results)
    
    for test_name, result in results.items():
        status = "PASS" if result["success"] else "FAIL"
        print(f"{test_name:30} {status}")
        if result["success"]:
            passed += 1
        else:
            print(f"  Error: {result.get('error', 'Unknown error')}")
    
    print("-"*50)
    print(f"PASSED: {passed}/{total}")
    
    # Return results as JSON-like structure for the agent
    output = {}
    for test_name, result in results.items():
        if result["success"]:
            output[test_name] = result["result"]
        else:
            output[test_name] = {"error": result["error"]}
    
    return output

if __name__ == "__main__":
    results = main_test()
    # Print results in a way that can be captured
    import json
    print("\nJSON RESULTS:")
    print(json.dumps(results, indent=2, default=str))
    
    # Clean up
    if created_init and os.path.exists(init_py):
        os.remove(init_py)