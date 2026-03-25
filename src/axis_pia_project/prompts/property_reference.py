"""
Generates a markdown property reference table from properties-full-schema.json.
Injected into agent system prompts so the LLM can resolve property names → propertyKeys
without needing the get_property_key tool call.
"""

import json
import os
from pathlib import Path
from functools import lru_cache


def _resolve_schema_path() -> Path:
    env_path = os.getenv("PROPERTY_SCHEMA_PATH")
    candidates = []
    if env_path:
        candidates.append(Path(env_path))

    current_file = Path(__file__).resolve()
    candidates.extend([
        Path.cwd() / "properties-full-schema.json",
        Path("/app/properties-full-schema.json"),
        current_file.parents[3] / "properties-full-schema.json",
    ])

    for candidate in candidates:
        if candidate.exists() and candidate.is_file():
            return candidate

    searched = "\n".join(f"- {path}" for path in candidates)
    raise FileNotFoundError(
        "properties-full-schema.json not found. Checked:\n"
        f"{searched}\n"
        "Set PROPERTY_SCHEMA_PATH to an absolute file path if needed."
    )


@lru_cache(maxsize=1)
def load_property_reference_table() -> str:
    """
    Load properties-full-schema.json and return a markdown table string
    with columns: propertyKey | propertyName | type.

    Cached so it's only built once per process.
    """
    schema_path = _resolve_schema_path()
    with open(schema_path, encoding="utf-8") as f:
        properties = json.load(f)

    lines = [
        "| propertyKey | propertyName | type |",
        "|-------------|-------------|------|",
    ]
    for prop in properties:
        key = prop.get("propertyKey", "")
        name = prop.get("propertyName", "")
        ptype = prop.get("type", "")
        lines.append(f"| {key} | {name} | {ptype} |")

    return "\n".join(lines)


# Common abbreviation / synonym hints that LLMs benefit from seeing explicitly.
# These cover the top-20 high-frequency user queries that are hardest to resolve.
PROPERTY_DISAMBIGUATION_RULES = """
**Resolution Rules:**
1. ONLY use propertyKey values from the table below. NEVER invent or guess a key.
2. If the user's wording is ambiguous (e.g., "resolution"), prefer the most commonly
   queried variant (maxVideoResolution) unless context clearly indicates otherwise
   (e.g., "HDMI resolution" → maxHDMIresolution).
3. Recognize common abbreviations and synonyms:
   - "resolution" / "max resolution" → maxVideoResolution
   - "horizontal field of view" / "FOV" / "FoV" → horizontalFoV
   - "IR" / "built-in IR" / "infrared LEDs" → IRLEDs
   - "WDR" / "wide dynamic range" → WideDynamicRange
   - "EIS" / "electronic image stabilization" → imageStabilization
   - "DLPU" / "deep learning processing unit" → processor
   - "autofocus" → autoBackFocus
   - "remote zoom" → remoteZoom
   - "remote focus" → remoteFocus
   - "power consumption" → powerConsumptionW
   - "operating temperature" → operationalTemperatureC
   - "vandal resistant" / "vandal proof" / "IK rating" → vandalRating
   - "IP rating" / "ingress protection" → IPRating
   - "optical zoom" → opticalZoom
   - "day/night" / "day night" → dayNightFunc
   - "local storage" / "SD card" → localStorage
   - "audio" / "audio support" → audioSupport
   - "I/O" / "IO ports" / "digital I/O" → digitalIO
   - "sustainability" → sustainability
   - "optimized IR" → optimizedIR
   - "lightfinder" / "low light" → lightfinder
4. For boolean properties (type = boolean), the value is always true/false.
   You do NOT need to call get_property_distinct_values for boolean properties.
5. For conceptual queries (e.g., "good in dark environments"), identify ALL relevant
   technical properties from the table and query each one. Example:
   "dark environments" → lightfinder, IRLEDs, minimumIllumination, WideDynamicRange
"""


def build_property_reference_prompt_section() -> str:
    """
    Returns the full prompt section (rules + table) ready to be appended
    to an agent's system prompt.
    """
    table = load_property_reference_table()
    return f"""
---

## Property Reference Table

Below is the **complete list of all 526 Axis product properties**.
When the user mentions a property, resolve it to the exact `propertyKey` from this table.
Do NOT call `get_property_key` — resolve the key yourself using this table.

{PROPERTY_DISAMBIGUATION_RULES}

{table}
"""
