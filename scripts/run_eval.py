"""
Automated batch evaluation runner — Axis PIA Assistant
Runs 30 products × 10 query types × 7 model combos = 2,100 queries.

Usage:
    python scripts/run_eval.py              # full run
    python scripts/run_eval.py --dry-run    # print matrix + ETA, no API calls
    python scripts/run_eval.py --smoke      # 1 product × 1 query × 2 combos
    python scripts/run_eval.py --status     # show progress of running/completed test
    python scripts/run_eval.py --rebuild    # rebuild checkpoint from existing JSONL
"""

import sys
import os
import json
import time
import argparse
import multiprocessing
import logging
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

# ── path setup ────────────────────────────────────────────────────────────────
ROOT    = Path(__file__).resolve().parent.parent
SRC     = ROOT / "src"
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SRC))
sys.path.insert(0, str(SCRIPTS))

from eval_config import (
    PRODUCTS, QUERY_TEMPLATES, MODEL_COMBOS,
    OUTPUT_DIR, REPORTS_DIR,
    RATE_LIMIT_SECONDS, ENABLE_REFLECTION, ENABLE_LANGFUSE,
    MAX_RETRIES,
)


# ── helpers ───────────────────────────────────────────────────────────────────

def setup_worker_logger(log_path: str, combo_id: str) -> logging.Logger:
    logger = logging.getLogger(combo_id)
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        fh = logging.FileHandler(log_path, encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s [%(name)s] %(message)s"))
        sh = logging.StreamHandler(sys.stdout)
        sh.setFormatter(logging.Formatter("%(asctime)s [%(name)s] %(message)s"))
        logger.addHandler(fh)
        logger.addHandler(sh)
    return logger


def load_checkpoint(path: str) -> set:
    try:
        with open(path, "r") as f:
            data = json.load(f)
        return set(data.get("completed_run_ids", []))
    except (FileNotFoundError, json.JSONDecodeError):
        return set()


def save_checkpoint(path: str, completed_ids: set) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"completed_run_ids": sorted(completed_ids)}, f)
    os.replace(tmp, path)


def append_result(results_path: str, record: dict) -> None:
    with open(results_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def save_progress(path: str, data: dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def rebuild_checkpoint_from_jsonl(output_dir: str) -> None:
    """Rebuild all per-combo checkpoints by scanning existing JSONL result files."""
    for combo in MODEL_COMBOS:
        cid = combo["id"]
        results_file = os.path.join(output_dir, f"results_{cid}.jsonl")
        checkpoint_file = os.path.join(output_dir, f"checkpoint_{cid}.json")
        completed = set()
        if os.path.exists(results_file):
            with open(results_file, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        try:
                            rec = json.loads(line)
                            completed.add(rec["run_id"])
                        except (json.JSONDecodeError, KeyError):
                            pass
        save_checkpoint(checkpoint_file, completed)
        print(f"Rebuilt checkpoint {cid}: {len(completed)} completed runs.")


# ── token counting ───────────────────────────────────────────────────────────

def count_output_tokens(result: dict) -> int:
    """Sum output tokens across all AIMessage objects in the graph result."""
    from langchain_core.messages import AIMessage
    total = 0
    for msg in result.get("messages", []):
        if isinstance(msg, AIMessage):
            usage = getattr(msg, "usage_metadata", None)
            if usage:
                total += usage.get("output_tokens", 0)
            else:
                rm = getattr(msg, "response_metadata", {}) or {}
                total += (rm.get("token_usage") or {}).get("completion_tokens", 0)
    return total


# ── single query execution ────────────────────────────────────────────────────

def run_single_query(app, product: dict, query_type: dict, combo: dict,
                     max_retries: int, logger: logging.Logger) -> dict:
    from axis_pia_project.schema import create_initial_state
    try:
        from langgraph.errors import GraphInterrupt
    except ImportError:
        GraphInterrupt = Exception

    query_text = query_type["template"].format(product=product["name"])
    thread_id  = str(uuid4())
    run_id     = f"{product['id']}_{query_type['id']}_{combo['id']}"

    for attempt in range(max_retries + 1):
        start = time.time()
        try:
            initial_state = create_initial_state(query_text)
            initial_state["enable_reflection"] = ENABLE_REFLECTION

            config = {"configurable": {"thread_id": thread_id}}

            try:
                result = app.invoke(initial_state, config=config)
                hitl_triggered    = False
                hitl_auto_accepted = False
            except GraphInterrupt:
                # Auto-accept HITL — should not happen with ENABLE_REFLECTION=False
                from langgraph.types import Command
                hitl_triggered    = True
                hitl_auto_accepted = True
                logger.warning(f"{run_id}: unexpected HITL interrupt — auto-accepting")
                result = app.invoke(Command(resume={"action": "accept"}), config=config)

            elapsed = round(time.time() - start, 2)
            final_answer = result.get("final_answer") or ""

            return {
                "run_id": run_id,
                "timestamp": datetime.now().isoformat(),
                "product": {
                    "id":       product["id"],
                    "name":     product["name"],
                    "index":    product["id"][1:],
                    "category": product.get("category", ""),
                },
                "query": {
                    "id":           query_type["id"],
                    "type":         query_type["type"],
                    "type_index":   query_type["index"],
                    "template":     query_type["template"],
                    "text":         query_text,
                },
                "model_combo": {
                    "id":                  combo["id"],
                    "label":               combo["label"],
                    "reasoning_model":     combo["reasoning"],
                    "synthesis_model":     combo["synthesis"],
                    "filtering_item_model": combo["filtering"],
                },
                "result": {
                    "final_answer":      final_answer,
                    "success":           bool(final_answer),
                    "error":             None,
                    "execution_time_s":  elapsed,
                    "hitl_triggered":    hitl_triggered,
                    "hitl_auto_accepted": hitl_auto_accepted,
                    "reflection_events": result.get("reflection_log", []),
                    "thread_id":         thread_id,
                    "output_tokens":     count_output_tokens(result),
                    "answer_correctness": None,  # filled via UI feedback post-run
                },
            }

        except Exception as exc:
            elapsed = round(time.time() - start, 2)
            if attempt < max_retries:
                logger.warning(f"{run_id}: attempt {attempt+1} failed ({exc}), retrying in 30s…")
                time.sleep(30)
                continue
            logger.error(f"{run_id}: all retries exhausted — {exc}")
            return {
                "run_id": run_id,
                "timestamp": datetime.now().isoformat(),
                "product": {
                    "id":       product["id"],
                    "name":     product["name"],
                    "index":    product["id"][1:],
                    "category": product.get("category", ""),
                },
                "query": {
                    "id":           query_type["id"],
                    "type":         query_type["type"],
                    "type_index":   query_type["index"],
                    "template":     query_type["template"],
                    "text":         query_text,
                },
                "model_combo": {
                    "id":                  combo["id"],
                    "label":               combo["label"],
                    "reasoning_model":     combo["reasoning"],
                    "synthesis_model":     combo["synthesis"],
                    "filtering_item_model": combo["filtering"],
                },
                "result": {
                    "final_answer":      None,
                    "success":           False,
                    "error":             str(exc),
                    "execution_time_s":  elapsed,
                    "hitl_triggered":    False,
                    "hitl_auto_accepted": False,
                    "reflection_events": [],
                    "thread_id":         thread_id,
                    "output_tokens":     0,
                    "answer_correctness": None,
                },
            }


# ── worker process ────────────────────────────────────────────────────────────

def worker_run_combo(combo: dict, work_items: list, output_dir: str,
                     smoke: bool = False) -> None:
    """
    Runs in an isolated subprocess. Processes all work_items for one model combo,
    enforcing rate limiting and checkpointing after every query.
    """
    # Re-insert src path (needed after fork/spawn)
    if str(SRC) not in sys.path:
        sys.path.insert(0, str(SRC))

    from axis_pia_project.config import LLMConfig
    from axis_pia_project.graph_workflow import create_agent_graph

    combo_id      = combo["id"]
    results_file  = os.path.join(output_dir, f"results_{combo_id}.jsonl")
    checkpoint_file = os.path.join(output_dir, f"checkpoint_{combo_id}.json")
    progress_file = os.path.join(output_dir, f"progress_{combo_id}.json")
    log_file      = os.path.join(output_dir, f"eval_{combo_id}.log")

    logger = setup_worker_logger(log_file, combo_id)
    logger.info(f"Worker starting — combo: {combo['label']} ({combo_id})")

    # Configure models (isolated per process)
    LLMConfig.set_reasoning_model(combo["reasoning"])
    LLMConfig.set_synthesis_model(combo["synthesis"])
    LLMConfig.set_filtering_item_model(combo["filtering"])

    # Initialize graph once
    logger.info("Initializing agent graph…")
    app = create_agent_graph(enable_langfuse=ENABLE_LANGFUSE)
    logger.info("Agent graph ready.")

    completed_ids = load_checkpoint(checkpoint_file)
    total         = len(work_items)
    completed     = len(completed_ids)
    last_run_time = 0.0

    logger.info(f"Resuming from {completed}/{total} completed.")

    for product, query_type in work_items:
        run_id = f"{product['id']}_{query_type['id']}_{combo_id}"

        if run_id in completed_ids:
            continue

        # Rate limiting
        if last_run_time > 0:
            elapsed_since_last = time.time() - last_run_time
            if elapsed_since_last < RATE_LIMIT_SECONDS:
                sleep_secs = RATE_LIMIT_SECONDS - elapsed_since_last
                logger.info(f"Rate limit: sleeping {sleep_secs:.1f}s before next query")
                time.sleep(sleep_secs)

        logger.info(f"Running {run_id}: {query_type['type']} / {product['name']}")
        record = run_single_query(app, product, query_type, combo, MAX_RETRIES, logger)

        append_result(results_file, record)
        completed_ids.add(run_id)
        save_checkpoint(checkpoint_file, completed_ids)
        last_run_time = time.time()
        completed += 1

        status = "✓" if record["result"]["success"] else "✗"
        logger.info(
            f"[{combo_id}] {completed}/{total} {status} "
            f"({record['result']['execution_time_s']}s) — {run_id}"
        )

        save_progress(progress_file, {
            "combo_id":     combo_id,
            "combo_label":  combo["label"],
            "total":        total,
            "completed":    completed,
            "failed":       sum(1 for _ in open(results_file)
                               if not json.loads(_)["result"]["success"]) if os.path.exists(results_file) else 0,
            "percent":      round(100 * completed / total, 1),
            "current_run_id": run_id,
            "last_updated": datetime.now().isoformat(),
        })

        if smoke:
            break  # smoke test: one query per combo

    logger.info(f"Worker {combo_id} finished: {completed}/{total} done.")


# ── progress display ──────────────────────────────────────────────────────────

def print_status(output_dir: str) -> None:
    total_completed = 0
    total_failed    = 0
    total_all       = len(PRODUCTS) * len(QUERY_TEMPLATES)

    print(f"\n{'─'*70}")
    print(f"{'Combo':<14} {'Label':<16} {'Done':>6} {'Total':>6} {'%':>6} {'Failed':>7}  Last updated")
    print(f"{'─'*70}")

    for combo in MODEL_COMBOS:
        cid  = combo["id"]
        prog = os.path.join(output_dir, f"progress_{cid}.json")
        if os.path.exists(prog):
            with open(prog) as f:
                d = json.load(f)
            done   = d.get("completed", 0)
            failed = d.get("failed", 0)
            pct    = d.get("percent", 0.0)
            ts     = d.get("last_updated", "—")[:19]
        else:
            done, failed, pct, ts = 0, 0, 0.0, "not started"
        total_completed += done
        total_failed    += failed
        print(f"{cid:<14} {combo['label']:<16} {done:>6} {total_all:>6} {pct:>5.1f}%  {failed:>6}  {ts}")

    print(f"{'─'*70}")
    grand_total = total_all * len(MODEL_COMBOS)
    pct_grand   = round(100 * total_completed / grand_total, 1) if grand_total else 0
    print(f"{'TOTAL':<14} {'':<16} {total_completed:>6} {grand_total:>6} {pct_grand:>5.1f}%  {total_failed:>6}")
    print(f"{'─'*70}\n")


# ── main ──────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Axis PIA batch evaluator")
    parser.add_argument("--dry-run",  action="store_true", help="Print matrix and ETA, no API calls")
    parser.add_argument("--smoke",    action="store_true", help="1 product × 1 query × 2 combos")
    parser.add_argument("--status",   action="store_true", help="Show current progress")
    parser.add_argument("--rebuild",  action="store_true", help="Rebuild checkpoints from JSONL")
    args = parser.parse_args()

    os.makedirs(OUTPUT_DIR,  exist_ok=True)
    os.makedirs(REPORTS_DIR, exist_ok=True)

    if args.status:
        print_status(OUTPUT_DIR)
        return

    if args.rebuild:
        rebuild_checkpoint_from_jsonl(OUTPUT_DIR)
        return

    # Build work item list (execution order: product → query_type)
    work_items = [
        (product, query_type)
        for product    in PRODUCTS
        for query_type in QUERY_TEMPLATES
    ]

    combos_to_run = MODEL_COMBOS

    if args.smoke:
        work_items    = work_items[:1]
        combos_to_run = MODEL_COMBOS[:2]
        print("── Smoke test: 1 work item × 2 combos ──")

    if args.dry_run:
        print(f"\n{'─'*60}")
        print(f"DRY RUN — test matrix summary")
        print(f"{'─'*60}")
        print(f"  Products:        {len(PRODUCTS)}")
        print(f"  Query types:     {len(QUERY_TEMPLATES)}")
        print(f"  Model combos:    {len(combos_to_run)}")
        print(f"  Total queries:   {len(work_items) * len(combos_to_run)}")
        est_hours = (len(work_items) * RATE_LIMIT_SECONDS) / 3600
        print(f"  Est. time/combo: {est_hours:.1f} h  (parallel → ~{est_hours:.1f} h total)")
        print(f"  Rate limit:      {RATE_LIMIT_SECONDS}s per combo")
        print(f"  Reflection:      {'ON' if ENABLE_REFLECTION else 'OFF'}")
        print(f"  Langfuse:        {'ON' if ENABLE_LANGFUSE else 'OFF'}")
        print(f"  Output dir:      {OUTPUT_DIR}")
        print(f"{'─'*60}\n")
        print("Model combos:")
        for c in combos_to_run:
            print(f"  {c['id']}  {c['label']:<16}  R={c['reasoning']}  S={c['synthesis']}  F={c['filtering']}")
        return

    print(f"\n{'═'*60}")
    print(f"  Axis PIA Batch Evaluation — {datetime.now():%Y-%m-%d %H:%M}")
    print(f"  {len(work_items)} work items × {len(combos_to_run)} combos = "
          f"{len(work_items)*len(combos_to_run)} queries")
    print(f"  Spawning {len(combos_to_run)} worker processes…")
    print(f"{'═'*60}\n")

    processes = []
    for combo in combos_to_run:
        p = multiprocessing.Process(
            target=worker_run_combo,
            args=(combo, work_items, OUTPUT_DIR, args.smoke),
            name=f"eval-{combo['id']}",
            daemon=False,
        )
        p.start()
        processes.append((combo["id"], p))
        time.sleep(2)  # stagger starts slightly

    # Monitor until all workers finish
    try:
        while any(p.is_alive() for _, p in processes):
            time.sleep(30)
            print_status(OUTPUT_DIR)
    except KeyboardInterrupt:
        print("\nInterrupted — workers will finish their current query then checkpoint.")
        for _, p in processes:
            p.join(timeout=300)
        return

    for cid, p in processes:
        p.join()
        if p.exitcode != 0:
            print(f"WARNING: worker {cid} exited with code {p.exitcode}")

    print("\n✅ All workers completed.")
    print_status(OUTPUT_DIR)
    print(f"Results saved to: {OUTPUT_DIR}")
    print(f"Run `python scripts/gen_report.py` to generate the Markdown report and HTML dashboard.")


if __name__ == "__main__":
    main()
