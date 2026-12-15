"""
Archipelag.io Python SDK

Official Python client for the Archipelag.io distributed compute platform.

Example usage:
    from archipelag import Client

    client = Client(api_key="ak_xxx")

    # Synchronous
    result = client.chat("Hello, how are you?")
    print(result.content)

    # Streaming
    for event in client.chat_stream("Tell me a story"):
        if event.type == "token":
            print(event.content, end="", flush=True)

    # Tool calling: the model calls your Python functions
    from archipelag import tool

    @tool
    def get_weather(city: str) -> str:
        "Current weather for a city."
        return "4°C and raining"

    result = client.run_agent(
        [{"role": "user", "content": "Weather in Oslo?"}], tools=[get_weather]
    )
    print(result.content)

    # Tool Cargos: files in, files out
    result = client.tools.run("resize", {"width": 320, "format": "webp"}, files="photo.jpg")
    result.save("image", "thumb.webp")
"""

from archipelag.client import AsyncClient, Client
from archipelag.exceptions import (
    ArchipelagError,
    AuthenticationError,
    InputTooLargeError,
    InsufficientCreditsError,
    JobFailedError,
    NotFoundError,
    RateLimitError,
    ValidationError,
)
from archipelag.models import (
    ApiKey,
    BatchChild,
    BatchConfig,
    BatchJob,
    BatchProgress,
    CancelJobResult,
    ChatResult,
    ImageResult,
    Job,
    JobOutput,
    JobState,
    JobStatus,
    StreamEvent,
    Usage,
    Workload,
)
from archipelag.tool_cargos import (
    TOOL_FILE_FIELDS,
    TOOL_INPUT_LIMIT,
    AsyncTools,
    ToolFile,
    ToolResult,
    Tools,
    build_input,
)
from archipelag.tools import AgentResult, Tool, tool

__version__ = "0.4.0"
__all__ = [
    # Clients
    "Client",
    "AsyncClient",
    # Tool calling
    "AgentResult",
    "Tool",
    "tool",
    # Tool Cargos
    "AsyncTools",
    "Tools",
    "ToolFile",
    "ToolResult",
    "TOOL_FILE_FIELDS",
    "TOOL_INPUT_LIMIT",
    "build_input",
    # Models
    "BatchChild",
    "BatchConfig",
    "BatchJob",
    "BatchProgress",
    "Job",
    "JobState",
    "JobStatus",
    "JobOutput",
    "CancelJobResult",
    "ChatResult",
    "ImageResult",
    "StreamEvent",
    "Usage",
    "Workload",
    "ApiKey",
    # Exceptions
    "ArchipelagError",
    "AuthenticationError",
    "RateLimitError",
    "InputTooLargeError",
    "InsufficientCreditsError",
    "JobFailedError",
    "NotFoundError",
    "ValidationError",
]
