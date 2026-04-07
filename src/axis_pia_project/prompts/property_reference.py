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
    with columns: propertyKey | propertyName | type | allowedValues.

    Only includes properties tagged with 'prodsel' (product selector),
    reducing the table from 526 to 249 entries for better signal-to-noise.

    Cached so it's only built once per process.
    """
    schema_path = _resolve_schema_path()
    with open(schema_path, encoding="utf-8") as f:
        properties = json.load(f)

    lines = [
        "| propertyKey | propertyName | type | allowedValues |",
        "|-------------|-------------|------|---------------|",
    ]
    for prop in properties:
        if "prodsel" not in prop.get("tags", []):
            continue

        key = prop.get("propertyKey", "")
        name = prop.get("propertyName", "")
        ptype = prop.get("type", "")

        allowed = prop.get("allowedValues") or []
        if allowed:
            values_str = ", ".join(av.get("value", "") for av in allowed[:15])
            if len(allowed) > 15:
                values_str += ", ..."
        elif ptype == "boolean":
            values_str = "true, false"
        else:
            values_str = ""

        lines.append(f"| {key} | {name} | {ptype} | {values_str} |")

    return "\n".join(lines)


@lru_cache(maxsize=1)
def load_property_reference_table_slim() -> str:
    """
    Slim 3-column variant (propertyKey | propertyName | type) without allowedValues.
    Used by property_agent which only needs to resolve property keys, not filter by values.
    Saves ~2000-4000 tokens per property_agent invocation.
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
        if "prodsel" not in prop.get("tags", []):
            continue

        key = prop.get("propertyKey", "")
        name = prop.get("propertyName", "")
        ptype = prop.get("type", "")
        lines.append(f"| {key} | {name} | {ptype} |")

    return "\n".join(lines)



PROPERTY_DISAMBIGUATION_RULES = """
**Resolution Rules:**
1. ONLY use propertyKey values from the table below. NEVER invent or guess a key.

2. If the user's wording is ambiguous (e.g., "resolution"), prefer the most commonly
   queried variant (maxVideoResolution) unless context clearly indicates otherwise
   (e.g., "HDMI resolution" → maxHDMIresolution).

3. Recognize common abbreviations and synonyms — organized by category:

   **Form Factor & Camera Type:**
   - "PTZ" / "pan-tilt-zoom" / "PTZ camera" → formFactor (value: "PTZ")
   - "dome" / "dome camera" → formFactor (value: "Dome")
   - "bullet" / "bullet camera" → formFactor (value: "Bullet")
   - "box" / "box camera" → formFactor (value: "Box")

   **Environmental & Physical Protection:**
   - "outdoor" / "outdoor ready" / "outdoor use" → outdoorReady
   - "vandal resistant" / "vandal proof" / "anti-vandal" → vandalResistant (boolean); for specific IK value use vandalRating
   - "IK rating" / "IK10" / "impact protection" → vandalRating (string, e.g., "IK10")
   - "IP rating" / "ingress protection" / "IP67" → IPRating (string, e.g., "IP66", "IP67")
   - "ruggedized" / "rugged" / "EN 50155" / "train" / "vehicle" → ruggedizedEN50155
   - "stainless steel" / "stainless" / "marine" / "corrosion resistant" → casingMaterial (value: ~=stainless) AND/OR stainlessSteelEnvironmentCertifications
   - "operating temperature" / "operational temperature" / "temperature range" → operationalTemperatureC

   **Power:**
   - "PoE" / "power over ethernet" → powerOverEthernet (boolean: has PoE)
   - "PoE class" / "max PoE class" / "PoE classification" → PoEClass (string, e.g., "Class 3", "Class 4")
   - "power consumption" → powerConsumptionW

   **Resolution & Frame Rate:**
   - "resolution" / "max resolution" / "video resolution" → maxVideoResolution
   - "minimum resolution" → maxVideoResolution (use >= operator)
   - "FPS" / "frame rate" / "frames per second" → MaxFPS
   - "minimum FPS" → MaxFPS (use >= operator)

   **Image Quality & Low Light:**
   - "corridor" / "corridor format" / "9:16" → corridorFormat
   - "backlight" / "backlight compensation" / "BLC" → WideDynamicRange (boolean); WDR handles backlight scenarios
   - "lightfinder" / "low light" / "low-light" → lightfinder
   - "WDR" / "wide dynamic range" / "WDR technology" → WideDynamicRange (boolean); for dB value use WDRRangedB; for technology name use WDRTechnology
   - "day/night" / "day night" / "day and night" / "day & night" → dayNightFunc
   - "illumination" / "minimum illumination" / "light sensitivity" → minIllumlightSensColor (color) or minIllumLightSensBW (B/W)

   **Lens & Optical:**
   - "optical zoom" → opticalZoom
   - "varifocal" / "variable focal length" → varifocal
   - "replaceable lens" / "interchangeable lens" / "lens changeable" / "CS-mount" / "C-mount" → lensChangeable
   - "remote focus" / "remote focus adjustment" → remoteFocus
   - "remote zoom" / "remote zoom adjustment" → remoteZoom
   - "EIS" / "electronic image stabilization" / "image stabilization" → imageStabilization
   - "autofocus" / "auto focus" → autoBackFocus

   **I/O & Connectivity:**
   - "alarm" / "alarm inputs" / "alarm outputs" / "alarm I/O" → alarmInputsOutputs (string)
   - "I/O" / "IO ports" / "digital I/O" → digitalIO
   - "HDMI" / "HDMI output" → HDMIOutput

   **Audio (CRITICAL - commonly confused properties):**
   - "audio" / "audio support" → audioSupport (boolean: does it support audio at all?)
   - "two-way audio" / "2-way audio" / "bidirectional audio" → twoWayAudio (NOT fullDuplexAudio)
   - "full duplex" / "full-duplex audio" / "simultaneous two-way" → fullDuplexAudio
   - "built-in microphone" / "integrated microphone" / "internal mic" → builtInMicrophone
   NOTE: twoWayAudio (general two-way) vs fullDuplexAudio (simultaneous send+receive) are DIFFERENT properties. When users say "two-way audio", ALWAYS use twoWayAudio.

   **IR & Night Vision (CRITICAL - commonly confused properties):**
   - "IR" / "built-in IR" / "infrared LEDs" / "IR illumination" / "IR LEDs" → IRLEDs (boolean: has built-in IR? NOT IRWhiteLedRange)
   - "IR range" / "IR distance" / "illumination range" / "LED range" → IRWhiteLedRange (string: the distance value)
   - "optimized IR" → optimizedIR
   - "IR filter" / "IR cut" → irFilter
   NOTE: IRLEDs (boolean: has IR?) vs IRWhiteLedRange (string: how far?). When users ask "has built-in IR" or "support IR", ALWAYS use IRLEDs.

   **Application & Analytics:**
   - "application support" / "ACAP" / "app platform" → intelligentVideoCapable
   - "analytics" / "analytics compute" / "compute capability" / "AI capability" → analyticsComputeCapability

   **Storage & Streaming:**
   - "zipstream" / "Axis Zipstream" / "bandwidth reduction" → zipStream
   - "local storage" / "SD card" / "memory card" / "edge storage" → localStorage (boolean); for card slot use slotForMemoryCard
   - "ONVIF" / "ONVIF profile" → ONVIFProfile (string); for boolean support use ONVIF

   **Network:**
   - "wireless" / "WiFi" / "Wi-Fi" / "WLAN" → wireless

   **Cybersecurity:**
   - "edge vault" / "Axis Edge Vault" / "secure element" → edgeVault
   - "secure boot" → secureBoot
   - "signed OS" / "signed firmware" → signedFirmware
   - "signed video" → signedVideo
   - "TPM" / "trusted platform module" → TPM

   **Other:**
   - "horizontal field of view" / "FOV" / "FoV" → horizontalFoV
   - "DLPU" / "deep learning processing unit" → processor
   - "sustainability" → sustainability

4. For boolean properties (type = boolean), the value is always true/false.
   You do NOT need to call get_property_distinct_values for boolean properties.
5. For conceptual queries (e.g., "good in dark environments"), identify ALL relevant
   technical properties from the table and query each one. Example:
   "dark environments" → lightfinder, IRLEDs, minimumIllumination, WideDynamicRange


6. CRITICAL DISAMBIGUATION: Pay close attention to these commonly confused property pairs:
   - twoWayAudio vs fullDuplexAudio: Use twoWayAudio for "two-way audio". fullDuplexAudio is a SUBSET (simultaneous only).
   - IRLEDs vs IRWhiteLedRange: Use IRLEDs for "has IR?". IRWhiteLedRange is the DISTANCE value.
   - vandalResistant vs vandalRating: Use vandalResistant for "is it vandal resistant?". vandalRating for specific IK level.
   - WideDynamicRange vs WDRTechnology vs WDRRangedB: Use WideDynamicRange for "has WDR?". Others for details.
"""



# The resolve_property_key tool tries an exact hit first, then substring
# matching, and finally falls back to "UNRESOLVED" so the LLM can reason
# over the Property Reference Table as before.

SYNONYM_TO_PROPERTY_KEY: dict[str, dict] = {
    # ── Form Factor & Camera Type ──
    "ptz":                  {"key": "formFactor", "value": "PTZ"},
    "pan-tilt-zoom":        {"key": "formFactor", "value": "PTZ"},
    "ptz camera":           {"key": "formFactor", "value": "PTZ"},
    "dome":                 {"key": "formFactor", "value": "Dome"},
    "dome camera":          {"key": "formFactor", "value": "Dome"},
    "bullet":               {"key": "formFactor", "value": "Bullet"},
    "bullet camera":        {"key": "formFactor", "value": "Bullet"},
    "box":                  {"key": "formFactor", "value": "Box"},
    "box camera":           {"key": "formFactor", "value": "Box"},
    "cube":                 {"key": "formFactor", "value": "Cube"},
    "cube camera":          {"key": "formFactor", "value": "Cube"},

    # ── Environmental & Physical Protection ──
    "outdoor":              {"key": "outdoorReady"},
    "outdoor ready":        {"key": "outdoorReady"},
    "outdoor use":          {"key": "outdoorReady"},
    "vandal resistant":     {"key": "vandalResistant"},
    "vandal proof":         {"key": "vandalResistant"},
    "anti-vandal":          {"key": "vandalResistant"},
    "ik rating":            {"key": "vandalRating"},
    "ik10":                 {"key": "vandalRating", "value": "IK10"},
    "ik08":                 {"key": "vandalRating", "value": "IK08"},
    "impact protection":    {"key": "vandalRating"},
    "ip rating":            {"key": "IPRating"},
    "ingress protection":   {"key": "IPRating"},
    "ip67":                 {"key": "IPRating", "value": "IP67"},
    "ip66":                 {"key": "IPRating", "value": "IP66"},
    "ruggedized":           {"key": "ruggedizedEN50155"},
    "rugged":               {"key": "ruggedizedEN50155"},
    "en 50155":             {"key": "ruggedizedEN50155"},
    "train":                {"key": "ruggedizedEN50155"},
    "stainless steel":      {"key": "casingMaterial", "value": "~=stainless"},
    "stainless":            {"key": "casingMaterial", "value": "~=stainless"},
    "marine":               {"key": "casingMaterial", "value": "~=stainless"},
    "corrosion resistant":  {"key": "casingMaterial", "value": "~=stainless"},
    "operating temperature":    {"key": "operationalTemperatureC"},
    "operational temperature":  {"key": "operationalTemperatureC"},
    "temperature range":        {"key": "operationalTemperatureC"},

    # ── Power ──
    "poe":                  {"key": "powerOverEthernet"},
    "power over ethernet":  {"key": "powerOverEthernet"},
    "poe class":            {"key": "PoEClass"},
    "max poe class":        {"key": "PoEClass"},
    "poe classification":   {"key": "PoEClass"},
    "power consumption":    {"key": "powerConsumptionW"},

    # ── Resolution & Frame Rate ──
    "resolution":           {"key": "maxVideoResolution"},
    "max resolution":       {"key": "maxVideoResolution"},
    "video resolution":     {"key": "maxVideoResolution"},
    "minimum resolution":   {"key": "maxVideoResolution"},
    "fps":                  {"key": "MaxFPS"},
    "frame rate":           {"key": "MaxFPS"},
    "frames per second":    {"key": "MaxFPS"},
    "minimum fps":          {"key": "MaxFPS"},

    # ── Image Quality & Low Light ──
    "corridor":             {"key": "corridorFormat"},
    "corridor format":      {"key": "corridorFormat"},
    "9:16":                 {"key": "corridorFormat"},
    "backlight":            {"key": "WideDynamicRange"},
    "backlight compensation": {"key": "WideDynamicRange"},
    "blc":                  {"key": "WideDynamicRange"},
    "lightfinder":          {"key": "lightfinder"},
    "low light":            {"key": "lightfinder"},
    "low-light":            {"key": "lightfinder"},
    "wdr":                  {"key": "WideDynamicRange"},
    "wide dynamic range":   {"key": "WideDynamicRange"},
    "wdr technology":       {"key": "WDRTechnology"},
    "day/night":            {"key": "dayNightFunc"},
    "day night":            {"key": "dayNightFunc"},
    "day and night":        {"key": "dayNightFunc"},
    "day & night":          {"key": "dayNightFunc"},
    "day and night functionality": {"key": "dayNightFunc"},
    "illumination":         {"key": "minIllumlightSensColor"},
    "minimum illumination": {"key": "minIllumlightSensColor"},
    "light sensitivity":    {"key": "minIllumlightSensColor"},

    # ── Lens & Optical ──
    "optical zoom":         {"key": "opticalZoom"},
    "varifocal":            {"key": "varifocal"},
    "variable focal length": {"key": "varifocal"},
    "replaceable lens":     {"key": "lensChangeable"},
    "interchangeable lens": {"key": "lensChangeable"},
    "lens changeable":      {"key": "lensChangeable"},
    "cs-mount":             {"key": "lensChangeable"},
    "c-mount":              {"key": "lensChangeable"},
    "remote focus":         {"key": "remoteFocus"},
    "remote zoom":          {"key": "remoteZoom"},
    "eis":                  {"key": "imageStabilization"},
    "electronic image stabilization": {"key": "imageStabilization"},
    "image stabilization":  {"key": "imageStabilization"},
    "autofocus":            {"key": "autoBackFocus"},
    "auto focus":           {"key": "autoBackFocus"},

    # ── I/O & Connectivity ──
    "alarm":                {"key": "alarmInputsOutputs"},
    "alarm inputs":         {"key": "alarmInputsOutputs"},
    "alarm outputs":        {"key": "alarmInputsOutputs"},
    "alarm i/o":            {"key": "alarmInputsOutputs"},
    "alarm inputs/outputs": {"key": "alarmInputsOutputs"},
    "i/o":                  {"key": "digitalIO"},
    "io ports":             {"key": "digitalIO"},
    "digital i/o":          {"key": "digitalIO"},
    "hdmi":                 {"key": "HDMIOutput"},
    "hdmi output":          {"key": "HDMIOutput"},

    # ── Audio  ──
    "audio":                {"key": "audioSupport"},
    "audio support":        {"key": "audioSupport"},
    "two-way audio":        {"key": "twoWayAudio"},
    "two way audio":        {"key": "twoWayAudio"},
    "2-way audio":          {"key": "twoWayAudio"},
    "bidirectional audio":  {"key": "twoWayAudio"},
    "twowayaudio":          {"key": "twoWayAudio"},
    "full duplex":          {"key": "fullDuplexAudio"},
    "full-duplex audio":    {"key": "fullDuplexAudio"},
    "full duplex audio":    {"key": "fullDuplexAudio"},
    "simultaneous two-way": {"key": "fullDuplexAudio"},
    "built-in microphone":  {"key": "builtInMicrophone"},
    "built in microphone":  {"key": "builtInMicrophone"},
    "integrated microphone": {"key": "builtInMicrophone"},
    "internal mic":         {"key": "builtInMicrophone"},
    "microphone":           {"key": "builtInMicrophone"},

    # ── IR & Night Vision  ──
    "ir":                   {"key": "IRLEDs"},
    "built-in ir":          {"key": "IRLEDs"},
    "built in ir":          {"key": "IRLEDs"},
    "infrared":             {"key": "IRLEDs"},
    "infrared leds":        {"key": "IRLEDs"},
    "ir leds":              {"key": "IRLEDs"},
    "ir illumination":      {"key": "IRLEDs"},
    "ir range":             {"key": "IRWhiteLedRange"},
    "ir distance":          {"key": "IRWhiteLedRange"},
    "illumination range":   {"key": "IRWhiteLedRange"},
    "led range":            {"key": "IRWhiteLedRange"},
    "optimized ir":         {"key": "optimizedIR"},
    "ir filter":            {"key": "irFilter"},
    "ir cut":               {"key": "irFilter"},

    # ── Application & Analytics ──
    "application support":  {"key": "intelligentVideoCapable"},
    "acap":                 {"key": "intelligentVideoCapable"},
    "app platform":         {"key": "intelligentVideoCapable"},
    "analytics":            {"key": "analyticsComputeCapability"},
    "analytics compute":    {"key": "analyticsComputeCapability"},
    "compute capability":   {"key": "analyticsComputeCapability"},
    "ai capability":        {"key": "analyticsComputeCapability"},
    "dlpu":                 {"key": "analyticsComputeCapability", "value": "DLPU"},

    # ── Storage & Streaming ──
    "zipstream":            {"key": "zipStream"},
    "axis zipstream":       {"key": "zipStream"},
    "bandwidth reduction":  {"key": "zipStream"},
    "local storage":        {"key": "localStorage"},
    "sd card":              {"key": "localStorage"},
    "memory card":          {"key": "localStorage"},
    "memory card slot":     {"key": "slotForMemoryCard"},
    "edge storage":         {"key": "localStorage"},
    "onvif":                {"key": "ONVIF"},
    "onvif profile":        {"key": "ONVIFProfile"},
    "onvif profiles":       {"key": "ONVIFProfile"},

    # ── Network ──
    "wireless":             {"key": "wireless"},
    "wifi":                 {"key": "wireless"},
    "wi-fi":                {"key": "wireless"},
    "wlan":                 {"key": "wireless"},

    # ── Cybersecurity ──
    "edge vault":           {"key": "edgeVault"},
    "axis edge vault":      {"key": "edgeVault"},
    "secure element":       {"key": "edgeVault"},
    "secure boot":          {"key": "secureBoot"},
    "signed os":            {"key": "signedFirmware"},
    "signed firmware":      {"key": "signedFirmware"},
    "signed video":         {"key": "signedVideo"},
    "tpm":                  {"key": "TPM"},
    "trusted platform module": {"key": "TPM"},

    # ── Other common terms ──
    "fov":                  {"key": "horizontalFoV"},
    "field of view":        {"key": "horizontalFoV"},
    "horizontal field of view": {"key": "horizontalFoV"},
    "sustainability":       {"key": "sustainability"},
    "processor":            {"key": "platform"},
    "soc":                  {"key": "platform"},
    "platform":             {"key": "platform"},
}


@lru_cache(maxsize=1)
def build_property_reference_prompt_section() -> str:
    """
    Returns the full prompt section (rules + table with allowedValues) ready to be appended
    to an agent's system prompt. Used by filtering_property_agent which needs allowedValues
    to skip get_property_distinct_values calls for enumerated properties.
    Cached so the string concatenation only runs once per process.
    """
    table = load_property_reference_table()
    return f"""
---

## Property Reference Table

Below is the list of **249 Axis product-selector properties** (filtered to those relevant for product filtering).
The `allowedValues` column shows valid values where available — for these properties you can skip `get_property_distinct_values` in Step 3.
When the user mentions a property, resolve it to the exact `propertyKey` from this table.
Do NOT call `get_property_key` — resolve the key yourself using this table.

{PROPERTY_DISAMBIGUATION_RULES}

{table}
"""


@lru_cache(maxsize=1)
def build_property_reference_prompt_section_slim() -> str:
    """
    Slim variant (no allowedValues column) for property_agent.
    property_agent only needs to look up propertyKey values, not filter by enumerated values.
    Saves ~2000-4000 tokens per property_agent call vs the full variant.
    Cached so the string concatenation only runs once per process.
    """
    table = load_property_reference_table_slim()
    return f"""
---

## Property Reference Table

Below is the list of **249 Axis product-selector properties** (filtered to those relevant for product selection).
When the user mentions a property, resolve it to the exact `propertyKey` from this table.
Do NOT guess or invent property keys — only use keys present in this table.

{PROPERTY_DISAMBIGUATION_RULES}

{table}
"""
