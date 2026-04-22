"""
Report generator for the Axis PIA batch evaluation.
Reads all results_M*.jsonl files and produces:
  - eval_reports/eval_report.md     (structured Markdown for thesis)
  - eval_reports/eval_dashboard.html (standalone HTML with Chart.js)

Can be run at any time — mid-run or post-run.

Usage:
    python scripts/gen_report.py
    python scripts/gen_report.py --output-dir data/eval --reports-dir eval_reports
"""

import sys
import os
import json
import argparse
from datetime import datetime
from pathlib import Path
from collections import defaultdict

ROOT    = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from eval_config import (
    PRODUCTS, QUERY_TEMPLATES, MODEL_COMBOS,
    OUTPUT_DIR, REPORTS_DIR, OUTLIER_THRESHOLD,
)


# ── data loading ──────────────────────────────────────────────────────────────

def load_all_results(output_dir: str) -> list:
    records = []
    for combo in MODEL_COMBOS:
        path = os.path.join(output_dir, f"results_{combo['id']}.jsonl")
        if not os.path.exists(path):
            continue
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        records.append(json.loads(line))
                    except json.JSONDecodeError:
                        pass
    return records


# ── aggregation helpers ───────────────────────────────────────────────────────

def agg_by(records: list, key_fn) -> dict:
    groups = defaultdict(list)
    for r in records:
        groups[key_fn(r)].append(r)
    return dict(groups)


def stats(records: list) -> dict:
    if not records:
        return {"total": 0, "success": 0, "failed": 0, "success_rate": 0.0, "avg_latency_s": 0.0}
    success = [r for r in records if r["result"]["success"]]
    failed  = [r for r in records if not r["result"]["success"]]
    latencies = [r["result"]["execution_time_s"] for r in success]
    return {
        "total":        len(records),
        "success":      len(success),
        "failed":       len(failed),
        "success_rate": round(100 * len(success) / len(records), 1),
        "avg_latency_s": round(sum(latencies) / len(latencies), 2) if latencies else 0.0,
    }


# ── similarity & outlier analysis ────────────────────────────────────────────

def compute_similarity_groups(records: list, outlier_threshold: float = 0.35) -> list:
    """
    Groups records by (product_id, query_id). For each group with >= 2 successful
    answers, computes pairwise TF-IDF cosine similarity and identifies outliers
    (models whose avg similarity to the rest is below outlier_threshold).
    Returns groups sorted by avg_group_similarity ascending (most divergent first).
    """
    import difflib

    try:
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.metrics.pairwise import cosine_similarity as sk_cosine
        import numpy as np
        _use_sklearn = True
        _has_numpy   = True
    except ImportError:
        _use_sklearn = False
        try:
            import numpy as np
            _has_numpy = True
        except ImportError:
            _has_numpy = False

    def _mean(values):
        return sum(values) / len(values) if values else 0.0

    groups: dict = defaultdict(list)
    for r in records:
        key = (r["product"]["id"], r["query"]["id"])
        groups[key].append(r)

    results = []
    for (pid, qid), group_recs in groups.items():
        successful  = [r for r in group_recs if r["result"]["success"] and r["result"].get("final_answer")]
        failed_ids  = [r["model_combo"]["id"] for r in group_recs if not r["result"]["success"]]

        if len(successful) < 2:
            continue

        answers      = [r["result"]["final_answer"] for r in successful]
        combo_ids    = [r["model_combo"]["id"]    for r in successful]
        combo_labels = [r["model_combo"]["label"] for r in successful]
        n = len(successful)

        # Build n×n similarity matrix
        use_sk = _use_sklearn
        if use_sk:
            try:
                vec        = TfidfVectorizer(ngram_range=(1, 2), min_df=1)
                tfidf      = vec.fit_transform(answers)
                sim_matrix = [[float(v) for v in row] for row in sk_cosine(tfidf)]
            except Exception:
                use_sk = False

        if not use_sk:
            sim_matrix = [[0.0] * n for _ in range(n)]
            for i in range(n):
                sim_matrix[i][i] = 1.0
                for j in range(i + 1, n):
                    ratio = difflib.SequenceMatcher(None, answers[i], answers[j]).ratio()
                    sim_matrix[i][j] = ratio
                    sim_matrix[j][i] = ratio

        # Per-model avg similarity (excluding self-similarity on diagonal)
        avg_sims = []
        for i in range(n):
            others = [sim_matrix[i][j] for j in range(n) if j != i]
            avg_sims.append(_mean(others))

        all_off       = [sim_matrix[i][j] for i in range(n) for j in range(n) if i != j]
        avg_group_sim = _mean(all_off)

        outliers = [
            {
                "combo_id":                combo_ids[i],
                "label":                   combo_labels[i],
                "avg_similarity_to_others": round(avg_sims[i], 3),
                "answer_preview":           answers[i][:150],
            }
            for i in range(n) if avg_sims[i] < outlier_threshold
        ]

        results.append({
            "product_id":           pid,
            "product_name":         successful[0]["product"]["name"],
            "query_id":             qid,
            "query_type":           successful[0]["query"]["type"],
            "query_text":           successful[0]["query"]["text"],
            "n_models_expected":    len(group_recs),
            "n_successful":         n,
            "n_failed":             len(failed_ids),
            "failed_combo_ids":     failed_ids,
            "avg_group_similarity": round(avg_group_sim, 3),
            "has_outlier":          len(outliers) > 0,
            "outliers":             outliers,
            "model_similarities": [
                {
                    "combo_id":                combo_ids[i],
                    "label":                   combo_labels[i],
                    "avg_similarity_to_others": round(avg_sims[i], 3),
                    "no_answer":               False,
                }
                for i in range(n)
            ] + [
                {"combo_id": cid, "label": cid, "avg_similarity_to_others": None, "no_answer": True}
                for cid in failed_ids
            ],
        })

    results.sort(key=lambda g: g["avg_group_similarity"])
    return results


# ── Markdown report ───────────────────────────────────────────────────────────

def generate_markdown(records: list, reports_dir: str, similarity_groups: list = None) -> str:
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    total_expected = len(PRODUCTS) * len(QUERY_TEMPLATES) * len(MODEL_COMBOS)

    by_combo      = agg_by(records, lambda r: r["model_combo"]["id"])
    by_query_type = agg_by(records, lambda r: r["query"]["type"])
    by_product    = agg_by(records, lambda r: r["product"]["name"])

    overall = stats(records)

    lines = []
    lines.append("# Axis PIA Assistant — Batch Evaluation Report")
    lines.append(f"\n> Generated: {now}  |  Total runs collected: {len(records)} / {total_expected} expected\n")

    # ── Executive Summary ──
    lines.append("## 1. Executive Summary\n")
    lines.append(f"| Metric | Value |")
    lines.append(f"|---|---|")
    lines.append(f"| Total queries collected | {overall['total']} |")
    lines.append(f"| Successful | {overall['success']} ({overall['success_rate']}%) |")
    lines.append(f"| Failed | {overall['failed']} |")
    lines.append(f"| Avg latency (successful) | {overall['avg_latency_s']} s |")
    lines.append(f"| Products tested | {len(PRODUCTS)} |")
    lines.append(f"| Query types | {len(QUERY_TEMPLATES)} |")
    lines.append(f"| Model combos | {len(MODEL_COMBOS)} |")
    lines.append(f"| Reflection enabled | No (pure model comparison) |")
    lines.append("")

    # ── Model Combo Performance ──
    lines.append("## 2. Model Combo Performance\n")
    lines.append("| Combo | Label | Total | Success | Failed | Success Rate | Avg Latency (s) |")
    lines.append("|---|---|---|---|---|---|---|")
    for combo in MODEL_COMBOS:
        cid = combo["id"]
        s   = stats(by_combo.get(cid, []))
        lines.append(
            f"| {cid} | {combo['label']} | {s['total']} | {s['success']} | "
            f"{s['failed']} | {s['success_rate']}% | {s['avg_latency_s']} |"
        )
    lines.append("")

    # ── Query Type Breakdown ──
    lines.append("## 3. Query Type Breakdown\n")
    header = "| Query Type |" + "".join(f" {c['label']} |" for c in MODEL_COMBOS)
    sep    = "|---|" + "---|" * len(MODEL_COMBOS)
    lines.append(header)
    lines.append(sep)
    for qt in QUERY_TEMPLATES:
        qt_records = by_query_type.get(qt["type"], [])
        qt_by_combo = agg_by(qt_records, lambda r: r["model_combo"]["id"])
        row = f"| {qt['type']} |"
        for combo in MODEL_COMBOS:
            s   = stats(qt_by_combo.get(combo["id"], []))
            row += f" {s['success_rate']}% |"
        lines.append(row)
    lines.append("")

    # ── Per-Product Summary ──
    lines.append("## 4. Per-Product Summary\n")
    lines.append("| # | Product | Category | Total | Success | Failed | Avg Latency (s) |")
    lines.append("|---|---|---|---|---|---|---|")
    for product in PRODUCTS:
        s   = stats(by_product.get(product["name"], []))
        flag = " ⚠️" if s["failed"] > 0 else ""
        lines.append(
            f"| {product['id']} | {product['name']}{flag} | {product['category']} | "
            f"{s['total']} | {s['success']} | {s['failed']} | {s['avg_latency_s']} |"
        )
    lines.append("")

    # ── Notable Failures ──
    lines.append("## 5. Notable Failures\n")
    failures = [r for r in records if not r["result"]["success"]]
    if failures:
        lines.append(f"Total failed runs: {len(failures)}\n")
        lines.append("| Run ID | Product | Query Type | Model | Error |")
        lines.append("|---|---|---|---|---|")
        for r in failures[:50]:  # cap at 50 rows
            err = str(r["result"].get("error", "unknown"))[:80].replace("|", "\\|")
            lines.append(
                f"| {r['run_id']} | {r['product']['name']} | {r['query']['type']} "
                f"| {r['model_combo']['label']} | `{err}` |"
            )
    else:
        lines.append("_No failures recorded._")
    lines.append("")

    # ── HITL Analysis ──
    lines.append("## 6. HITL Auto-Accept Events\n")
    hitl = [r for r in records if r["result"].get("hitl_triggered")]
    if hitl:
        lines.append(f"Total HITL triggers (auto-accepted): {len(hitl)}\n")
        lines.append("| Run ID | Model | Query Type |")
        lines.append("|---|---|---|")
        for r in hitl[:20]:
            lines.append(f"| {r['run_id']} | {r['model_combo']['label']} | {r['query']['type']} |")
    else:
        lines.append("_No HITL events recorded (reflection was disabled)._")
    lines.append("")

    # ── Data Reference ──
    lines.append("## 7. Raw Data Reference\n")
    lines.append(f"- Raw results: `data/eval/results_M*.jsonl`")
    lines.append(f"- Checkpoints: `data/eval/checkpoint_M*.json`")
    lines.append(f"- Worker logs:  `data/eval/eval_M*.log`")
    lines.append(f"- This report:  `eval_reports/eval_report.md`")
    lines.append(f"- Dashboard:    `eval_reports/eval_dashboard.html`")
    lines.append("")
    # ── Answer Consensus & Outlier Analysis ──
    lines.append("## 8. Answer Consensus & Outlier Analysis\n")
    if similarity_groups is None:
        lines.append("_Similarity analysis not computed (no data)._\n")
    else:
        groups_with_outlier = [g for g in similarity_groups if g["has_outlier"]]
        groups_full         = [g for g in similarity_groups if not g["has_outlier"]]

        lines.append(f"**Outlier threshold**: avg cosine similarity < {OUTLIER_THRESHOLD} (TF-IDF, unigram+bigram)  ")
        lines.append(f"**Fallback**: `difflib.SequenceMatcher` ratio when scikit-learn is unavailable\n")
        lines.append("| Metric | Value |")
        lines.append("|---|---|")
        lines.append(f"| Total groups analyzed | {len(similarity_groups)} |")
        lines.append(f"| Groups with ≥ 1 outlier | {len(groups_with_outlier)} |")
        lines.append(f"| Full-consensus groups | {len(groups_full)} |")
        lines.append("")

        outlier_freq: dict = defaultdict(int)
        for g in groups_with_outlier:
            for o in g["outliers"]:
                outlier_freq[o["label"]] += 1

        lines.append("### Outlier Frequency by Model\n")
        lines.append("| Model | Times as Outlier |")
        lines.append("|---|---|")
        for combo in MODEL_COMBOS:
            lines.append(f"| {combo['label']} | {outlier_freq.get(combo['label'], 0)} |")
        lines.append("")

        lines.append(f"### Divergent Answer Groups (top 50 of {len(groups_with_outlier)})\n")
        if groups_with_outlier:
            lines.append("| Product | Query Type | Outlier Model | Avg Sim | Answer Preview |")
            lines.append("|---|---|---|---|---|")
            shown = 0
            for g in groups_with_outlier:
                for o in g["outliers"]:
                    if shown >= 50:
                        break
                    preview = o["answer_preview"][:80].replace("|", "\\|").replace("\n", " ")
                    lines.append(
                        f"| {g['product_name']} | {g['query_type']} | {o['label']} "
                        f"| {o['avg_similarity_to_others']:.3f} | `{preview}` |"
                    )
                    shown += 1
        else:
            lines.append("_No outlier groups detected._")
    lines.append("")

    lines.append("---")
    lines.append(f"_Report generated by `scripts/gen_report.py` on {now}_")

    content = "\n".join(lines)
    out_path = os.path.join(reports_dir, "eval_report.md")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(content)
    return out_path


# ── HTML dashboard ────────────────────────────────────────────────────────────

def generate_dashboard(records: list, reports_dir: str, similarity_groups: list = None) -> str:
    now = datetime.now().strftime("%Y-%m-%d %H:%M")

    by_combo      = agg_by(records, lambda r: r["model_combo"]["id"])
    by_query_type = agg_by(records, lambda r: r["query"]["type"])

    combo_labels   = [c["label"] for c in MODEL_COMBOS]
    combo_success  = [stats(by_combo.get(c["id"], []))["success_rate"] for c in MODEL_COMBOS]
    combo_latency  = [stats(by_combo.get(c["id"], []))["avg_latency_s"] for c in MODEL_COMBOS]
    combo_failed   = [stats(by_combo.get(c["id"], []))["failed"] for c in MODEL_COMBOS]

    # Heatmap data: query_type × combo
    heatmap_labels_y = [qt["type"] for qt in QUERY_TEMPLATES]
    heatmap_data = []
    for qt in QUERY_TEMPLATES:
        row = []
        qt_recs = by_query_type.get(qt["type"], [])
        qt_by_combo = agg_by(qt_recs, lambda r: r["model_combo"]["id"])
        for combo in MODEL_COMBOS:
            row.append(stats(qt_by_combo.get(combo["id"], []))["success_rate"])
        heatmap_data.append(row)

    # Table data (all records, capped at 2100)
    table_rows = []
    for r in records:
        ans = (r["result"].get("final_answer") or "")[:120].replace("<", "&lt;").replace(">", "&gt;")
        err = (r["result"].get("error") or "")[:80]
        table_rows.append({
            "run_id":    r["run_id"],
            "product":   r["product"]["name"],
            "query":     r["query"]["type"],
            "model":     r["model_combo"]["label"],
            "success":   r["result"]["success"],
            "latency":   r["result"]["execution_time_s"],
            "answer":    ans,
            "error":     err,
        })

    palette = [
        "#3b82f6","#10b981","#f59e0b","#ef4444","#8b5cf6","#06b6d4","#f97316"
    ]
    combo_colors = json.dumps(palette[:len(MODEL_COMBOS)])

    # Similarity / outlier data
    _outlier_counts = {c["label"]: 0 for c in MODEL_COMBOS}
    _divergent_rows = []
    if similarity_groups:
        for g in similarity_groups:
            for o in g["outliers"]:
                if o["label"] in _outlier_counts:
                    _outlier_counts[o["label"]] += 1
            if g["has_outlier"]:
                for o in g["outliers"]:
                    _divergent_rows.append({
                        "product":    g["product_name"],
                        "query_type": g["query_type"],
                        "outlier":    o["label"],
                        "avg_sim":    round(o["avg_similarity_to_others"], 3),
                        "preview":    o["answer_preview"][:100]
                                      .replace("<", "&lt;").replace(">", "&gt;"),
                    })
    outlier_counts_list = [_outlier_counts.get(c["label"], 0) for c in MODEL_COMBOS]
    n_outlier_groups    = sum(1 for g in (similarity_groups or []) if g["has_outlier"])
    n_sim_groups_total  = len(similarity_groups) if similarity_groups else 0

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Axis PIA — Eval Dashboard</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.0/dist/chart.umd.min.js"></script>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{ font-family: 'Inter', system-ui, sans-serif; background: #f1f5f9; color: #0f172a; }}
  .header {{ background: #1e3a8a; color: #fff; padding: 24px 40px; }}
  .header h1 {{ font-size: 22px; font-weight: 700; }}
  .header p  {{ font-size: 13px; opacity: .75; margin-top: 4px; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fit,minmax(380px,1fr));
           gap: 20px; padding: 28px 40px; }}
  .card {{ background: #fff; border-radius: 14px; padding: 20px 24px;
           box-shadow: 0 2px 8px rgba(0,0,0,.07); }}
  .card h2 {{ font-size: 14px; font-weight: 700; color: #475569; margin-bottom: 16px;
              text-transform: uppercase; letter-spacing: .5px; }}
  .stat-row {{ display: flex; gap: 16px; flex-wrap: wrap; padding: 0 40px 4px; }}
  .stat {{ background: #fff; border-radius: 12px; padding: 16px 24px;
           box-shadow: 0 1px 4px rgba(0,0,0,.07); flex: 1; min-width: 140px; }}
  .stat .val {{ font-size: 28px; font-weight: 800; color: #1e3a8a; }}
  .stat .lbl {{ font-size: 12px; color: #94a3b8; margin-top: 2px; }}
  .wide {{ grid-column: 1 / -1; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 12px; }}
  th {{ background: #f8fafc; padding: 8px 10px; text-align: left;
        font-weight: 600; color: #475569; border-bottom: 1px solid #e2e8f0; }}
  td {{ padding: 7px 10px; border-bottom: 1px solid #f1f5f9; }}
  tr:hover td {{ background: #f8fafc; }}
  .badge {{ display:inline-block; padding:2px 8px; border-radius:999px; font-size:11px;
            font-weight:600; }}
  .ok  {{ background:#d1fae5; color:#065f46; }}
  .fail{{ background:#fee2e2; color:#991b1b; }}
  input[type=text] {{ width:100%; padding:8px 12px; border:1px solid #e2e8f0;
                      border-radius:8px; font-size:13px; margin-bottom:12px; }}
  .chart-wrap {{ position:relative; height:280px; }}
</style>
</head>
<body>
<div class="header">
  <h1>Axis PIA Assistant — Evaluation Dashboard</h1>
  <p>Generated: {now} &nbsp;·&nbsp; {len(records)} runs collected &nbsp;·&nbsp;
     {len(MODEL_COMBOS)} model combos &nbsp;·&nbsp; reflection OFF</p>
</div>

<div class="stat-row" style="margin-top:24px;">
  <div class="stat"><div class="val">{len(records)}</div><div class="lbl">Runs Collected</div></div>
  <div class="stat"><div class="val">{sum(1 for r in records if r['result']['success'])}</div><div class="lbl">Successful</div></div>
  <div class="stat"><div class="val">{sum(1 for r in records if not r['result']['success'])}</div><div class="lbl">Failed</div></div>
  <div class="stat"><div class="val">{round(sum(r['result']['execution_time_s'] for r in records if r['result']['success']) / max(1, sum(1 for r in records if r['result']['success'])), 1)}s</div><div class="lbl">Avg Latency</div></div>
  <div class="stat"><div class="val">{n_outlier_groups}</div><div class="lbl">Outlier Groups / {n_sim_groups_total}</div></div>
</div>

<div class="grid">

  <div class="card">
    <h2>Success Rate by Model Combo (%)</h2>
    <div class="chart-wrap">
      <canvas id="barSuccess"></canvas>
    </div>
  </div>

  <div class="card">
    <h2>Avg Latency by Model Combo (s)</h2>
    <div class="chart-wrap">
      <canvas id="barLatency"></canvas>
    </div>
  </div>

  <div class="card">
    <h2>Failed Queries by Model Combo</h2>
    <div class="chart-wrap">
      <canvas id="pieFailed"></canvas>
    </div>
  </div>

  <div class="card wide">
    <h2>Success Rate Heatmap — Query Type × Model Combo (%)</h2>
    <div style="overflow-x:auto;">
      <table id="heatmapTable">
        <thead>
          <tr><th>Query Type</th>{"".join(f"<th>{c['label']}</th>" for c in MODEL_COMBOS)}</tr>
        </thead>
        <tbody id="heatmapBody"></tbody>
      </table>
    </div>
  </div>

  <div class="card">
    <h2>Outlier Count by Model</h2>
    <div class="chart-wrap">
      <canvas id="barOutlier"></canvas>
    </div>
  </div>

  <div class="card wide">
    <h2>Divergent Answer Groups ({len(_divergent_rows)} entries across {n_outlier_groups} groups)</h2>
    <input type="text" id="outlierSearch" placeholder="Search by product, query type, model…" oninput="filterOutlierTable()">
    <div style="max-height:400px;overflow-y:auto;">
      <table id="outlierTable">
        <thead>
          <tr>
            <th>Product</th><th>Query Type</th><th>Outlier Model</th>
            <th>Avg Similarity</th><th>Answer Preview</th>
          </tr>
        </thead>
        <tbody id="outlierBody"></tbody>
      </table>
    </div>
  </div>

  <div class="card wide">
    <h2>All Runs ({len(records)} total)</h2>
    <input type="text" id="tableSearch" placeholder="Search by product, query type, model, run ID…" oninput="filterTable()">
    <div style="max-height:480px;overflow-y:auto;">
      <table id="resultsTable">
        <thead>
          <tr>
            <th>Run ID</th><th>Product</th><th>Query Type</th><th>Model</th>
            <th>Status</th><th>Latency</th><th>Answer (preview)</th>
          </tr>
        </thead>
        <tbody id="resultsBody"></tbody>
      </table>
    </div>
  </div>

</div>

<script>
const COMBOS         = {json.dumps(combo_labels)};
const COLORS         = {combo_colors};
const SUCCESS        = {json.dumps(combo_success)};
const LATENCY        = {json.dumps(combo_latency)};
const FAILED         = {json.dumps(combo_failed)};
const HM_Y           = {json.dumps(heatmap_labels_y)};
const HM_DATA        = {json.dumps(heatmap_data)};
const ROWS           = {json.dumps(table_rows)};
const OUTLIER_COUNTS = {json.dumps(outlier_counts_list)};
const OUTLIER_ROWS   = {json.dumps(_divergent_rows)};

// Bar: success rate
new Chart(document.getElementById('barSuccess'), {{
  type: 'bar',
  data: {{ labels: COMBOS, datasets: [{{ data: SUCCESS, backgroundColor: COLORS,
    borderRadius: 6, borderSkipped: false }}] }},
  options: {{ responsive:true, maintainAspectRatio:false, plugins:{{ legend:{{display:false}} }},
    scales:{{ y:{{ min:0, max:100, ticks:{{ callback: v => v+'%' }} }} }} }}
}});

// Bar: latency
new Chart(document.getElementById('barLatency'), {{
  type: 'bar',
  data: {{ labels: COMBOS, datasets: [{{ data: LATENCY, backgroundColor: COLORS,
    borderRadius: 6, borderSkipped: false }}] }},
  options: {{ responsive:true, maintainAspectRatio:false, plugins:{{ legend:{{display:false}} }},
    scales:{{ y:{{ beginAtZero:true, ticks:{{ callback: v => v+'s' }} }} }} }}
}});

// Pie: failures
new Chart(document.getElementById('pieFailed'), {{
  type: 'doughnut',
  data: {{ labels: COMBOS, datasets: [{{ data: FAILED, backgroundColor: COLORS, borderWidth:2 }}] }},
  options: {{ responsive:true, maintainAspectRatio:false,
    plugins:{{ legend:{{ position:'right' }} }} }}
}});

// Bar: outlier count by model
new Chart(document.getElementById('barOutlier'), {{
  type: 'bar',
  data: {{ labels: COMBOS, datasets: [{{ data: OUTLIER_COUNTS, backgroundColor: COLORS,
    borderRadius: 6, borderSkipped: false }}] }},
  options: {{ responsive:true, maintainAspectRatio:false, plugins:{{ legend:{{display:false}} }},
    scales:{{ y:{{ beginAtZero:true, ticks:{{ stepSize:1 }} }} }} }}
}});

// Outlier / divergent groups table
const oTbody = document.getElementById('outlierBody');
OUTLIER_ROWS.forEach(r => {{
  const tr = document.createElement('tr');
  const simColor = r.avg_sim < 0.2 ? '#dc2626' : r.avg_sim < 0.35 ? '#ea580c' : '#64748b';
  tr.innerHTML = `
    <td>${{r.product}}</td>
    <td>${{r.query_type}}</td>
    <td><span class="badge" style="background:#fee2e2;color:#991b1b">${{r.outlier}}</span></td>
    <td style="font-weight:700;color:${{simColor}}">${{r.avg_sim.toFixed(3)}}</td>
    <td style="max-width:320px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap"
        title="${{r.preview}}">${{r.preview}}</td>
  `;
  oTbody.appendChild(tr);
}});

function filterOutlierTable() {{
  const q = document.getElementById('outlierSearch').value.toLowerCase();
  document.querySelectorAll('#outlierBody tr').forEach(tr => {{
    tr.style.display = tr.textContent.toLowerCase().includes(q) ? '' : 'none';
  }});
}}

// Heatmap table
const hBody = document.getElementById('heatmapBody');
HM_Y.forEach((qt, i) => {{
  const tr = document.createElement('tr');
  tr.innerHTML = `<td><strong>${{qt}}</strong></td>`;
  HM_DATA[i].forEach(v => {{
    const bg = v >= 90 ? '#d1fae5' : v >= 70 ? '#fef9c3' : v > 0 ? '#fee2e2' : '#f1f5f9';
    const color = v >= 90 ? '#065f46' : v >= 70 ? '#713f12' : '#991b1b';
    tr.innerHTML += `<td style="background:${{bg}};color:${{color}};font-weight:600;text-align:center">${{v}}%</td>`;
  }});
  hBody.appendChild(tr);
}});

// Results table
const tbody = document.getElementById('resultsBody');
ROWS.forEach(r => {{
  const tr = document.createElement('tr');
  const badge = r.success
    ? '<span class="badge ok">✓ OK</span>'
    : '<span class="badge fail">✗ FAIL</span>';
  tr.innerHTML = `
    <td><code style="font-size:11px">${{r.run_id}}</code></td>
    <td>${{r.product}}</td>
    <td>${{r.query}}</td>
    <td>${{r.model}}</td>
    <td>${{badge}}</td>
    <td>${{r.latency}}s</td>
    <td style="max-width:260px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap"
        title="${{r.answer || r.error}}">${{r.answer || ('<em style=color:#ef4444>' + r.error + '</em>')}}</td>
  `;
  tbody.appendChild(tr);
}});

function filterTable() {{
  const q = document.getElementById('tableSearch').value.toLowerCase();
  document.querySelectorAll('#resultsBody tr').forEach(tr => {{
    tr.style.display = tr.textContent.toLowerCase().includes(q) ? '' : 'none';
  }});
}}
</script>
</body>
</html>"""

    out_path = os.path.join(reports_dir, "eval_dashboard.html")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)
    return out_path


# ── main ──────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Generate eval report and dashboard")
    parser.add_argument("--output-dir",  default=OUTPUT_DIR)
    parser.add_argument("--reports-dir", default=REPORTS_DIR)
    args = parser.parse_args()

    os.makedirs(args.reports_dir, exist_ok=True)

    print("Loading results…")
    records = load_all_results(args.output_dir)
    print(f"  {len(records)} records loaded from {args.output_dir}")

    if not records:
        print("No results found. Run `python scripts/run_eval.py` first.")
        return

    print("Computing answer similarity groups…")
    similarity_groups = compute_similarity_groups(records, OUTLIER_THRESHOLD)
    n_outliers = sum(1 for g in similarity_groups if g["has_outlier"])
    print(f"  {len(similarity_groups)} groups analyzed, {n_outliers} with outliers")

    sim_json_path = os.path.join(args.reports_dir, "similarity_analysis.json")
    with open(sim_json_path, "w", encoding="utf-8") as f:
        json.dump(similarity_groups, f, indent=2, ensure_ascii=False)
    print(f"  → {sim_json_path}")

    print("Generating Markdown report…")
    md_path = generate_markdown(records, args.reports_dir, similarity_groups)
    print(f"  → {md_path}")

    print("Generating HTML dashboard…")
    html_path = generate_dashboard(records, args.reports_dir, similarity_groups)
    print(f"  → {html_path}")

    print("\nDone.")


if __name__ == "__main__":
    main()
