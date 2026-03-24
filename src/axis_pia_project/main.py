from uuid import uuid4

from langgraph.types import Command

from axis_pia_project.graph_workflow import create_agent_graph
from axis_pia_project.config import get_langfuse_handler, langfuse_config
from axis_pia_project.schema import AgentState, create_initial_state


def main():
    """Main entry point with HITL (Human-in-the-Loop) support."""

    app = create_agent_graph(enable_langfuse=True)

    while True:
        user_question = input("Your question: ").strip()

        if user_question.lower() in ['quit', 'exit', 'q', '']:
            break

        # Each question gets a unique thread_id for checkpointer isolation
        thread_id = str(uuid4())
        config = {"configurable": {"thread_id": thread_id}}

        if app._langfuse_handler:
            config["callbacks"] = [app._langfuse_handler]

        print("\n" + "-" * 60)
        try:
            initial_state = create_initial_state(user_question)
            result = app.invoke(initial_state, config=config)

            # HITL loop: check if graph was interrupted by Tier 2 reflection
            result = handle_hitl_loop(app, config, result)

            print(f"\nThe final answer is: {result['final_answer']}")

        except Exception as e:
            print(f"\nError processing question: {e}")

        print("-" * 60 + "\n")


def handle_hitl_loop(app, config, result):
    """Handle interrupt/resume cycles for HITL interaction."""

    while True:
        snapshot = app.get_state(config)

        # If no next nodes, graph completed normally — no HITL needed
        if not snapshot.next:
            break

        # Extract interrupt payload from the suspended task
        hitl_info = None
        for task in snapshot.tasks:
            if hasattr(task, 'interrupts') and task.interrupts:
                hitl_info = task.interrupts[0].value
                break

        if hitl_info is None:
            print("⚠️ Graph interrupted but no HITL payload found. Exiting.")
            break

        # Display the HITL message to user
        separator = "=" * 60
        print(f"\n{separator}")
        print(f"⚠️  REFLECTION DETECTED AN ISSUE")
        print(f"{separator}")
        print(f"\n{hitl_info.get('message', 'Unknown issue')}")

        missing = hitl_info.get('missing_conditions', [])
        if missing:
            print(f"\nMissing conditions: {', '.join(missing)}")

        diagnosis = hitl_info.get('diagnosis', '')
        if diagnosis and diagnosis != 'none':
            print(f"Diagnosis: {diagnosis}")

        suggested = hitl_info.get('type', '')
        print(f"Suggested action: {suggested}")
        print(f"{separator}")

        # Get user decision
        print("\nOptions:")
        print("  [1] Accept current partial result as-is")
        print("  [2] Provide additional information (supplement)")
        print("  [3] Replan the entire query")
        choice = input("\nYour choice (1/2/3): ").strip()

        if choice == "1":
            response = {"action": "accept", "content": ""}
        elif choice == "2":
            extra = input("Please provide clarification: ").strip()
            response = {"action": "supplement", "content": extra}
        elif choice == "3":
            extra = input("Additional context for replanning (optional, Enter to skip): ").strip()
            response = {"action": "replan", "content": extra}
        else:
            print("Invalid choice, accepting partial result.")
            response = {"action": "accept", "content": ""}

        # Resume graph execution with user's response
        result = app.invoke(Command(resume=response), config=config)

    return result


if __name__ == "__main__":
    main()
