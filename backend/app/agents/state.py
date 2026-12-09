from typing import Any, Literal, TypedDict


class StepPlan(TypedDict):
    step_order: int
    goal: str
    needs_chart: bool


class StepResult(TypedDict):
    step_order: int
    goal: str
    code: str
    stdout: str
    stderr: str
    chart_path: str | None
    chart_url: str | None
    status: Literal["success", "error"]
    attempt: int
    duration_ms: int


class AgentState(TypedDict, total=False):
    session_id: str
    assistant_message_id: str
    user_query: str
    mentor_mode: bool
    dataset_filename: str
    profile_json: dict[str, Any]
    chat_history: list[dict[str, str]]

    # Planner output
    route_mode: Literal["chat", "analyze", "out_of_scope"]
    refusal_reason: str | None
    plan: list[StepPlan]

    # Coder + Sandbox loop state
    current_step_idx: int
    current_attempt: int
    current_code: str
    last_error: str | None
    step_results: list[StepResult]

    # Reviewer output
    final_insight: str
    mentor_notes: str | None
    verification_passed: bool | None
    verification_retries: int
    needs_reviewer_revision: bool
    checked_numbers: list[str]
    ungrounded_numbers: list[str]
