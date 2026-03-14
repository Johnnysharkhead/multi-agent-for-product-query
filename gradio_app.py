"""
Enhanced Gradio UI for testing the multi-agent workflow.
Features: Modern UI, detailed logs, user feedback system, log export, real-time streaming.
"""

import gradio as gr
import json
import io
import sys
import os
import time
from datetime import datetime
from pathlib import Path
from axis_pia_project.graph_workflow import create_agent_graph
from axis_pia_project.schema import create_initial_state
from axis_pia_project.schema.memory_notes import MemoryNotes


# Initialize the agent graph once at startup
print("\n" + "="*60)
print("🔧 Initializing agent graph...")
print("="*60)
try:
    app = create_agent_graph(enable_langfuse=True)
    print("✅ Agent graph initialized successfully!")
except Exception as e:
    print(f"❌ Failed to initialize agent graph: {e}")
    import traceback
    traceback.print_exc()
    raise
print("="*60 + "\n")


# Custom stdout/stderr capturer that also prints to console
class TeeOutput:
    """Capture output while also printing to console."""
    def __init__(self, original_stream):
        self.original = original_stream
        self.captured = io.StringIO()
    
    def write(self, text):
        self.original.write(text)  # Print to console
        self.captured.write(text)  # Capture for UI
    
    def flush(self):
        self.original.flush()
    
    def getvalue(self):
        return self.captured.getvalue()


def process_query(message):
    """
    Process user query using the same logic as main.py.
    Captures all console output for display.
    """
    if not message or message.strip() == "":
        return "Please enter a question.", "", ""

    MemoryNotes().clear_all_notes()
    
    # Set up output capture (while still printing to console)
    tee_stdout = TeeOutput(sys.stdout)
    tee_stderr = TeeOutput(sys.stderr)
    
    old_stdout, old_stderr = sys.stdout, sys.stderr
    sys.stdout, sys.stderr = tee_stdout, tee_stderr
    
    try:
        print("\n" + "="*60)
        print(f"📝 User Query: {message}")
        print("="*60 + "\n")
        
        # === Main workflow logic (same as main.py) ===
        initial_state = create_initial_state(message)
        
        # Prepare config with LangFuse callback if enabled
        invoke_config = {}
        if hasattr(app, '_langfuse_handler') and app._langfuse_handler:
            invoke_config = {"callbacks": [app._langfuse_handler]}
        
        # Invoke the workflow
        result = app.invoke(
            initial_state,
            config=invoke_config if invoke_config else None
        )
        
        final_answer = result.get('final_answer', 'No answer generated')
        
        print("\n" + "="*60)
        print(f"✅ Final Answer: {final_answer}")
        print("="*60 + "\n")
        
    except Exception as e:
        import traceback
        print(f"\n❌ Error: {str(e)}")
        print(traceback.format_exc())
        final_answer = f"❌ Error: {str(e)}"
    
    finally:
        # Restore stdout/stderr
        sys.stdout, sys.stderr = old_stdout, old_stderr
    
    # Combine captured output
    detailed_logs = tee_stdout.getvalue() + tee_stderr.getvalue()
    
    return final_answer, detailed_logs, message


def process_query_stream(message):
    """
    Stream-enabled version of process_query.
    Yields real-time updates of logs and answers during processing.
    
    Yields:
        tuple: (answer, logs, question, answer_copy, rating, feedback_status, logs_copy, metadata)
    """
    if not message or message.strip() == "":
        yield "Please enter a question", "", "", "", None, "", "", "", {}
        return

    MemoryNotes().clear_all_notes()
    
    # Get current model configuration
    from axis_pia_project.config.llm_config import LLMConfig
    reasoning_model = LLMConfig.reasoning_model
    synthesis_model = LLMConfig.synthesis_model
    filtering_item_model = LLMConfig.filtering_item_model

    # Set up output capture (while still printing to console)
    tee_stdout = TeeOutput(sys.stdout)
    tee_stderr = TeeOutput(sys.stderr)
    
    old_stdout, old_stderr = sys.stdout, sys.stderr
    sys.stdout, sys.stderr = tee_stdout, tee_stderr
    
    final_answer = "⏳ Processing your query..."
    start_time = time.time()
    last_yield_time = start_time
    
    # Metadata to track
    metadata = {
        "reasoning_model": reasoning_model,
        "synthesis_model": synthesis_model,
        #"filtering_item_model": filtering_item_model,
        "start_time": start_time,
        "total_tokens": 0,
        "elapsed_time": 0
    }
    
    try:
        print("\n" + "="*60)
        print(f"📝 User Query: {message}")
        print(f"Reasoning Model: {reasoning_model}")
        print(f"Synthesis Model: {synthesis_model}")
        print("="*60 + "\n")
        
        # Initial yield to show processing started
        initial_logs = tee_stdout.getvalue() + tee_stderr.getvalue()
        yield (
            final_answer,
            initial_logs,
            message,
            final_answer,
            None,
            "",
            initial_logs,
            metadata
        )
        
        # === Streaming workflow logic ===
        initial_state = create_initial_state(message)
        
        # Prepare config with LangFuse callback if enabled
        invoke_config = {}
        if hasattr(app, '_langfuse_handler') and app._langfuse_handler:
            invoke_config = {"callbacks": [app._langfuse_handler]}
        
        # Stream the workflow execution
        for event in app.stream(
            initial_state,
            config=invoke_config if invoke_config else None
        ):
            # Get current logs
            current_logs = tee_stdout.getvalue() + tee_stderr.getvalue()
            
            # Check if we got a final answer in this event
            if isinstance(event, dict):
                for node_name, node_result in event.items():
                    if isinstance(node_result, dict):
                        # Check if this node produced a final answer
                        if 'final_answer' in node_result and node_result['final_answer']:
                            final_answer = node_result['final_answer']
                            print(f"\n🎯 Node '{node_name}' produced final answer")

            
            # Throttle yields to avoid overwhelming the UI (max 10 updates per second)
            current_time = time.time()
            if current_time - last_yield_time >= 0.1:
                current_logs = tee_stdout.getvalue() + tee_stderr.getvalue()
                elapsed = current_time - start_time
                metadata["elapsed_time"] = elapsed
                last_yield_time = current_time
                
                # Yield current state
                yield (
                    final_answer,           # answer_output
                    current_logs,           # logs_output
                    message,                # current_question
                    final_answer,           # current_answer
                    None,                   # current_rating (reset)
                    "",                     # feedback_status
                    current_logs,           # current_logs (for export)
                    metadata                # metadata
                )
        
        # Final state after all nodes complete
        end_time = time.time()
        total_elapsed = end_time - start_time
        metadata["elapsed_time"] = total_elapsed
        
        print("\n" + "="*60)
        print(f"✅ Workflow Complete!")
        print(f"⏱️ Total Time: {total_elapsed:.2f}s")
        print("="*60 + "\n")
        
    except Exception as e:
        import traceback
        print(f"\n❌ Error: {str(e)}")
        print(traceback.format_exc())
        final_answer = f"❌ Error: {str(e)}"
        end_time = time.time()
        metadata["elapsed_time"] = end_time - start_time
    
    finally:
        # Restore stdout/stderr
        sys.stdout, sys.stderr = old_stdout, old_stderr
    
    # Final yield with complete logs
    complete_logs = tee_stdout.getvalue() + tee_stderr.getvalue()
    yield (
        final_answer,
        complete_logs,
        message,
        final_answer,
        None,
        "",
        complete_logs,
        metadata
    )


def export_logs(logs, question, metadata=None):
    """Export logs to a .log file with metadata and return the file path."""
    if not logs or logs.strip() == "":
        return None, "⚠️ No logs to export"
    
    # Create exports directory if it doesn't exist
    export_dir = os.getenv("EXPORTS_DIR", "/data/exports")
    os.makedirs(export_dir, exist_ok=True)
    
    # Generate filename with timestamp
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_question = "".join(c if c.isalnum() or c in ' -_' else '_' for c in question[:50])
    filename = f"{export_dir}/reasoning_{timestamp}_{safe_question}.log"
    
    # Write logs to file with enhanced metadata
    with open(filename, 'w', encoding='utf-8') as f:
        f.write(f"=" * 80 + "\n")
        f.write(f"Axis PIA Assistant - Reasoning Process Log\n")
        f.write(f"=" * 80 + "\n\n")
        
        # Export metadata section
        f.write(f"📋 QUERY INFORMATION\n")
        f.write(f"{'-' * 80}\n")
        f.write(f"Question: {question}\n")
        f.write(f"Exported: {datetime.now().isoformat()}\n\n")
        
        if metadata:
            f.write(f"⚙️ MODEL CONFIGURATION\n")
            f.write(f"{'-' * 80}\n")
            f.write(f"Reasoning Model: {metadata.get('reasoning_model', 'N/A')}\n")
            f.write(f"Synthesis Model: {metadata.get('synthesis_model', 'N/A')}\n\n")
            
            f.write(f"📊 PERFORMANCE METRICS\n")
            f.write(f"{'-' * 80}\n")
            elapsed = metadata.get('elapsed_time', 0)
            f.write(f"Total Processing Time: {elapsed:.2f}s ({elapsed/60:.2f} min)\n")
            
            total_tokens = metadata.get('total_tokens', 0)
            if total_tokens > 0:
                f.write(f"Total Tokens Used: {total_tokens:,}\n")
                f.write(f"Average Tokens/Second: {total_tokens/elapsed:.1f}\n")
            else:
                f.write(f"Total Tokens Used: Not available (enable LangFuse for token tracking)\n")
            f.write("\n")
        
        f.write(f"{'=' * 80}\n")
        f.write(f"DETAILED REASONING PROCESS\n")
        f.write(f"{'=' * 80}\n\n")
        f.write(logs)
    
    return filename, f"✅ Logs exported to: {filename}"


def save_feedback(question, answer, rating, comment):
    """Save user feedback to a JSON file."""

    feedback_dir = Path(os.getenv("FEEDBACK_DIR", "/data/feedback"))
    feedback_dir.mkdir(exist_ok=True, parents=True)
    feedback_file = feedback_dir / "user_feedback.json"
    
    feedback_entry = {
        "timestamp": datetime.now().isoformat(),
        "question": question,
        "answer": answer,
        "rating": rating,
        "comment": comment
    }
    
    try:
        try:
            with open(feedback_file, 'r', encoding='utf-8') as f:
                feedback_data = json.load(f)
        except FileNotFoundError:
            feedback_data = []
        
        feedback_data.append(feedback_entry)
        
        with open(feedback_file, 'w', encoding='utf-8') as f:
            json.dump(feedback_data, f, indent=2, ensure_ascii=False)
        
        return "✅ Thank you for your feedback!"
    except Exception as e:
        return f"❌ Error saving feedback: {str(e)}"


def submit_feedback(question, answer, rating_type, comment):
    """Handle feedback submission."""
    if not question:
        return "No question to rate. Please ask a question first."
    if rating_type is None:
        return "Please click 👍 or 👎 before submitting."
    return save_feedback(question, answer, rating_type, comment)


# Create custom CSS for modern styling
custom_css = """
.gradio-container {
    font-family: 'SF Pro Display', -apple-system, BlinkMacSystemFont, sans-serif;
}
.question-box {
    background: linear-gradient(145deg, #ffffff 0%, #f8f9fa 100%);
    color: #2d3748;
    padding: 18px 22px;
    border-radius: 12px;
    font-size: 15px;
    line-height: 1.5;
    font-weight: 600;
    text-shadow: 1px 1px 2px rgba(255,255,255,0.8), -1px -1px 2px rgba(0,0,0,0.1);
    box-shadow: 0 4px 6px rgba(0,0,0,0.07), inset 0 1px 0 rgba(255,255,255,0.9);
    border: 1px solid #e2e8f0;
}
.answer-box {
    background: linear-gradient(145deg, #ffffff 0%, #fafbfc 100%);
    color: #1a202c;
    padding: 20px 24px;
    border-radius: 12px;
    font-size: 16px;
    line-height: 1.7;
    font-weight: 500;
    text-shadow: 1px 1px 2px rgba(255,255,255,0.8), -1px -1px 2px rgba(0,0,0,0.1);
    box-shadow: 0 4px 6px rgba(0,0,0,0.07), inset 0 1px 0 rgba(255,255,255,0.9);
    border: 1px solid #e2e8f0;
}
.log-box {
    background: #1e1e1e;
    color: #d4d4d4;
    font-family: 'Monaco', 'Menlo', monospace;
    font-size: 12px;
    padding: 15px;
    border-radius: 8px;
    max-height: 500px;
    overflow-y: auto;
}
.feedback-section {
    background: #f8f9fa;
    padding: 20px;
    border-radius: 10px;
    margin-top: 15px;
}
"""

# Build the interface with Gradio Blocks
with gr.Blocks(css=custom_css, theme=gr.themes.Soft()) as demo:
    
    # Header
    gr.Markdown("""
    # Axis PIA Assistant v1.1
    
    Get instant answers about Axis products powered by multi-agent AI
    
    ### 03/14 upgrade log: Support multi-condition product filtering, such as "List cameras that are outdoor ready, can do 4K video, have built-in IR and an IK10 rating."
    
    ### Note: There are some products that are searchable on PIA website but not retrievable via this external API. 
    ### PIA engineering team are actively working on fixing this issue. Thank you for your understanding!
    """)
    
    # Model Configuration Section
    gr.Markdown("---")
    gr.Markdown("### ⚙️ Model Configuration")
    with gr.Row():
        reasoning_model_dropdown = gr.Dropdown(
            label="🤖 Reasoning Model (for planning and executing agents)",
            choices=[
                "prisma_qwen3_coder",
                "prisma_g_claude_haiku_4_5",
                "prisma_g_claude_opus_4_6",
                "prisma_g_claude_sonnet_4_5",
                "prisma_gemini",
                "prisma_gemini_3_flash",
                "prisma_gemini_3_pro_preview",
                "prisma_gemini_pro",
                "prisma_gpt",
                "prisma_gpt_5_mini"
            ],
            value="prisma_g_claude_haiku_4_5",
            interactive=True,
            scale=1
        )
        
        synthesis_model_dropdown = gr.Dropdown(
            label="✨ Synthesis Model (for generating final answer)",
            choices=[
                "prisma_qwen3_coder",
                "prisma_g_claude_haiku_4_5",
                "prisma_g_claude_opus_4_6",
                "prisma_g_claude_sonnet_4_5",
                "prisma_gemini",
                "prisma_gemini_3_flash",
                "prisma_gemini_3_pro_preview",
                "prisma_gemini_pro",
                "prisma_gpt",
                "prisma_gpt_5_mini"
            ],
            value="prisma_qwen3_coder",
            interactive=True,
            scale=1
        )

        filtering_item_model_dropdown = gr.Dropdown(
            label="🔍 Filtering Item Model (for multi-condition filtering agent)",
            choices=[
                "prisma_qwen3_coder",
                "prisma_g_claude_haiku_4_5",
                "prisma_g_claude_opus_4_6",
                "prisma_g_claude_sonnet_4_5",
                "prisma_gemini",
                "prisma_gemini_3_flash",
                "prisma_gemini_3_pro_preview",
                "prisma_gemini_pro",
                "prisma_gpt",
                "prisma_gpt_5_mini"
            ],
            value="prisma_g_claude_sonnet_4_5",
            interactive=True,
            scale=1
        )

    # Status message for model updates
    model_status = gr.Markdown("", visible=True)
    
    gr.Markdown("---")
    
    # Example queries as buttons
    gr.Markdown("**Quick Examples:**")
    with gr.Row():
        example1 = gr.Button("📷 Resolution of AXIS M5075", size="sm")
        example2 = gr.Button("🔧 Is Q6074-E compatible with Q6010-E?", size="sm")
        example3 = gr.Button("🔄 Replacement for M3004-V", size="sm")
        example4 = gr.Button("⚖️ What is the axis M5000 category?", size="sm")
    
    # Main input section
    with gr.Row():
        question_input = gr.Textbox(
            label="Your Question",
            placeholder="e.g., What is the resolution of AXIS M5075?",
            lines=2,
            scale=4
        )
        submit_btn = gr.Button("🚀 Ask", variant="primary", scale=1)
    
    # Results section
    gr.Markdown("---")
    
    with gr.Row():
        # Left column - Final Answer
        with gr.Column(scale=1):
            gr.Markdown("### 📋 Final Answer")
            answer_output = gr.Markdown(
                value="*Ask a question to see the answer here*",
                elem_classes=["answer-box"]
            )
            
            # Feedback section
            with gr.Group(elem_classes=["feedback-section"]):
                gr.Markdown("#### 💭 Was this answer helpful?")
                with gr.Row():
                    thumbs_up = gr.Button("👍 Yes", size="sm")
                    thumbs_down = gr.Button("👎 No", size="sm")
                
                feedback_text = gr.Textbox(
                    label="Additional comments (optional)",
                    placeholder="Share your thoughts...",
                    lines=2
                )
                submit_feedback_btn = gr.Button("Submit Feedback", size="sm")
                feedback_status = gr.Markdown("")
        
        # Right column - Detailed Logs
        with gr.Column(scale=1):
            gr.Markdown("### 🔍 Reasoning Process")
            with gr.Accordion("View Full Logs", open=True):
                logs_output = gr.Code(
                    value="# Logs will appear here after processing\n# All reasoning steps will be shown in real-time\n",
                    label="System Logs",
                    language="shell",
                    lines=25
                )
            with gr.Row():
                export_btn = gr.Button("📥 Export Logs", size="sm")
                export_status = gr.Markdown("")
    
    # Hidden state to track current Q&A, rating, logs, and metadata
    current_question = gr.State("")
    current_answer = gr.State("")
    current_rating = gr.State(None)
    current_logs = gr.State("")
    current_metadata = gr.State({})
    
    # Event handlers
    def set_example(text):
        return text
    
    # Model update handlers
    def update_reasoning_model(model_name):
        from axis_pia_project.config.llm_config import LLMConfig
        LLMConfig.set_reasoning_model(model_name)
        return f"✅ Reasoning model updated to: **{model_name}**"
    
    def update_synthesis_model(model_name):
        from axis_pia_project.config.llm_config import LLMConfig
        LLMConfig.set_synthesis_model(model_name)
        return f"✅ Synthesis model updated to: **{model_name}**"
    
    def update_filtering_item_model(model_name):
        from axis_pia_project.config.llm_config import LLMConfig
        LLMConfig.set_filtering_item_model(model_name)
        return f"✅ Filtering Item model updated to: **{model_name}**"
    
    reasoning_model_dropdown.change(
        fn=update_reasoning_model,
        inputs=reasoning_model_dropdown,
        outputs=model_status
    )
    
    synthesis_model_dropdown.change(
        fn=update_synthesis_model,
        inputs=synthesis_model_dropdown,
        outputs=model_status
    )

    filtering_item_model_dropdown.change(
        fn=update_filtering_item_model,
        inputs=filtering_item_model_dropdown,
        outputs=model_status
    )
    
    example1.click(
        lambda: "What is the resolution of AXIS M5075?",
        outputs=question_input
    )
    example2.click(
        lambda: "is Q6074-E compatible with Q6010-E?",
        outputs=question_input
    )
    example3.click(
        lambda: "What replaced the AXIS M3004-V?",
        outputs=question_input
    )
    example4.click(
        lambda: "What is the axis M5000 category?",
        outputs=question_input
    )
    
    # Main submission with streaming
    def handle_submit_stream(question):
        """Stream-enabled handler that yields real-time updates."""
        if not question or question.strip() == "":
            yield "⚠️ Please enter a question", "", "", "", None, "", "", {}
            return
        
        # Use the streaming version of process_query
        for update in process_query_stream(question):
            yield update
    
    submit_btn.click(
        fn=handle_submit_stream,
        inputs=[question_input],
        outputs=[answer_output, logs_output, current_question, current_answer, current_rating, feedback_status, current_logs, current_metadata]
    )
    
    question_input.submit(
        fn=handle_submit_stream,
        inputs=[question_input],
        outputs=[answer_output, logs_output, current_question, current_answer, current_rating, feedback_status, current_logs, current_metadata]
    )
    
    # Export logs handler
    def handle_export(logs, question, metadata):
        if not logs or logs.strip() == "" or logs.startswith("# Logs will appear"):
            return "⚠️ No logs to export. Please ask a question first."
        filepath, status = export_logs(logs, question, metadata)
        return status
    
    export_btn.click(
        fn=handle_export,
        inputs=[current_logs, current_question, current_metadata],
        outputs=[export_status]
    )
    
    # Rating buttons
    thumbs_up.click(
        lambda: "positive",
        outputs=current_rating
    ).then(
        lambda: "✅ Rated as helpful. You can add comments or submit now.",
        outputs=feedback_status
    )
    
    thumbs_down.click(
        lambda: "negative",
        outputs=current_rating
    ).then(
        lambda: "📝 Rated as not helpful. Please tell us how to improve!",
        outputs=feedback_status
    )
    
    # Feedback submission
    submit_feedback_btn.click(
        fn=submit_feedback,
        inputs=[current_question, current_answer, current_rating, feedback_text],
        outputs=feedback_status
    ).then(
        lambda: ("", None),  # Clear feedback text and rating after submission
        outputs=[feedback_text, current_rating]
    )
    
    # Footer
    gr.Markdown("""
    ---
    <div style='text-align: center; color: #666; font-size: 14px;'>
        <p>Powered by LangGraph Multi-Agent Architecture | 
        <a href='https://github.com/your-repo' target='_blank'>Documentation</a></p>
    </div>
    """)


if __name__ == "__main__":
    print("\n" + "="*60)
    print("🚀 Starting Enhanced Gradio UI...")
    print("="*60)
    print("📌 Debug mode enabled - check console for detailed logs")
    # Get port from environment variable or use default
    import os
    port = int(os.getenv("GRADIO_PORT", "8080"))
    host = os.getenv("GRADIO_HOST", "0.0.0.0")
    
    print(f"📍 Server will start at: http://localhost:{port}")
    print(f"📍 Or access via: http://{host}:{port}")
    print("="*60 + "\n")
    
    try:
        demo.launch(
            share=False,
            server_name=host,
            server_port=port,
            debug=True  # Enable debug mode
        )
    except Exception as e:
        print(f"\n❌ Failed to launch UI: {e}")
        import traceback
        traceback.print_exc()

