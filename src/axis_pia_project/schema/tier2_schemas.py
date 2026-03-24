from pydantic import BaseModel, Field
from typing import Literal

# The output schema for Tier 2 LLM semantic evaluation, which will be used by the orchestrator to decide the next step (e.g., accept the result, ask worker to supplement more information, or trigger replan to change the agent assignment and task decomposition)
class Tier2Verdict(BaseModel):
    """Tier 2 LLM semantic evaluation output."""

    verdict: Literal["complete", "incomplete", "incorrect"] = Field(
        description="Whether the task result fully addresses the task input"
    )

    missing_conditions: list[str] = Field(
        default=[],
        description="Conditions from task_input that are NOT addressed in the result"
    )

    diagnosis: Literal[
        "none",
        "property_not_recognized",
        "wrong_category",
        "ambiguous_input",
        "underspecified_concept",
        "context_misrouted",
        "partial_found",
    ] = Field(
        description=(
            "none: no issue; "
            "property_not_recognized: one or more property names could not be found in the database — may be misspelled or phrased differently; "
            "wrong_category: the condition does not belong to this type of search (e.g., software compatibility sent to property filter); "
            "ambiguous_input: user input is unclear and needs clarification; "
            "underspecified_concept: user used a high-level concept (e.g., 'dark environments') that maps to multiple technical properties and needs expansion; "
            "context_misrouted: a polysemous term (e.g., 'support') was interpreted with the wrong technical meaning; "
            "partial_found: some requested products were resolved but others could not be found — may be misspelled or not in the database"
        )
    )

    suggested_expansions: list[str] = Field(
        default=[],
        description="When diagnosis is 'underspecified_concept', list specific technical "
                    "properties the concept could map to. Empty for other diagnoses."
    )

    suggested_action: Literal["accept", "supplement", "replan"] = Field(
        description=(
            "accept: result is complete; "
            "supplement: adding user clarification to the same task can fix it; "
            "replan: task decomposition needs to be redone with different agents"
        )
    )

    reasoning: str = Field(description="Brief explanation of the evaluation")
