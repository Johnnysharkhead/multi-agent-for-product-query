"""
Production-oriented dashboard web app for Axis PIA.

Routes:
  - /dashboard/                 : history list (thread-scoped)
  - /dashboard/{trace_id}       : metrics dashboard page for a specific trace

This server reuses the existing metrics and dashboard HTML rendering logic from
`eval_dashboard_web.py` and only adds routing/history UX.
"""

import argparse
import html
import http.server
import os
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import parse_qs, unquote, urlparse

from dotenv import load_dotenv

from eval_dashboard_web import build_html, collect_metrics
from quick_eval_dashboard import connect_langfuse


HISTORY_CUTOFF_DATE = os.getenv("HISTORY_CUTOFF_DATE", "2026-04-13")


def _tz(dt):
    if dt and hasattr(dt, "tzinfo") and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _history_cutoff_start() -> datetime:
    try:
        dt = datetime.strptime(HISTORY_CUTOFF_DATE, "%Y-%m-%d")
    except Exception:
        dt = datetime(2026, 4, 13)
    return dt.astimezone().replace(hour=0, minute=0, second=0, microsecond=0)


def _is_since_today(trace) -> bool:
    ts = _tz(getattr(trace, "timestamp", None))
    if not ts:
        return False
    return ts >= _history_cutoff_start()


def _extract_trace_meta(trace) -> dict:
    """Extract latency from a trace object (best-effort)."""
    latency = getattr(trace, "latency", None)
    latency_s = f"{float(latency):.1f}s" if latency is not None else None
    metadata = getattr(trace, "metadata", {}) or {}
    tester_email = (
        metadata.get("tester_email")
        or metadata.get("user_email")
        or metadata.get("user_id")
        or "unknown@axis.com"
    )
    return {
        "latency_s": latency_s,
        "tester_email": str(tester_email),
    }


def _extract_query_from_trace(trace) -> str:
    raw_in = getattr(trace, "input", None)
    if isinstance(raw_in, dict):
        msgs = raw_in.get("messages", [{}])
        if isinstance(msgs, list) and msgs and isinstance(msgs[0], dict):
            return str(msgs[0].get("content", ""))
        return str(raw_in)
    return str(raw_in or "")


def _thread_id_from_trace_id(client, trace_id: str) -> str:
    trace = client.api.trace.get(trace_id)
    metadata = getattr(trace, "metadata", {}) or {}
    return str(metadata.get("thread_id", "") or "")


def _parse_positive_int(value: str, default: int) -> int:
    try:
        parsed = int(value)
        return parsed if parsed > 0 else default
    except Exception:
        return default


def _list_traces_page(client, page: int, page_size: int):
    safe_page = max(1, int(page or 1))
    safe_page_size = max(1, min(int(page_size or 20), 100))

    scan_page = 1
    filtered_all = []
    cutoff_start = _history_cutoff_start()

    while True:
        result = client.api.trace.list(
            page=scan_page,
            limit=safe_page_size,
            order_by="timestamp.DESC",
        )
        batch = result.data or []
        if not batch:
            break

        for trace in batch:
            ts = _tz(getattr(trace, "timestamp", None))
            if ts and ts >= cutoff_start:
                filtered_all.append(trace)

        oldest_ts = _tz(getattr(batch[-1], "timestamp", None))
        if (oldest_ts and oldest_ts < cutoff_start) or len(batch) < safe_page_size:
            break

        scan_page += 1
        if scan_page > 50:
            break

    start_idx = (safe_page - 1) * safe_page_size
    end_idx = start_idx + safe_page_size
    page_items = filtered_all[start_idx:end_idx]
    has_next = len(filtered_all) > end_idx
    return page_items, has_next


def _list_traces_for_thread(client, thread_id: str, limit: int = 100):
    safe_limit = max(1, min(int(limit or 100), 100))
    result = client.api.trace.list(limit=safe_limit, order_by="timestamp.DESC")
    traces = result.data or []
    filtered = [
        t for t in traces
        if ((getattr(t, "metadata", {}) or {}).get("thread_id") == thread_id) and _is_since_today(t)
    ]

    def _ts(t):
        ts = getattr(t, "timestamp", None)
        return _tz(ts) if ts else datetime.min.replace(tzinfo=timezone.utc)

    return sorted(filtered, key=_ts, reverse=True)


def _history_page(
    thread_id: Optional[str],
    traces: list,
    error: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
    has_next: bool = False,
    scope: str = "all",
) -> str:
    title = "Dashboard History"
    escaped_thread = html.escape(thread_id or "")

    if scope == "all":
        subtitle = f"Scope: All traces (from {html.escape(HISTORY_CUTOFF_DATE)} 00:00)"
    elif thread_id:
        subtitle = f"Scope: thread {escaped_thread} (from {html.escape(HISTORY_CUTOFF_DATE)} 00:00)"
    else:
        subtitle = "Scope: filtered"

    nav_html = ""
    if scope == "all":
        prev_link = (
            f"<a class='pager-link' href='/dashboard/?page={page - 1}&page_size={page_size}'>← Prev</a>"
            if page > 1 else "<span class='pager-link disabled'>← Prev</span>"
        )
        next_link = (
            f"<a class='pager-link' href='/dashboard/?page={page + 1}&page_size={page_size}'>Next →</a>"
            if has_next else "<span class='pager-link disabled'>Next →</span>"
        )
        nav_html = (
            f"<div class='pager'>"
            f"<span class='pager-meta'>Page {page} · Page size {page_size}</span>"
            f"<span class='pager-actions'>{prev_link}{next_link}</span>"
            f"</div>"
        )

    if error:
        content = f"<div class='empty'>⚠️ Failed to load history: {html.escape(error)}</div>"
    elif not traces:
        if scope == "all":
            content = "<div class='empty'>No traces found in Langfuse.</div>"
        elif thread_id:
            content = f"<div class='empty'>No traces found for thread <code>{escaped_thread}</code>.</div>"
        else:
            content = "<div class='empty'>No traces found for the current filter.</div>"
    else:
        rows = []
        for t in traces:
            trace_id = str(getattr(t, "id", ""))
            query = _extract_query_from_trace(t) or "(empty query)"
            query_preview = query.strip().replace("\n", " ")
            if len(query_preview) > 160:
                query_preview = query_preview[:157] + "..."
            ts = getattr(t, "timestamp", None)
            ts_text = _tz(ts).strftime("%Y-%m-%d %H:%M:%S") if ts else ""

            tm = _extract_trace_meta(t)
            chips = []
            chips.append(f'<span class="chip chip-email">{html.escape(tm["tester_email"])}</span>')
            if tm["latency_s"]:
                chips.append(f'<span class="chip chip-latency">{html.escape(tm["latency_s"])}</span>')
            chips_html = "".join(chips)

            rows.append(
                f"""
                <a class="item" href="/dashboard/{html.escape(trace_id)}" target="_blank" rel="noopener noreferrer">
                  <div class="trace">{html.escape(trace_id)}</div>
                  <div class="query">{html.escape(query_preview)}</div>
                  <div class="item-meta-row">
                    <span class="ts">{html.escape(ts_text)}</span>
                    <span class="chips">{chips_html}</span>
                  </div>
                </a>
                """
            )
        content = "\n".join(rows)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{title}</title>
  <style>
    :root {{
      --bg: #0b1020;
      --panel: #121932;
      --text: #eef2ff;
      --muted: #a8b1d1;
      --border: #2a3358;
      --accent: #60a5fa;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      background: var(--bg);
      color: var(--text);
      font-family: Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
    }}
    .container {{ max-width: 1100px; margin: 28px auto; padding: 0 16px; }}
    h1 {{ margin: 0 0 8px 0; font-size: 28px; }}
    .sub {{ color: var(--muted); margin-bottom: 20px; }}
    .pager {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 14px; color: var(--muted); font-size: 13px; }}
    .pager-actions {{ display: flex; gap: 10px; }}
    .pager-link {{ color: #93c5fd; text-decoration: none; padding: 4px 8px; border: 1px solid var(--border); border-radius: 8px; }}
    .pager-link.disabled {{ color: #6b7280; border-color: #374151; }}
    .list {{ display: grid; gap: 10px; }}
    .item {{
      display: block;
      text-decoration: none;
      color: inherit;
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 14px 16px;
      transition: border-color 0.15s ease;
    }}
    .item:hover {{ border-color: var(--accent); }}
    .trace {{ font-size: 12px; color: #93c5fd; margin-bottom: 4px; word-break: break-all; }}
    .query {{ font-size: 14px; margin-bottom: 8px; }}
    .item-meta-row {{ display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }}
    .ts {{ font-size: 12px; color: var(--muted); white-space: nowrap; }}
    .chips {{ display: flex; gap: 6px; flex-wrap: wrap; }}
    .chip {{
      font-size: 11px; padding: 2px 8px; border-radius: 20px;
      white-space: nowrap; font-weight: 500;
    }}
        .chip-email {{ background: #1f2d63; color: #bfd2ff; border: 1px solid #5f7de8aa; }}
    .chip-latency {{ background: #1a3a2a; color: #6ee7b7; border: 1px solid #059669aa; }}
    .empty {{
      background: var(--panel);
      border: 1px dashed var(--border);
      border-radius: 12px;
      padding: 16px;
      color: var(--muted);
    }}
    code {{ background: #1c2446; border: 1px solid #2f3b6b; border-radius: 6px; padding: 1px 6px; }}
  </style>
</head>
<body>
  <div class="container">
    <h1>Dashboard History</h1>
        <div class="sub">{subtitle}</div>
        {nav_html}
    <div class="list">{content}</div>
  </div>
</body>
</html>
"""


def _error_page(title: str, message: str, status_code: int = 500) -> tuple[str, int]:
    page = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{html.escape(title)}</title>
  <style>
    body {{ margin: 0; font-family: Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: #0b1020; color: #eef2ff; }}
    .wrap {{ max-width: 800px; margin: 48px auto; padding: 0 16px; }}
    .box {{ background: #121932; border: 1px solid #2a3358; border-radius: 12px; padding: 18px; }}
    .hint {{ color: #a8b1d1; margin-top: 8px; }}
    a {{ color: #93c5fd; }}
  </style>
</head>
<body>
  <div class="wrap">
    <div class="box">
      <h2>{html.escape(title)}</h2>
      <div>{html.escape(message)}</div>
      <div class="hint"><a href="/dashboard/">Back to history</a></div>
    </div>
  </div>
</body>
</html>
"""
    return page, status_code


def create_handler():
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urlparse(self.path)
            path = parsed.path

            if path in ("/dashboard", "/dashboard/"):
                self._serve_history(parsed)
                return

            if path.startswith("/dashboard/"):
                trace_id = unquote(path[len("/dashboard/"):]).strip("/")
                if not trace_id:
                    self._serve_history(parsed)
                    return
                self._serve_trace(trace_id)
                return

            page, status = _error_page("Not Found", "Only /dashboard/ and /dashboard/{trace_id} are supported.", 404)
            self._send_html(page, status)

        def _serve_history(self, parsed):
            query = parse_qs(parsed.query or "")
            thread_id = (query.get("thread_id", [""])[0] or "").strip()
            trace_id = (query.get("trace_id", [""])[0] or "").strip()
            page = _parse_positive_int((query.get("page", ["1"])[0] or "1").strip(), 1)
            page_size = _parse_positive_int((query.get("page_size", ["20"])[0] or "20").strip(), 20)
            page_size = min(page_size, 100)

            traces = []
            error = None
            has_next = False
            scope = "all"
            if thread_id or trace_id:
                scope = "thread"
                try:
                    load_dotenv()
                    client = connect_langfuse()
                    if not thread_id and trace_id:
                        thread_id = _thread_id_from_trace_id(client, trace_id)
                    traces = _list_traces_for_thread(client, thread_id=thread_id)
                except BaseException as e:
                    error = str(e)
            else:
                try:
                    load_dotenv()
                    client = connect_langfuse()
                    traces, has_next = _list_traces_page(client, page=page, page_size=page_size)
                except BaseException as e:
                    error = str(e)

            body = _history_page(
                thread_id=thread_id,
                traces=traces,
                error=error,
                page=page,
                page_size=page_size,
                has_next=has_next,
                scope=scope,
            )
            self._send_html(body, 200)

        def _serve_trace(self, trace_id: str):
            try:
                m = collect_metrics(trace_id)
                page = build_html(m)
                self._send_html(page, 200)
            except BaseException as e:
                page, status = _error_page("Failed to render dashboard", str(e), 500)
                self._send_html(page, status)

        def _send_html(self, body: str, status_code: int):
            self.send_response(status_code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body.encode("utf-8"))

        def log_message(self, fmt, *args):
            pass

    return Handler


class ReuseServer(http.server.ThreadingHTTPServer):
    allow_reuse_address = True


def run_server(host: str, port: int):
    server = ReuseServer((host, port), create_handler())
    print(f"Dashboard web app listening on http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main():
    parser = argparse.ArgumentParser(description="Axis PIA Dashboard Web App")
    parser.add_argument("--host", type=str, default=os.getenv("DASHBOARD_HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.getenv("DASHBOARD_PORT", "8501")))
    args = parser.parse_args()
    run_server(args.host, args.port)


if __name__ == "__main__":
    main()
