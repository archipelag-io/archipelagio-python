<a href="https://docs.archipelag.io/sdks/python/">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset=".github/assets/banner-dark.png">
    <img src=".github/assets/banner-light.png" alt="Archipelag.io banner: Archipelag.io in Python, sync and async.">
  </picture>
</a>

<p align="center">
  <a href="https://pypi.org/project/archipelag/"><img src="https://img.shields.io/pypi/v/archipelag?color=blue" alt="PyPI"></a>
  <a href="https://pypi.org/project/archipelag/"><img src="https://img.shields.io/pypi/pyversions/archipelag" alt="Python versions"></a>
  <a href="https://github.com/archipelag-io/archipelagio-python/blob/main/LICENSE"><img src="https://img.shields.io/github/license/archipelag-io/archipelagio-python" alt="License"></a>
</p>

Official Python SDK for the [Archipelag.io](https://archipelag.io) distributed compute platform.

## Installation

```bash
pip install archipelag
```

## Quick Start

```python
from archipelag import Client

# Initialize the client
client = Client(api_key="ak_xxx")

# Chat completion
result = client.chat("Hello, how are you?")
print(result.content)

# Streaming chat
for event in client.chat_stream("Tell me a story"):
    if event.type == "token":
        print(event.content, end="", flush=True)

# Image generation
image = client.generate_image(prompt="a sunset over mountains")
# image.image_data contains a base64-encoded PNG (512x512, Stable Diffusion 1.5)
```

## Async Usage

```python
import asyncio
from archipelag import AsyncClient


async def main():
    async with AsyncClient(api_key="ak_xxx") as client:
        # Async chat
        result = await client.chat("Hello!")
        print(result.content)

        # Async streaming
        async for event in client.chat_stream("Tell me a story"):
            if event.type == "token":
                print(event.content, end="", flush=True)


asyncio.run(main())
```

## Features

- **Synchronous and Async clients**
- **Streaming support** via Server-Sent Events
- **Type hints** with Pydantic models
- **Automatic retries** and error handling
- **Cargo helpers** for chat, image generation, and more
- **Tool calling**: turn Python functions into tools and let `run_agent` drive the loop
- **Tool Cargos**: `client.tools.run` sends files, waits for the Job and decodes the files it returns

## API Reference

### Client

```python
client = Client(
    api_key="ak_xxx",  # Your API key
    base_url="https://app.archipelag.io",  # Optional: custom API URL
    timeout=60.0,  # Optional: request timeout
)
```

### Chat

```python
# Simple chat
result = client.chat("Hello!")
print(result.content)
print(result.usage.total_tokens)

# With options
result = client.chat(
    prompt="Explain quantum computing",
    system_prompt="You are a physics professor",
    max_tokens=500,
    temperature=0.7,
)

# Streaming
for event in client.chat_stream("Tell me a joke"):
    if event.type == "token":
        print(event.content, end="")
    elif event.type == "done":
        print(f"\n[{event.usage.total_tokens} tokens]")
```

`chat` and `chat_stream` pick a model automatically; pass `workload="gguf-qwen3.5-9b"`
(any chat Cargo slug) to choose one.

### Chat Completions (OpenAI-compatible)

Full control over the conversation, with any OpenAI parameter:

```python
response = client.chat_completion(
    [
        {"role": "system", "content": "Answer in one sentence."},
        {"role": "user", "content": "What is an archipelago?"},
    ],
    model="auto",
    temperature=0.3,
)
print(response["choices"][0]["message"]["content"])

for chunk in client.chat_completion_stream(messages):
    print(chunk["choices"][0]["delta"].get("content", ""), end="")
```

An answer that reaches `max_tokens` ends with `finish_reason` `"length"`. Send it back
with `continue_final_message=True` to get the rest: the model goes on from its last
character, and the response holds only the new text.

```python
messages = [{"role": "user", "content": "Tell me the history of lighthouses."}]
choice = client.chat_completion(messages, model="gguf-qwen3.5-4b")["choices"][0]
answer = choice["message"]["content"]

while choice["finish_reason"] == "length":
    choice = client.chat_completion(
        [*messages, {"role": "assistant", "content": answer}],
        model="gguf-qwen3.5-4b",
        continue_final_message=True,
    )["choices"][0]
    answer += choice["message"]["content"]
```

This works with GGUF models, without `tools` or `response_format`.

### Tool Calling and Agents

Decorate a function with `@tool`; its signature and docstring become the
tool's schema. `run_agent` sends the conversation, runs the tools the model
asks for, feeds the results back, and returns the final answer.

```python
from archipelag import tool


@tool
def get_weather(city: str, unit: str = "celsius") -> dict:
    """Current weather for a city."""
    return {"city": city, "temp": 4, "unit": unit}


result = client.run_agent(
    [{"role": "user", "content": "Should I bring an umbrella in Oslo?"}],
    tools=[get_weather],
    max_steps=6,  # most tool rounds before giving up
    on_step=lambda message: print(message.get("tool_calls") or message["content"]),
)
print(result.content)  # final answer
print(result.messages)  # full conversation, including tool calls and results
```

Tool errors are sent to the model as the tool's result, so it can recover.
With `AsyncClient`, tools may be `async def` and a round's calls run
concurrently. You can also pass OpenAI tool dicts to `chat_completion(tools=...)`
and handle `message["tool_calls"]` yourself.

### Image Generation

```python
result = client.generate_image(
    prompt="a cat astronaut on mars",
    negative_prompt="blurry, low quality",
    width=512,  # 256 to 1024, a multiple of 8
    height=512,
    steps=20,
    guidance_scale=7.5,
    seed=42,  # For reproducibility
)
# The default Cargo is "diffusers-stable-diffusion" (Stable Diffusion 1.5);
# pass workload="..." for another image Cargo.

# Save image
import base64

with open("output.png", "wb") as f:
    f.write(base64.b64decode(result.image_data))
```

### Tool Cargos

Tool Cargos are small sandboxed tools for files and data: `resize`,
`convert-image`, `audio-convert`, `pdf-extract`, `xlsx-parse`,
`language-detect` and more. The [Tool Reference](https://docs.archipelag.io/tools/reference/)
lists each tool's input and result fields. `client.tools.run` base64-encodes
your files into the input, submits the Job, waits for it and decodes the
files in the result:

```python
result = client.tools.run(
    "resize",
    {"width": 320, "format": "webp"},  # the tool's other input fields
    files="photo.jpg",  # a path, bytes or a binary file object
)
print(result["width"], result["height"])  # any result field
result.save("image", "thumb.webp")  # or result.file("image").data

# Name the field when a tool takes several files, or isn't in TOOL_FILE_FIELDS
diff = client.tools.run("image-diff", files={"image_a": "a.png", "image_b": "b.png"})

# Files nested in the result are found too, by path
thumbs = client.tools.run("video-thumbnail", {"count": 3}, files="clip.mp4")
for name, f in thumbs.files.items():  # "thumbnails[0].image", ...
    f.save(f"{name}.{f.ext}")
```

A tool Job's input may be at most 6 MB as JSON, so the files of one Job can
be about 4.5 MB together. A larger input raises `InputTooLargeError` before
anything is sent. A Job the tool rejects raises `JobFailedError` with the
tool's message. `AsyncClient` has the same `await client.tools.run(...)`.

### Batch Processing

```python
# Create multiple jobs
jobs = client.batch(
    [
        {"workload": "diffusers-stable-diffusion", "input": {"prompt": "a cat"}},
        {"workload": "diffusers-stable-diffusion", "input": {"prompt": "a dog"}},
        {"workload": "diffusers-stable-diffusion", "input": {"prompt": "a bird"}},
    ]
)

# Wait for all to complete
results = client.wait_all(jobs)
for job in results:
    print(f"Job {job.id}: {job.state}")
```

### Low-Level Job API

```python
# Create job manually
job = client.create_job(
    workload="gguf-qwen3.5-9b", input={"messages": [{"role": "user", "content": "Hello!"}]}
)

# Check its state: queued, assigned, started, streaming, succeeded, failed,
# cancelled, expired, ...
job = client.get_job(job.id)
print(job.state)

# Wait until it finishes; raises JobFailedError if it failed, was cancelled
# or expired (error_code is the state)
job = client.wait_for_job(job.id, timeout=120)
print(job.text)  # streamed text; job.result holds an image or container result

# Stream events: status, token, progress, image, result, then done
for event in client.stream_job(job.id):
    print(event.type, event.content or event.state or "")

# Cancel a job that has not finished
client.cancel_job(job.id)

# List recent jobs (up to 100)
jobs = client.list_jobs(limit=10)
```

### Cargos

```python
# List available Cargos
workloads = client.list_workloads()
for w in workloads:
    print(f"{w.slug}: {w.name} ({w.price_per_job} credits per Job)")

# Get Cargo details
workload = client.get_workload("diffusers-stable-diffusion")
print(f"Requires {workload.required_vram_mb} MB VRAM")
```

### Account

```python
account = client.get_account()
print(f"Credits: {account.credits}")
```

## Error Handling

```python
from archipelag import (
    ArchipelagError,
    AuthenticationError,
    RateLimitError,
    InsufficientCreditsError,
    JobFailedError,
)

try:
    result = client.chat("Hello!")
except AuthenticationError:
    print("Invalid API key")
except InsufficientCreditsError as e:
    print(f"Not enough credits. Need {e.required}, have {e.available}")
except RateLimitError as e:
    print(f"Rate limited. Retry after {e.retry_after}s")
except JobFailedError as e:
    print(f"Job {e.job_id} failed: {e.message}")
except ArchipelagError as e:
    print(f"API error: {e}")
```

Every API error has `status_code` (also `status`), `message`, `code` (the
API's short error code such as `"not_found"`, or `None`), `details` (a dict
of further fields, such as the fields that failed validation) and
`response_body`.

## Contributing

Contributions are welcome! Please see our [Contributing Guidelines](https://github.com/archipelag-io/.github/blob/main/CONTRIBUTING.md) and [Code of Conduct](https://github.com/archipelag-io/.github/blob/main/CODE_OF_CONDUCT.md).

## License

MIT
