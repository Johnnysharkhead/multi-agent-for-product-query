"""
Shared requests.Session singleton for all PIA API tools.

Reusing one session across all tool calls allows TCP connection keep-alive,
eliminating repeated TLS handshakes on every tool invocation.
"""

import os
import requests
from dotenv import load_dotenv

load_dotenv()

_session: requests.Session | None = None


def get_pia_session() -> requests.Session:
    """Return the shared PIA API session, creating it on first call."""
    global _session
    if _session is None:
        _session = requests.Session()
        _session.headers["accept"] = "application/json"
        token = os.getenv("PIA_GATEWAY_TOKEN", "")
        _session.headers["Authorization"] = f"Bearer {token}".strip()
    return _session
