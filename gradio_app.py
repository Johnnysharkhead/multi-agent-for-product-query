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
import re
import urllib.parse
from datetime import datetime
from pathlib import Path
from uuid import uuid4
from langgraph.types import Command
from axis_pia_project.graph_workflow import create_agent_graph
from axis_pia_project.schema import create_initial_state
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
        
        # Prepare config with thread_id (required by checkpointer) and LangFuse callback
        invoke_config = {"configurable": {"thread_id": str(uuid4())}}
        if hasattr(app, '_langfuse_handler') and app._langfuse_handler:
            invoke_config["callbacks"] = [app._langfuse_handler]

        # Invoke the workflow
        result = app.invoke(
            initial_state,
            config=invoke_config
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


def process_query_stream(message, tester_email: str = ""):
    """
    Stream-enabled version of process_query.
    Yields real-time updates of logs and answers during processing.
    
    Yields:
        tuple: (answer, logs, question, answer_copy, rating, feedback_status, logs_copy, metadata)
    """
    if not message or message.strip() == "":
        yield "Please enter a question", "", "", "", None, "", "", {}
        return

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
        "elapsed_time": 0,
        "tester_email": tester_email or ""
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
        
        # Prepare config with thread_id (required by checkpointer) and LangFuse callback
        invoke_config = {"configurable": {"thread_id": str(uuid4())}}
        metadata["thread_id"] = invoke_config["configurable"]["thread_id"]
        invoke_config["metadata"] = {
            "tester_email": tester_email or "",
            "thread_id": metadata["thread_id"],
            "reasoning_model": reasoning_model,
            "synthesis_model": synthesis_model,
            "filtering_item_model": filtering_item_model,
        }
        if hasattr(app, '_langfuse_handler') and app._langfuse_handler:
            invoke_config["callbacks"] = [app._langfuse_handler]

        # Store config in metadata so HITL resume can reuse it
        metadata["invoke_config"] = invoke_config

        # Stream the workflow execution
        for event in app.stream(
            initial_state,
            config=invoke_config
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

        # Capture Langfuse trace ID for post-query evaluation
        if hasattr(app, '_langfuse_handler') and app._langfuse_handler:
            trace_id = getattr(app._langfuse_handler, 'last_trace_id', None)
            if trace_id:
                metadata["last_trace_id"] = trace_id

        print("\n" + "="*60)
        print(f"✅ Workflow Complete!")
        print(f"⏱️ Total Time: {total_elapsed:.2f}s")
        if metadata.get("last_trace_id"):
            print(f"📊 Trace ID: {metadata['last_trace_id']}")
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


def check_hitl_interrupt(metadata):
    """Check if the graph is interrupted and needs HITL input."""
    config = metadata.get("invoke_config") if metadata else None
    if not config:
        return gr.update(visible=False), "", ""

    try:
        snapshot = app.get_state(config)
    except Exception:
        return gr.update(visible=False), "", ""

    if not snapshot.next:
        return gr.update(visible=False), "", ""

    # Extract interrupt payload
    hitl_info = None
    for task in snapshot.tasks:
        if hasattr(task, 'interrupts') and task.interrupts:
            hitl_info = task.interrupts[0].value
            break

    if not hitl_info:
        return gr.update(visible=False), "", ""

    missing = hitl_info.get('missing_conditions', [])
    diagnosis = hitl_info.get('diagnosis', '')
    reasoning = hitl_info.get('reasoning', '')
    error_details = hitl_info.get('error_details', '')
    suggested = hitl_info.get('type', 'replan')

    suggested_expansions = hitl_info.get('suggested_expansions', [])

    # User-friendly diagnosis labels
    diagnosis_labels = {
        "property_not_recognized": "Property name not recognized",
        "wrong_category": "Search category mismatch",
        "ambiguous_input": "Input needs clarification",
        "underspecified_concept": "Concept needs expansion to specific properties",
        "context_misrouted": "Term interpreted with wrong meaning",
        "partial_found": "Some products could not be identified",
    }
    diagnosis_display = diagnosis_labels.get(diagnosis, diagnosis)

    # User-friendly suggested action descriptions
    action_descriptions = {
        "accept": "Use the partial result as-is",
        "supplement": "Correct or clarify your input, then retry the same search",
        "replan": "Re-analyze the query and use a different search strategy",
    }

    # Build a clean, readable display
    display = f"### The system could not fully process your query\n\n"
    display += f"**What happened:** {diagnosis_display}\n\n"

    if missing:
        display += "**These conditions could not be resolved:**\n"
        for cond in missing:
            display += f"- {cond}\n"
        display += "\n"

    if suggested_expansions:
        display += "**Suggested technical properties to query instead:**\n"
        for prop in suggested_expansions:
            display += f"- `{prop}`\n"
        display += "\n"

    if reasoning:
        display += f"**Analysis:** {reasoning}\n\n"

    if error_details:
        display += f"<details><summary>Technical details</summary>\n\n`{error_details}`\n\n</details>\n\n"

    display += f"---\n**Recommended action:** {action_descriptions.get(suggested, suggested)}"

    return gr.update(visible=True), display, suggested


def handle_hitl_resume(action, clarification, metadata):
    """
    Resume the interrupted graph with user's HITL response.
    Uses streaming to provide real-time log updates in the UI.
    Yields: (answer, logs, hitl_group, hitl_message, updated_query_display, current_answer, current_logs, metadata)
    """
    config = metadata.get("invoke_config") if metadata else None
    if not config:
        yield ("❌ No active session to resume.", "", gr.update(visible=False), "",
               "", "", "", metadata)
        return

    response = {"action": action, "content": clarification or ""}

    # Build a human-readable summary of the updated query
    updated_query_info = f"**Action:** {action}"
    if clarification:
        updated_query_info += f"\n**Your clarification:** {clarification}"
    if action == "replan":
        updated_query_info += "\n\n*Re-analyzing query with a different search strategy...*"
    elif action == "supplement":
        updated_query_info += "\n\n*Retrying the same search with your updated input...*"
    elif action == "accept":
        updated_query_info += "\n\n*Using the partial result as the final answer.*"

    # Show updated query immediately, before streaming starts
    yield ("⏳ Resuming workflow...", "", gr.update(visible=False), "",
           updated_query_info, "", "", metadata)

    # Capture logs during resume with streaming
    tee_stdout = TeeOutput(sys.stdout)
    tee_stderr = TeeOutput(sys.stderr)
    old_stdout, old_stderr = sys.stdout, sys.stderr
    sys.stdout, sys.stderr = tee_stdout, tee_stderr

    final_answer = "⏳ Processing..."
    last_yield_time = time.time()

    try:
        print(f"\n{'='*60}")
        print(f"▶️ HITL Resume: action={action}, content={clarification or '(none)'}")
        print(f"{'='*60}\n")

        for event in app.stream(Command(resume=response), config=config):
            # Check for final answer in stream events
            if isinstance(event, dict):
                for node_name, node_result in event.items():
                    if isinstance(node_result, dict) and 'final_answer' in node_result and node_result['final_answer']:
                        final_answer = node_result['final_answer']
                        print(f"\n🎯 Node '{node_name}' produced final answer")

            # Throttled yield for real-time log updates
            current_time = time.time()
            if current_time - last_yield_time >= 0.1:
                current_logs = tee_stdout.getvalue() + tee_stderr.getvalue()
                last_yield_time = current_time
                yield (final_answer, current_logs, gr.update(visible=False), "",
                       updated_query_info, final_answer, current_logs, metadata)

        print(f"\n{'='*60}")
        print(f"✅ Resume Complete!")
        print(f"{'='*60}\n")

    except Exception as e:
        import traceback
        print(f"\n❌ Resume Error: {str(e)}")
        print(traceback.format_exc())
        final_answer = f"❌ Error during resume: {str(e)}"

    finally:
        sys.stdout, sys.stderr = old_stdout, old_stderr

    complete_logs = tee_stdout.getvalue() + tee_stderr.getvalue()

    # Update trace_id — HITL resume creates a new Langfuse trace
    if hasattr(app, '_langfuse_handler') and app._langfuse_handler:
        try:
            app._langfuse_handler.flush()
            new_trace_id = getattr(app._langfuse_handler, 'last_trace_id', None)
            if new_trace_id:
                metadata = dict(metadata or {})
                metadata["last_trace_id"] = new_trace_id
        except Exception:
            pass

    # After resume, check if there's yet another interrupt
    hitl_visible = False
    hitl_msg = ""
    try:
        snapshot = app.get_state(config)
        if snapshot.next:
            hitl_visible = True
            final_answer = "⏳ Another issue detected. Please respond below."
            for task in snapshot.tasks:
                if hasattr(task, 'interrupts') and task.interrupts:
                    info = task.interrupts[0].value
                    # Reuse the same user-friendly formatting
                    missing = info.get('missing_conditions', [])
                    diagnosis = info.get('diagnosis', '')
                    reasoning = info.get('reasoning', '')
                    diagnosis_labels = {
                        "property_not_recognized": "Property name not recognized",
                        "wrong_category": "Search category mismatch",
                        "ambiguous_input": "Input needs clarification",
                        "underspecified_concept": "Concept needs expansion to specific properties",
                        "context_misrouted": "Term interpreted with wrong meaning",
                        "partial_found": "Some products could not be identified",
                    }
                    suggested_expansions = info.get('suggested_expansions', [])
                    hitl_msg = f"### Another issue was detected\n\n"
                    hitl_msg += f"**What happened:** {diagnosis_labels.get(diagnosis, diagnosis)}\n\n"
                    if missing:
                        hitl_msg += "**Unresolved conditions:**\n"
                        for cond in missing:
                            hitl_msg += f"- {cond}\n"
                    if suggested_expansions:
                        hitl_msg += "\n**Suggested technical properties to query instead:**\n"
                        for prop in suggested_expansions:
                            hitl_msg += f"- `{prop}`\n"
                    if reasoning:
                        hitl_msg += f"\n**Analysis:** {reasoning}\n"
                    break
    except Exception:
        pass

    yield (final_answer, complete_logs, gr.update(visible=hitl_visible), hitl_msg,
           updated_query_info, final_answer, complete_logs, metadata)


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


def save_feedback(question, answer, rating, comment, tester_email):
    """Save user feedback to a JSON file."""

    feedback_dir = Path(os.getenv("FEEDBACK_DIR", "/data/feedback"))
    feedback_dir.mkdir(exist_ok=True, parents=True)
    feedback_file = feedback_dir / "user_feedback.json"
    
    feedback_entry = {
        "timestamp": datetime.now().isoformat(),
        "question": question,
        "answer": answer,
        "rating": rating,
        "comment": comment,
        "tester_email": tester_email or ""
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


def submit_feedback(question, answer, rating_type, comment, tester_email):
    """Handle feedback submission."""
    if not question:
        return "No question to rate. Please ask a question first."
    if rating_type is None:
        return "Please click 👍 or 👎 before submitting."
    if not tester_email:
        return "Please enter your Axis email before submitting feedback."
    return save_feedback(question, answer, rating_type, comment, tester_email)


def save_correctness_feedback(question, answer, correctness, tester_email):
    """Save answer correctness feedback to user_feedback.json."""
    if not question:
        return "Ask a question first."
    if not tester_email:
        return "Please enter your Axis email first."
    feedback_dir = Path(os.getenv("FEEDBACK_DIR", "/data/feedback"))
    feedback_dir.mkdir(exist_ok=True, parents=True)
    feedback_file = feedback_dir / "user_feedback.json"
    entry = {
        "timestamp": datetime.now().isoformat(),
        "question": question,
        "answer": answer,
        "answer_correctness": correctness,
        "tester_email": tester_email or ""
    }
    try:
        try:
            with open(feedback_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
        except FileNotFoundError:
            data = []
        data.append(entry)
        with open(feedback_file, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        icon = "✅" if correctness == "good" else "❌"
        return f"{icon} Correctness recorded, thank you very much!"
    except Exception as e:
        return f"❌ Error saving: {str(e)}"


# Create custom CSS for modern styling
custom_css = """
/* ── Global ──────────────────────────────────── */
.gradio-container {
    font-family: 'Inter', 'SF Pro Display', -apple-system, BlinkMacSystemFont,
                 'Segoe UI', system-ui, sans-serif;
    font-size: 15px;
    -webkit-font-smoothing: antialiased;
    -moz-osx-font-smoothing: grayscale;
}
.gradio-container hr {
    border: none !important;
    border-top: 1px solid #e9edf5 !important;
    margin: 24px 0 !important;
}

/* ── Answer box ───────────────────────────────── */
.answer-box {
    background: #ffffff;
    color: #0d1b2a;
    padding: 24px 28px;
    border-radius: 12px;
    font-size: 15px;
    line-height: 1.8;
    font-weight: 400;
    box-shadow: 0 1px 3px rgba(0,0,0,0.06), 0 4px 12px rgba(0,0,0,0.04);
    border: 1px solid #e2e8f0;
}
.answer-box p { margin: 0 0 12px 0; }
.answer-box h1, .answer-box h2, .answer-box h3 { color: #1a1a1a; font-weight: 600; }
.answer-box code {
    background: #f1f5f9; padding: 2px 6px; border-radius: 4px;
    font-size: 13px; color: #1e3a5f;
}

/* ── Question box ─────────────────────────────── */
.question-box {
    background: #ffffff;
    color: #0d1b2a;
    padding: 18px 22px;
    border-radius: 12px;
    font-size: 15px;
    line-height: 1.5;
    font-weight: 600;
    box-shadow: 0 1px 3px rgba(0,0,0,0.06);
    border: 1px solid #e2e8f0;
}

/* ── Quick Examples spacing ───────────────────── */
.quick-examples-title {
    margin-bottom: 6px !important;
}
.quick-examples-title p {
    margin-bottom: 6px !important;
}
.quick-examples-row {
    margin-bottom: 6px !important;
}
.question-row {
    margin-top: 4px !important;
    position: relative !important;
    max-width: 68% !important;
}
/* Ask button inside textarea via absolute positioning */
.ask-btn-inline {
    position: absolute !important;
    right: 10px !important;
    bottom: 10px !important;
    z-index: 10 !important;
    width: 75px !important;
    height: 40px !important;
    min-height: 40px !important;
    flex: 0 0 0px !important;
    margin: 0 !important;
    padding: 0 !important;
}
.ask-btn-inline button {
    width: 75px !important;
    min-height: 40px !important;
    height: 40px !important;
    max-height: 40px !important;
    line-height: 1 !important;
    font-size: 14px !important;
    border-radius: 10px !important;
    padding: 0 !important;
    display: flex !important;
    align-items: center !important;
    justify-content: center !important;
}
#main-question-input textarea {
    padding-right: 98px !important;
}

/* ── Log box ──────────────────────────────────── */
.log-box {
    background: #1a1d23;
    color: #d4d4d4;
    font-family: 'Monaco', 'Menlo', 'Fira Code', monospace;
    font-size: 12px;
    padding: 15px;
    border-radius: 8px;
    max-height: 500px;
    overflow-y: auto;
}
#logs_output_code .cm-editor {
    height: 480px !important;
    max-height: 480px !important;
}
#logs_output_code .cm-scroller {
    overflow-y: auto !important;
}

/* ── Feedback section ─────────────────────────── */
.feedback-section {
    background: #ffffff;
    padding: 22px 24px;
    border-radius: 14px;
    margin-top: 20px;
    border: 1px solid #e2e8f0;
    box-shadow: 0 1px 4px rgba(0,0,0,0.05);
}
.feedback-intro p {
    margin: 0 !important;
}
.feedback-status p {
    margin: 6px 0 2px 0 !important;
    font-size: 13px !important;
    line-height: 1.5 !important;
}
.feedback-tip p {
    margin: 4px 0 0 0 !important;
    font-size: 13px !important;
    line-height: 1.5 !important;
    color: #64748b !important;
}
/* Helpful button — green tint */
.feedback-btn-helpful button {
    height: 48px !important;
    border-radius: 8px !important;
    font-size: 15px !important;
    font-weight: 600 !important;
    border: 1.5px solid #bbf7d0 !important;
    background: #f0fdf4 !important;
    color: #15803d !important;
    transition: all 0.15s ease !important;
    box-shadow: none !important;
}
.feedback-btn-helpful button:hover {
    background: #dcfce7 !important;
    border-color: #22c55e !important;
    box-shadow: 0 2px 10px rgba(34, 197, 94, 0.20) !important;
    transform: translateY(-1px) !important;
}
/* Not helpful button — red tint */
.feedback-btn-nothelp button {
    height: 48px !important;
    border-radius: 8px !important;
    font-size: 15px !important;
    font-weight: 600 !important;
    border: 1.5px solid #fecaca !important;
    background: #fff5f5 !important;
    color: #dc2626 !important;
    transition: all 0.15s ease !important;
    box-shadow: none !important;
}
.feedback-btn-nothelp button:hover {
    background: #fee2e2 !important;
    border-color: #ef4444 !important;
    box-shadow: 0 2px 10px rgba(239, 68, 68, 0.20) !important;
    transform: translateY(-1px) !important;
}
.feedback-btn-helpful button *,
.feedback-btn-nothelp button * {
    font-size: 15px !important;
}
/* Submit feedback button — Ask style base + feedback size overrides */
.submit-btn.feedback-submit-btn button {
    width: 58% !important;
    min-height: 50px !important;
    height: 50px !important;
    border-radius: 8px !important;
    font-size: 14px !important;
    margin: 6px auto 0 auto !important;
}
.submit-btn.feedback-submit-btn button * {
    font-size: 14px !important;
}

/* ── HITL panel ───────────────────────────────── */
.hitl-panel {
    background: linear-gradient(145deg, #fffbeb 0%, #fef3c7 100%);
    border: 1px solid #f59e0b;
    border-radius: 12px;
    padding: 20px 24px;
    margin-top: 16px;
    box-shadow: 0 2px 8px rgba(245, 158, 11, 0.12);
}

/* ── Email gate overlay ───────────────────────── */
.email-gate-overlay {
    position: relative !important;
    display: block !important;
    margin: 8px 0 10px 0 !important;
    background: transparent !important;
    border: none !important;
    box-shadow: none !important;
    padding: 0 !important;
    pointer-events: auto !important;
}
.email-gate-overlay[style*="display: none"],
.email-gate-overlay[style*="display:none"] {
    display: none !important;
    margin: 0 !important;
    padding: 0 !important;
    pointer-events: none !important;
}
.email-gate-card {
    width: min(400px, 92vw) !important;
    background: #ffffff !important;
    border: 1px solid #e2e8f0 !important;
    border-radius: 16px !important;
    box-shadow: 0 8px 32px rgba(15, 23, 42, 0.10) !important;
    padding: 36px 32px 28px 32px !important;
    position: relative !important;
    z-index: 1 !important;
    margin: 0 auto !important;
}
/* ── Email gate input textbox ─────────────────── */
.email-gate-input input {
    font-size: 15px !important;
    border: 1.5px solid #cbd5e1 !important;
    border-radius: 10px !important;
    padding: 12px 14px !important;
    background: #f8fafc !important;
    color: #0f172a !important;
    transition: border-color 0.18s ease, box-shadow 0.18s ease !important;
}
.email-gate-input input:focus {
    border-color: #3b82f6 !important;
    box-shadow: 0 0 0 3px rgba(59, 130, 246, 0.15) !important;
    background: #ffffff !important;
    outline: none !important;
}
.email-gate-input label {
    font-size: 13px !important;
    font-weight: 600 !important;
    color: #374151 !important;
    margin-bottom: 6px !important;
}
/* ── Continue button ──────────────────────────── */
.email-gate-card button.primary {
    width: 100% !important;
    height: 46px !important;
    background: #2563eb !important;
    border: none !important;
    border-radius: 10px !important;
    font-size: 15px !important;
    font-weight: 600 !important;
    color: #ffffff !important;
    margin-top: 12px !important;
    box-shadow: 0 2px 8px rgba(37, 99, 235, 0.30) !important;
    transition: background 0.15s ease, box-shadow 0.15s ease !important;
}
.email-gate-card button.primary:hover {
    background: #1d4ed8 !important;
    box-shadow: 0 4px 14px rgba(37, 99, 235, 0.40) !important;
}
.email-gate-card button.primary:active {
    background: #1e40af !important;
    box-shadow: none !important;
}

/* ── Tester email badge ───────────────────────── */
.tester-email-badge {
    margin: 8px 0 2px 0;
    color: #1a1a1a;
    font-size: 13px;
    font-weight: 500;
}

/* ── Example pill buttons ─────────────────────── */
.example-pill button {
    background: #ffffff !important;
    border: 1.5px solid #FFE066 !important;
    border-radius: 999px !important;
    color: #1a1a1a !important;
    font-size: 13px !important;
    font-weight: 500 !important;
    transition: all 0.15s ease !important;
    box-shadow: none !important;
}
.example-pill button:hover {
    background: #FFFBEB !important;
    border-color: #FFCC33 !important;
    color: #1a1a1a !important;
    box-shadow: 0 2px 8px rgba(255, 204, 51, 0.25) !important;
}

/* ── Question input and submit ────────────────── */
#main-question-input textarea {
    font-size: 15px !important;
    line-height: 1.8 !important;
    font-weight: 400 !important;
    color: #0d1b2a !important;
    border: 2px solid #c7d9f5 !important;
    border-radius: 12px !important;
    padding: 14px 18px !important;
    background: #ffffff !important;
    transition: border-color 0.2s ease, box-shadow 0.2s ease !important;
}
#main-question-input textarea,
#main-question-input textarea::placeholder {
    font-size: 15px !important;
}
#main-question-input textarea:focus {
    border-color: #004A97 !important;
    box-shadow: 0 0 0 3px rgba(0, 74, 151, 0.12) !important;
    outline: none !important;
}
#main-question-input label {
    font-size: 13px !important;
    font-weight: 600 !important;
    color: #374151 !important;
    letter-spacing: 0.2px !important;
}
.submit-btn button {
    background: #bfdbfe !important;
    border: 1px solid #93c5fd !important;
    border-radius: 12px !important;
    color: #1e3a8a !important;
    font-size: 16px !important;
    font-weight: 700 !important;
    letter-spacing: 0.3px !important;
    height: auto !important;
    min-height: 44px !important;
    align-self: flex-end !important;
    margin-bottom: 2px !important;
    box-shadow: 0 2px 8px rgba(59, 130, 246, 0.15) !important;
    transition: all 0.18s ease !important;
}
.submit-btn button:hover:not(:disabled) {
    background: #93c5fd !important;
    border-color: #60a5fa !important;
    box-shadow: 0 4px 14px rgba(59, 130, 246, 0.28) !important;
    transform: translateY(-1px) !important;
}
.submit-btn button:disabled {
    background: #e0eeff !important;
    border-color: #bfdbfe !important;
    color: #93a8c4 !important;
    box-shadow: none !important;
    cursor: not-allowed !important;
}
.submit-btn.ask-btn-inline button {
    width: 75px !important;
    min-height: 40px !important;
    height: 40px !important;
    max-height: 40px !important;
}
.question-row .ask-btn-inline button {
    width: 75px !important;
    min-height: 40px !important;
    height: 40px !important;
    max-height: 40px !important;
}

/* ── Two-column layout ────────────────────────── */
.answer-column {
    /* Transparent — answer-box and feedback-section are the only visual boxes */
    background: transparent !important;
    border: none !important;
    box-shadow: none !important;
    padding: 0 !important;
}
.logs-column {
    background: #f8fafc;
    border-radius: 16px;
    padding: 24px;
    border: 1px solid #e9edf5;
}

/* ── Model config accordion de-emphasis ─────── */
.model-config-accordion > .label-wrap {
    font-size: 13px !important;
    color: #94a3b8 !important;
    font-weight: 500 !important;
}

/* ── Answer Correctness bar ───────────────────── */
.correctness-section {
    background: linear-gradient(135deg, #eff6ff 0%, #dbeafe 100%);
    border: 1px solid #bfdbfe;
    border-radius: 14px;
    padding: 18px 20px;
    margin-top: 12px;
    box-shadow: 0 2px 8px rgba(59, 130, 246, 0.08);
}
.correctness-btn-good button {
    background: #ffffff !important;
    border: 2px solid #10b981 !important;
    border-radius: 10px !important;
    color: #065f46 !important;
    font-size: 16px !important;
    font-weight: 700 !important;
    height: 44px !important;
    letter-spacing: 0.2px !important;
    transition: all 0.15s ease !important;
    box-shadow: 0 2px 8px rgba(16, 185, 129, 0.15) !important;
}
.correctness-btn-good button:hover {
    background: #d1fae5 !important;
    border-color: #059669 !important;
    box-shadow: 0 4px 14px rgba(16, 185, 129, 0.35) !important;
    transform: translateY(-1px) !important;
}
.correctness-btn-bad button {
    background: #ffffff !important;
    border: 2px solid #f87171 !important;
    border-radius: 10px !important;
    color: #991b1b !important;
    font-size: 16px !important;
    font-weight: 700 !important;
    height: 44px !important;
    letter-spacing: 0.2px !important;
    transition: all 0.15s ease !important;
    box-shadow: 0 2px 8px rgba(248, 113, 113, 0.15) !important;
}
.correctness-btn-bad button:hover {
    background: #fee2e2 !important;
    border-color: #ef4444 !important;
    box-shadow: 0 4px 14px rgba(248, 113, 113, 0.35) !important;
    transform: translateY(-1px) !important;
}
.correctness-status p {
    font-size: 13px !important;
    font-weight: 700 !important;
    color: #1e3a5f !important;
    margin: 8px 0 0 0 !important;
}
"""

# Build the interface with Gradio Blocks
with gr.Blocks(css=custom_css, theme=gr.themes.Soft()) as demo:

    gr.HTML('<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap">')


    # Header
    gr.Markdown("""
<div style="text-align: center; padding: 12px 0 16px 0;">
    <h1 style="color:#0d1b2a; margin:0 0 8px 0; font-size:28px; font-weight:700; letter-spacing:-0.5px;">
        Axis PIA Assistant
        <span style="font-size:14px; font-weight:500; color:#64748b; vertical-align:middle; margin-left:8px;">v1.3</span>
    </h1>
    <p style="font-size:15px; color:#64748b; margin:0; max-width:480px; display:inline-block; line-height:1.6;">
        Get instant answers about Axis products powered by multi-agent AI
    </p>
</div>
""")

    with gr.Accordion("🆕 Release Notes", open=False):
        gr.Markdown("""
        ### 04/13 Updates
        * **Support for part number queries** 
   
        * **Evaluation dashboard export:** Provide visualization of latency, token cost, completeness, task decomposition and dependencies, and the impact of reflection/HITL.

        * **Strengthened reflection logic:** improved Tier-1 error inference, refined Tier-2 trigger behavior.

        ### 03/25 Updates
        * **Featured self-check on every task:** The system automatically reviews each step's result. If a product isn't found or a property isn't recognized, it catches the issue early instead of silently passing bad data.<br>
        <span style="color:#666;">💡 *Example: when comparing Q1805-LE, Q1800-LE, and a misspelled model, the system won't skip the missing one.*</span>

        * **Human-in-the-loop recovery:** When the system can't fully answer a query, it pauses and lets you choose: **Accept** the partial result, **Supplement** with a correction, or **Replan** with a different strategy.<br>
        <span style="color:#666;">💡 *Example: asking "Would the S3016 support 4 Q6300-E cameras?" — **if Q6300-E isn't found, you can clarify "I mean P1445-LE instead"** and the workflow resumes automatically.*</span>

        * **Smarter property matching:** Property lookups now use semantic matching, so terms like "IR" or "resolution" reliably map to the correct technical property on the first try.<br>
        
        ### 03/14 Updates
        * **Multi-condition product filtering:** Support for complex queries like "List cameras that are outdoor ready, can do 4K video, have built-in IR and an IK10 rating".
        """)
    
    # Model Configuration Section
    gr.Markdown("---")
    with gr.Accordion("⚙️ Model Configuration", open=True, elem_classes=["model-config-accordion"]):
      with gr.Row():
        reasoning_model_dropdown = gr.Dropdown(
            label="🤖 Reasoning Model (for planning and executing agents)",
            choices=[
                "prisma_qwen_3.5",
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
                "prisma_qwen_3.5",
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

        filtering_item_model_dropdown = gr.Dropdown(
            label="🔍 Filtering Item Model (for multi-condition filtering agent)",
            choices=[
                "prisma_qwen_3.5",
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

    # Example queries as buttons
    gr.Markdown("**Quick Examples:**", elem_classes=["quick-examples-title"])
    with gr.Row(elem_classes=["quick-examples-row"]):
        example1 = gr.Button("📷 Resolution of AXIS M5075", size="sm", elem_classes=["example-pill"])
        example2 = gr.Button("🔧 Is Q6074-E compatible with Q6010-E?", size="sm", elem_classes=["example-pill"])
        example3 = gr.Button("🔄 Replacement for M3004-V", size="sm", elem_classes=["example-pill"])
        example4 = gr.Button("⚖️ What is the axis M5000 category?", size="sm", elem_classes=["example-pill"])

    with gr.Group(visible=True, elem_classes=["email-gate-overlay"]) as email_gate_group:
        with gr.Column(elem_classes=["email-gate-card"]):
            gr.Markdown("""
<div style="margin-bottom:20px;">
    <div style="font-size:20px; font-weight:700; color:#0f172a; margin-bottom:6px; letter-spacing:-0.3px;">
        Welcome to Axis PIA Assistant
    </div>
    <div style="font-size:13px; color:#94a3b8; line-height:1.5;">
        Enter your Axis email so we can better connect your feedback and improve upcoming versions. Thank you!
    </div>
</div>
""")
            tester_email_local = gr.Textbox(
                label="Email",
                value="@axis.com",
                lines=1,
                interactive=True,
                elem_classes=["email-gate-input"],
            )
            email_gate_status = gr.Markdown("")
            email_gate_btn = gr.Button("Continue", variant="primary", interactive=True)
    
    # Main input section
    with gr.Row(elem_classes=["question-row"]):
        question_input = gr.Textbox(
            label="Your Question",
            placeholder="e.g., What is the resolution of AXIS M5075?",
            lines=2,
            scale=1,
            interactive=False,
            elem_id="main-question-input",
        )
        submit_btn = gr.Button("Ask", variant="primary", scale=0, interactive=False,
                               elem_classes=["submit-btn", "ask-btn-inline"])

    email_gate_badge = gr.Markdown("")
    
    # Results section
    gr.Markdown("---")
    
    with gr.Row():
        # Left column - Final Answer
        with gr.Column(scale=1, elem_classes=["answer-column"]):
            gr.Markdown("### 📋 Final Answer")
            answer_output = gr.Markdown(
                value="*Ask a question to see the answer here*",
                elem_classes=["answer-box"]
            )
            
            # Answer Correctness — primary evaluation signal, one-click save
            with gr.Group(elem_classes=["correctness-section"]):
                gr.Markdown("""
<div style="margin-bottom:14px;">
    <div style="display:flex; align-items:center; gap:8px; margin-bottom:5px;">
        <span style="font-size:20px; line-height:1;">🎯</span>
        <span style="font-size:14px; font-weight:800; color:#1e3a8a; letter-spacing:-0.2px;">Is this answer factually correct?</span>
        <span style="font-size:10px; font-weight:700; color:#ffffff; background:#2563eb; border-radius:999px; padding:2px 9px; letter-spacing:0.5px; text-transform:uppercase;">Key Metric</span>
    </div>
    <div style="font-size:12px; color:#3b5bdb; line-height:1.6; font-weight:500;">
        Most important: does the answer match what you know to be true?
        <strong style="color:#1e3a8a;">One click, saves immediately. No submit needed.</strong>
    </div>
</div>
""")
                with gr.Row():
                    correct_btn = gr.Button("👍  Correct", size="lg", elem_classes=["correctness-btn-good"])
                    incorrect_btn = gr.Button("👎  Incorrect", size="lg", elem_classes=["correctness-btn-bad"])
                correctness_status = gr.Markdown("", elem_classes=["correctness-status"])

            # HITL section (hidden by default, shown when Tier 2 triggers interrupt)
            with gr.Group(visible=False, elem_classes=["hitl-panel"]) as hitl_group:
                hitl_message = gr.Markdown("")
                hitl_action = gr.Radio(
                    choices=["accept", "supplement", "replan"],
                    label="How would you like to proceed?",
                    value="replan",
                    info="Accept: use partial result | Supplement: correct/clarify your input | Replan: use a different search strategy"
                )
                hitl_input = gr.Textbox(
                    label="Your clarification (optional for Accept, recommended for Supplement/Replan)",
                    placeholder="e.g., 'AXIS License Plate Verifier is a software application, check compatibility instead'",
                    lines=2
                )
                hitl_resume_btn = gr.Button("Resume Workflow", variant="primary")

            # Shows the updated query after user makes HITL decision (visible after resume)
            hitl_updated_query = gr.Markdown("", visible=True)

            # Feedback section
            with gr.Group(elem_classes=["feedback-section"]):
                gr.Markdown("""
<div style="margin-bottom:16px;">
    <div style="font-size:14px; font-weight:700; color:#0d1b2a; margin-bottom:3px;">💬 How was your experience?</div>
    <div style="font-size:12px; color:#94a3b8; line-height:1.5;">
        <strong style="color:#64748b;">Usage experience</strong> — was the assistant easy to use, was the answer clear and useful?
        Takes 10 seconds — your input directly shapes the next version.
    </div>
</div>
""", elem_classes=["feedback-intro"])
                with gr.Row():
                    thumbs_up = gr.Button("👍  Helpful", size="md", elem_classes=["feedback-btn-helpful"])
                    thumbs_down = gr.Button("👎  Needs improvement", size="md", elem_classes=["feedback-btn-nothelp"])
                feedback_status = gr.Markdown("", elem_classes=["feedback-status"])
                feedback_text = gr.Textbox(
                    label="Comment",
                    placeholder="What could be better? Any context helps… (optional)",
                    lines=2,
                )
                gr.Markdown("**Final step:** Click **Send Feedback** to complete your submission.", elem_classes=["feedback-tip"])
                submit_feedback_btn = gr.Button("Send Feedback", size="md", variant="primary", elem_classes=["submit-btn", "feedback-submit-btn"])
        
        # Right column - Detailed Logs
        with gr.Column(scale=1, elem_classes=["logs-column"]):
            gr.Markdown("### 🔍 Reasoning Process")
            with gr.Row():
                export_btn = gr.Button("📥 Export Logs", size="sm")
                eval_btn = gr.Button("📊 Metrics Dashboard", size="sm", variant="secondary", interactive=False)
                history_btn = gr.Button("🕘 Query History", size="sm", variant="secondary", interactive=False)
                export_status = gr.Markdown("")
            with gr.Accordion("View Full Logs", open=True):
                logs_output = gr.Code(
                    value="# Logs will appear here after processing\n# All reasoning steps will be shown in real-time\n",
                    label="System Logs",
                    language="shell",
                    lines=25,
                    elem_id="logs_output_code"
                )
            nav_url_state = gr.State("")
    
    # Hidden state to track current Q&A, rating, logs, and metadata
    current_question = gr.State("")
    current_answer = gr.State("")
    current_rating = gr.State(None)
    current_logs = gr.State("")
    current_metadata = gr.State({})
    current_tester_email = gr.State("")
    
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

    def _normalize_axis_email(local_part: str) -> str:
        cleaned = (local_part or "").strip()
        # Accept both "firstname.lastname" and "firstname.lastname@axis.com"
        if cleaned.endswith("@axis.com"):
            cleaned = cleaned[: -len("@axis.com")]
        elif "@" in cleaned:
            return ""  # wrong domain
        if not cleaned or not re.fullmatch(r"[A-Za-z0-9._%+-]+", cleaned):
            return ""
        return f"{cleaned}@axis.com"

    def load_cached_email(cached_email: str):
        # Always show the email gate so users must explicitly confirm each session.
        # Pre-fill with full email (or bare @axis.com suffix) so the user just types before the @.
        local_part = cached_email.replace("@axis.com", "").strip() if cached_email else ""
        prefill = f"{local_part}@axis.com" if local_part else "@axis.com"
        return (
            gr.update(visible=True),
            gr.update(value=prefill, interactive=True),
            "",
            "",
            gr.update(),
            gr.update(interactive=False),
            gr.update(interactive=False),
            gr.update(interactive=False),
            gr.update(interactive=False),
        )

    demo.load(
        fn=load_cached_email,
        inputs=[tester_email_local],
        outputs=[
            email_gate_group,
            tester_email_local,
            email_gate_status,
            current_tester_email,
            email_gate_badge,
            question_input,
            submit_btn,
            eval_btn,
            history_btn,
        ],
        js="(x) => { return [localStorage.getItem('axis_tester_local') || '']; }"
    )

    def handle_email_gate(local_part: str):
        email = _normalize_axis_email(local_part)
        if not email:
            return (
                gr.update(visible=True),
                "❌ Please enter a valid Axis username (only the part before @axis.com).",
                "",
                gr.update(),
                gr.update(interactive=False),
                gr.update(interactive=False),
                gr.update(interactive=False),
                gr.update(interactive=False),
            )
        return (
            gr.update(visible=False),
            "✅ Email confirmed. Welcome!",
            email,
            f"<div class='tester-email-badge'>Tester: <b>{email}</b></div>",
            gr.update(interactive=True),
            gr.update(interactive=True),
            gr.update(interactive=True),
            gr.update(interactive=True),
        )

    email_gate_btn.click(
        fn=handle_email_gate,
        inputs=[tester_email_local],
        outputs=[
            email_gate_group,
            email_gate_status,
            current_tester_email,
            email_gate_badge,
            question_input,
            submit_btn,
            eval_btn,
            history_btn,
        ],
        js="(val) => { if (val && val.trim() !== '') localStorage.setItem('axis_tester_local', val.trim()); return [val]; }"
    )

    # Main submission with streaming
    # HITL check is merged into the final yield to avoid .then() loading overlay
    stream_outputs = [
        answer_output, logs_output, current_question, current_answer,
        current_rating, feedback_status, current_logs, current_metadata,
        hitl_group, hitl_message, hitl_action
    ]

    def handle_submit_stream(question, tester_email):
        """Stream-enabled handler that yields real-time updates + HITL check at the end."""
        if not tester_email:
            yield ("⚠️ Please enter your Axis email first.", "", "", "", None, "", "", {},
                   gr.update(visible=False), "", "replan")
            return
        if not question or question.strip() == "":
            yield ("⚠️ Please enter a question", "", "", "", None, "", "", {},
                   gr.update(visible=False), "", "replan")
            return

        # Stream workflow updates — keep HITL hidden during processing
        last_update = None
        for update in process_query_stream(question, tester_email=tester_email):
            last_update = update
            yield update + (gr.update(), gr.update(), gr.update())

        # After stream ends, check for HITL interrupt
        if last_update:
            metadata = last_update[7]
            hitl_visibility, hitl_msg, hitl_suggested = check_hitl_interrupt(metadata)
            yield last_update + (hitl_visibility, hitl_msg, hitl_suggested)

    submit_btn.click(
        fn=handle_submit_stream,
        inputs=[question_input, current_tester_email],
        outputs=stream_outputs
    )

    question_input.submit(
        fn=handle_submit_stream,
        inputs=[question_input, current_tester_email],
        outputs=stream_outputs
    )

    # HITL resume handler (streaming)
    hitl_resume_btn.click(
        fn=handle_hitl_resume,
        inputs=[hitl_action, hitl_input, current_metadata],
        outputs=[answer_output, logs_output, hitl_group, hitl_message, hitl_updated_query, current_answer, current_logs, current_metadata]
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

    def _dashboard_base_url() -> str:
        explicit_base = (os.getenv("DASHBOARD_BASE_URL") or "").rstrip("/")
        if explicit_base:
            return explicit_base
        if os.getenv("KUBERNETES_SERVICE_HOST"):
            return ""
        local_port = os.getenv("DASHBOARD_PORT", "8501")
        return f"http://127.0.0.1:{local_port}".rstrip("/")

    def _build_dashboard_url(path: str) -> str:
        base = _dashboard_base_url()
        if base:
            return f"{base}{path}"
        return path

    def _thread_id_from_metadata(metadata) -> str:
        thread_id = (metadata or {}).get("thread_id", "")
        if thread_id:
            return thread_id
        invoke_cfg = (metadata or {}).get("invoke_config") or {}
        configurable = invoke_cfg.get("configurable") or {}
        return configurable.get("thread_id", "")

    # Evaluation handler — open dashboard detail in a new tab
    def handle_evaluate(metadata):
        trace_id = (metadata or {}).get("last_trace_id")
        if not trace_id:
            return "⚠️ No trace found. Please run a query first.", ""
        url = _build_dashboard_url(f"/dashboard/{urllib.parse.quote(trace_id)}")
        return (
            f"📊 Opening dashboard for trace: `{trace_id}`（new tab）<br>"
            f"<a href=\"{url}\" target=\"_blank\" rel=\"noopener noreferrer\">Open dashboard</a>",
            url,
        )

    # History handler — open global history (paginated) in a new tab
    def handle_history(metadata):
        url = "/dashboard/"
        final_url = _build_dashboard_url(url)
        message = "🕘 Opening dashboard history (all traces, paginated) in new tab"
        return (
            message
            + f"<br><a href=\"{final_url}\" target=\"_blank\" rel=\"noopener noreferrer\">Open history</a>",
            final_url,
        )

    eval_btn.click(
        fn=handle_evaluate,
        inputs=[current_metadata],
        outputs=[export_status, nav_url_state]
    ).then(
        fn=None,
        inputs=[nav_url_state],
        outputs=[],
        js="""
        (url) => {
            if (!url) return;
            window.open(url, "_blank", "noopener,noreferrer");
        }
        """
    )

    history_btn.click(
        fn=handle_history,
        inputs=[current_metadata],
        outputs=[export_status, nav_url_state]
    ).then(
        fn=None,
        inputs=[nav_url_state],
        outputs=[],
        js="""
        (url) => {
            if (!url) return;
            window.open(url, "_blank", "noopener,noreferrer");
        }
        """
    )

    # Rating buttons
    thumbs_up.click(
        lambda: "positive",
        outputs=current_rating
    ).then(
        lambda: "✅ Rated as helpful. Final step: click Send Feedback to submit.",
        outputs=feedback_status
    )
    
    thumbs_down.click(
        lambda: "negative",
        outputs=current_rating
    ).then(
        lambda: "📝 Rated as not helpful. Add a comment if needed, then click Send Feedback to submit.",
        outputs=feedback_status
    )

    # Answer correctness one-click handlers
    correct_btn.click(
        fn=lambda q, a, email: save_correctness_feedback(q, a, "good", email),
        inputs=[current_question, current_answer, current_tester_email],
        outputs=correctness_status
    )
    incorrect_btn.click(
        fn=lambda q, a, email: save_correctness_feedback(q, a, "bad", email),
        inputs=[current_question, current_answer, current_tester_email],
        outputs=correctness_status
    )

    # Feedback submission
    submit_feedback_btn.click(
        fn=submit_feedback,
        inputs=[current_question, current_answer, current_rating, feedback_text, current_tester_email],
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

