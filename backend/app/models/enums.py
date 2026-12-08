import enum


class MessageRole(str, enum.Enum):
    USER = "user"
    ASSISTANT = "assistant"


class AgentName(str, enum.Enum):
    PLANNER = "planner"
    CODER = "coder"
    REVIEWER = "reviewer"


class StepStatus(str, enum.Enum):
    SUCCESS = "success"
    ERROR = "error"


class ExportFormat(str, enum.Enum):
    IPYNB = "ipynb"
    PDF = "pdf"
