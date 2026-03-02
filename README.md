# Axis PIA Project

A LangGraph-based multi-agent system for Axis product information queries with orchestrator-worker architecture.

## Overview

This project implements an orchestrator-worker multi-agent architecture using LangGraph for Axis product information queries with intelligent task decomposition and coordination.

## System Architecture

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
┌─────┐  ┌──────┐  ┌──────┐
│ItemId│  │Property│  │Relation│
│Agent │  │ Agent │  │ Agent │
└──┬──┘  └───┬──┘  └───┬───┘
   │         │          │
   └─────────┴──────────┘
             │
             ▼
      ┌────────────┐
      │   Final    │
      │   Answer   │
      └────────────┘
```

### Components

- **Orchestrator Agent**: Decomposes queries into tasks, manages dependencies, and synthesizes results
- **ItemId Agent**: Extracts product itemIds from names/model numbers
- **Property Agent**: Queries technical specifications with inheritance logic
- **Relation Agent**: Handles compatibility and replacement relationships
- **Graph Workflow**: Orchestrates the multi-agent flow with dynamic routing

### Project Structure

```
src/axis_pia_project/
├── agents/              # Agent implementations
│   ├── orchestrator_agent.py    # Task decomposition & coordination
│   ├── itemId_extraction_agent.py
│   ├── property_agent.py
│   └── relation_agent.py
├── config/              # LLM configuration
├── graph_workflow/      # LangGraph workflow
├── schema/              # Pydantic schemas & state definitions
│   ├── LLM_output_schemas.py
│   └── graph_state.py
├── prompts/             # External prompt management
│   ├── loader.py
│   ├── orchestrator/
│   ├── itemId_extraction/
│   ├── property_query/
│   └── relation_query/
├── tools/               # Agent tools (API queries)
└── main.py              # Entry point
```

## Installation

```bash
# Install dependencies
uv sync

# Or with pip
pip install -e .
```

## Usage

**CLI Mode:**
```bash
python -m axis_pia_project.main
```


## Configuration

Create a `.env` file with your API credentials:

```env
AXIS_DEV_API_KEY=your_axis_api_key
OPENAI_API_KEY=your_openai_api_key
LANGFUSE_SECRET_KEY=your_langfuse_key  # Optional for monitoring
LANGFUSE_PUBLIC_KEY=your_langfuse_public_key
LANGFUSE_HOST=https://cloud.langfuse.com
```

## Requirements

See `pyproject.toml` for complete dependencies.
