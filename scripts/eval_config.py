"""
Evaluation configuration for the 2,100-query automated test suite.
Edit MODEL_COMBOS if you need to change model assignments.
"""

import os

# ── Output paths ─────────────────────────────────────────────────────────────
OUTPUT_DIR     = os.path.join(os.path.dirname(__file__), "..", "data", "eval")
REPORTS_DIR    = os.path.join(os.path.dirname(__file__), "..", "eval_reports")

# ── Test parameters ───────────────────────────────────────────────────────────
RATE_LIMIT_SECONDS = 120   # minimum gap between queries for the same model combo
ENABLE_REFLECTION  = False  # pure model comparison (no Tier-1/Tier-2/HITL)
ENABLE_LANGFUSE    = False  # disable Langfuse during bulk testing
MAX_RETRIES        = 2      # retries with 30s backoff before marking as failed
OUTLIER_THRESHOLD  = 0.35   # avg cosine similarity below this → model flagged as outlier

# ── 30 products ───────────────────────────────────────────────────────────────
PRODUCTS = [
    {"id": "P01",  "name": "AXIS P1465-LE",                       "category": "Outdoor Bullet"},
    {"id": "P02",  "name": "AXIS P1468-LE",                       "category": "Outdoor Bullet"},
    {"id": "P03",  "name": "AXIS Q1786-LE",                       "category": "Outdoor PTZ"},
    {"id": "P04",  "name": "AXIS Q1798-LE",                       "category": "Outdoor PTZ"},
    {"id": "P05",  "name": "AXIS M2036-LE",                       "category": "Indoor/Outdoor Compact"},
    {"id": "P06",  "name": "AXIS P3265-V",                        "category": "Indoor Dome"},
    {"id": "P07",  "name": "AXIS P3265-LVE",                      "category": "Outdoor Dome"},
    {"id": "P08",  "name": "AXIS P3268-LV",                       "category": "Indoor Dome"},
    {"id": "P09",  "name": "AXIS P3268-LVE",                      "category": "Outdoor Dome"},
    {"id": "P10",  "name": "AXIS M3075-V",                        "category": "Indoor Mini Dome"},
    {"id": "P11",  "name": "AXIS M3085-V",                        "category": "Indoor Mini Dome"},
    {"id": "P12",  "name": "AXIS M3086-V",                        "category": "Indoor Mini Dome"},
    {"id": "P13",  "name": "AXIS Q3536-LVE",                      "category": "Outdoor Compact"},
    {"id": "P14",  "name": "AXIS Q3538-LVE",                      "category": "Outdoor Compact"},
    {"id": "P15",  "name": "AXIS Q6315-LE",                       "category": "Outdoor PTZ"},
    {"id": "P16",  "name": "AXIS Q6135-LE",                       "category": "Outdoor PTZ"},
    {"id": "P17",  "name": "AXIS V5938",                          "category": "PTZ Conferencing"},
    {"id": "P18",  "name": "AXIS M5525-E",                        "category": "Outdoor Compact PTZ"},
    {"id": "P19",  "name": "AXIS P3727-PLE",                      "category": "Panoramic Multisensor"},
    {"id": "P20",  "name": "AXIS P3738-PLE",                      "category": "Panoramic Multisensor"},
    {"id": "P21",  "name": "AXIS M3077-PLVE",                     "category": "Panoramic"},
    {"id": "P22",  "name": "AXIS M4308-PLE",                      "category": "Panoramic 360"},
    {"id": "P23",  "name": "AXIS Q2101-TE",                       "category": "Thermal"},
    {"id": "P24",  "name": "AXIS Q1961-TE",                       "category": "Thermal"},
    {"id": "P25",  "name": "AXIS P1455-LE-3",                     "category": "Ruggedized Bullet"},
    {"id": "P26",  "name": "AXIS W110",                           "category": "Body Worn"},
    {"id": "P27",  "name": "AXIS S3008",                          "category": "Recorder"},
    {"id": "P28",  "name": "AXIS Camera Station S1116",           "category": "Recording Server"},
    {"id": "P29",  "name": "AXIS C1410",                          "category": "Audio"},
    {"id": "P30",  "name": "AXIS A1610 Network Door Controller",  "category": "Access Control"},
]

# ── 10 query templates ────────────────────────────────────────────────────────
QUERY_TEMPLATES = [
    {
        "id": "Q01", "index": 1,
        "type": "EOL Date",
        "template": "What is the End of Life (EOL) date for {product}?",
    },
    {
        "id": "Q02", "index": 2,
        "type": "Launch Date",
        "template": "What is the launch date for {product}?",
    },
    {
        "id": "Q03", "index": 3,
        "type": "Property Lookup",
        "template": "What are resolution and SoC for {product}?",
    },
    {
        "id": "Q04", "index": 4,
        "type": "Replacement Relations",
        "template": "What product did {product} replace, and what product replaced {product}?",
    },
    {
        "id": "Q05", "index": 5,
        "type": "Compatibility",
        "template": "What is {product} compatible with, and what is it implicitly compatible with?",
    },
    {
        "id": "Q06", "index": 6,
        "type": "Included Accessories",
        "template": "What parts and accessories are included with {product}?",
    },
    {
        "id": "Q07", "index": 7,
        "type": "Compatible Mounts",
        "template": "Which mounting brackets are compatible with {product}?",
    },
    {
        "id": "Q08", "index": 8,
        "type": "Pre-installed ACAP",
        "template": "Which ACAPs are pre-installed in {product}?",
    },
    {
        "id": "Q09", "index": 9,
        "type": "Part Number",
        "template": "What is the part number of {product}?",
    },
    {
        "id": "Q10", "index": 10,
        "type": "Replacement Dome",
        "template": "Which dome is compatible as a replacement for {product}?",
    },
]

# ── 7 model combinations ──────────────────────────────────────────────────────
# All homogeneous (same model for reasoning, synthesis, and filtering).
# "prisma_coder" is an alias resolved by LLMConfig → "prisma_qwen_3.5"
MODEL_COMBOS = [
    {
        "id": "M01", "label": "Qwen-3.5",
        "reasoning": "prisma_coder",
        "synthesis": "prisma_coder",
        "filtering": "prisma_coder",
    },
    {
        "id": "M02", "label": "Gemma",
        "reasoning": "prisma_gemma",
        "synthesis": "prisma_gemma",
        "filtering": "prisma_gemma",
    },
    {
        "id": "M03", "label": "Claude-Haiku",
        "reasoning": "prisma_g_claude_haiku_4_5",
        "synthesis": "prisma_g_claude_haiku_4_5",
        "filtering": "prisma_g_claude_haiku_4_5",
    },
    {
        "id": "M04", "label": "Claude-Sonnet",
        "reasoning": "prisma_g_claude_sonnet_4_5",
        "synthesis": "prisma_g_claude_sonnet_4_5",
        "filtering": "prisma_g_claude_sonnet_4_5",
    },
    {
        "id": "M05", "label": "Gemini-Flash",
        "reasoning": "prisma_gemini_3_flash",
        "synthesis": "prisma_gemini_3_flash",
        "filtering": "prisma_gemini_3_flash",
    },
    {
        "id": "M06", "label": "Gemini",
        "reasoning": "prisma_gemini",
        "synthesis": "prisma_gemini",
        "filtering": "prisma_gemini",
    },
    {
        "id": "M07", "label": "Gemini-Pro",
        "reasoning": "prisma_gemini_pro",
        "synthesis": "prisma_gemini_pro",
        "filtering": "prisma_gemini_pro",
    },
]
