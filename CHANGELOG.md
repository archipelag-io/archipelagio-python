# Changelog

All notable changes to the Archipelag.io Python SDK are recorded here.
This project follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- Documented `continue_final_message=True` for `chat_completion` and `chat_completion_stream`: it carries an answer that ended with `finish_reason` `"length"` on from its last character. The SDK passes it through, so 0.4.0 can use it too.

## [0.4.0] - 2026-12-15

### Added
- `client.tools.run(slug, input=None, files=None, *, wait=True, timeout=300, poll_interval=1)` runs a tool Cargo (`resize`, `convert-image`, `pdf-extract`, ...). It base64-encodes the files into the input, submits the Job, waits for it and returns a `ToolResult`. `AsyncClient` has the same as `await client.tools.run(...)`.
  - `files` is a mapping of input field to a file (a path, bytes or a binary file object) or a list of files. For the tools in `TOOL_FILE_FIELDS` (resize, ocr, audio-convert, video-thumbnail, pdf-extract, pdf-merge, xlsx-parse, ...) it can be the file, or list of files, alone.
  - `ToolResult`: `raw` is the result object; `result["field"]` reads a field. `files` maps every base64 file in it whose type is known from its first bytes (images, audio, video, PDF, ZIP) to a `ToolFile` (`data`, `mime`, `ext`, `save(path)`), keyed by path such as `"image"` or `"thumbnails[0].image"`. `file(name)` decodes any base64 field; `save(name, path)` and `save_all(directory)` write files.
  - `wait=False` returns the submitted Job; `client.tools.wait(job)` waits for it later.
  - `build_input(slug, input, files)` builds a tool Job's input without sending it.
- `InputTooLargeError` (a `ValidationError`): a tool Job's input is over 6 MB as JSON (`TOOL_INPUT_LIMIT`), so files of about 4.5 MB together. It is raised before the Job is sent.
- Every `ArchipelagError` has `code`, `details` and `status` (the same as `status_code`). The SDK reads all three error bodies of the API: `{"error": "<code>", "message", "details"}`, `{"error": "<text>"}`, and the OpenAI-compatible `{"error": {"message", "type", "code"}}`. `response_body` is now set on every API error.

### Changed
- HTTP 413 raises `ValidationError` (it was `ArchipelagError`; `ValidationError` is a subclass of it).

## [0.3.1] - 2026-12-13

### Fixed
- The package's documentation link pointed to `docs.archipelag.io/sdk/python`, which does not exist. It now points to https://docs.archipelag.io/sdks/python/.

## [0.3.0] - 2026-12-12

The Job, Cargo, account and API key calls now match the Coordinator API. Before this, they read a `data` wrapper the API never sends, so each of them failed.

### Changed
- `Job` matches the API:
  - `state: JobState` (submitted, queued, assigned, started, streaming, retrying, succeeded, failed, cancelled, expired) replaces `status`. `job.status` still works and returns the state.
  - `workload` (the Cargo slug) replaces `workload_id` / `workload_slug`.
  - `output` is a `JobOutput` (`text`, `result`, `events`) or `None`. New properties `job.text` and `job.result`.
  - `duration_ms` and `usage` are removed; the API has neither.
- `JobStatus` is now an alias of `JobState`, with the real state names (`COMPLETED`, `RUNNING`, `PENDING` and `TIMEOUT` are gone).
- `JobOutput` is now a Job's stored output; it was an unused streaming-chunk model.
- `wait_for_job` returns at succeeded, failed, cancelled or expired. It raises `JobFailedError` unless the Job succeeded; `error_code` is the state.
- `cancel_job` returns `CancelJobResult` (`id`, `state`, `message`). Cancelling a finished Job raises `ArchipelagError` with `status_code` 409.
- `list_jobs(limit)` reads `{"jobs": [...]}`. The `offset` argument is removed; the API has none.
- `generate_image`:
  - It defaults to the `diffusers-stable-diffusion` Cargo (Stable Diffusion 1.5), at 512×512 with 20 steps. It used to default to `"sdxl"`, which is not a Cargo.
  - It reads the image from `output.result`.
  - If the Job succeeded but the image hasn't been stored yet, it waits up to 10 s for it, then raises `JobFailedError` with `error_code` `"no_image"`.
  - New `timeout` argument.
  - `ImageResult.usage` is now optional and always `None`.
- `stream_job` reads the stream's named events:
  - `state` → `status`, `chunk` → `token`, `progress`, `image`, the new `result` type, `complete` → `done`, `timeout` → `error`.
  - It stops after `done` or `error`.
  - `StreamEvent` gains `state`, `width`, `height`, `seed`, `result` and `output`.
- `Workload` matches `/api/v1/workloads`: `slug`, `name`, `description`, `runtime_type` (a string), `requirements` and `pricing`. `required_vram_mb`, `required_ram_mb` and `price_per_job` are now properties. `id` and `is_enabled` are removed.
- `Account`: `id` is an integer, `credits` is read from the API's decimal string, and there are new `name` and `role` fields. `created_at` is removed.
- `ApiKey`: `id` is an integer and `key_prefix` replaces `prefix` (`prefix` still works). There is a new `scopes` field; `expires_at` is removed. `create_api_key` reads `{"api_key": {..., "key"}}`.
- Error messages are read from the API's `{"error": "code", "message": ...}` (and from chat's `{"error": {"message": ...}}`). Validation details land in `ValidationError.errors`, and the status code is kept.

## [0.2.0]

See the git history.
