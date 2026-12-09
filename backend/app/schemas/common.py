from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.models.enums import AgentName, ExportFormat, MessageRole, StepStatus


class HealthResponse(BaseModel):
    status: str
    app_name: str
    environment: str
    llm_provider: str
    llm_model: str
    llm_configured: bool
    sandbox_provider: str
    sandbox_configured: bool
    storage_provider: str
    database_connected: bool | None = None
    database_error: str | None = None


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    email: EmailStr
    created_at: datetime


class RegisterRequest(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)

    @field_validator("name")
    @classmethod
    def validate_name_not_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Nama lengkap minimal 2 karakter.")
        return cleaned


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class AuthResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class SessionCreateRequest(BaseModel):
    title: str = Field(default="Sesi Analisis Baru", min_length=1, max_length=150)
    mentor_mode: bool = False

    @field_validator("title")
    @classmethod
    def validate_title_not_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Judul sesi tidak boleh kosong.")
        return cleaned


class SessionUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=150)
    mentor_mode: bool | None = None

    @field_validator("title")
    @classmethod
    def validate_optional_title_not_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Judul sesi tidak boleh kosong.")
        return cleaned


class ProfileSummary(BaseModel):
    missing_columns_count: int = 0
    outlier_rows_count: int = 0
    duplicate_rows_count: int = 0
    strong_correlations_count: int = 0


class ColumnProfile(BaseModel):
    name: str
    dtype: str
    missing_count: int
    missing_pct: float
    unique_count: int
    stats: dict[str, Any] = Field(default_factory=dict)
    outlier_count: int = 0


class StrongCorrelation(BaseModel):
    col_a: str
    col_b: str
    r: float


class DatasetProfile(BaseModel):
    summary: ProfileSummary
    columns: list[ColumnProfile] = Field(default_factory=list)
    strong_correlations: list[StrongCorrelation] = Field(default_factory=list)
    sample_rows: list[dict[str, Any]] = Field(default_factory=list)


class DatasetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    session_id: UUID
    filename: str
    file_size: int
    row_count: int
    column_count: int
    profile_json: dict[str, Any] | None = None
    uploaded_at: datetime


class AgentStepOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    message_id: UUID
    step_order: int
    agent: AgentName
    code: str | None = None
    output_text: str | None = None
    chart_path: str | None = None
    chart_url: str | None = None
    status: StepStatus
    attempt: int
    duration_ms: int
    created_at: datetime


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    session_id: UUID
    role: MessageRole
    content: str
    created_at: datetime
    agent_steps: list[AgentStepOut] = Field(default_factory=list)


class SessionSummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    mentor_mode: bool
    created_at: datetime
    updated_at: datetime
    dataset_filename: str | None = None
    dataset_row_count: int | None = None
    preview_chart_url: str | None = None


class SessionDetailOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    mentor_mode: bool
    created_at: datetime
    updated_at: datetime
    datasets: list[DatasetOut] = Field(default_factory=list)
    messages: list[MessageOut] = Field(default_factory=list)


class ExportCreateRequest(BaseModel):
    format: ExportFormat
    include_code: bool = True
    include_charts: bool = True
    include_mentor: bool = False


class ExportOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    session_id: UUID
    format: ExportFormat
    file_path: str
    download_url: str | None = None
    direct_download_url: str | None = None
    created_at: datetime
