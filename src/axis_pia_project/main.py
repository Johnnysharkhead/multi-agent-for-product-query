from langchain.messages import HumanMessage

from axis_pia_project.graph_workflow import create_agent_graph
from axis_pia_project.config import get_langfuse_handler, langfuse_config
from axis_pia_project.schema import AgentState, create_initial_state


def main():
    """Main entry point with LangFuse monitoring enabled."""
    
    # Create the agent graph
    app = create_agent_graph(enable_langfuse=True)
    
    while True:
        # Get user input
        user_question = input("Your question: ").strip()
        
        # Check exit conditions
        if user_question.lower() in ['quit', 'exit', 'q', '']:
            break
        
        # Prepare config with LangFuse callback if enabled
        invoke_config = {} # Initialize an empty config dictionary for the invoke method

        if app._langfuse_handler:
            invoke_config = {"callbacks": [app._langfuse_handler]} #the value of the "callbacks" key is a list of callback handlers, and we pass the LangFuse handler in this list if it's enabled. This way, all nodes in the workflow can use this handler for monitoring their execution in the LangFuse dashboard.


        # Invoke the agent graph with optional LangFuse monitoring
        print("\n" + "-" * 60)
        try:
            
            # Create clean state for this question only
            initial_state = create_initial_state(user_question)
            
            result = app.invoke(
                initial_state,
                # Pass the LangFuse callback handler in the invoke config if it's enabled, so that all nodes in the workflow can use it for monitoring their execution in the LangFuse dashboard.
                config = invoke_config if invoke_config else None
            )
            
            # Print the final answer
            print(f"\nThe final answer is: {result['final_answer']}") 

            
        except Exception as e:
            print(f"\nError processing question: {e}")
        
        print("-" * 60 + "\n")


if __name__ == "__main__":
    main()
