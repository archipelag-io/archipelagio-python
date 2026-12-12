"""
Archipelag SDK Models

Pydantic models for API requests and responses.
"""

from datetime import datetime
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict


class JobState(str, Enum):
    """A Job's state, as the Coordinator reports it."""

    SUBMITTED = "submitted"
    QUEUED = "queued"
    ASSIGNED = "assigned"
    STARTED = "started"
    STREAMING = "streaming"
    RETRYING = "retrying"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


# The name before 0.3.0
JobStatus = JobState

TERMINAL_JOB_STATES = frozenset(
    {JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELLED, JobState.EXPIRED}
)


class RuntimeType(str, Enum):
    """Workload runtime type."""

    CONTAINER = "container"
    WASM = "wasm"


class Usage(BaseModel):
    """Token/resource usage information."""

    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    total_tokens: Optional[int] = None
    credits_used: float = 0.0


class JobOutput(BaseModel):
    """
    A Job's stored output.

    ``text`` is the streamed text (LLM Cargos). ``result`` is the result
    object of an image Cargo (``{"type": "result", "image": "<base64>",
    "format": "png", ...}``) or of a container Cargo. ``events`` holds
    further objects the Cargo reported.
    """

    model_config = ConfigDict(extra="allow")

    text: Optional[str] = None
    result: Optional[dict[str, Any]] = None
    events: list[Any] = []


class Job(BaseModel):
    """A Job, as ``GET /api/v1/jobs/:id`` returns it."""

    id: str
    state: JobState
    workload: Optional[str] = None  # Cargo slug
    input: dict[str, Any] = {}
    output: Optional[JobOutput] = None
    error: Optional[str] = None
    created_at: Optional[datetime] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None

    @property
    def status(self) -> JobState:
        """The Job's state (the name before 0.3.0)."""
        return self.state

    @property
    def is_complete(self) -> bool:
        """Check if job is in a terminal state."""
        return self.state in TERMINAL_JOB_STATES

    @property
    def is_success(self) -> bool:
        """Check if job completed successfully."""
        return self.state == JobState.SUCCEEDED

    @property
    def text(self) -> str:
        """The Job's streamed text, or "" when it has none."""
        return (self.output.text if self.output else None) or ""

    @property
    def result(self) -> Optional[dict[str, Any]]:
        """The Job's result object, if it has one."""
        return self.output.result if self.output else None


class CancelJobResult(BaseModel):
    """Answer to cancelling a Job."""

    id: str
    state: JobState
    message: Optional[str] = None


class StreamEventType(str, Enum):
    """Types of streaming events."""

    TOKEN = "token"
    STATUS = "status"
    PROGRESS = "progress"
    IMAGE = "image"
    RESULT = "result"
    ERROR = "error"
    DONE = "done"


class StreamEvent(BaseModel):
    """
    A streaming event from a job.

    From ``stream_job``: ``status`` (``state``), ``token`` (``content``),
    ``progress`` (``step``, ``total``), ``image`` (``image_data``,
    ``image_format``, ``width``, ``height``, ``seed``), ``result``
    (``result``, a container Cargo's result object), ``done`` (``state``,
    and ``output`` for a Job that had already finished) and ``error``.
    """

    type: StreamEventType
    content: Optional[str] = None
    state: Optional[str] = None
    step: Optional[int] = None
    total: Optional[int] = None
    image_data: Optional[str] = None
    image_format: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    seed: Optional[int] = None
    result: Optional[dict[str, Any]] = None
    output: Optional[JobOutput] = None
    error: Optional[str] = None
    usage: Optional[Usage] = None


class ChatResult(BaseModel):
    """Result from a chat completion."""

    content: str
    job_id: str
    usage: Usage
    model: Optional[str] = None
    finish_reason: Optional[str] = None


class ImageResult(BaseModel):
    """Result from image generation."""

    image_data: str  # Base64 encoded
    image_format: str  # png, jpeg, etc.
    width: int
    height: int
    seed: Optional[int] = None
    job_id: str
    # Jobs carry no usage; kept so code that read it does not break
    usage: Optional[Usage] = None


class Workload(BaseModel):
    """A Cargo in the catalog (``/api/v1/workloads``)."""

    slug: str
    name: str
    description: Optional[str] = None
    runtime_type: str
    requirements: dict[str, Any] = {}
    pricing: dict[str, Any] = {}

    @property
    def required_vram_mb(self) -> Optional[int]:
        return self.requirements.get("vram_mb")

    @property
    def required_ram_mb(self) -> Optional[int]:
        return self.requirements.get("ram_mb")

    @property
    def price_per_job(self) -> float:
        """Credits per Job."""
        return float(self.pricing.get("per_job") or 0)


class ApiKey(BaseModel):
    """API key information (the key itself is only returned on creation)."""

    id: int
    name: Optional[str] = None
    key_prefix: str
    scopes: list[str] = []
    created_at: Optional[datetime] = None
    last_used_at: Optional[datetime] = None

    @property
    def prefix(self) -> str:
        """The key's first characters (the name before 0.3.0)."""
        return self.key_prefix


class Account(BaseModel):
    """Your account (``/api/v1/account``)."""

    id: int
    email: str
    name: Optional[str] = None
    credits: float
    role: Optional[str] = None


# Request models


class ChatRequest(BaseModel):
    """Request for chat completion."""

    prompt: str
    system_prompt: Optional[str] = None
    max_tokens: Optional[int] = None
    temperature: Optional[float] = None
    workload: str = "auto"


class ImageRequest(BaseModel):
    """Request for image generation."""

    prompt: str
    negative_prompt: Optional[str] = None
    width: int = 512
    height: int = 512
    steps: int = 20
    guidance_scale: float = 7.5
    seed: Optional[int] = None
    scheduler: Optional[str] = None
    workload: str = "diffusers-stable-diffusion"


class JobCreateRequest(BaseModel):
    """Generic job creation request."""

    workload: str
    input: dict[str, Any]


# =========================================================================
# Batch models
# =========================================================================


class BatchChild(BaseModel):
    """A child job in a batch."""

    id: str
    batch_index: int
    state: str
    error: Optional[str] = None
    host_id: Optional[str] = None


class BatchConfig(BaseModel):
    """Batch configuration and progress."""

    chunk_count: int
    merge_strategy: str = "concat"
    fail_mode: str = "best_effort"
    completed: int = 0
    failed: int = 0


class BatchJob(BaseModel):
    """A batch job (parent) with its children."""

    id: str
    state: str
    workload: str
    batch: BatchConfig
    children: list[BatchChild] = []
    created_at: datetime

    @property
    def is_complete(self) -> bool:
        return self.state in ("succeeded", "failed", "cancelled")

    @property
    def progress(self) -> float:
        if self.batch.chunk_count == 0:
            return 0.0
        return (self.batch.completed + self.batch.failed) / self.batch.chunk_count


class BatchProgress(BaseModel):
    """Detailed batch progress."""

    parent_id: str
    parent_state: str
    chunk_count: int
    merge_strategy: str
    fail_mode: str
    child_states: dict[str, int] = {}
    children: list[BatchChild] = []
