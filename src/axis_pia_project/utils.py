"""Utility functions for monitoring short-term memory which includes the current conversation messages, the current task input, and the retrieved itemId based on the user query. 
These functions can be used for debugging and monitoring the agent's state during execution."""

from typing import Dict, Any, Optional
import json


def print_agent_state(state: Dict[str, Any]):

    separator = "=" * 80

    # 1. So far Completed Tasks
    completed = state.get("completed_tasks_id_and_results", [])
    print(f"\n✅ Completed Tasks: {len(completed)}")
    for task in completed:
        task_id = task.get("task_id", "?")
        agent = task.get("agent", "?")
        result_preview = str(task.get("result", ""))[:1000] + "..." if len(str(task.get("result", ""))) > 1000 else str(task.get("result", ""))
        print(f"   Task {task_id} [{agent}]: {result_preview}")

    # 2. Pending Tasks
    pending_tasks = state.get("pending_tasks", [])
    print(f"\n⏳ Pending Tasks:")
    for i, task in enumerate(pending_tasks, 1):
        status_emoji = "✅" if task.status == "completed" else "⏸️" if task.status == "pending" else "❌"
        depends = f"→ depends on {task.depends_on}" if task.depends_on else ""
        print(f"   {status_emoji} Task {task.task_id}: [{task.agent_choose}] {task.status} {depends}")
    

  
    print(f"\n{separator}\n")

