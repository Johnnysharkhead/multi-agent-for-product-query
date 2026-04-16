"""
eval_dashboard_web.py — Web-based evaluation dashboard for Axis PIA.

Launches a lightweight HTTP server that renders a single-page evaluation dashboard
for a given Langfuse trace. Opens automatically in the browser.

Usage:
    python eval_dashboard_web.py                      # latest trace
    python eval_dashboard_web.py --trace-id <id>      # specific trace
    python eval_dashboard_web.py --port 8501           # custom port
"""

import argparse
import html as html_mod
import http.server
import json
import os
import sys
import threading
import webbrowser
from datetime import datetime, timezone
from typing import Optional

from dotenv import load_dotenv

# ── reuse data-extraction utilities from quick_eval_dashboard ────────────────
from quick_eval_dashboard import (
    connect_langfuse,
    get_trace,
    get_observations,
    build_agent_observation_map,
    LANGGRAPH_NODE_MAP,
    compute_token_metrics,
    compute_latency_metrics,
    compute_traversal_metrics,
    compute_error_metrics,
    extract_task_dag,
    compute_dag_levels,
)

_AGENT_SHORT = {
    "itemId_agent":             "itemId",
    "property_agent":           "property",
    "relation_agent":           "relation",
    "children_agent":           "children",
    "filtering_property_agent": "filtering",
    "partNum_agent":            "partNum",
}

# status colour map
_STATUS_COLOR = {"completed": "#10b981", "failed": "#ef4444", "skipped": "#f59e0b", "unknown": "#9ca3af"}
_STATUS_ICON  = {"completed": "✓", "failed": "✗", "skipped": "⊘", "unknown": "○"}


# ── helpers ──────────────────────────────────────────────────────────────────

def _esc(s: str) -> str:
    return html_mod.escape(str(s))


def _task_status(tid, completed, failed, skipped):
    if tid in completed:
        return "completed"
    if tid in failed:
        return "failed"
    if tid in skipped:
        return "skipped"
    return "unknown"


# ── collect all metrics into a plain dict ────────────────────────────────────

def _find_session_traces(client, primary_trace):
    """Return all traces in the same LangGraph thread (same session), sorted by timestamp."""
    thread_id = (getattr(primary_trace, "metadata", {}) or {}).get("thread_id")
    if not thread_id:
        return [primary_trace]
    try:
        resp = client.api.trace.list(limit=50)
        siblings = [
            t for t in resp.data
            if (getattr(t, "metadata", {}) or {}).get("thread_id") == thread_id
        ]
        # sort by timestamp ascending
        def _ts(t):
            ts = getattr(t, "timestamp", None)
            return ts if ts else datetime.min.replace(tzinfo=timezone.utc)
        return sorted(siblings, key=_ts)
    except Exception:
        return [primary_trace]


def _tz(dt):
    if dt and hasattr(dt, "tzinfo") and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def collect_metrics(trace_id: Optional[str] = None):
    load_dotenv()
    client = connect_langfuse()
    trace  = get_trace(client, trace_id)

    # ── Multi-trace session merging (HITL replan creates sibling traces) ─────
    all_traces = _find_session_traces(client, trace)
    n_attempts = len(all_traces)

    # Primary trace = last one with a final_answer (fully completed)
    primary_trace = trace
    for t in reversed(all_traces):
        out_t = getattr(t, "output", None) or {}
        if isinstance(out_t, dict) and out_t.get("final_answer"):
            primary_trace = t
            break

    # Merge observations from ALL session traces (for token/latency metrics)
    obs: list = []
    per_trace_obs: dict = {}
    for t in all_traces:
        t_obs = get_observations(client, t.id)
        per_trace_obs[t.id] = t_obs
        obs.extend(t_obs)

    # Primary trace observations only (for DAG extraction — must NOT use merged obs
    # because replan creates new tasks with same IDs as original plan tasks in other traces)
    primary_obs = per_trace_obs[primary_trace.id]

    raw_output = getattr(primary_trace, "output", None)

    # Model configuration from trace metadata (source of truth from Gradio selection)
    primary_meta = getattr(primary_trace, "metadata", {}) or {}
    first_meta = getattr(all_traces[0], "metadata", {}) or {} if all_traces else {}
    selected_models = {
        "reasoning_model": (
            primary_meta.get("reasoning_model")
            or first_meta.get("reasoning_model")
            or ""
        ),
        "synthesis_model": (
            primary_meta.get("synthesis_model")
            or first_meta.get("synthesis_model")
            or ""
        ),
        "filtering_item_model": (
            primary_meta.get("filtering_item_model")
            or first_meta.get("filtering_item_model")
            or ""
        ),
    }

    # Merge reflection_log across all traces (deduplicate by task_id + tier + timestamp)
    refl_log_data: list = []
    seen_refl = set()
    for t in all_traces:
        out_t = getattr(t, "output", None) or {}
        for entry in (out_t.get("reflection_log") or [] if isinstance(out_t, dict) else []):
            key = (entry.get("task_id"), entry.get("tier"), entry.get("timestamp", ""))
            if key not in seen_refl:
                seen_refl.add(key)
                refl_log_data.append(entry)

    # Merge completed_tasks_id_and_results + skipped_tasks across all traces
    merged_task_results: list = []
    merged_skipped: set = set()
    seen_task_ids: set = set()
    for t in reversed(all_traces):   # reversed = latest wins for same task_id
        out_t = getattr(t, "output", None) or {}
        if not isinstance(out_t, dict):
            continue
        for r in (out_t.get("completed_tasks_id_and_results") or []):
            tid = r.get("task_id")
            if tid is not None and tid not in seen_task_ids:
                seen_task_ids.add(tid)
                merged_task_results.append(r)
        for s in (out_t.get("skipped_tasks") or []):
            merged_skipped.add(s)

    # hitl_clarification from the first trace that has it
    hitl_clarification = ""
    for t in all_traces:
        out_t = getattr(t, "output", None) or {}
        hc = out_t.get("hitl_clarification") if isinstance(out_t, dict) else None
        if hc:
            hitl_clarification = hc
            break

    # ── Compute metrics on merged observations ────────────────────────────────
    per_agent_tok, g_in, g_out, g_total = compute_token_metrics(obs)
    latency_s, per_agent_lat             = compute_latency_metrics(primary_trace, obs)
    traversal                            = compute_traversal_metrics(primary_trace, obs)
    errors                               = compute_error_metrics(obs, traversal)
    # Use primary_obs only for DAG — merged obs causes the original plan to overwrite replan tasks
    dag_tasks, dag_ok, dag_fail, dag_skip = extract_task_dag(primary_trace, primary_obs)

    # Replan cycles = number of sibling traces - 1
    replan_cycles = max(n_attempts - 1, errors.replan_cycles)

    # ── Per-task execution details from merged results ────────────────────────
    per_task_details: dict = {}
    for r in merged_task_results:
        tid = r.get("task_id")
        if tid is not None:
            per_task_details[tid] = {
                "result":        r.get("result", ""),
                "error_type":    r.get("error_type", "none"),
                "error_details": r.get("error_details", ""),
                "agent":         r.get("agent", ""),
            }
    # Also cover tasks not yet in merged_task_results (from raw output)
    if isinstance(raw_output, dict):
        for r in (raw_output.get("completed_tasks_id_and_results") or []):
            tid = r.get("task_id")
            if tid is not None and tid not in per_task_details:
                per_task_details[tid] = {
                    "result":        r.get("result", ""),
                    "error_type":    r.get("error_type", "none"),
                    "error_details": r.get("error_details", ""),
                    "agent":         r.get("agent", ""),
                }

    # ── Build session-wide DAG (original failed tasks + replan tasks) ────────
    # After replan, primary trace only contains NEW tasks (e.g. 2, 3).
    # Original failed tasks (e.g. 1) are in first_attempt completed_tasks but
    # not in primary_trace planning observations. We stitch them together so
    # the dashboard shows the complete session story.
    if n_attempts > 1:
        primary_task_ids = {t["task_id"] for t in dag_tasks}
        # Add original-attempt tasks that aren't already in the replan dag
        first_out = getattr(all_traces[0], "output", None) or {}
        orig_completed = (first_out.get("completed_tasks_id_and_results") or []
                          if isinstance(first_out, dict) else [])
        for r in orig_completed:
            tid_r = r.get("task_id")
            if tid_r is not None and tid_r not in primary_task_ids:
                # Reconstruct a minimal task dict for display
                dag_tasks = [{"task_id": tid_r,
                              "agent_choose": r.get("agent", ""),
                              "input": f"[Attempt 1] {r.get('result','')[:60]}",
                              "depends_on": []}] + dag_tasks
                # Mark original failed tasks as failed in dag_fail
                et = r.get("error_type", "none")
                if et and et != "none" and tid_r not in set(dag_ok) | set(dag_fail):
                    dag_fail = list(dag_fail) + [tid_r]
                elif tid_r not in set(dag_ok) | set(dag_fail) | set(dag_skip):
                    dag_ok = list(dag_ok) + [tid_r]

    # ── Task-level completeness ───────────────────────────────────────────────
    n_tasks  = len(dag_tasks)
    n_ok     = len(dag_ok)
    n_fail   = len(dag_fail)
    n_skip   = len(dag_skip)
    task_pct = round(100.0 * n_ok / n_tasks, 1) if n_tasks else 100.0

    # ── Per-agent models + timeline (Gantt) ───────────────────────────────────
    agent_map = build_agent_observation_map(obs)
    per_agent_models: dict = {}
    per_agent_timeline: list = []

    all_starts = [_tz(getattr(o, "start_time", None)) for o in obs if getattr(o, "start_time", None)]
    trace_t0   = min(all_starts) if all_starts else None

    for agent_name, obs_list in agent_map.items():
        for o in obs_list:
            model = getattr(o, "model", None)
            if not model:
                meta = getattr(o, "metadata", None) or {}
                model = meta.get("ls_model_name")
            if model:
                per_agent_models[agent_name] = model
                break
        if trace_t0:
            a_starts = [_tz(getattr(o, "start_time", None)) for o in obs_list if getattr(o, "start_time", None)]
            a_ends   = [_tz(getattr(o, "end_time",   None)) for o in obs_list if getattr(o, "end_time",   None)]
            if a_starts and a_ends:
                per_agent_timeline.append({
                    "name":         agent_name,
                    "start_offset": max(0.0, (min(a_starts) - trace_t0).total_seconds()),
                    "end_offset":   (max(a_ends) - trace_t0).total_seconds(),
                })

    # ── Model Configuration entries (used workers + orchestrator + synthesis) ──
    worker_display_map = {
        "itemId_agent": LANGGRAPH_NODE_MAP.get("itemId_extraction_agent", "ItemID Agent"),
        "property_agent": LANGGRAPH_NODE_MAP.get("property_query_agent", "Property Agent"),
        "relation_agent": LANGGRAPH_NODE_MAP.get("relation_agent", "Relation Agent"),
        "children_agent": LANGGRAPH_NODE_MAP.get("children_agent", "Children Agent"),
        "filtering_property_agent": LANGGRAPH_NODE_MAP.get("filtering_property_agent", "Filtering Agent"),
        "partNum_agent": LANGGRAPH_NODE_MAP.get("partNum_agent", "PartNum Agent"),
    }

    used_worker_keys = set()
    for task in dag_tasks:
        agent_key = task.get("agent_choose")
        if agent_key in worker_display_map:
            used_worker_keys.add(agent_key)
    for detail in per_task_details.values():
        agent_key = detail.get("agent")
        if agent_key in worker_display_map:
            used_worker_keys.add(agent_key)

    model_config_entries: list[dict] = []

    for agent_key in sorted(used_worker_keys):
        display_name = worker_display_map[agent_key]
        model_name = per_agent_models.get(display_name, "")
        if not model_name:
            if agent_key == "filtering_property_agent":
                model_name = selected_models.get("filtering_item_model", "")
            else:
                model_name = selected_models.get("reasoning_model", "")
        if model_name:
            model_config_entries.append({"name": display_name, "model": model_name})

    orchestrator_name = LANGGRAPH_NODE_MAP.get("orchestrator_agent", "Orchestrator")
    orchestrator_model = per_agent_models.get(orchestrator_name, "") or selected_models.get("reasoning_model", "")
    if orchestrator_model:
        model_config_entries.append({"name": orchestrator_name, "model": orchestrator_model})

    def _obs_output_text(o) -> str:
        raw_out = getattr(o, "output", None)
        if isinstance(raw_out, str):
            return raw_out
        if isinstance(raw_out, dict):
            content = raw_out.get("content", "")
            if isinstance(content, str):
                return content
            if isinstance(content, list):
                return " ".join(
                    (c.get("text", "") if isinstance(c, dict) else str(c))
                    for c in content
                )
            return str(raw_out)
        return str(raw_out or "")

    synthesis_model = ""
    for o in sorted(
        primary_obs,
        key=lambda x: _tz(getattr(x, "start_time", None)) or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    ):
        meta_o = (getattr(o, "metadata", {}) or {})
        if meta_o.get("langgraph_node") != "orchestrator_agent":
            continue
        if (getattr(o, "type", "") or "").upper() != "GENERATION":
            continue
        out_text = _obs_output_text(o)
        if out_text and "tasks_needed" not in out_text and len(out_text) > 20:
            synthesis_model = getattr(o, "model", None) or meta_o.get("ls_model_name") or ""
            if synthesis_model:
                break

    if not synthesis_model:
        synthesis_model = selected_models.get("synthesis_model", "")
    if synthesis_model:
        model_config_entries.append({"name": "Synthesis", "model": synthesis_model})

    # ── Query / answer ────────────────────────────────────────────────────────
    # Query from the FIRST trace (original user input)
    first_trace = all_traces[0]
    raw_in = getattr(first_trace, "input", None)
    if isinstance(raw_in, dict):
        msgs  = raw_in.get("messages", [{}])
        query = (msgs[0].get("content", "") if isinstance(msgs, list) and msgs
                 and isinstance(msgs[0], dict) else str(raw_in))
    else:
        query = str(raw_in or "")

    # Answer from primary (completed) trace
    answer = (raw_output.get("final_answer") or "") if isinstance(raw_output, dict) else str(raw_output or "")

    # Fallback: last synthesis GENERATION observation
    if not answer:
        for o in sorted(obs, key=lambda x: _tz(getattr(x, "start_time", None)) or datetime.min.replace(tzinfo=timezone.utc), reverse=True):
            meta_o = (getattr(o, "metadata", {}) or {})
            if meta_o.get("langgraph_node") != "orchestrator_agent":
                continue
            if (getattr(o, "type", "") or "").upper() != "GENERATION":
                continue
            out_o   = getattr(o, "output", None)
            content = (out_o.get("content") if isinstance(out_o, dict) else str(out_o or "")) or ""
            if content and "tasks_needed" not in content and len(content) > 20:
                answer = content
                break

    ts = getattr(primary_trace, "timestamp", None)

    # ── Reflection flow aggregation ──────────────────────────────────────────
    # Collect per-task reflection entries indexed by task_id
    _refl_by_task: dict = {}
    for entry in refl_log_data:
        tid_r = entry.get("task_id")
        if tid_r is not None:
            _refl_by_task.setdefault(tid_r, []).append(entry)

    # Tier 1 / Tier 2 / HITL flow counts
    t1_accept = 0; t1_skip = 0; t1_escalate = 0; t1_needs_diagnosis = 0
    t2_triggered = 0; t2_complete = 0; t2_incomplete = 0; t2_incorrect = 0

    # Task IDs that went through reflection
    reflected_task_ids: set = set()
    for entry in refl_log_data:
        reflected_task_ids.add(entry.get("task_id"))
        tier = entry.get("tier", 1)
        verdict = entry.get("verdict", "")
        etype = entry.get("error_type", "")
        if tier == 2 or "tier2" in str(etype):
            t2_triggered += 1
            # Classify by verdict (more reliable than error_type substring)
            if verdict in ("supplement", "replan"):
                t2_incomplete += 1
            elif verdict == "incorrect":
                t2_incorrect += 1
            elif verdict == "accept":
                t2_complete += 1
            elif "incomplete" in str(etype):
                t2_incomplete += 1
            elif "incorrect" in str(etype):
                t2_incorrect += 1
            else:
                t2_complete += 1
        else:
            # Tier 1
            if verdict == "skip":
                t1_skip += 1
            elif verdict == "escalate":
                t1_escalate += 1
            elif verdict in ("supplement", "replan"):
                t1_needs_diagnosis += 1
            else:
                t1_accept += 1

    # Use errors.tier2_evaluations as authoritative count (from compute_error_metrics)
    # if it's higher than what we counted from the reflection_log alone
    if errors.tier2_evaluations > t2_triggered:
        # The extra T2 calls returned "complete" and weren't logged
        t2_complete += errors.tier2_evaluations - t2_triggered
        t2_triggered = errors.tier2_evaluations

    # Tasks that were NOT in reflection log at all are implicit Tier 1 accepts.
    # Exclude tasks that appear in the log only as T2-complete entries (P0-B),
    # since those already count toward t2_complete, not t1_accept.
    t2_complete_only_ids = {
        e.get("task_id") for e in refl_log_data
        if e.get("tier") == 2 and e.get("verdict") == "accept"
           and not any(  # has no other (non-T2-accept) entry
               e2.get("task_id") == e.get("task_id")
               and not (e2.get("tier") == 2 and e2.get("verdict") == "accept")
               for e2 in refl_log_data
           )
    }
    all_dag_task_ids = {t["task_id"] for t in dag_tasks} if dag_tasks else set()
    implicit_accept = all_dag_task_ids - reflected_task_ids - t2_complete_only_ids
    t1_accept += len(implicit_accept)

    # Issues = tasks where reflection found a problem (non-accept verdict)
    issues_found = t1_skip + t1_escalate + t1_needs_diagnosis + t2_incomplete + t2_incorrect
    # Recovered:
    # - For replan/supplement: the original task is gone (in dag_fail), but new replacement
    #   tasks were created and succeeded. Recovery = HITL cycle that produced a final_answer.
    # - For skip/escalate: task was in dag_skip → not recovered.
    # - For pure accept: no issue, skip.
    has_final_answer = bool(
        (isinstance(raw_output, dict) and raw_output.get("final_answer"))
        if raw_output else False
    )
    replan_issues = sum(1 for e in refl_log_data if e.get("verdict") in ("replan", "supplement"))
    supplement_issues = sum(1 for e in refl_log_data if e.get("verdict") == "supplement")
    skip_issues = t1_skip
    escalate_issues = t1_escalate
    # Replan/supplement = recovered if final_answer present (new tasks completed successfully)
    recovered_via_hitl = replan_issues if (has_final_answer and replan_issues > 0) else 0
    # Direct recovery: task was reflected but ended up in dag_ok with non-replan verdict
    recovered_direct = sum(1 for tid_r in reflected_task_ids
                           if tid_r in set(dag_ok) and any(
                               e.get("verdict") not in ("accept", "replan", "supplement")
                               for e in _refl_by_task.get(tid_r, [])))
    recovered = recovered_via_hitl + recovered_direct

    # HITL action: infer from reflection_log verdicts
    hitl_action = ""
    for entry in refl_log_data:
        v = entry.get("verdict", "")
        if v in ("supplement", "replan"):
            hitl_action = v
            break
    hitl_triggered = bool(hitl_clarification) or n_attempts > 1

    refl_flow = {
        "total_tasks":        n_tasks,
        "t1_accept":          t1_accept,
        "t1_skip":            t1_skip,
        "t1_escalate":        t1_escalate,
        "t1_needs_diagnosis": t1_needs_diagnosis,
        "t2_triggered":       t2_triggered,
        "t2_complete":        t2_complete,
        "t2_incomplete":      t2_incomplete,
        "t2_incorrect":       t2_incorrect,
        "hitl_triggered":     hitl_triggered,
        "hitl_action":        hitl_action,
        "issues_found":       issues_found,
        "recovered":          recovered,
        "not_recovered":      issues_found - recovered,
    }

    # ── Per-attempt task snapshots (before/after for HITL) ───────────────────
    first_attempt_tasks: dict = {}
    first_attempt_dag: dict = {"tasks": [], "ok": [], "fail": [], "skip": []}
    if n_attempts > 1:
        first_out = getattr(all_traces[0], "output", None) or {}
        if isinstance(first_out, dict):
            for r in (first_out.get("completed_tasks_id_and_results") or []):
                tid_r = r.get("task_id")
                if tid_r is not None:
                    first_attempt_tasks[tid_r] = {
                        "result":     r.get("result", ""),
                        "error_type": r.get("error_type", "none"),
                        "agent":      r.get("agent", ""),
                    }
        # Extract DAG from first trace (reuse already-fetched observations)
        try:
            first_obs = per_trace_obs.get(all_traces[0].id) or get_observations(client, all_traces[0].id)
            fa_tasks, fa_ok, fa_fail, fa_skip = extract_task_dag(all_traces[0], first_obs)
            first_attempt_dag = {
                "tasks": fa_tasks, "ok": list(fa_ok),
                "fail": list(fa_fail), "skip": list(fa_skip),
            }
        except Exception:
            pass

    # ── Tier 2 token cost ────────────────────────────────────────────────────
    # All LLM calls are named 'ChatOpenAI' in Langfuse — detect Tier-2 calls
    # by checking if output/input JSON contains "verdict"/"diagnosis" fields
    # (the Tier2Verdict structured output schema).
    tier2_tokens = {"input": 0, "output": 0, "total": 0}
    tier2_latency = 0.0
    def _is_tier2_obs(o) -> bool:
        """Return True if this observation is a Tier-2 LLM evaluation call."""
        name_o = (getattr(o, "name", "") or "").lower()
        # Fast path: name contains tier2/tier_2
        if "tier2" in name_o or "tier_2" in name_o or "evaluation input" in name_o:
            return True
        # Slow path: inspect output content for Tier2Verdict JSON structure
        o_type = (getattr(o, "type", "") or "").upper()
        if o_type == "GENERATION":
            raw_out = getattr(o, "output", None)
            out_str = ""
            if isinstance(raw_out, str):
                out_str = raw_out
            elif isinstance(raw_out, dict):
                # LiteLLM wraps as {'role':'assistant','content':'...'}
                content = raw_out.get("content", "")
                if isinstance(content, str):
                    out_str = content
                elif isinstance(content, list):
                    out_str = " ".join(
                        (c.get("text", "") if isinstance(c, dict) else str(c))
                        for c in content
                    )
            if out_str and '"verdict"' in out_str and '"diagnosis"' in out_str:
                return True
        return False

    for o in obs:
        if _is_tier2_obs(o):
            usage = getattr(o, "usage", None)
            if isinstance(usage, dict):
                t2_in  = usage.get("input", 0) or 0
                t2_out = usage.get("output", 0) or 0
            else:
                t2_in  = getattr(usage, "input", 0) or 0
                t2_out = getattr(usage, "output", 0) or 0
            tier2_tokens["input"] += t2_in
            tier2_tokens["output"] += t2_out
            tier2_tokens["total"] += t2_in + t2_out
            st = _tz(getattr(o, "start_time", None))
            et = _tz(getattr(o, "end_time", None))
            if st and et:
                tier2_latency += (et - st).total_seconds()

    return {
        "trace_id":  primary_trace.id,
        "timestamp": ts.strftime("%Y-%m-%d %H:%M:%S") if ts else "",
        "n_attempts": n_attempts,
        "hitl_clarification": hitl_clarification,
        "query":     query,
        "answer":    answer,
        "latency_s": latency_s,
        "tokens":    {"input": g_in, "output": g_out, "total": g_total},
        "per_agent_tokens": [{"name": a.name, "input": a.input, "output": a.output, "total": a.total} for a in per_agent_tok],
        "per_agent_latency": [{"name": a.name, "duration_s": round(a.duration_s, 2)} for a in per_agent_lat],
        "traversal": {"planned": n_tasks or traversal.planned_tasks,
                      "completed": n_ok  if n_tasks else traversal.completed_workers,
                      "failed":    n_fail if n_tasks else 0,
                      "skipped":   n_skip if n_tasks else traversal.skipped_tasks,
                      "pct":       task_pct if n_tasks else traversal.completeness_pct},
        "errors":    {"observations": errors.error_observations, "tier2": errors.tier2_evaluations,
                      "replans": replan_cycles, "escalations": errors.escalations,
                      "rate": errors.error_propagation_rate},
        "dag_tasks": dag_tasks,
        "dag_ok":          list(dag_ok),
        "dag_fail":        list(dag_fail),
        "dag_skip":        list(dag_skip),
        "per_task_details":   per_task_details,
        "per_agent_models":   per_agent_models,
        "selected_models":    selected_models,
        "model_config_entries": model_config_entries,
        "per_agent_timeline": per_agent_timeline,
        "reflection_log":     refl_log_data,
        # ── NEW: reflection analysis ──
        "refl_flow":           refl_flow,
        "first_attempt_tasks": first_attempt_tasks,
        "first_attempt_dag":   first_attempt_dag,
        "tier2_tokens":        tier2_tokens,
        "tier2_latency":       tier2_latency,
    }


# ── build DAG SVG ────────────────────────────────────────────────────────────

_ERROR_COLOR = {
    "none":                  None,
    "not_found":             "#f59e0b",
    "reach_max_iterations":  "#f59e0b",
    "partial_found":         "#f59e0b",
}
_ERROR_LABEL = {
    "none":                  "",
    "not_found":             "⚠ not found",
    "reach_max_iterations":  "⚠ max iterations",
    "partial_found":         "⚠ partial",
}


_REFL_VERDICT_COLOR = {
    "accept":     "#10b981",
    "skip":       "#f59e0b",
    "escalate":   "#ef4444",
    "supplement": "#f59e0b",
    "replan":     "#ef4444",
}


def _build_dag_svg(tasks, completed, failed, skipped, per_task_details=None, reflection_log=None):
    """Horizontal left-to-right DAG. Each level = one column. Parallel tasks branch vertically."""
    if not tasks:
        return '<p style="color:#9ca3af;text-align:center;">No planning data available.</p>'

    completed = set(completed)
    failed    = set(failed)
    skipped   = set(skipped)
    details   = per_task_details or {}

    # per-task reflection summary  {task_id: (tier, verdict)}
    refl_by_task: dict = {}
    for entry in (reflection_log or []):
        tid = entry.get("task_id")
        if tid is not None:
            existing = refl_by_task.get(tid)
            tier = entry.get("tier", 1)
            if existing is None or tier > existing[0]:
                refl_by_task[tid] = (tier, entry.get("verdict", ""))

    levels = compute_dag_levels(tasks)   # list of lists; each inner list = tasks at that level

    # ── layout constants ─────────────────────────────────────────────────────
    NODE_W    = 200   # node width
    NODE_H    = 86    # node height
    COL_GAP   = 54    # horizontal gap between columns (space for arrows)
    ROW_GAP   = 28    # vertical gap between parallel rows within a column
    TOP_PAD   = 28    # space at top for column labels
    LEFT_PAD  = 10
    BOTTOM_PAD = 10

    n_cols   = len(levels)
    max_rows = max(len(lvl) for lvl in levels)

    # total SVG dimensions
    svg_w = LEFT_PAD + n_cols * NODE_W + (n_cols - 1) * COL_GAP + LEFT_PAD
    svg_h = TOP_PAD  + max_rows * NODE_H + (max_rows - 1) * ROW_GAP + BOTTOM_PAD

    # node centres {task_id: (cx, cy)}
    pos: dict = {}
    for col, lvl_tasks in enumerate(levels):
        n = len(lvl_tasks)
        # center this column's nodes vertically in the SVG content area
        col_h    = n * NODE_H + (n - 1) * ROW_GAP
        start_y  = TOP_PAD + (svg_h - TOP_PAD - BOTTOM_PAD - col_h) / 2
        col_cx   = LEFT_PAD + col * (NODE_W + COL_GAP) + NODE_W / 2
        for row, task in enumerate(lvl_tasks):
            cy = start_y + row * (NODE_H + ROW_GAP) + NODE_H / 2
            pos[task["task_id"]] = (col_cx, cy)

    # ── SVG open ─────────────────────────────────────────────────────────────
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {svg_w} {svg_h}" '
        f'style="width:100%;max-width:{int(svg_w)}px;display:block;margin:0 auto;">'
    ]

    # arrowhead marker
    parts.append(
        '<defs>'
        '<marker id="ah" viewBox="0 0 10 10" refX="9" refY="5"'
        ' markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
        '<path d="M 0 0 L 10 5 L 0 10 z" fill="#475569"/>'
        '</marker>'
        '</defs>'
    )

    # ── column background strips ──────────────────────────────────────────────
    for col, lvl_tasks in enumerate(levels):
        col_x = LEFT_PAD + col * (NODE_W + COL_GAP) - 6
        n_par = len(lvl_tasks)
        label = f"Step {col + 1}" + (f"  ∥ ×{n_par}" if n_par > 1 else "")
        bg    = "#192236" if col % 2 == 0 else "#131b2e"
        parts.append(
            f'<rect x="{col_x}" y="0" width="{NODE_W + 12}" height="{svg_h}" '
            f'fill="{bg}" rx="6" opacity="0.6"/>'
        )
        col_cx = LEFT_PAD + col * (NODE_W + COL_GAP) + NODE_W / 2
        parts.append(
            f'<text x="{col_cx}" y="18" text-anchor="middle" fill="#475569" '
            f'font-size="9" font-family="system-ui" font-weight="600">{_esc(label)}</text>'
        )

    # ── edges (cubic bezier, left→right) ─────────────────────────────────────
    for task in tasks:
        tid = task["task_id"]
        for dep_id in (task.get("depends_on") or []):
            if dep_id not in pos or tid not in pos:
                continue
            x1, y1 = pos[dep_id]
            x2, y2 = pos[tid]
            ex1 = x1 + NODE_W / 2   # right edge of source
            ex2 = x2 - NODE_W / 2   # left  edge of target
            cp  = (ex1 + ex2) / 2   # bezier control x
            parts.append(
                f'<path d="M {ex1:.1f} {y1:.1f} C {cp:.1f} {y1:.1f}, {cp:.1f} {y2:.1f}, {ex2:.1f} {y2:.1f}" '
                f'fill="none" stroke="#334155" stroke-width="1.5" marker-end="url(#ah)"/>'
            )
            # edge label at midpoint, slightly above the curve
            mx, my = (ex1 + ex2) / 2, (y1 + y2) / 2
            parts.append(
                f'<text x="{mx:.1f}" y="{my - 5:.1f}" text-anchor="middle" fill="#3d4f66" '
                f'font-size="8.5" font-family="system-ui">T{dep_id}→</text>'
            )

    # ── nodes ────────────────────────────────────────────────────────────────
    for task in tasks:
        tid    = task["task_id"]
        cx, cy = pos[tid]
        status = _task_status(tid, completed, failed, skipped)
        color  = _STATUS_COLOR[status]
        icon   = _STATUS_ICON[status]
        agent  = _AGENT_SHORT.get(task.get("agent_choose", ""), task.get("agent_choose", "?"))
        inp    = _esc((task.get("input") or "")[:42])

        det        = details.get(tid, {})
        error_type = det.get("error_type", "none") or "none"
        result_txt = _esc((det.get("result") or "")[:42])
        err_label  = _ERROR_LABEL.get(error_type, f"⚠ {error_type}")
        err_color  = _ERROR_COLOR.get(error_type, "#f59e0b") or color

        rx, ry = cx - NODE_W / 2, cy - NODE_H / 2

        # node rect
        parts.append(
            f'<rect x="{rx:.1f}" y="{ry:.1f}" width="{NODE_W}" height="{NODE_H}" rx="10" '
            f'fill="#1e293b" stroke="{color}" stroke-width="2"/>'
        )

        # L1 — "Task N · agent"
        parts.append(
            f'<text x="{cx:.1f}" y="{ry+16:.1f}" text-anchor="middle" fill="#f1f5f9" '
            f'font-size="12" font-weight="600" font-family="system-ui">'
            f'Task {tid} · {_esc(agent)}</text>'
        )
        # L2 — input snippet
        parts.append(
            f'<text x="{cx:.1f}" y="{ry+30:.1f}" text-anchor="middle" fill="#64748b" '
            f'font-size="9" font-family="system-ui">{inp}</text>'
        )
        # L3 — result or error
        if error_type != "none" and err_label:
            parts.append(
                f'<text x="{cx:.1f}" y="{ry+47:.1f}" text-anchor="middle" fill="{err_color}" '
                f'font-size="9" font-weight="600" font-family="system-ui">{_esc(err_label)}</text>'
            )
        elif result_txt:
            parts.append(
                f'<text x="{cx:.1f}" y="{ry+47:.1f}" text-anchor="middle" fill="#475569" '
                f'font-size="9" font-family="system-ui">{result_txt}</text>'
            )
        # L4 — status
        parts.append(
            f'<text x="{cx:.1f}" y="{ry+66:.1f}" text-anchor="middle" fill="{color}" '
            f'font-size="11" font-weight="700" font-family="system-ui">{icon} {status}</text>'
        )

        # reflection badge (top-right corner)
        if tid in refl_by_task:
            r_tier, r_verdict = refl_by_task[tid]
            r_color     = _REFL_VERDICT_COLOR.get(r_verdict, "#94a3b8")
            badge_label = f"T{r_tier} {r_verdict}"
            bw = 48
            bx = rx + NODE_W - bw - 3
            by = ry + 3
            parts.append(
                f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bw}" height="13" rx="4" '
                f'fill="{r_color}" opacity="0.18"/>'
            )
            parts.append(
                f'<text x="{bx + bw/2:.1f}" y="{by + 9.5:.1f}" text-anchor="middle" fill="{r_color}" '
                f'font-size="8" font-weight="700" font-family="system-ui">{_esc(badge_label)}</text>'
            )

    parts.append('</svg>')
    return "\n".join(parts)


# ── HTML template ────────────────────────────────────────────────────────────

# ── P1/P2 HTML builder helpers ───────────────────────────────────────────────

def _build_gantt_html(per_agent_timeline: list, total_s: float) -> str:
    """Pure-CSS horizontal Gantt chart showing per-agent execution windows."""
    if not per_agent_timeline or total_s <= 0:
        return '<p style="color:var(--dim);font-size:12px;">No timeline data available.</p>'

    rows_by_start = sorted(per_agent_timeline, key=lambda x: x["start_offset"])
    span = max(a["end_offset"] for a in rows_by_start) or total_s

    def pct(t): return f"{100.0 * t / span:.1f}%"

    # tick marks: 4 ticks
    ticks = [round(span * i / 4, 1) for i in range(5)]

    rows_html = ""
    for a in rows_by_start:
        left  = pct(a["start_offset"])
        width = pct(max(0.2, a["end_offset"] - a["start_offset"]))
        dur   = a["end_offset"] - a["start_offset"]
        rows_html += f'''<div class="gt-row">
  <div class="gt-label">{_esc(a["name"])}</div>
  <div class="gt-track">
    <div class="gt-bar" style="left:{left};width:{width};">
      <span class="gt-bar-val">{dur:.1f}s</span>
    </div>
  </div>
</div>'''

    tick_html = "".join(
        f'<span style="left:{pct(t)};transform:translateX(-50%)">{t}s</span>'
        for t in ticks
    )
    return f'''<div class="gantt">
{rows_html}
<div class="gt-axis">{tick_html}</div>
</div>'''


def _build_coverage_html(dag_tasks: list, per_task_details: dict,
                         dag_ok: list, dag_fail: list, dag_skip: list,
                         reflection_log: list) -> str:
    """Table showing query condition coverage per task."""
    if not dag_tasks:
        return '<p style="color:var(--dim);font-size:12px;">No task data available.</p>'

    ok_set   = set(dag_ok)
    fail_set = set(dag_fail)
    skip_set = set(dag_skip)

    # collect missing conditions from reflection log
    missing_by_task: dict = {}
    for entry in reflection_log:
        tid = entry.get("task_id")
        mc  = entry.get("missing_conditions") or []
        if tid is not None and mc:
            missing_by_task.setdefault(tid, []).extend(mc)

    rows = ""
    for task in dag_tasks:
        tid    = task.get("task_id")
        agent  = _AGENT_SHORT.get(task.get("agent_choose", ""), task.get("agent_choose", "?"))
        inp    = _esc((task.get("input") or "")[:80])
        det    = per_task_details.get(tid, {})
        etype  = (det.get("error_type") or "none")
        result = _esc((det.get("result") or "")[:60])
        missing = missing_by_task.get(tid, [])

        if tid in ok_set and etype == "none":
            icon, cls, status_txt = "✓", "green", "Covered"
        elif tid in ok_set and etype == "partial_found":
            icon, cls, status_txt = "◑", "amber", "Partial"
        elif tid in fail_set:
            icon, cls, status_txt = "✗", "red", f"Failed ({etype})"
        elif tid in skip_set:
            icon, cls, status_txt = "⊘", "amber", "Skipped"
        else:
            icon, cls, status_txt = "○", "dim", "Unknown"

        missing_html = ""
        if missing:
            items = "".join(f'<li>{_esc(c)}</li>' for c in missing)
            missing_html = f'<ul style="margin:4px 0 0 16px;color:var(--amber);font-size:11px;">{items}</ul>'

        rows += f'''<tr>
  <td style="text-align:center;font-size:16px;color:var(--{cls})">{icon}</td>
  <td style="color:var(--dim);font-size:11px;">T{tid} · {_esc(agent)}</td>
  <td style="font-size:12px;">{inp}{missing_html}</td>
  <td style="font-size:11px;color:var(--dim)">{result}</td>
  <td style="font-size:11px;color:var(--{cls});white-space:nowrap">{status_txt}</td>
</tr>'''

    covered = sum(1 for t in dag_tasks if t.get("task_id") in ok_set
                  and (per_task_details.get(t.get("task_id"), {}).get("error_type") or "none") == "none")
    total   = len(dag_tasks)
    pct_cov = round(100 * covered / total) if total else 0

    return f'''<div style="font-size:12px;color:var(--dim);margin-bottom:10px;">
  {covered}/{total} tasks fully covered &nbsp;·&nbsp; <strong style="color:{'var(--green)' if pct_cov>=80 else 'var(--amber)'}">{pct_cov}%</strong>
</div>
<table>
  <thead><tr>
    <th style="width:28px"></th>
    <th>Task</th>
    <th>Requirement / Input</th>
    <th>Result Preview</th>
    <th>Status</th>
  </tr></thead>
  <tbody>{rows}</tbody>
</table>'''


def _build_task_details_html(dag_tasks: list, per_task_details: dict,
                              dag_ok: list, dag_fail: list, dag_skip: list,
                              reflection_log: list,
                              per_agent_latency: list, per_agent_tokens: list,
                              per_agent_models: dict) -> str:
    """<details> collapsible block per task."""
    if not dag_tasks:
        return ""

    ok_set   = set(dag_ok)
    fail_set = set(dag_fail)
    skip_set = set(dag_skip)

    # index latency / tokens by agent name
    lat_by_agent = {a["name"]: a["duration_s"] for a in per_agent_latency}
    tok_by_agent = {a["name"]: a for a in per_agent_tokens}

    # reflection entries by task
    refl_by_task: dict = {}
    for entry in reflection_log:
        tid = entry.get("task_id")
        if tid is not None:
            refl_by_task.setdefault(tid, []).append(entry)

    from quick_eval_dashboard import LANGGRAPH_NODE_MAP
    # reverse map: agent_choose value → logical agent name
    rev_map = {v: k for k, v in LANGGRAPH_NODE_MAP.items()}

    blocks = ""
    for task in dag_tasks:
        tid    = task.get("task_id")
        agent_choose = task.get("agent_choose", "")
        agent_short  = _AGENT_SHORT.get(agent_choose, agent_choose)
        agent_label  = LANGGRAPH_NODE_MAP.get(agent_choose, agent_choose)
        det    = per_task_details.get(tid, {})
        etype  = (det.get("error_type") or "none")
        edetail = _esc(det.get("error_details") or "")
        result = _esc(det.get("result") or "—")
        inp    = _esc(task.get("input") or "")
        deps   = task.get("depends_on") or []

        if tid in ok_set and etype == "none":
            status_icon, status_cls = "✓", "green"
        elif tid in fail_set:
            status_icon, status_cls = "✗", "red"
        elif tid in skip_set:
            status_icon, status_cls = "⊘", "amber"
        else:
            status_icon, status_cls = "○", "dim"

        # latency + tokens for this agent
        dur   = lat_by_agent.get(agent_label, 0.0)
        t_ent = tok_by_agent.get(agent_label, {})
        tok_total = t_ent.get("total", 0)
        model_s = _shorten_model(per_agent_models.get(agent_label, ""))

        # reflection entries
        refl_html = ""
        for re in refl_by_task.get(tid, []):
            tier    = re.get("tier", 1)
            verdict = _esc(re.get("verdict", ""))
            diag    = _esc(re.get("diagnosis", "") or "")
            mc      = re.get("missing_conditions") or []
            mc_html = (", ".join(f'<code>{_esc(c)}</code>' for c in mc)) if mc else "—"
            reasoning = _esc((re.get("reasoning") or re.get("error_detail") or "")[:200])
            r_color = _REFL_VERDICT_COLOR.get(re.get("verdict",""), "#94a3b8")
            refl_html += f'''<div class="refl-entry">
  <span style="color:{r_color};font-weight:700">Tier {tier} · {verdict}</span>
  {f'· <span style="color:var(--amber)">{diag}</span>' if diag and diag != "none" else ""}
  <div style="margin-top:4px;font-size:11px;color:var(--dim)">
    Missing: {mc_html}<br>{reasoning}
  </div>
</div>'''

        dep_str = (", ".join(f"T{d}" for d in deps)) if deps else "none"

        # Decision chain visualization
        final_status = _task_status(tid, ok_set, fail_set, skip_set)
        chain_html = _build_decision_chain_html(tid, refl_by_task.get(tid, []), det, final_status)

        blocks += f'''<details class="task-detail">
  <summary>
    <span style="color:var(--{status_cls})">{status_icon}</span>
    Task {tid} · <strong>{_esc(agent_short)}</strong>
    <span class="td-meta">{dur:.2f}s &nbsp;·&nbsp; {tok_total:,} tokens &nbsp;·&nbsp; {_esc(model_s)} &nbsp;·&nbsp; deps: {dep_str}</span>
  </summary>
  <div class="td-body">
    <div class="td-row"><span class="td-key">Chain</span><div class="td-val">{chain_html}</div></div>
    <div class="td-row"><span class="td-key">Input</span><span class="td-val">{inp}</span></div>
    <div class="td-row"><span class="td-key">Result</span><span class="td-val">{result}</span></div>
    {f'<div class="td-row"><span class="td-key">Error</span><span class="td-val" style="color:var(--amber)">{edetail}</span></div>' if etype != "none" else ""}
    {f'<div class="td-row"><span class="td-key">Reflection</span><div class="td-val">{refl_html}</div></div>' if refl_html else ""}
  </div>
</details>'''

    return blocks


def _build_reflection_html(reflection_log: list) -> str:
    """Compact reflection decision table."""
    if not reflection_log:
        return '<p style="color:var(--dim);font-size:12px;">No reflection events recorded.</p>'

    from collections import Counter
    verdict_counts = Counter(e.get("verdict", "") for e in reflection_log)
    diag_counts    = Counter(e.get("diagnosis", "") for e in reflection_log
                             if e.get("diagnosis") and e.get("diagnosis") != "none")

    # summary pills
    pills = "".join(
        f'<span class="pill"><span class="pill-label">{_esc(v)}</span>{c}×</span>'
        for v, c in sorted(verdict_counts.items())
    )
    diag_pills = "".join(
        f'<span class="pill"><span class="pill-label">{_esc(d)}</span>{c}×</span>'
        for d, c in sorted(diag_counts.items())
    ) if diag_counts else '<span style="color:var(--dim);font-size:12px;">none</span>'

    rows = ""
    for e in reflection_log:
        tid     = e.get("task_id", "?")
        tier    = e.get("tier", 1)
        verdict = e.get("verdict", "")
        etype   = _esc(e.get("error_type") or e.get("error_detail") or "—")
        diag    = _esc(e.get("diagnosis") or "—")
        mc      = e.get("missing_conditions") or []
        mc_str  = _esc(", ".join(mc[:3])) if mc else "—"
        r_color = _REFL_VERDICT_COLOR.get(verdict, "#94a3b8")
        rows += f'''<tr>
  <td class="num">T{tid}</td>
  <td style="color:var(--dim)">Tier {tier}</td>
  <td style="color:{r_color};font-weight:600">{_esc(verdict)}</td>
  <td style="font-size:11px;color:var(--dim)">{etype}</td>
  <td style="font-size:11px;color:var(--amber)">{diag}</td>
  <td style="font-size:11px;color:var(--dim)">{mc_str}</td>
</tr>'''

    return f'''<div style="margin-bottom:12px;">
  <div style="font-size:11px;color:var(--dim);margin-bottom:6px;">Verdicts</div>
  <div class="pill-row">{pills}</div>
  <div style="font-size:11px;color:var(--dim);margin:8px 0 6px;">Diagnoses</div>
  <div class="pill-row">{diag_pills}</div>
</div>
<table>
  <thead><tr>
    <th class="num">Task</th><th>Tier</th><th>Verdict</th>
    <th>Error Type</th><th>Diagnosis</th><th>Missing Conditions</th>
  </tr></thead>
  <tbody>{rows}</tbody>
</table>'''


def _shorten_model(name: str) -> str:
    """Shorten model IDs for display, e.g. 'prisma_g_claude_haiku_4_5' -> 'claude-haiku-4.5'."""
    if not name:
        return "—"
    n = name.lower().replace("prisma_g_", "").replace("prisma_", "")
    n = n.replace("_", "-")
    # prettify version numbers: haiku-4-5 -> haiku-4.5
    import re
    n = re.sub(r"-(\d+)-(\d+)$", r"-\1.\2", n)
    return n


# ── NEW: Reflection-aware builder functions ─────────────────────────────────


def _build_reflection_flow_html(rf: dict) -> str:
    """Pure CSS 4-column flow diagram: Total → Tier1 → Tier2 → Resolution."""
    total = rf["total_tasks"]
    if total == 0:
        return '<p style="color:var(--dim);font-size:12px;">No tasks to display.</p>'

    # Tier 2 column only if triggered
    has_t2 = rf["t2_triggered"] > 0
    has_hitl = rf["hitl_triggered"]

    def _pill(label, count, color):
        if count == 0:
            return ""
        return (f'<div class="rf-pill" style="border-left:3px solid {color};">'
                f'<span class="rf-pill-label">{_esc(label)}</span>'
                f'<span class="rf-pill-count" style="color:{color}">{count}</span></div>')

    # Column 1: Total
    col1 = (f'<div class="rf-col"><div class="rf-col-title">Total</div>'
            f'<div class="rf-big" style="color:var(--accent)">{total}</div>'
            f'<div class="rf-sub">tasks planned</div></div>')

    # Column 2: Tier 1 Routing
    t1_pills = ""
    t1_pills += _pill("Accept", rf["t1_accept"], "#10b981")
    t1_pills += _pill("Skip", rf["t1_skip"], "#f59e0b")
    t1_pills += _pill("Escalate", rf["t1_escalate"], "#ef4444")
    t1_pills += _pill("→ Diagnosis", rf["t1_needs_diagnosis"], "#38bdf8")
    col2 = (f'<div class="rf-col"><div class="rf-col-title">Tier 1 · Heuristic</div>'
            f'{t1_pills}</div>')

    # Column 3: Tier 2 (conditional)
    col3 = ""
    if has_t2:
        t2_pills = ""
        t2_pills += _pill("Complete", rf["t2_complete"], "#10b981")
        t2_pills += _pill("Incomplete", rf["t2_incomplete"], "#f59e0b")
        t2_pills += _pill("Incorrect", rf["t2_incorrect"], "#ef4444")
        col3 = (f'<div class="rf-col"><div class="rf-col-title">Tier 2 · LLM Eval</div>'
                f'{t2_pills}</div>')

    # Column 4: Resolution
    final_ok = total - rf["not_recovered"]
    res_pills = ""
    res_pills += _pill("Completed", final_ok, "#10b981")
    if rf["not_recovered"] > 0:
        res_pills += _pill("Failed/Skipped", rf["not_recovered"], "#ef4444")
    if has_hitl:
        action_color = "#f59e0b" if rf["hitl_action"] == "supplement" else "#ef4444"
        res_pills += (f'<div class="rf-hitl-badge" style="border-color:{action_color}">'
                      f'HITL: {_esc(rf["hitl_action"] or "triggered")}</div>')
    col4 = (f'<div class="rf-col"><div class="rf-col-title">Resolution</div>'
            f'{res_pills}</div>')

    # Arrows between columns
    arrow = '<div class="rf-arrow">→</div>'
    cols = col1 + arrow + col2
    if col3:
        cols += arrow + col3
    cols += arrow + col4

    return f'<div class="rf-flow">{cols}</div>'


def _build_before_after_html(m: dict) -> str:
    """Before/After comparison panel for HITL scenarios."""
    n_attempts = m.get("n_attempts", 1)
    hitl_clar = m.get("hitl_clarification", "")
    refl = m.get("reflection_log", [])
    rf = m.get("refl_flow", {})
    first_tasks = m.get("first_attempt_tasks", {})
    first_dag = m.get("first_attempt_dag", {})

    # If no HITL and no significant reflection events, show simplified view
    if not rf.get("hitl_triggered") and rf.get("issues_found", 0) == 0:
        return (f'<div class="card" style="margin-bottom:20px;text-align:center;padding:28px;">'
                f'<span style="color:var(--green);font-size:16px;font-weight:700;">✓ All Tasks Passed</span>'
                f'<div style="color:var(--dim);font-size:12px;margin-top:6px;">'
                f'No reflection intervention needed</div></div>')

    # Collect failed/problematic tasks from reflection log
    problem_entries = [e for e in refl if e.get("verdict") not in ("accept", None, "")]
    per_task_details = m.get("per_task_details", {})

    # ── BEFORE column ──
    before_items = ""
    for entry in problem_entries:
        tid = entry.get("task_id", "?")
        tier = entry.get("tier", 1)
        verdict = entry.get("verdict", "")
        etype = entry.get("error_type", "")
        diag = entry.get("diagnosis", "")
        mc = entry.get("missing_conditions") or []
        reasoning = (entry.get("reasoning") or entry.get("error_detail") or "")[:200]
        v_color = _REFL_VERDICT_COLOR.get(verdict, "#94a3b8")

        # First attempt result (if available)
        fa = first_tasks.get(tid, {})
        fa_result = _esc((fa.get("result") or "")[:120])
        fa_error = fa.get("error_type", "none")

        before_items += f'''<div class="ba-task-box ba-before">
  <div class="ba-task-header">
    <span style="color:var(--red)">✗</span> Task {tid}
    <span class="ba-badge" style="background:{v_color}22;color:{v_color};">Tier {tier} · {_esc(verdict)}</span>
  </div>
  {f'<div class="ba-detail"><span class="ba-key">Error:</span> {_esc(etype)}</div>' if etype and etype != "none" else ""}
  {f'<div class="ba-detail"><span class="ba-key">Diagnosis:</span> <span style="color:var(--amber)">{_esc(diag)}</span></div>' if diag and diag != "none" else ""}
  {f'<div class="ba-detail"><span class="ba-key">Missing:</span> {", ".join(_esc(c) for c in mc[:3])}</div>' if mc else ""}
  {f'<div class="ba-detail"><span class="ba-key">Result:</span> <span style="color:var(--dim)">{fa_result}</span></div>' if fa_result else ""}
  {f'<div class="ba-reasoning">{_esc(reasoning)}</div>' if reasoning else ""}
</div>'''

    # First attempt stats
    fa_dag = first_dag
    fa_ok_count = len(fa_dag.get("ok", []))
    fa_fail_count = len(fa_dag.get("fail", []))
    fa_total = len(fa_dag.get("tasks", []))
    before_stats = ""
    if fa_total > 0:
        before_stats = (f'<div class="ba-stats">'
                        f'<span style="color:var(--green)">{fa_ok_count} ok</span> · '
                        f'<span style="color:var(--red)">{fa_fail_count} failed</span> · '
                        f'{fa_total} total</div>')

    # ── AFTER column ──
    after_items = ""

    # HITL intervention badge
    hitl_badge = ""
    if hitl_clar:
        action = rf.get("hitl_action", "")
        action_color = "#f59e0b" if action == "supplement" else "#ef4444"
        hitl_badge = f'''<div class="ba-hitl-box">
  <div class="ba-hitl-header" style="color:{action_color}">HITL: {_esc(action.upper() or "INTERVENTION")}</div>
  <div class="ba-hitl-text">"{_esc(hitl_clar[:300])}"</div>
</div>'''

    # Show recovered/new tasks from final state
    dag_ok_set = set(m.get("dag_ok", []))
    for task in m.get("dag_tasks", []):
        tid = task.get("task_id")
        # Only show tasks that were involved in reflection or are new (post-replan)
        was_problem = tid in {e.get("task_id") for e in problem_entries}
        is_new = tid not in first_tasks and n_attempts > 1 and first_tasks
        if not was_problem and not is_new:
            continue

        det = per_task_details.get(tid, {})
        status = "completed" if tid in dag_ok_set else "failed"
        s_icon = "✓" if status == "completed" else "✗"
        s_color = "var(--green)" if status == "completed" else "var(--red)"
        agent = _AGENT_SHORT.get(task.get("agent_choose", ""), task.get("agent_choose", "?"))
        result_preview = _esc((det.get("result") or "")[:120])
        inp = _esc((task.get("input") or "")[:100])
        tag = '<span class="ba-new-tag">NEW</span>' if is_new else '<span class="ba-recov-tag">RECOVERED</span>' if status == "completed" else ''

        after_items += f'''<div class="ba-task-box ba-after">
  <div class="ba-task-header">
    <span style="color:{s_color}">{s_icon}</span> Task {tid} · {_esc(agent)} {tag}
  </div>
  <div class="ba-detail"><span class="ba-key">Input:</span> {inp}</div>
  {f'<div class="ba-detail"><span class="ba-key">Result:</span> <span style="color:var(--dim)">{result_preview}</span></div>' if result_preview else ""}
</div>'''

    # After stats
    final_ok = len(m.get("dag_ok", []))
    final_fail = len(m.get("dag_fail", []))
    final_total = len(m.get("dag_tasks", []))
    after_stats = (f'<div class="ba-stats">'
                   f'<span style="color:var(--green)">{final_ok} ok</span> · '
                   f'<span style="color:var(--red)">{final_fail} failed</span> · '
                   f'{final_total} total</div>')

    return f'''<div class="grid grid-2" style="margin-bottom:20px;">
  <div class="card">
    <div class="card-title" style="color:var(--red);">Before Reflection {f"(Attempt 1)" if n_attempts > 1 else ""}</div>
    {before_items or '<p style="color:var(--dim);font-size:12px;">No issues detected in initial attempt.</p>'}
    {before_stats}
  </div>
  <div class="card">
    <div class="card-title" style="color:var(--green);">After Reflection {f"(Attempt {n_attempts})" if n_attempts > 1 else "(Final)"}</div>
    {hitl_badge}
    {after_items or '<p style="color:var(--dim);font-size:12px;">No task changes after reflection.</p>'}
    {after_stats}
  </div>
</div>'''


def _build_decision_chain_html(tid, refl_entries, task_detail, final_status):
    """Horizontal pipeline: Worker → Tier1 → [Tier2] → [HITL] → Resolution."""
    if not refl_entries:
        # No reflection — simple pass-through
        return (f'<div class="dc-chain">'
                f'<span class="dc-step dc-green">Worker</span>'
                f'<span class="dc-arrow">→</span>'
                f'<span class="dc-step dc-green">T1 Accept</span>'
                f'<span class="dc-arrow">→</span>'
                f'<span class="dc-step dc-green">✓</span></div>')

    steps = []
    etype = (task_detail.get("error_type") or "none")

    # Step 1: Worker return
    if etype == "none":
        steps.append(('<span class="dc-step dc-green">Worker ✓</span>', ""))
    else:
        steps.append((f'<span class="dc-step dc-red">Worker: {_esc(etype)}</span>', ""))

    # Process reflection entries for this task
    for entry in sorted(refl_entries, key=lambda e: e.get("tier", 1)):
        tier = entry.get("tier", 1)
        verdict = entry.get("verdict", "")
        diag = entry.get("diagnosis", "")
        v_color_cls = "dc-green" if verdict == "accept" else ("dc-blue" if verdict in ("supplement", "replan") else ("dc-amber" if verdict == "skip" else "dc-red"))

        if tier == 2 or "tier2" in str(entry.get("error_type", "")):
            label = f"T2: {verdict}"
            if diag and diag != "none":
                label += f" ({diag})"
            steps.append((f'<span class="dc-step {v_color_cls}">{_esc(label)}</span>', ""))
        else:
            steps.append((f'<span class="dc-step {v_color_cls}">T1: {_esc(verdict)}</span>', ""))

    # Final resolution
    if final_status == "completed":
        steps.append(('<span class="dc-step dc-green">✓ Completed</span>', ""))
    elif final_status == "failed":
        steps.append(('<span class="dc-step dc-red">✗ Failed</span>', ""))
    elif final_status == "skipped":
        steps.append(('<span class="dc-step dc-amber">⊘ Skipped</span>', ""))

    chain = '<span class="dc-arrow">→</span>'.join(s[0] for s in steps)
    return f'<div class="dc-chain">{chain}</div>'


def _build_effectiveness_html(m: dict) -> str:
    """2x2 grid: Error Interception + Reflection Cost + Diagnosis Distribution + Verdict Chart."""
    rf = m.get("refl_flow", {})
    t2tok = m.get("tier2_tokens", {})
    t2lat = m.get("tier2_latency", 0.0)
    tok = m["tokens"]
    total_s = m["latency_s"]
    refl = m.get("reflection_log", [])

    # ── Card 1: Error Interception ──
    issues = rf.get("issues_found", 0)
    recovered = rf.get("recovered", 0)
    total_t = rf.get("total_tasks", 0)
    interception_pct = round(100 * issues / total_t) if total_t else 0
    recovery_pct = round(100 * recovered / issues) if issues else 0

    # Count downstream tasks protected by reflection
    dag_tasks = m.get("dag_tasks", [])
    problem_tids = {e.get("task_id") for e in refl if e.get("verdict") not in ("accept", None, "")}
    downstream_protected = 0
    for task in dag_tasks:
        deps = set(task.get("depends_on") or [])
        if deps & problem_tids:
            downstream_protected += 1

    card1 = f'''<div class="card">
  <div class="card-title">Error Interception</div>
  <div class="eff-stat"><span class="eff-label">Tasks Checked</span><span class="eff-val">{total_t}</span></div>
  <div class="eff-stat"><span class="eff-label">Issues Found</span><span class="eff-val" style="color:{'var(--amber)' if issues > 0 else 'var(--green)'}">{issues} ({interception_pct}%)</span></div>
  <div class="eff-stat"><span class="eff-label">Recovered</span><span class="eff-val" style="color:var(--green)">{recovered}</span></div>
  <div class="eff-stat"><span class="eff-label">Not Recovered</span><span class="eff-val" style="color:{'var(--red)' if rf.get("not_recovered", 0) > 0 else 'inherit'}">{rf.get("not_recovered", 0)}</span></div>
  <div class="eff-stat"><span class="eff-label">Downstream Protected</span><span class="eff-val">{downstream_protected} tasks</span></div>
</div>'''

    # ── Card 2: Reflection Cost ──
    t2_total = t2tok.get("total", 0)
    t2_pct_tok = round(100 * t2_total / tok["total"]) if tok["total"] else 0
    t2_pct_lat = round(100 * t2lat / total_s) if total_s else 0

    card2 = f'''<div class="card">
  <div class="card-title">Reflection Cost</div>
  <div class="eff-stat"><span class="eff-label">Tier 2 Tokens</span><span class="eff-val">{t2tok.get("input",0):,} in / {t2tok.get("output",0):,} out</span></div>
  <div class="eff-stat"><span class="eff-label">Token Share</span><span class="eff-val">{t2_pct_tok}% of total</span></div>
  <div class="eff-stat"><span class="eff-label">Tier 2 Latency</span><span class="eff-val">{t2lat:.1f}s ({t2_pct_lat}%)</span></div>
  {f'<div class="eff-stat"><span class="eff-label">Replan Overhead</span><span class="eff-val">{m["n_attempts"]-1} extra attempt(s)</span></div>' if m.get("n_attempts", 1) > 1 else ""}
</div>'''

    # ── Card 3: Diagnosis Distribution ──
    from collections import Counter
    diag_counts = Counter(e.get("diagnosis", "") for e in refl
                          if e.get("diagnosis") and e.get("diagnosis") != "none")
    if diag_counts:
        max_d = max(diag_counts.values())
        diag_bars = ""
        for d, c in sorted(diag_counts.items(), key=lambda x: -x[1]):
            pct = round(100 * c / max_d)
            diag_bars += (f'<div class="eff-bar-row">'
                          f'<span class="eff-bar-label">{_esc(d)}</span>'
                          f'<div class="eff-bar-track"><div class="eff-bar-fill" style="width:{pct}%;background:var(--amber);"></div></div>'
                          f'<span class="eff-bar-val">{c}</span></div>')
        card3 = f'''<div class="card">
  <div class="card-title">Diagnosis Distribution</div>
  {diag_bars}
</div>'''
    else:
        card3 = f'''<div class="card">
  <div class="card-title">Diagnosis Distribution</div>
  <p style="color:var(--dim);font-size:12px;">No Tier 2 diagnoses recorded.</p>
</div>'''

    # ── Card 4: Verdict Distribution ──
    verdict_counts = Counter(e.get("verdict", "") for e in refl if e.get("verdict"))
    verdict_colors = {"accept": "#10b981", "skip": "#f59e0b", "escalate": "#ef4444",
                      "supplement": "#f59e0b", "replan": "#ef4444"}
    total_v = sum(verdict_counts.values()) or 1
    verdict_bars = ""
    for v, c in sorted(verdict_counts.items(), key=lambda x: -x[1]):
        pct = round(100 * c / total_v)
        color = verdict_colors.get(v, "#94a3b8")
        verdict_bars += (f'<div class="eff-bar-row">'
                         f'<span class="eff-bar-label">{_esc(v)}</span>'
                         f'<div class="eff-bar-track"><div class="eff-bar-fill" style="width:{pct}%;background:{color};"></div></div>'
                         f'<span class="eff-bar-val">{c}</span></div>')
    card4 = f'''<div class="card">
  <div class="card-title">Verdict Distribution</div>
  {verdict_bars if verdict_bars else '<p style="color:var(--dim);font-size:12px;">No reflection verdicts.</p>'}
</div>'''

    return f'''<div class="grid grid-2" style="margin-bottom:20px;">
  {card1}{card2}
</div>
<div class="grid grid-2" style="margin-bottom:20px;">
  {card3}{card4}
</div>'''


def build_html(m: dict) -> str:
    tok     = m["tokens"]
    trav    = m["traversal"]
    err     = m["errors"]
    models  = m.get("per_agent_models", {})
    refl    = m.get("reflection_log", [])
    dag_svg = _build_dag_svg(m["dag_tasks"], m["dag_ok"], m["dag_fail"], m["dag_skip"],
                             m.get("per_task_details", {}), refl)

    # ── Token bar chart (stacked: input dark + output light) ──
    max_tok = max((a["total"] for a in m["per_agent_tokens"]), default=1)
    tok_bars = ""
    for a in sorted(m["per_agent_tokens"], key=lambda x: -x["total"]):
        in_pct  = (100 * a["input"]  / max_tok) if max_tok else 0
        out_pct = (100 * a["output"] / max_tok) if max_tok else 0
        tok_bars += f'''<div class="bar-row">
          <div class="bar-label">{_esc(a["name"])}</div>
          <div class="bar-track">
            <div class="bar-seg" style="width:{in_pct:.1f}%;background:#10b981;"></div><div class="bar-seg" style="width:{out_pct:.1f}%;background:#6ee7b7;"></div>
          </div>
          <div class="bar-val">{a["total"]:,}</div>
        </div>'''

    # ── Token donut (input vs output) ──
    in_ratio = (100 * tok["input"] / tok["total"]) if tok["total"] else 0
    out_ratio = 100 - in_ratio

    # ── Token table rows ──
    tok_rows = ""
    for a in m["per_agent_tokens"]:
        pct = (100 * a["total"] / tok["total"]) if tok["total"] else 0
        model_short = _shorten_model(models.get(a["name"], ""))
        tok_rows += f'''<tr>
            <td>{_esc(a["name"])}</td>
            <td class="model-cell">{_esc(model_short)}</td>
            <td class="num">{a["input"]:,}</td>
            <td class="num">{a["output"]:,}</td>
            <td class="num bold">{a["total"]:,}</td>
            <td class="num">{pct:.1f}%</td>
        </tr>'''
    tok_rows += f'''<tr class="total-row">
        <td>Total</td>
        <td class="model-cell"></td>
        <td class="num">{tok["input"]:,}</td>
        <td class="num">{tok["output"]:,}</td>
        <td class="num bold">{tok["total"]:,}</td>
        <td class="num">100%</td>
    </tr>'''

    # ── Latency bar chart ──
    max_lat = max((a["duration_s"] for a in m["per_agent_latency"]), default=1)
    lat_bars = ""
    for a in sorted(m["per_agent_latency"], key=lambda x: -x["duration_s"]):
        pct = (100 * a["duration_s"] / max_lat) if max_lat else 0
        lat_bars += f'''<div class="bar-row">
          <div class="bar-label">{_esc(a["name"])}</div>
          <div class="bar-track">
            <div class="bar-seg" style="width:{pct:.1f}%;background:#f59e0b;"></div>
          </div>
          <div class="bar-val">{a["duration_s"]:.2f}s</div>
        </div>'''

    # ── Latency table rows ──
    lat_rows = ""
    for a in sorted(m["per_agent_latency"], key=lambda x: -x["duration_s"]):
        pct = (100 * a["duration_s"] / max_lat) if max_lat else 0
        model_short = _shorten_model(models.get(a["name"], ""))
        lat_rows += f'''<tr>
            <td>{_esc(a["name"])}</td>
            <td class="model-cell">{_esc(model_short)}</td>
            <td class="num">{a["duration_s"]:.2f}s</td>
            <td class="num">{pct:.0f}%</td>
        </tr>'''

    # ── Model pills ──
    model_pills = ""
    model_entries = m.get("model_config_entries", []) or []
    for entry in model_entries:
        model_label = entry.get("name", "")
        model_id = entry.get("model", "")
        if model_label and model_id:
            short = _shorten_model(model_id)
            model_pills += f'<span class="pill"><span class="pill-label">{_esc(model_label)}</span> {_esc(short)}</span>'

    if not model_pills:
        for agent_name, model_id in sorted(models.items()):
            short = _shorten_model(model_id)
            model_pills += f'<span class="pill"><span class="pill-label">{_esc(agent_name)}</span> {_esc(short)}</span>'

    # P1/P2 sections
    gantt_html    = _build_gantt_html(m.get("per_agent_timeline", []), m["latency_s"])
    coverage_html = _build_coverage_html(
        m["dag_tasks"], m.get("per_task_details", {}),
        m["dag_ok"], m["dag_fail"], m["dag_skip"], refl)
    task_details_html = _build_task_details_html(
        m["dag_tasks"], m.get("per_task_details", {}),
        m["dag_ok"], m["dag_fail"], m["dag_skip"], refl,
        m["per_agent_latency"], m["per_agent_tokens"], models)
    reflection_html = _build_reflection_html(refl)

    # NEW: Reflection-aware sections
    rf = m.get("refl_flow", {})
    refl_flow_html = _build_reflection_flow_html(rf)
    before_after_html = _build_before_after_html(m)
    effectiveness_html = _build_effectiveness_html(m)

    # Reflection KPI calculations
    issues_found = rf.get("issues_found", 0)
    recovered = rf.get("recovered", 0)
    interception_pct = round(100 * issues_found / rf.get("total_tasks", 1)) if rf.get("total_tasks") else 0
    recovery_pct = round(100 * recovered / issues_found) if issues_found else 0
    hitl_count = max(0, m.get("n_attempts", 1) - 1)
    interception_cls = "green" if issues_found == 0 else ("amber" if interception_pct < 50 else "red")
    recovery_cls = "green" if recovery_pct >= 80 else ("amber" if recovery_pct >= 50 else "red")
    hitl_cls = "green" if hitl_count == 0 else ("amber" if hitl_count == 1 else "red")

    # completeness colour
    comp_pct = trav["pct"]
    comp_cls = "green" if comp_pct >= 80 else ("amber" if comp_pct >= 50 else "red")
    err_rate = err["rate"]
    err_cls  = "green" if err_rate < 20 else ("amber" if err_rate < 50 else "red")

    return f'''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>Evaluation Dashboard — Axis PIA</title>
<style>
  :root {{
    --bg: #0f172a; --card: #1e293b; --border: #334155;
    --text: #f1f5f9; --dim: #94a3b8; --accent: #38bdf8;
    --green: #10b981; --amber: #f59e0b; --red: #ef4444;
  }}
  * {{ margin:0; padding:0; box-sizing:border-box; }}
  body {{ background:var(--bg); color:var(--text); font-family:'Inter',system-ui,sans-serif; padding:24px; line-height:1.5; }}
  h1 {{ font-size:22px; font-weight:700; letter-spacing:-.5px; text-align:center; margin-bottom:4px; }}
  .subtitle {{ text-align:center; color:var(--dim); font-size:13px; margin-bottom:28px; }}
  .grid {{ display:grid; gap:20px; }}
  .grid-2 {{ grid-template-columns:1fr 1fr; }}
  .grid-4 {{ grid-template-columns:repeat(4,1fr); }}
  @media(max-width:900px) {{ .grid-2,.grid-4 {{ grid-template-columns:1fr; }} }}
  .card {{ background:var(--card); border:1px solid var(--border); border-radius:14px; padding:20px; }}
  .card-title {{ font-size:12px; text-transform:uppercase; letter-spacing:1px; color:var(--dim); margin-bottom:12px; font-weight:600; }}
  .kpi {{ text-align:center; padding:18px 12px; }}
  .kpi .value {{ font-size:28px; font-weight:700; color:var(--accent); }}
  .kpi .label {{ font-size:11px; color:var(--dim); margin-top:4px; text-transform:uppercase; letter-spacing:.5px; }}
  .kpi .kpi-detail {{ font-size:12px; color:var(--dim); margin-top:2px; }}
  .kpi .value.green {{ color:var(--green); }}
  .kpi .value.amber {{ color:var(--amber); }}
  .kpi .value.red {{ color:var(--red); }}
  table {{ width:100%; border-collapse:collapse; font-size:13px; }}
  th {{ color:var(--dim); font-weight:500; padding:6px 8px; border-bottom:1px solid var(--border); font-size:11px; text-transform:uppercase; letter-spacing:.5px; }}
  th {{ text-align:left; }}
  th.num {{ text-align:right; }}
  td {{ padding:7px 8px; border-bottom:1px solid #1e293b; }}
  .num {{ text-align:right; font-variant-numeric:tabular-nums; min-width:64px; }}
  .model-cell {{ font-size:11px; color:var(--dim); max-width:120px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }}
  .bold {{ font-weight:600; }}
  .total-row td {{ border-top:2px solid var(--border); font-weight:600; }}
  .bar-bg {{ background:#0f172a; border-radius:6px; height:8px; overflow:hidden; min-width:80px; }}
  .bar-fill {{ background:var(--green); height:100%; border-radius:6px; transition:width .4s; }}
  .bar-fill.lat {{ background:var(--amber); }}
  /* bar chart */
  .bar-chart {{ display:flex; flex-direction:column; gap:8px; margin-bottom:16px; }}
  .bar-row {{ display:flex; align-items:center; gap:10px; }}
  .bar-row .bar-label {{ width:120px; font-size:12px; color:var(--dim); text-align:right; flex-shrink:0; }}
  .bar-row .bar-track {{ flex:1; height:22px; background:var(--bg); border-radius:6px; overflow:hidden; display:flex; }}
  .bar-row .bar-seg {{ height:100%; }}
  .bar-row .bar-val {{ font-size:11px; color:var(--dim); width:60px; text-align:right; flex-shrink:0; font-variant-numeric:tabular-nums; }}
  .bar-legend {{ display:flex; gap:16px; margin-top:8px; font-size:11px; color:var(--dim); }}
  .bar-legend span::before {{ content:""; display:inline-block; width:10px; height:10px; border-radius:2px; margin-right:4px; vertical-align:middle; }}
  .bar-legend .leg-in::before {{ background:#10b981; }}
  .bar-legend .leg-out::before {{ background:#6ee7b7; }}
  /* pills */
  .pill-row {{ display:flex; flex-wrap:wrap; gap:8px; }}
  .pill {{ background:var(--bg); border:1px solid var(--border); border-radius:8px; padding:6px 12px; font-size:12px; color:var(--text); }}
  .pill .pill-label {{ color:var(--dim); margin-right:6px; }}
  .query-box {{ background:#0f172a; border-radius:10px; padding:14px 16px; font-size:13px; color:var(--dim); margin-bottom:10px; word-break:break-word; }}
  .query-box strong {{ color:var(--text); }}
  .ring-chart {{ position:relative; display:inline-flex; align-items:center; justify-content:center; }}
  .ring-chart svg {{ transform:rotate(-90deg); }}
  .ring-label {{ position:absolute; font-size:18px; font-weight:700; }}
  .stat-row {{ display:flex; justify-content:space-between; padding:6px 0; border-bottom:1px solid var(--border); font-size:13px; }}
  .stat-row:last-child {{ border:none; }}
  .stat-row .label {{ color:var(--dim); }}
  .stat-row .val {{ font-weight:600; font-variant-numeric:tabular-nums; }}
  .dag-container {{ overflow-x:auto; padding:8px 0; }}
  .dag-container svg {{ min-height:120px; }}
  /* ── Gantt ── */
  .gantt {{ font-size:12px; }}
  .gt-row {{ display:flex; align-items:center; gap:10px; margin-bottom:8px; }}
  .gt-label {{ width:130px; text-align:right; font-size:12px; color:var(--dim); flex-shrink:0; }}
  .gt-track {{ flex:1; height:24px; background:var(--bg); border-radius:6px; position:relative; overflow:visible; }}
  .gt-bar {{ position:absolute; top:2px; height:20px; background:linear-gradient(90deg,#38bdf8,#0ea5e9);
             border-radius:4px; display:flex; align-items:center; padding:0 6px; min-width:4px; }}
  .gt-bar-val {{ font-size:10px; color:#fff; white-space:nowrap; overflow:hidden; }}
  .gt-axis {{ position:relative; height:18px; margin-left:140px; font-size:10px; color:var(--dim); }}
  .gt-axis span {{ position:absolute; }}
  /* ── Task Details ── */
  details.task-detail {{ border:1px solid var(--border); border-radius:10px; margin-bottom:8px; overflow:hidden; }}
  details.task-detail summary {{ padding:10px 16px; cursor:pointer; display:flex; align-items:center;
    gap:8px; font-size:13px; background:var(--card); list-style:none; user-select:none; }}
  details.task-detail summary::-webkit-details-marker {{ display:none; }}
  details.task-detail summary::before {{ content:"▸"; color:var(--dim); flex-shrink:0; transition:transform .2s; }}
  details.task-detail[open] summary::before {{ transform:rotate(90deg); }}
  .td-meta {{ margin-left:auto; font-size:11px; color:var(--dim); font-weight:400; }}
  .td-body {{ padding:12px 16px; background:#0d1627; display:flex; flex-direction:column; gap:8px; }}
  .td-row {{ display:flex; gap:12px; font-size:12px; }}
  .td-key {{ width:72px; flex-shrink:0; color:var(--dim); font-weight:600; padding-top:2px; }}
  .td-val {{ flex:1; color:var(--text); word-break:break-word; }}
  .refl-entry {{ background:var(--card); border-radius:8px; padding:8px 12px; font-size:12px;
                  margin-bottom:6px; border-left:3px solid var(--border); }}
  /* ── Reflection Flow Diagram ── */
  .rf-flow {{ display:flex; align-items:stretch; gap:0; overflow-x:auto; padding:8px 0; }}
  .rf-col {{ flex:1; min-width:120px; background:var(--bg); border-radius:10px; padding:14px 12px; display:flex; flex-direction:column; gap:6px; }}
  .rf-col-title {{ font-size:10px; text-transform:uppercase; letter-spacing:1px; color:var(--dim); font-weight:700; margin-bottom:4px; }}
  .rf-big {{ font-size:28px; font-weight:700; }}
  .rf-sub {{ font-size:11px; color:var(--dim); }}
  .rf-pill {{ display:flex; justify-content:space-between; align-items:center; padding:5px 10px; background:var(--card); border-radius:6px; font-size:12px; }}
  .rf-pill-label {{ color:var(--dim); }}
  .rf-pill-count {{ font-weight:700; font-variant-numeric:tabular-nums; }}
  .rf-arrow {{ display:flex; align-items:center; padding:0 6px; color:var(--border); font-size:20px; font-weight:700; flex-shrink:0; }}
  .rf-hitl-badge {{ margin-top:6px; padding:6px 10px; border:2px solid; border-radius:8px; font-size:11px; font-weight:700; text-align:center; }}
  /* ── Before/After Panel ── */
  .ba-task-box {{ background:var(--bg); border-radius:8px; padding:10px 12px; margin-bottom:8px; }}
  .ba-before {{ border-left:3px solid var(--red); }}
  .ba-after {{ border-left:3px solid var(--green); }}
  .ba-task-header {{ font-size:13px; font-weight:600; margin-bottom:6px; display:flex; align-items:center; gap:8px; }}
  .ba-badge {{ font-size:10px; padding:2px 8px; border-radius:4px; font-weight:700; }}
  .ba-detail {{ font-size:12px; color:var(--text); margin-bottom:3px; }}
  .ba-key {{ color:var(--dim); font-weight:600; margin-right:4px; }}
  .ba-reasoning {{ font-size:11px; color:var(--dim); margin-top:4px; font-style:italic; }}
  .ba-stats {{ margin-top:10px; font-size:12px; color:var(--dim); padding-top:8px; border-top:1px solid var(--border); }}
  .ba-new-tag {{ font-size:9px; padding:1px 6px; background:#38bdf822; color:var(--accent); border-radius:3px; font-weight:700; }}
  .ba-recov-tag {{ font-size:9px; padding:1px 6px; background:#10b98122; color:var(--green); border-radius:3px; font-weight:700; }}
  .ba-hitl-box {{ background:var(--bg); border:2px solid var(--amber); border-radius:8px; padding:10px 14px; margin-bottom:10px; }}
  .ba-hitl-header {{ font-size:13px; font-weight:700; margin-bottom:4px; }}
  .ba-hitl-text {{ font-size:12px; color:var(--dim); font-style:italic; }}
  /* ── Decision Chain ── */
  .dc-chain {{ display:flex; align-items:center; gap:4px; flex-wrap:wrap; margin:6px 0; }}
  .dc-step {{ font-size:11px; padding:3px 8px; border-radius:5px; font-weight:600; white-space:nowrap; }}
  .dc-arrow {{ color:var(--dim); font-size:12px; }}
  .dc-green {{ background:#10b98118; color:#10b981; }}
  .dc-amber {{ background:#f59e0b18; color:#f59e0b; }}
  .dc-red {{ background:#ef444418; color:#ef4444; }}
  .dc-blue {{ background:#38bdf818; color:#38bdf8; }}
  /* ── Effectiveness Metrics ── */
  .eff-stat {{ display:flex; justify-content:space-between; padding:5px 0; border-bottom:1px solid var(--border); font-size:12px; }}
  .eff-stat:last-child {{ border:none; }}
  .eff-label {{ color:var(--dim); }}
  .eff-val {{ font-weight:600; font-variant-numeric:tabular-nums; }}
  .eff-bar-row {{ display:flex; align-items:center; gap:8px; margin-bottom:6px; }}
  .eff-bar-label {{ width:140px; font-size:11px; color:var(--dim); text-align:right; flex-shrink:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }}
  .eff-bar-track {{ flex:1; height:16px; background:var(--bg); border-radius:4px; overflow:hidden; }}
  .eff-bar-fill {{ height:100%; border-radius:4px; }}
  .eff-bar-val {{ font-size:11px; color:var(--dim); width:24px; text-align:right; flex-shrink:0; }}
  /* ── KPI 6-column ── */
  .grid-6 {{ grid-template-columns:repeat(6,1fr); }}
  @media(max-width:1100px) {{ .grid-6 {{ grid-template-columns:repeat(3,1fr); }} }}
  @media(max-width:600px) {{ .grid-6 {{ grid-template-columns:1fr 1fr; }} }}
  /* ── Section Header ── */
  .section-header {{ font-size:14px; font-weight:700; color:var(--accent); margin:24px 0 12px; padding-left:4px; letter-spacing:-.3px; }}
</style>
</head>
<body>

<h1>Evaluation Dashboard</h1>
<p class="subtitle">Trace {_esc(m["trace_id"][:16])}… &nbsp;|&nbsp; {_esc(m["timestamp"])}</p>

<!-- ① KPI Summary (6 cards) -->
<div class="grid grid-6" style="margin-bottom:20px;">
  <div class="card kpi">
    <div class="value">{m["latency_s"]:.1f}s</div>
    <div class="label">End-to-End Latency</div>
  </div>
  <div class="card kpi">
    <div class="value">{tok["total"]:,}</div>
    <div class="label">Total Tokens</div>
    <div class="kpi-detail">in {tok["input"]:,} / out {tok["output"]:,}</div>
  </div>
  <div class="card kpi">
    <div class="value {comp_cls}">{comp_pct:.0f}%</div>
    <div class="label">Task Completion</div>
  </div>
  <div class="card kpi">
    <div class="value {interception_cls}">{issues_found}</div>
    <div class="label">Issues Intercepted</div>
    <div class="kpi-detail">{interception_pct}% of tasks</div>
  </div>
  <div class="card kpi">
    <div class="value {recovery_cls}">{'—' if issues_found == 0 else f'{recovery_pct}%'}</div>
    <div class="label">Recovery Rate</div>
    <div class="kpi-detail">{recovered}/{issues_found} recovered</div>
  </div>
  <div class="card kpi">
    <div class="value {hitl_cls}">{'None' if hitl_count == 0 else hitl_count}</div>
    <div class="label">HITL Interventions</div>
  </div>
</div>

<!-- ② Query & Resolution Story -->
<div class="card" style="margin-bottom:20px;">
  <div class="card-title">Query & Resolution</div>
  <div class="query-box"><strong>Q:</strong> {_esc(m["query"] or "—")}</div>
  {'<div class="query-box" style="border-left:3px solid var(--amber);padding-left:14px;"><strong style="color:var(--amber);">HITL Clarification:</strong> ' + _esc(m["hitl_clarification"]) + '</div>' if m.get("hitl_clarification") else ''}
  <div class="query-box"><strong>A:</strong> {_esc((m["answer"] or "—")[:500])}</div>
  {'<div style="font-size:11px;color:var(--dim);margin-top:6px;">Session: <strong>' + str(m["n_attempts"]) + ' attempt(s)</strong> (traces merged)</div>' if m.get("n_attempts", 1) > 1 else ''}
</div>

<!-- ③ Reflection Flow Diagram -->
<div class="section-header">Reflection Analysis</div>
<div class="card" style="margin-bottom:20px;">
  <div class="card-title">Reflection Decision Flow</div>
  {refl_flow_html}
</div>

<!-- ④⑤ Before/After Comparison -->
{before_after_html}

<!-- ⑥ Task Execution Plan (DAG) -->
<div class="section-header">Execution Details</div>
<div class="card" style="margin-bottom:20px;">
  <div class="card-title">Task Execution Plan (DAG)</div>
  <div class="dag-container">{dag_svg}</div>
</div>

<!-- Task Details (collapsible with decision chains) -->
<div class="card" style="margin-bottom:20px;">
  <div class="card-title">Task Execution Details</div>
  {task_details_html}
</div>

<!-- ⑦ Reflection Effectiveness Metrics -->
{effectiveness_html}

<!-- Answer Coverage + Reflection Log (2-col) -->
<div class="grid grid-2" style="margin-bottom:20px;">
  <div class="card">
    <div class="card-title">Answer Coverage</div>
    {coverage_html}
  </div>
  <div class="card">
    <div class="card-title">Reflection Log</div>
    {reflection_html}
  </div>
</div>

<!-- Token + Latency -->
<div class="section-header">Resource Consumption</div>
<div class="grid grid-2" style="margin-bottom:20px;">
  <div class="card">
    <div class="card-title" style="display:flex;justify-content:space-between;align-items:center;">
      <span>Token Consumption</span>
      <div class="bar-legend"><span class="leg-in">Input</span><span class="leg-out">Output</span></div>
    </div>
    <div class="bar-chart">{tok_bars}</div>
    <table>
      <thead><tr><th>Agent</th><th>Model</th><th class="num">Input</th><th class="num">Output</th><th class="num">Total</th><th class="num">Share</th></tr></thead>
      <tbody>{tok_rows}</tbody>
    </table>
  </div>
  <div class="card">
    <div class="card-title">Latency Breakdown</div>
    <div class="bar-chart">{lat_bars}</div>
    <table>
      <thead><tr><th>Agent / Phase</th><th>Model</th><th class="num">Duration</th><th class="num">Share</th></tr></thead>
      <tbody>{lat_rows}</tbody>
    </table>
  </div>
</div>

<!-- Gantt + Model Config -->
<div class="grid grid-2" style="margin-bottom:20px;">
  <div class="card">
    <div class="card-title">Execution Timeline</div>
    {gantt_html}
  </div>
  <div class="card">
    <div class="card-title">Model Configuration</div>
    <div class="pill-row">{model_pills if model_pills else '<span style="color:var(--dim);font-size:13px;">No model info available</span>'}</div>
  </div>
</div>

<!-- Traversal & Errors -->
<div class="grid grid-2" style="margin-bottom:20px;">
  <div class="card">
    <div class="card-title">Traversal</div>
    <div style="display:flex;align-items:center;gap:28px;">
      <div class="ring-chart">
        <svg width="100" height="100" viewBox="0 0 36 36">
          <circle cx="18" cy="18" r="15.9" fill="none" stroke="var(--border)" stroke-width="3"/>
          <circle cx="18" cy="18" r="15.9" fill="none" stroke="var(--{comp_cls})"
                  stroke-width="3" stroke-dasharray="{comp_pct} {100-comp_pct}"
                  stroke-linecap="round"/>
        </svg>
        <span class="ring-label {comp_cls}">{comp_pct:.0f}%</span>
      </div>
      <div style="flex:1;">
        <div class="stat-row"><span class="label">Planned Tasks</span><span class="val">{trav["planned"]}</span></div>
        <div class="stat-row"><span class="label">Completed</span><span class="val" style="color:var(--green)">{trav["completed"]}</span></div>
        <div class="stat-row"><span class="label">Failed</span><span class="val" style="color:{'var(--red)' if trav.get('failed',0) > 0 else 'inherit'}">{trav.get("failed", 0)}</span></div>
        <div class="stat-row"><span class="label">Skipped</span><span class="val" style="color:{'var(--amber)' if trav['skipped'] > 0 else 'inherit'}">{trav["skipped"]}</span></div>
      </div>
    </div>
  </div>
  <div class="card">
    <div class="card-title">Error Analysis</div>
    <div style="display:flex;align-items:center;gap:28px;">
      <div class="ring-chart">
        <svg width="100" height="100" viewBox="0 0 36 36">
          <circle cx="18" cy="18" r="15.9" fill="none" stroke="var(--border)" stroke-width="3"/>
          <circle cx="18" cy="18" r="15.9" fill="none" stroke="var(--{err_cls})"
                  stroke-width="3" stroke-dasharray="{err_rate} {100-err_rate}"
                  stroke-linecap="round"/>
        </svg>
        <span class="ring-label {err_cls}">{err_rate:.0f}%</span>
      </div>
      <div style="flex:1;">
        <div class="stat-row"><span class="label">Error Observations</span><span class="val">{err["observations"]}</span></div>
        <div class="stat-row"><span class="label">Tier-2 Evaluations</span><span class="val">{err["tier2"]}</span></div>
        <div class="stat-row"><span class="label">Replan Cycles</span><span class="val">{err["replans"]}</span></div>
        <div class="stat-row"><span class="label">Escalations</span><span class="val">{err["escalations"]}</span></div>
      </div>
    </div>
  </div>
</div>

<p style="text-align:center;color:var(--dim);font-size:11px;margin-top:16px;">
  Axis PIA Evaluation Dashboard — powered by Langfuse
</p>

</body>
</html>'''


# ── serve ────────────────────────────────────────────────────────────────────

def serve_dashboard(html_content: str, port: int = 8501):
    """Serve a single-page dashboard on localhost, then auto-open in browser."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(html_content.encode("utf-8"))

        def log_message(self, fmt, *args):
            pass  # silence request logs

    class ReuseServer(http.server.HTTPServer):
        allow_reuse_address = True

    server = ReuseServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{port}"
    print(f"  Dashboard ready at {url}")

    threading.Timer(0.3, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


# ── CLI ──────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Axis PIA Web Evaluation Dashboard")
    parser.add_argument("--trace-id", type=str, default=None)
    parser.add_argument("--port", type=int, default=8501)
    args = parser.parse_args()

    print("Collecting metrics from Langfuse …")
    m = collect_metrics(args.trace_id)
    html = build_html(m)
    serve_dashboard(html, args.port)


if __name__ == "__main__":
    main()
