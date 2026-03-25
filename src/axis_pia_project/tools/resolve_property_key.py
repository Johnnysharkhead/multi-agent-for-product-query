"""
Level 3 deterministic property-key resolver.

Looks up user's natural-language property name against a curated synonym
dictionary.  Hits are returned instantly (no LLM, no API call).  Misses
fall back to a lightweight substring search across all prodsel property
names so the LLM receives a short candidate list instead of the full
249-row table.
"""

import json
from typing import Dict, Any
from langchain_community.tools import tool

from axis_pia_project.prompts.property_reference import (
    SYNONYM_TO_PROPERTY_KEY,
    load_property_reference_table,
)


def _fuzzy_candidates(query: str, max_results: int = 5) -> list[dict]:
    """
    Return up to *max_results* property entries whose propertyKey or
    propertyName contains *query* as a substring (case-insensitive).
    """
    query_lower = query.lower()
    table_text = load_property_reference_table()
    candidates = []
    for line in table_text.split("\n")[2:]:          # skip header rows
        cols = [c.strip() for c in line.split("|") if c.strip()]
        if len(cols) < 3:
            continue
        p_key, p_name, p_type = cols[0], cols[1], cols[2]
        if query_lower in p_key.lower() or query_lower in p_name.lower():
            candidates.append({"propertyKey": p_key, "propertyName": p_name, "type": p_type})
            if len(candidates) >= max_results:
                break
    return candidates


@tool
def resolve_property_key(user_property_name: str) -> str:
    """
    [Step 2 of 4] Resolves a user's natural-language property name to the
    exact API propertyKey using a curated synonym dictionary.

    Call this tool ONCE PER property_name extracted from Step 1
    (convert_natural_language_to_property_conditions).

    Input:
        user_property_name (str): The property name in the user's own
            wording, e.g. "two-way audio", "built-in IR", "PTZ", "outdoor".

    Output (JSON string):
        On hit  → {"status":"resolved", "propertyKey":"twoWayAudio",
                    "value":"true"  // optional suggested value
                   }
        On miss → {"status":"unresolved",
                    "candidates":[{"propertyKey":...,"propertyName":...},...],
                    "hint":"Pick the best candidate from the list or from the
                            Property Reference Table in your system prompt."
                   }

    After calling this tool for every property, proceed to Step 3
    (validate values) and then Step 4 (execute filter).
    """
    normalized = user_property_name.lower().strip()

    # ── 1. Exact match in synonym dictionary ──
    if normalized in SYNONYM_TO_PROPERTY_KEY:
        entry = SYNONYM_TO_PROPERTY_KEY[normalized]
        result: Dict[str, Any] = {
            "status": "resolved",
            "propertyKey": entry["key"],
        }
        if "value" in entry:
            result["suggestedValue"] = entry["value"]
        return json.dumps(result)

    # ── 2. Substring match against synonym dictionary keys ──
    # Try both directions: query ⊂ synonym  OR  synonym ⊂ query
    for synonym, entry in SYNONYM_TO_PROPERTY_KEY.items():
        if normalized in synonym or synonym in normalized:
            result = {
                "status": "resolved",
                "propertyKey": entry["key"],
                "matchedSynonym": synonym,
            }
            if "value" in entry:
                result["suggestedValue"] = entry["value"]
            return json.dumps(result)

    # ── 3. Fuzzy search across prodsel property names ──
    candidates = _fuzzy_candidates(normalized)
    return json.dumps({
        "status": "unresolved",
        "query": user_property_name,
        "candidates": candidates,
        "hint": (
            "No exact synonym found. Pick the best candidate from the list "
            "above, or look up the Property Reference Table in your system "
            "prompt. Do NOT guess — if unsure, ask the user for clarification."
        ),
    })
