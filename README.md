# Multi-Agent System for Product Information Query

A LangGraph-based multi-agent system that answers natural language product information queries using an orchestrator-worker architecture with intelligent task decomposition.

## Architecture

```
┌─────────────┐
│   User      │
│   Query     │
└──────┬──────┘
       │
       ▼
┌──────────────────────────────────────┐
│    Orchestrator Agent                │
│  Planning → Executing → Synthesizing │
└──────┬───────────────────────────────┘
       │
  ┌────┴────┬──────────┐
  │         │          │
  ▼         ▼          ▼
┌──────┐ ┌────────┐ ┌────────┐
│ItemId│ │Property│ │Relation│
│Agent │ │ Agent  │ │ Agent  │
└──┬───┘ └───┬────┘ └───┬────┘
   │         │           │
   └─────────┴───────────┘
             │
             ▼
      ┌────────────┐
      │   Final    │
      │   Answer   │
      └────────────┘
```

**Agents:**
- **Orchestrator**: Decomposes queries into sub-tasks, manages dependencies, synthesizes results
- **ItemId Agent**: Resolves product names/model numbers to item IDs
- **Property Agent**: Queries technical specifications with property inheritance logic
- **Relation Agent**: Handles compatibility and replacement relationships

## Project Structure

```
src/axis_pia_project/
├── agents/              # Agent implementations
│   ├── orchestrator_agent.py
│   ├── itemId_extraction_agent.py
│   ├── property_agent.py
│   └── relation_agent.py
├── config/              # LLM configuration
├── graph_workflow/      # LangGraph workflow definition
├── schema/              # Pydantic schemas & graph state
├── prompts/             # External prompt files per agent
└── tools/               # API query tools
```

## Installation

**Requires Python 3.12+**

```bash
# Using uv (recommended)
uv sync

# Or with pip
pip install -e .
```

## Configuration

Create a `.env` file in the project root:

```env
# Product API
PIA_GATEWAY_TOKEN=your_gateway_token

# LLM provider
AXIS_DEV_API_KEY=your_api_key

# Monitoring (optional)
LANGFUSE_SECRET_KEY=sk-lf-...
LANGFUSE_PUBLIC_KEY=pk-lf-...
LANGFUSE_BASE_URL=https://cloud.langfuse.com
```

## Usage

**CLI:**
```bash
python -m axis_pia_project.main
```

**Gradio Web UI:**
```bash
python gradio_app.py
```

**Metrics Dashboard:**
```bash
python dashboard_web_app.py
```

## Deployment

Docker and Kubernetes manifests are available in `deployment/`:

```bash
docker build -t multi-agent-pia .
# Edit deployment/.env with your credentials, then:
kubectl apply -f deployment/
```

## Branches

| Branch | Description |
|--------|-------------|
| `main` | Stable release |
| `orchestrator-worker` | Core orchestrator-worker pattern |
| `reflection` | Agent self-reflection & correction |
| `reflection-with-new-search` | Reflection + improved search tools |
| `children-recursive` | Recursive child-property traversal |
| `basic-query` | Baseline single-agent query |
| `eval/batch-testing-2100` | Batch evaluation pipeline |

## Dependencies

See `pyproject.toml` for the full list. Key packages:
- `langgraph` — multi-agent workflow orchestration
- `langchain-openai` — LLM integration
- `pydantic` — schema validation
- `gradio` — web UI
- `langfuse` — LLM observability (optional)
