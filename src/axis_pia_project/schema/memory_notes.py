import json
import os
from pathlib import Path
from typing import Dict, List, Optional, Any


class MemoryNotes:
    """
    This class is used to store the memory notes for each agent. The memory notes are used to store the information that the agent has learned from the user query and the interactions with other agents. The memory notes can be used to guide the agent's reasoning and decision making in the next steps of the workflow.
    """

    def __init__(self, persist_dir: Path | None = None):
        self.notes: Dict[str, List[Dict[str, str]]] = {}
        persist_flag = os.getenv("MEMORY_NOTES_PERSIST", "0").lower()
        self.persist_enabled = persist_flag in {"1", "true", "yes", "on"}

        self.persist_dir: Path | None = None
        if self.persist_enabled:
            project_root = Path(__file__).resolve().parents[3]
            self.persist_dir = persist_dir or (project_root / "feedback" / "memory_notes")
            try:
                self.persist_dir.mkdir(parents=True, exist_ok=True)
            except OSError:
                self.persist_enabled = False
                self.persist_dir = None

    def _agent_file_path(self, agent_name: str) -> Path:
        safe_name = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in agent_name)
        if self.persist_dir is None:
            raise RuntimeError("Memory notes persistence is disabled.")
        return self.persist_dir / f"{safe_name}.json"

    def _load_agent_notes(self, agent_name: str) -> List[Dict[str, str]]:
        if not self.persist_enabled:
            return []

        file_path = self._agent_file_path(agent_name)
        if not file_path.exists():
            return []

        try:
            with file_path.open("r", encoding="utf-8") as file:
                payload = json.load(file)
        except (json.JSONDecodeError, OSError):
            return []

        interactions = payload.get("interactions", []) if isinstance(payload, dict) else []
        loaded_notes: List[Dict[str, str]] = []
        for interaction in interactions:
            normalized_interaction: Dict[str, str] = {}

            if isinstance(interaction, (list, tuple)) and len(interaction) == 4:
                input_value, output_value, tool_name, tool_results = interaction
                if str(input_value):
                    normalized_interaction["agent_input"] = str(input_value)
                if str(output_value):
                    normalized_interaction["agent_output"] = str(output_value)
                if str(tool_name):
                    normalized_interaction["tool_name"] = str(tool_name)
                if str(tool_results):
                    normalized_interaction["tool_results"] = str(tool_results)
                if normalized_interaction:
                    loaded_notes.append(normalized_interaction)
                continue

            if not isinstance(interaction, dict):
                continue
            input_value = interaction.get("agent_input", "")
            output_value = interaction.get("agent_output", "")
            tool_name = interaction.get("tool_name", "")
            tool_results = interaction.get("tool_results", "")

            if str(input_value):
                normalized_interaction["agent_input"] = str(input_value)
            if str(output_value):
                normalized_interaction["agent_output"] = str(output_value)
            if str(tool_name):
                normalized_interaction["tool_name"] = str(tool_name)
            if str(tool_results):
                normalized_interaction["tool_results"] = str(tool_results)

            if normalized_interaction:
                loaded_notes.append(normalized_interaction)

        return loaded_notes



    def _persist_agent_notes(self, agent_name: str):
        if not self.persist_enabled:
            return

        file_path = self._agent_file_path(agent_name)
        interactions = self.notes.get(agent_name, [])
        payload = {
            "agent_name": agent_name,
            "interactions": interactions,
        }
        with file_path.open("w", encoding="utf-8") as file:
            json.dump(payload, file, ensure_ascii=False, indent=2)



    def add_note(
        self,
        agent_name: str,
        agent_input: Optional[str] = None,
        agent_output: Optional[str] = None,
        tool_name: Optional[str] = None,
        tool_results: Optional[str] = None,
        **kwargs: Any,
    ):
        if tool_name is None and "tool_call" in kwargs:
            tool_name = kwargs.get("tool_call")

        if agent_name not in self.notes:
            self.notes[agent_name] = self._load_agent_notes(agent_name)

        interaction: Dict[str, str] = {}
        if agent_input not in (None, ""):
            interaction["agent_input"] = str(agent_input)
        if agent_output not in (None, ""):
            interaction["agent_output"] = str(agent_output)
        if tool_name not in (None, ""):
            interaction["tool_name"] = str(tool_name)
        if tool_results not in (None, ""):
            interaction["tool_results"] = str(tool_results)

        if not interaction:
            return

        self.notes[agent_name].append(interaction)
        self._persist_agent_notes(agent_name)



    def get_notes(self, agent_name: str) -> list:
        if agent_name not in self.notes:
            self.notes[agent_name] = self._load_agent_notes(agent_name)
        return self.notes.get(agent_name, [])

    def clear_notes(self, agent_name: str):
        self.notes[agent_name] = []
        if not self.persist_enabled:
            return

        file_path = self._agent_file_path(agent_name)
        if file_path.exists():
            file_path.unlink()

    def clear_all_notes(self):
        self.notes = {}
        if not self.persist_enabled or self.persist_dir is None:
            return

        for file_path in self.persist_dir.glob("*.json"):
            if file_path.is_file():
                file_path.unlink()

    def get_all_notes(self) -> dict:
        return self.notes

