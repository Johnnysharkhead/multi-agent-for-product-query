"""
quick_eval_dashboard.py — Post-query evaluation dashboard for Axis PIA multi-agent system.

Fetches a Langfuse trace (by ID or latest) and renders a rich terminal dashboard
aligned with thesis evaluation metrics (RQ1–RQ3). Completely decoupled from the
main business logic — read-only access to Langfuse API.

Usage:
    python quick_eval_dashboard.py                          # latest trace
    python quick_eval_dashboard.py --trace-id <id>          # specific trace
    python quick_eval_dashboard.py --judge                  # + LLM-as-a-judge (RQ1)
    python quick_eval_dashboard.py --export-json out.json   # export metrics
    python quick_eval_dashboard.py --debug                  # dump raw observations
"""

import argparse
import json
import os
import sys
from enum import Enum
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Optional

from langfuse.api.resources.commons.types import ObservationLevel

from dotenv import load_dotenv
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from rich.rule import Rule
from rich import box
from rich.columns import Columns

# ─── constants ────────────────────────────────────────────────────────────────

LANGGRAPH_NODE_MAP = {
    "orchestrator_agent": "Orchestrator",
    "itemId_extraction_agent": "ItemID Agent",
    "property_query_agent": "Property Agent",
    "relation_agent": "Relation Agent",
    "children_agent": "Children Agent",
    "filtering_property_agent": "Filtering Agent",
    "partNum_agent": "PartNum Agent",
}

WORKER_NODES = set(LANGGRAPH_NODE_MAP.keys()) - {"orchestrator_agent"}

BAR_WIDTH = 20

# ─── data classes ─────────────────────────────────────────────────────────────

@dataclass
class AgentTokens:
    name: str
    input: int = 0
    output: int = 0
    total: int = 0


@dataclass
class AgentLatency:
    name: str
    duration_s: float = 0.0


@dataclass
class TraversalMetrics:
    planned_tasks: int = 0
    completed_workers: int = 0
    skipped_tasks: int = 0
    completeness_pct: float = 0.0


@dataclass
class ErrorMetrics:
    error_observations: int = 0
    tier2_evaluations: int = 0
    replan_cycles: int = 0
    escalations: int = 0
    error_propagation_rate: float = 0.0


@dataclass
class JudgeScores:
    correctness: float = 0.0
    completeness: float = 0.0
    conciseness: float = 0.0
    relevance: float = 0.0
    reasoning: str = ""


@dataclass
class EvalMetrics:
    trace_id: str = ""
    timestamp: str = ""
    query: str = ""
    final_answer: str = ""
    status: str = ""
    latency_s: float = 0.0
    total_tokens_input: int = 0
    total_tokens_output: int = 0
    total_tokens_total: int = 0
    per_agent_tokens: list = field(default_factory=list)
    per_agent_latency: list = field(default_factory=list)
    traversal: TraversalMetrics = field(default_factory=TraversalMetrics)
    errors: ErrorMetrics = field(default_factory=ErrorMetrics)
    judge: Optional[JudgeScores] = None


# ─── Langfuse fetching ────────────────────────────────────────────────────────

def connect_langfuse():
    load_dotenv()
    host = os.getenv("LANGFUSE_HOST") or os.getenv("LANGFUSE_BASE_URL")
    public_key = os.getenv("LANGFUSE_PUBLIC_KEY")
    secret_key = os.getenv("LANGFUSE_SECRET_KEY")

    if not public_key or not secret_key:
        print("[ERROR] LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY are required in .env")
        sys.exit(1)

    from langfuse import Langfuse
    client = Langfuse(public_key=public_key, secret_key=secret_key, host=host)
    return client


def get_trace(client, trace_id: Optional[str]):
    if trace_id:
        return client.api.trace.get(trace_id)
    else:
        result = client.api.trace.list(limit=1, order_by="timestamp.DESC")
        if not result.data:
            print("[ERROR] No traces found in Langfuse.")
            sys.exit(1)
        return client.api.trace.get(result.data[0].id)


def get_observations(client, trace_id: str):
    all_obs = []
    page = 1
    while True:
        result = client.api.observations.get_many(trace_id=trace_id, limit=100, page=page)
        all_obs.extend(result.data)
        if len(result.data) < 100:
            break
        page += 1
    return all_obs


# ─── Observation mapping ──────────────────────────────────────────────────────

def resolve_agent_name(obs) -> Optional[str]:
    """Return the logical agent name for an observation, or None if unresolvable."""
    # LangGraph injects langgraph_node in metadata
    meta = getattr(obs, "metadata", None) or {}
    node = meta.get("langgraph_node") or meta.get("ls_provider") or ""
    if node in LANGGRAPH_NODE_MAP:
        return LANGGRAPH_NODE_MAP[node]

    # Fallback: observation name substring match
    name = (getattr(obs, "name", "") or "").lower()
    for key, label in LANGGRAPH_NODE_MAP.items():
        if key.replace("_agent", "").replace("_", " ") in name or key in name:
            return label

    return None


def build_agent_observation_map(observations) -> dict:
    """Returns {logical_agent_name: [observations]} grouped by agent."""
    groups: dict = {}
    for obs in observations:
        agent = resolve_agent_name(obs)
        if agent:
            groups.setdefault(agent, []).append(obs)
    return groups


# ─── Metrics computation ──────────────────────────────────────────────────────

def compute_token_metrics(observations) -> tuple[list[AgentTokens], int, int, int]:
    agent_map = build_agent_observation_map(observations)
    per_agent = []
    grand_input = grand_output = grand_total = 0

    for agent_name, obs_list in sorted(agent_map.items()):
        at = AgentTokens(name=agent_name)
        for obs in obs_list:
            usage = getattr(obs, "usage", None)
            if usage:
                at.input += getattr(usage, "input", 0) or 0
                at.output += getattr(usage, "output", 0) or 0
                at.total += getattr(usage, "total", 0) or 0
        if at.total > 0:
            per_agent.append(at)
            grand_input += at.input
            grand_output += at.output
            grand_total += at.total

    # If per-agent grouping failed, fall back to summing all generations
    if grand_total == 0:
        for obs in observations:
            if getattr(obs, "type", "") == "GENERATION":
                usage = getattr(obs, "usage", None)
                if usage:
                    grand_input += getattr(usage, "input", 0) or 0
                    grand_output += getattr(usage, "output", 0) or 0
                    grand_total += getattr(usage, "total", 0) or 0

    return per_agent, grand_input, grand_output, grand_total


def compute_latency_metrics(trace, observations) -> tuple[float, list[AgentLatency]]:
    # End-to-end latency
    latency = getattr(trace, "latency", None)
    if latency is None:
        start = getattr(trace, "timestamp", None)
        end = None
        # Try to find end from observations
        for obs in observations:
            et = getattr(obs, "end_time", None)
            if et and (end is None or et > end):
                end = et
        if start and end:
            latency = (end - start).total_seconds()
        else:
            latency = 0.0

    # Per-agent latency: wall-clock span = max(end_time) - min(start_time)
    # Summing individual obs durations would double-count overlapping LLM calls.
    agent_map = build_agent_observation_map(observations)
    per_agent = []
    for agent_name, obs_list in sorted(agent_map.items()):
        earliest = None
        latest = None
        for obs in obs_list:
            st = getattr(obs, "start_time", None)
            et = getattr(obs, "end_time", None)
            if st and (earliest is None or st < earliest):
                earliest = st
            if et and (latest is None or et > latest):
                latest = et
        if earliest and latest:
            wall_clock = (latest - earliest).total_seconds()
            if wall_clock > 0:
                per_agent.append(AgentLatency(name=agent_name, duration_s=wall_clock))

    return float(latency or 0.0), per_agent


def compute_traversal_metrics(trace, observations) -> TraversalMetrics:
    m = TraversalMetrics()

    # Count distinct worker node executions
    worker_labels = {LANGGRAPH_NODE_MAP[k] for k in WORKER_NODES}
    completed_workers = set()
    for obs in observations:
        agent = resolve_agent_name(obs)
        if agent in worker_labels:
            st = getattr(obs, "start_time", None)
            et = getattr(obs, "end_time", None)
            lvl = getattr(obs, "level", None)
            if st and et and lvl != ObservationLevel.ERROR:
                completed_workers.add(agent)

    m.completed_workers = len(completed_workers)

    # Try to get planned task count from trace output (PlanningDecision JSON)
    # The orchestrator planning output is often stored in trace.output or observation output
    planned = _extract_planned_task_count(trace, observations)
    m.planned_tasks = planned if planned else m.completed_workers  # fallback: assume all completed

    if m.planned_tasks > 0:
        m.completeness_pct = round(100.0 * m.completed_workers / m.planned_tasks, 1)
    else:
        m.completeness_pct = 100.0

    # Skipped tasks: observations where level == ERROR or name contains "skip"
    skipped = set()
    for obs in observations:
        name = (getattr(obs, "name", "") or "").lower()
        lvl = getattr(obs, "level", None)
        if "skip" in name or lvl == ObservationLevel.ERROR:
            agent = resolve_agent_name(obs)
            if agent and agent in worker_labels:
                skipped.add(agent)
    m.skipped_tasks = len(skipped)

    return m


def _extract_planned_task_count(trace, observations) -> int:
    """Try to parse planning task count from planning generation output."""
    # Look for observations whose output contains tasks_needed JSON
    for obs in observations:
        output = getattr(obs, "output", None)
        if not output:
            continue
        try:
            if isinstance(output, str):
                data = json.loads(output)
            elif isinstance(output, dict):
                data = output
            else:
                continue
            # PlanningDecision has tasks_needed list
            tasks = data.get("tasks_needed") or data.get("tasks") or []
            if isinstance(tasks, list) and len(tasks) > 0:
                return len(tasks)
        except (json.JSONDecodeError, AttributeError):
            continue
    return 0


def compute_error_metrics(observations, traversal: TraversalMetrics) -> ErrorMetrics:
    m = ErrorMetrics()

    orchestrator_planning_count = 0
    for obs in observations:
        name = (getattr(obs, "name", "") or "").lower()
        lvl = getattr(obs, "level", None)
        obs_type = (getattr(obs, "type", "") or "").upper()
        output = str(getattr(obs, "output", "") or "")
        input_str = str(getattr(obs, "input", "") or "")

        if lvl == ObservationLevel.ERROR:
            m.error_observations += 1

        # Tier 2 evaluation: look for generation that contains tier2/evaluation prompts,
        # or whose output contains the Tier2Verdict JSON structure (verdict+diagnosis fields).
        if obs_type == "GENERATION":
            _is_t2 = (
                "tier2" in name or "tier_2" in name
                or "tier2" in input_str.lower()
                or "tier 2" in input_str.lower()
                or "evaluation input" in input_str.lower()
                or ('"verdict"' in output and '"diagnosis"' in output)
            )
            if _is_t2:
                m.tier2_evaluations += 1

        # Replan detection: orchestrator planning phase runs multiple times
        if "orchestrator" in name and "planning" in name:
            orchestrator_planning_count += 1

        # Escalation: orchestrator output mentions escalate/synthesizing early
        if "orchestrator" in name and ("escalat" in output.lower() or "escalat" in input_str.lower()):
            m.escalations += 1

    # replans = extra planning runs beyond the first
    m.replan_cycles = max(0, orchestrator_planning_count - 1)

    # error propagation rate: tasks that had errors / total tasks
    total = traversal.planned_tasks or 1
    errors_affecting_tasks = min(traversal.skipped_tasks + m.replan_cycles, total)
    m.error_propagation_rate = round(100.0 * errors_affecting_tasks / total, 1)

    return m


# ─── LLM-as-a-judge ───────────────────────────────────────────────────────────

def run_llm_judge(query: str, answer: str) -> JudgeScores:
    load_dotenv()
    from langchain_openai import ChatOpenAI
    from langchain_core.messages import SystemMessage, HumanMessage

    llm = ChatOpenAI(
        model="prisma_g_claude_haiku_4_5",
        temperature=0.0,
        base_url=os.getenv("AXIS_API_BASE", "https://api-dev.ai.auth.axis.cloud/v1"),
        api_key=os.getenv("AXIS_DEV_API_KEY"),
    )

    prompt = """You are an impartial evaluator for a product retrieval system.
Score the following answer on 4 dimensions (each 1–5, where 5 is best):
- correctness: Is the answer factually accurate given the question?
- completeness: Does it cover all aspects of the question?
- conciseness: Is it appropriately concise without being vague?
- relevance: Is it directly relevant to the user's query?

Respond ONLY with a valid JSON object with keys: correctness, completeness, conciseness, relevance, reasoning.
Example: {"correctness": 4, "completeness": 3, "conciseness": 5, "relevance": 4, "reasoning": "..."}"""

    user_msg = f"Question: {query}\n\nAnswer: {answer}"

    try:
        response = llm.invoke([SystemMessage(content=prompt), HumanMessage(content=user_msg)])
        data = json.loads(response.content)
        return JudgeScores(
            correctness=float(data.get("correctness", 0)),
            completeness=float(data.get("completeness", 0)),
            conciseness=float(data.get("conciseness", 0)),
            relevance=float(data.get("relevance", 0)),
            reasoning=data.get("reasoning", ""),
        )
    except Exception as e:
        return JudgeScores(reasoning=f"Judge failed: {e}")


# ─── Task DAG extraction & rendering ─────────────────────────────────────────

_AGENT_SHORT = {
    "itemId_agent":             "itemId",
    "property_agent":           "property",
    "relation_agent":           "relation",
    "children_agent":           "children",
    "filtering_property_agent": "filtering",
    "partNum_agent":            "partNum",
}

_DAG_COL_WIDTH = 44   # characters per task column (including padding)


def _try_extract_tasks(output) -> list:
    """Try to extract tasks_needed list from any observation output format."""
    if not output:
        return []
    try:
        data = json.loads(output) if isinstance(output, str) else output
    except (json.JSONDecodeError, TypeError):
        return []

    if not isinstance(data, dict):
        return []

    # 1. Top-level tasks_needed / tasks key (CHAIN/RunnableSequence output)
    candidates = data.get("tasks_needed") or data.get("tasks")
    if isinstance(candidates, list) and candidates:
        return candidates

    # 2. Nested inside 'content' string (GENERATION output from LiteLLM:
    #    {'role': 'assistant', 'content': '{"reasoning":...,"tasks_needed":[...]}'})
    content = data.get("content") or data.get("text")
    if isinstance(content, str):
        try:
            inner = json.loads(content)
            if isinstance(inner, dict):
                candidates = inner.get("tasks_needed") or inner.get("tasks")
                if isinstance(candidates, list) and candidates:
                    return candidates
        except (json.JSONDecodeError, TypeError):
            pass

    # 3. LangGraph AGENT update: {'graph': None, 'update': {'pending_tasks': [...]}}
    update = data.get("update")
    if isinstance(update, dict):
        candidates = update.get("pending_tasks")
        if isinstance(candidates, list) and candidates:
            # pending_tasks items are Task-like dicts — convert to planning format
            result = []
            for t in candidates:
                if isinstance(t, dict) and "task_id" in t:
                    result.append(t)
            if result:
                return result

    return []


def extract_task_dag(trace, observations):
    """Extract PlanningDecision tasks + execution statuses from Langfuse trace data."""
    tasks = []

    sorted_obs = sorted(
        observations,
        key=lambda o: getattr(o, "start_time", None) or datetime.min.replace(tzinfo=timezone.utc)
    )

    # Pass 1: orchestrator GENERATION observations (most precise — structured LLM output)
    for obs in sorted_obs:
        meta = getattr(obs, "metadata", {}) or {}
        if meta.get("langgraph_node") != "orchestrator_agent":
            continue
        if (getattr(obs, "type", "") or "").upper() != "GENERATION":
            continue
        tasks = _try_extract_tasks(getattr(obs, "output", None))
        if tasks:
            break

    # Pass 2: orchestrator CHAIN observations (RunnableSequence — parsed Pydantic dict)
    if not tasks:
        for obs in sorted_obs:
            meta = getattr(obs, "metadata", {}) or {}
            if meta.get("langgraph_node") != "orchestrator_agent":
                continue
            if (getattr(obs, "type", "") or "").upper() not in ("CHAIN", "SPAN"):
                continue
            tasks = _try_extract_tasks(getattr(obs, "output", None))
            if tasks:
                break

    # Pass 3: any orchestrator observation (AGENT update with pending_tasks)
    if not tasks:
        for obs in sorted_obs:
            meta = getattr(obs, "metadata", {}) or {}
            if meta.get("langgraph_node") != "orchestrator_agent":
                continue
            tasks = _try_extract_tasks(getattr(obs, "output", None))
            if tasks:
                break

    # Pass 4: brute-force — any observation whose output contains tasks_needed
    if not tasks:
        for obs in sorted_obs:
            raw = getattr(obs, "output", None)
            if raw and "tasks_needed" in str(raw):
                tasks = _try_extract_tasks(raw)
                if tasks:
                    break

    # Extract execution statuses from trace.output
    completed_ids: set = set()
    failed_ids:    set = set()
    skipped_ids:   set = set()

    raw_output = getattr(trace, "output", None)
    if isinstance(raw_output, dict):
        for r in raw_output.get("completed_tasks_id_and_results", []):
            tid = r.get("task_id")
            if tid is None:
                continue
            if (r.get("error_type") or "none") == "none":
                completed_ids.add(tid)
            else:
                failed_ids.add(tid)
        skipped_ids = set(raw_output.get("skipped_tasks", []))

    return tasks, completed_ids, failed_ids, skipped_ids


def compute_dag_levels(tasks: list) -> list:
    """Topological sort into levels. Level 0 = no deps; level N = max(dep levels)+1."""
    task_map = {t["task_id"]: t for t in tasks}
    level_cache: dict = {}

    def _level(tid):
        if tid in level_cache:
            return level_cache[tid]
        task = task_map.get(tid)
        deps = (task.get("depends_on") or []) if task else []
        lvl = (max(_level(d) for d in deps) + 1) if deps else 0
        level_cache[tid] = lvl
        return lvl

    for t in tasks:
        _level(t["task_id"])

    max_lvl = max(level_cache.values(), default=0)
    buckets: list = [[] for _ in range(max_lvl + 1)]
    for t in tasks:
        buckets[level_cache[t["task_id"]]].append(t)
    return buckets


def render_dag_panel(tasks, completed_ids, failed_ids, skipped_ids) -> Panel:
    """Render task DAG as a rich terminal panel using circles + arrows."""
    if not tasks:
        return Panel(
            Text("No planning data available in this trace.", style="dim"),
            title="[bold]Task Execution Plan[/bold]",
            border_style="blue",
        )

    levels = compute_dag_levels(tasks)

    def _status_text(tid) -> Text:
        if tid in completed_ids:
            return Text("  ✓ completed", style="green")
        if tid in failed_ids:
            return Text("  ✗ failed", style="red")
        if tid in skipped_ids:
            return Text("  ⊘ skipped", style="yellow")
        return Text("  ○ unknown", style="dim")

    CW = _DAG_COL_WIDTH  # column width

    all_lines: list[Text] = []
    all_lines.append(Text(""))

    for lvl_idx, lvl_tasks in enumerate(levels):
        # ── Row 1: ● Task N · agent ───────────────────────────────────────────
        row1 = Text("  ")
        for i, task in enumerate(lvl_tasks):
            tid = task["task_id"]
            agent_s = _AGENT_SHORT.get(task.get("agent_choose", ""), task.get("agent_choose", "?"))
            cell = f"● Task {tid} · {agent_s}"
            row1.append(cell.ljust(CW), style="bold")
        all_lines.append(row1)

        # ── Row 2: input (truncated) ─────────────────────────────────────────
        row2 = Text("  ")
        for task in lvl_tasks:
            inp = task.get("input") or ""
            short = inp[:38] + ("…" if len(inp) > 38 else "")
            row2.append(f'  "{short}"'.ljust(CW), style="dim")
        all_lines.append(row2)

        # ── Row 3: depends_on info ────────────────────────────────────────────
        row3 = Text("  ")
        for task in lvl_tasks:
            deps = task.get("depends_on") or []
            if deps:
                dep_str = "  dep: [" + ", ".join(f"Task {d}" for d in deps) + "]"
            else:
                dep_str = "  (entry point)"
            row3.append(dep_str.ljust(CW), style="dim italic")
        all_lines.append(row3)

        # ── Row 4: status ────────────────────────────────────────────────────
        row4 = Text("  ")
        for task in lvl_tasks:
            st = _status_text(task["task_id"])
            row4.append(st.plain.ljust(CW), style=st._spans[0].style if st._spans else "")
        all_lines.append(row4)

        # ── Arrows to next level ──────────────────────────────────────────────
        if lvl_idx < len(levels) - 1:
            next_tasks = levels[lvl_idx + 1]
            # Which columns in this level have tasks depended upon by the next level?
            arrow_cols: set = set()
            for nt in next_tasks:
                for dep_id in (nt.get("depends_on") or []):
                    for col_i, ct in enumerate(lvl_tasks):
                        if ct["task_id"] == dep_id:
                            arrow_cols.add(col_i)

            if arrow_cols:
                mid = CW // 2  # center arrow horizontally within column
                pipe_line = Text("  ")
                down_line = Text("  ")
                for col_i in range(len(lvl_tasks)):
                    if col_i in arrow_cols:
                        pipe_line.append((" " * mid) + "│" + (" " * (CW - mid - 1)))
                        down_line.append((" " * mid) + "▼" + (" " * (CW - mid - 1)))
                    else:
                        pipe_line.append(" " * CW)
                        down_line.append(" " * CW)
                all_lines.append(Text(""))
                all_lines.append(pipe_line)
                all_lines.append(down_line)
                all_lines.append(Text(""))

    all_lines.append(Text(""))

    # Assemble into a single Text block
    content = Text()
    for i, line in enumerate(all_lines):
        if i > 0:
            content.append("\n")
        content.append_text(line)

    return Panel(content, title="[bold]Task Execution Plan[/bold]", border_style="blue")


# ─── Rich dashboard renderer ──────────────────────────────────────────────────

console = Console()


def _bar(value: float, max_val: float, width: int = BAR_WIDTH) -> str:
    if max_val <= 0:
        return "░" * width
    filled = int(round(width * value / max_val))
    filled = max(0, min(width, filled))
    return "█" * filled + "░" * (width - filled)


def render_dashboard(m: EvalMetrics, dag_tasks=None, dag_completed=None,
                     dag_failed=None, dag_skipped=None):
    console.print()
    console.rule("[bold cyan]AXIS PIA — EVALUATION DASHBOARD[/bold cyan]")
    console.print()

    # ── Overview ──────────────────────────────────────────────────────────────
    overview = Table.grid(padding=(0, 2))
    overview.add_column(style="bold cyan", no_wrap=True)
    overview.add_column()
    overview.add_row("Trace ID:", m.trace_id)
    overview.add_row("Timestamp:", m.timestamp)
    overview.add_row("Query:", Text(m.query[:120] + ("…" if len(m.query) > 120 else ""), style="italic"))
    overview.add_row("Status:", Text(m.status, style="green" if m.status == "SUCCESS" else "red"))
    overview.add_row("E2E Latency:", f"[bold]{m.latency_s:.2f}s[/bold]")
    overview.add_row(
        "Total Tokens:",
        f"[bold]{m.total_tokens_total:,}[/bold]  (in {m.total_tokens_input:,} / out {m.total_tokens_output:,})"
        if m.total_tokens_total else "[dim]N/A (token tracking requires Langfuse)[/dim]",
    )
    console.print(Panel(overview, title="[bold]Overview[/bold]", border_style="cyan"))

    # ── Task DAG ──────────────────────────────────────────────────────────────
    console.print(render_dag_panel(
        dag_tasks or [],
        dag_completed or set(),
        dag_failed or set(),
        dag_skipped or set(),
    ))

    # ── Token Consumption ─────────────────────────────────────────────────────
    if m.per_agent_tokens:
        tok_table = Table(box=box.SIMPLE_HEAD, show_footer=True, expand=True)
        tok_table.add_column("Agent", style="bold", footer="TOTAL")
        tok_table.add_column("Input", justify="right", footer=f"{m.total_tokens_input:,}")
        tok_table.add_column("Output", justify="right", footer=f"{m.total_tokens_output:,}")
        tok_table.add_column("Total", justify="right", footer=f"[bold]{m.total_tokens_total:,}[/bold]")
        tok_table.add_column("Share %", justify="right", footer="100%")
        tok_table.add_column("Bar", no_wrap=True, footer="")

        for at in m.per_agent_tokens:
            pct = (100.0 * at.total / m.total_tokens_total) if m.total_tokens_total else 0
            bar = _bar(at.total, m.total_tokens_total)
            tok_table.add_row(
                at.name,
                f"{at.input:,}",
                f"{at.output:,}",
                f"{at.total:,}",
                f"{pct:.1f}%",
                bar,
            )
        console.print(Panel(tok_table, title="[bold]Token Consumption[/bold]", border_style="green"))
    else:
        console.print(Panel("[dim]No per-agent token data available.[/dim]",
                            title="[bold]Token Consumption[/bold]", border_style="green"))

    # ── Latency Breakdown (RQ2) ───────────────────────────────────────────────
    lat_table = Table(box=box.SIMPLE_HEAD, show_footer=True, expand=True)
    lat_table.add_column("Agent / Phase", style="bold", footer="TOTAL")
    lat_table.add_column("Duration", justify="right", footer=f"[bold]{m.latency_s:.2f}s[/bold]")
    lat_table.add_column("Bar", no_wrap=True, footer="")

    max_dur = max((al.duration_s for al in m.per_agent_latency), default=m.latency_s or 1.0)
    for al in sorted(m.per_agent_latency, key=lambda x: -x.duration_s):
        lat_table.add_row(al.name, f"{al.duration_s:.2f}s", _bar(al.duration_s, max_dur))

    if not m.per_agent_latency:
        lat_table.add_row("[dim]No per-agent data[/dim]", f"{m.latency_s:.2f}s", "")

    console.print(Panel(lat_table, title="[bold]Latency Breakdown[/bold]", border_style="yellow"))

    # ── Traversal & Errors (RQ2/RQ3) ─────────────────────────────────────────
    tv = m.traversal
    er = m.errors

    trav_grid = Table.grid(padding=(0, 3))
    trav_grid.add_column(style="bold cyan", no_wrap=True)
    trav_grid.add_column()
    trav_grid.add_row("Planned Tasks:", str(tv.planned_tasks) if tv.planned_tasks else "[dim]unknown[/dim]")
    trav_grid.add_row("Completed Workers:", str(tv.completed_workers))
    trav_grid.add_row("Skipped Tasks:", str(tv.skipped_tasks))

    comp_bar = _bar(tv.completeness_pct, 100)
    comp_color = "green" if tv.completeness_pct >= 80 else ("yellow" if tv.completeness_pct >= 50 else "red")
    trav_grid.add_row(
        "Traversal Completeness:",
        f"[{comp_color}][bold]{tv.completeness_pct:.1f}%[/bold]  {comp_bar}[/{comp_color}]",
    )

    trav_grid.add_row("", "")
    trav_grid.add_row("Error Observations:", str(er.error_observations))
    trav_grid.add_row("Tier 2 Evaluations:", str(er.tier2_evaluations))
    trav_grid.add_row("Replan Cycles:", str(er.replan_cycles))
    trav_grid.add_row("Escalations:", str(er.escalations))

    err_color = "green" if er.error_propagation_rate < 20 else ("yellow" if er.error_propagation_rate < 50 else "red")
    err_bar = _bar(er.error_propagation_rate, 100)
    trav_grid.add_row(
        "Error Propagation Rate:",
        f"[{err_color}][bold]{er.error_propagation_rate:.1f}%[/bold]  {err_bar}[/{err_color}]",
    )

    console.print(Panel(trav_grid, title="[bold]Traversal & Error Propagation[/bold]", border_style="red"))

    # ── Response Quality (RQ1, optional) ─────────────────────────────────────
    if m.judge:
        j = m.judge
        score_table = Table.grid(padding=(0, 2))
        score_table.add_column(style="bold cyan", no_wrap=True)
        score_table.add_column(justify="right", no_wrap=True)
        score_table.add_column(no_wrap=True)

        for label, val in [("Correctness", j.correctness), ("Completeness", j.completeness),
                           ("Conciseness", j.conciseness), ("Relevance", j.relevance)]:
            bar = _bar(val, 5.0, width=10)
            color = "green" if val >= 4 else ("yellow" if val >= 3 else "red")
            score_table.add_row(f"{label}:", f"[{color}][bold]{val:.0f}[/bold]/5[/{color}]", bar)

        if j.reasoning:
            score_table.add_row("", "", "")
            score_table.add_row("[dim]Reasoning:[/dim]", "", Text(j.reasoning[:200], style="dim italic"))

        console.print(Panel(score_table, title="[bold]Response Quality  (LLM Judge)[/bold]", border_style="magenta"))

    console.print()


# ─── Debug dump ───────────────────────────────────────────────────────────────

def debug_dump(trace, observations):
    console.rule("[dim]DEBUG: Raw Trace[/dim]")
    console.print(f"id={trace.id}  name={getattr(trace, 'name', '')}  status={getattr(trace, 'level', '')}")
    console.print(f"input={str(getattr(trace, 'input', ''))[:200]}")
    console.print(f"output={str(getattr(trace, 'output', ''))[:200]}")
    console.rule("[dim]DEBUG: Observations[/dim]")

    t = Table(box=box.MINIMAL, show_lines=False)
    t.add_column("id", no_wrap=True)
    t.add_column("name")
    t.add_column("type")
    t.add_column("level")
    t.add_column("parent_id", no_wrap=True)
    t.add_column("metadata keys")
    t.add_column("tokens")

    for obs in observations:
        meta = getattr(obs, "metadata", {}) or {}
        usage = getattr(obs, "usage", None)
        tok_str = ""
        if usage:
            tok_str = f"in={getattr(usage,'input',0)} out={getattr(usage,'output',0)}"
        t.add_row(
            str(getattr(obs, "id", ""))[:8],
            str(getattr(obs, "name", ""))[:40],
            str(getattr(obs, "type", "")),
            str(getattr(obs, "level", "")),
            str(getattr(obs, "parent_observation_id", ""))[:8],
            str(list(meta.keys()))[:50],
            tok_str,
        )
    console.print(t)


# ─── Main ─────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Axis PIA Evaluation Dashboard")
    parser.add_argument("--trace-id", type=str, default=None,
                        help="Langfuse trace ID. If omitted, fetches the latest trace.")
    parser.add_argument("--judge", action="store_true",
                        help="Enable LLM-as-a-judge scoring (RQ1 response quality).")
    parser.add_argument("--export-json", type=str, default=None, metavar="FILE",
                        help="Export metrics to a JSON file for batch thesis data collection.")
    parser.add_argument("--env-file", type=str, default=".env",
                        help="Path to .env file (default: .env)")
    parser.add_argument("--debug", action="store_true",
                        help="Dump raw observations before rendering the dashboard.")
    args = parser.parse_args()

    if args.env_file != ".env":
        load_dotenv(args.env_file)
    else:
        load_dotenv()

    console.print("[dim]Connecting to Langfuse…[/dim]")
    client = connect_langfuse()

    console.print("[dim]Fetching trace…[/dim]")
    trace = get_trace(client, args.trace_id)

    console.print("[dim]Fetching observations…[/dim]")
    observations = get_observations(client, trace.id)
    console.print(f"[dim]  → {len(observations)} observations retrieved.[/dim]")

    if args.debug:
        debug_dump(trace, observations)

    # ── Extract query and answer from trace ───────────────────────────────────
    raw_input = getattr(trace, "input", None)
    if isinstance(raw_input, dict):
        query = raw_input.get("messages", [{}])
        if isinstance(query, list) and query:
            first = query[0]
            query = first.get("content", "") if isinstance(first, dict) else str(first)
        else:
            query = str(raw_input)
    elif isinstance(raw_input, str):
        query = raw_input
    else:
        query = ""

    raw_output = getattr(trace, "output", None)
    if isinstance(raw_output, dict):
        final_answer = raw_output.get("final_answer", str(raw_output))
    elif isinstance(raw_output, str):
        final_answer = raw_output
    else:
        final_answer = ""

    ts = getattr(trace, "timestamp", None)
    timestamp_str = ts.strftime("%Y-%m-%d %H:%M:%S") if ts else ""
    trace_level = getattr(trace, "level", None)
    status = "ERROR" if (trace_level and str(trace_level).upper() in ("ERROR", "OBSERVATIONLEVEL.ERROR")) else "SUCCESS"

    # ── Compute metrics ───────────────────────────────────────────────────────
    per_agent_tokens, grand_in, grand_out, grand_total = compute_token_metrics(observations)
    latency_s, per_agent_latency = compute_latency_metrics(trace, observations)
    traversal = compute_traversal_metrics(trace, observations)
    errors = compute_error_metrics(observations, traversal)
    dag_tasks, dag_completed, dag_failed, dag_skipped = extract_task_dag(trace, observations)

    judge_scores = None
    if args.judge:
        console.print("[dim]Running LLM-as-a-judge (this may take a few seconds)…[/dim]")
        judge_scores = run_llm_judge(query, final_answer)

    metrics = EvalMetrics(
        trace_id=trace.id,
        timestamp=timestamp_str,
        query=query,
        final_answer=final_answer,
        status=status,
        latency_s=latency_s,
        total_tokens_input=grand_in,
        total_tokens_output=grand_out,
        total_tokens_total=grand_total,
        per_agent_tokens=per_agent_tokens,
        per_agent_latency=per_agent_latency,
        traversal=traversal,
        errors=errors,
        judge=judge_scores,
    )

    render_dashboard(metrics, dag_tasks, dag_completed, dag_failed, dag_skipped)

    if args.export_json:
        export_data = asdict(metrics)
        with open(args.export_json, "w", encoding="utf-8") as f:
            json.dump(export_data, f, indent=2, ensure_ascii=False)
        console.print(f"[green]Metrics exported to {args.export_json}[/green]")


if __name__ == "__main__":
    main()
