"""
Tool Cargos: small sandboxed containers that do one thing to a file or a
piece of data (resize an image, convert audio, extract a PDF, ...).

A tool Job takes one JSON object as input. Files travel inside it as plain
base64 strings, and the result is a JSON object that may hold base64 files
too. ``client.tools.run`` does the encoding, checks the size limit, submits
the Job, waits for it and decodes the files in its result.

Not to be confused with tool *calling* (``archipelag.tool`` and
``run_agent``), where a chat model calls your own functions.
"""

import asyncio
import base64
import binascii
import json
import os
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO, Literal, Optional, Union, overload

from archipelag.exceptions import TOOL_INPUT_LIMIT_BYTES, InputTooLargeError, JobFailedError
from archipelag.models import Job

if TYPE_CHECKING:
    from archipelag.client import AsyncClient, Client

# The whole input of a tool (container) Cargo's Job may be at most this many
# bytes of JSON; the Coordinator refuses a larger one with HTTP 400
TOOL_INPUT_LIMIT = TOOL_INPUT_LIMIT_BYTES

# How long ``run`` waits for a Job by default, in seconds. A tool itself is
# stopped after 60 s; the rest is room for the Job to wait for an Island.
DEFAULT_TOOL_TIMEOUT = 300.0

# The result can be stored a moment after the Job's state became "succeeded"
RESULT_WAIT = 10.0
RESULT_POLL = 0.5

# The input field that takes the file, for the tools that take files (as in
# the Coordinator's "Try it" panel and each tool's code in
# workload-containers). With one of these tools, ``files`` can be the file
# itself rather than a mapping. Other tools, and tools with more than one
# file field (image-diff: image_a and image_b), need ``{"field": file}``.
TOOL_FILE_FIELDS: dict[str, str] = {
    "resize": "image",
    "compress-image": "image",
    "convert-image": "image",
    "crop-smart": "image",
    "image-metadata": "image",
    "ocr": "image",
    "blur-face": "image",
    "colorize": "image",
    "watermark": "file",
    "audio-convert": "audio",
    "audio-split": "audio",
    "normalize-audio": "audio",
    "audio-merge": "files",
    "video-clip": "video",
    "video-compress": "video",
    "video-thumbnail": "video",
    "gif-make": "frames",
    "pdf-extract": "pdf",
    "pdf-merge": "files",
    "docx-extract": "file",
    "xlsx-parse": "file",
}

FileLike = Union[bytes, bytearray, memoryview, str, "os.PathLike[str]", BinaryIO]
FilesArg = Union[FileLike, Sequence[FileLike], Mapping[str, Union[FileLike, Sequence[FileLike]]]]

_MP4_BRANDS = frozenset(
    {b"isom", b"iso2", b"iso4", b"iso5", b"iso6", b"mp41", b"mp42", b"avc1", b"dash", b"M4V "}
)

# Shortest base64 string looked at as a possible file
_MIN_FILE_CHARS = 16


def _sniff(data: bytes) -> Optional[tuple[str, str]]:
    """A file's MIME type and extension from its first bytes, or None."""
    if data.startswith(b"\x89PNG"):
        return "image/png", "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", "jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", "webp"
    if data.startswith(b"GIF8"):
        return "image/gif", "gif"
    if data.startswith(b"BM"):
        return "image/bmp", "bmp"
    if data.startswith((b"II*\x00", b"MM\x00*")):
        return "image/tiff", "tiff"
    if data[4:12] == b"ftypavif":
        return "image/avif", "avif"
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "audio/wav", "wav"
    if data.startswith(b"fLaC"):
        return "audio/flac", "flac"
    if data.startswith(b"OggS"):
        return "audio/ogg", "ogg"
    if data.startswith(b"ID3") or (
        len(data) > 1 and data[0] == 0xFF and data[1] in (0xFB, 0xFA, 0xF3, 0xF2, 0xE3, 0xE2)
    ):
        return "audio/mpeg", "mp3"
    if data[4:12] == b"ftypM4A ":
        return "audio/mp4", "m4a"
    if data[4:8] == b"ftyp" and data[8:12] in _MP4_BRANDS:
        return "video/mp4", "mp4"
    if data.startswith(b"\x1a\x45\xdf\xa3"):
        return "video/webm", "webm"
    if data.startswith(b"%PDF-"):
        return "application/pdf", "pdf"
    if data.startswith(b"PK\x03\x04"):
        return "application/zip", "zip"
    return None


def _b64decode(value: str) -> Optional[bytes]:
    """Decode standard base64 (whitespace and a ``data:`` prefix allowed)."""
    if value.startswith("data:") and "," in value:
        value = value.split(",", 1)[1]
    value = "".join(value.split())
    try:
        return base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        return None


class ToolFile:
    """A file a tool returned: its bytes, and its type from its first bytes."""

    def __init__(self, name: str, data: bytes, mime: Optional[str], ext: Optional[str]):
        self.name = name
        self.data = data
        self.mime = mime
        self.ext = ext

    def __len__(self) -> int:
        return len(self.data)

    def __repr__(self) -> str:
        return f"ToolFile(name={self.name!r}, mime={self.mime!r}, size={len(self.data)})"

    def save(self, path: Union[str, "os.PathLike[str]"]) -> Path:
        """Write the file to ``path`` and return the path."""
        target = Path(path)
        target.write_bytes(self.data)
        return target


def _find_files(value: Any, path: str, found: dict[str, ToolFile]) -> None:
    if isinstance(value, str):
        if len(value) >= _MIN_FILE_CHARS:
            data = _b64decode(value)
            kind = _sniff(data) if data else None
            if data and kind:
                found[path] = ToolFile(path, data, kind[0], kind[1])
    elif isinstance(value, Mapping):
        for key, item in value.items():
            if path == "" and key == "type":
                continue
            _find_files(item, f"{path}.{key}" if path else str(key), found)
    elif isinstance(value, list):
        for i, item in enumerate(value):
            _find_files(item, f"{path}[{i}]", found)


def _lookup(result: Mapping[str, Any], name: str) -> Any:
    """A value by top-level key or by path such as ``thumbnails[0].image``."""
    if name in result:
        return result[name]
    value: Any = result
    for part in name.replace("]", "").replace("[", ".").split("."):
        if isinstance(value, Mapping) and part in value:
            value = value[part]
        elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        else:
            raise KeyError(name)
    return value


class ToolResult:
    """
    A tool Job's result.

    ``raw`` is ``output.result`` as the tool wrote it (base64 files left
    as strings); ``result["width"]`` reads from it. ``files`` holds every
    base64 file found in it whose type is known from its first bytes
    (images, audio, video, PDF, ZIP-based documents), keyed by path:
    ``"image"``, ``"thumbnails[0].image"``, ``"pages[0].images[1].image"``.
    ``file(name)`` decodes any base64 field, known type or not.
    """

    def __init__(self, job: Job, raw: dict[str, Any]):
        self.job = job
        self.raw = raw
        found: dict[str, ToolFile] = {}
        _find_files(raw, "", found)
        self.files = found

    @property
    def job_id(self) -> str:
        return self.job.id

    def __getitem__(self, key: str) -> Any:
        return self.raw[key]

    def __contains__(self, key: object) -> bool:
        return key in self.raw

    def get(self, key: str, default: Any = None) -> Any:
        return self.raw.get(key, default)

    def __repr__(self) -> str:
        return f"ToolResult(job_id={self.job.id!r}, files={list(self.files)})"

    def file(self, name: Optional[str] = None) -> ToolFile:
        """
        A file of the result by field name or path. Without a name, the
        only file (raises KeyError if there are none or several).

        Raises:
            KeyError: no such field
            ValueError: the field is not a base64 string
        """
        if name is None:
            if len(self.files) != 1:
                raise KeyError(
                    f"The result has {len(self.files)} files ({', '.join(self.files) or 'none'});"
                    " name one"
                )
            return next(iter(self.files.values()))
        if name in self.files:
            return self.files[name]
        value = _lookup(self.raw, name)
        data = _b64decode(value) if isinstance(value, str) else None
        if data is None:
            raise ValueError(f"Result field {name!r} is not a base64 file")
        kind = _sniff(data)
        return ToolFile(name, data, kind[0] if kind else None, kind[1] if kind else None)

    def save(
        self, name: Optional[str] = None, path: Union[str, "os.PathLike[str]", None] = None
    ) -> Path:
        """
        Save one file of the result. ``path`` defaults to
        ``<slug>-<name>.<ext>`` in the current directory.
        """
        f = self.file(name)
        if path is None:
            path = _default_name(self.job.workload or "tool", f)
        return f.save(path)

    def save_all(self, directory: Union[str, "os.PathLike[str]"] = ".") -> list[Path]:
        """Save every file in ``files`` into ``directory``; returns the paths."""
        target = Path(directory)
        target.mkdir(parents=True, exist_ok=True)
        slug = self.job.workload or "tool"
        return [f.save(target / _default_name(slug, f)) for f in self.files.values()]


def _default_name(slug: str, f: ToolFile) -> str:
    label = "".join(c if c.isalnum() or c in "-_" else "-" for c in f.name).strip("-")
    return f"{slug}-{label}.{f.ext or 'bin'}"


def _read_file(item: Any) -> bytes:
    if isinstance(item, (bytes, bytearray, memoryview)):
        return bytes(item)
    if isinstance(item, (str, os.PathLike)):
        return Path(item).read_bytes()
    if hasattr(item, "read"):
        data = item.read()
        if isinstance(data, str):
            raise TypeError("Open files in binary mode ('rb') to pass them to a tool")
        return bytes(data)
    raise TypeError(f"Can't send {type(item).__name__} as a file: pass bytes, a path or a file")


def _is_single_file(value: Any) -> bool:
    return isinstance(value, (bytes, bytearray, memoryview, str, os.PathLike)) or hasattr(
        value, "read"
    )


def _encode(value: Any) -> Union[str, list[str]]:
    if _is_single_file(value):
        return base64.b64encode(_read_file(value)).decode("ascii")
    if isinstance(value, Sequence):
        return [base64.b64encode(_read_file(v)).decode("ascii") for v in value]
    raise TypeError(f"Can't send {type(value).__name__} as a file")


def build_input(
    slug: str,
    input: Optional[Mapping[str, Any]] = None,
    files: Optional[FilesArg] = None,
    *,
    max_bytes: Optional[int] = TOOL_INPUT_LIMIT,
) -> dict[str, Any]:
    """
    Build a tool Job's input: ``input`` plus each file base64-encoded into
    its field.

    ``files`` is a mapping of field name to a file (bytes, a path or a
    binary file object) or a list of files (for fields such as
    ``audio-merge``'s ``files``). For the tools in ``TOOL_FILE_FIELDS``
    it can also be the file, or list of files, alone.

    Raises:
        InputTooLargeError: the input is over ``max_bytes`` of JSON
            (``None`` skips the check)
        ValueError: the tool's file field is unknown; name it
    """
    data: dict[str, Any] = dict(input or {})
    if files is not None:
        if isinstance(files, Mapping):
            mapping: Mapping[str, Any] = files
        else:
            field = TOOL_FILE_FIELDS.get(slug)
            if field is None:
                raise ValueError(
                    f"No default file field for '{slug}': pass files as "
                    f"{{'<field>': file}}, using the field names in the Tool Reference"
                )
            mapping = {field: files}
        for field, value in mapping.items():
            data[field] = _encode(value)

    if max_bytes is not None:
        size = len(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        if size > max_bytes:
            raise InputTooLargeError(size, max_bytes)
    return data


def _result_of(job: Job) -> Optional[dict[str, Any]]:
    result = job.result
    return result if isinstance(result, dict) and result else None


def _no_result(job: Job) -> JobFailedError:
    return JobFailedError(
        "The Job succeeded but no result arrived", job_id=job.id, error_code="no_result"
    )


class Tools:
    """Run tool Cargos; available as ``client.tools``."""

    def __init__(self, client: "Client"):
        self._client = client

    @overload
    def run(
        self,
        slug: str,
        input: Optional[Mapping[str, Any]] = ...,
        files: Optional[FilesArg] = ...,
        *,
        wait: Literal[True] = ...,
        timeout: Optional[float] = ...,
        poll_interval: float = ...,
    ) -> ToolResult: ...

    @overload
    def run(
        self,
        slug: str,
        input: Optional[Mapping[str, Any]] = ...,
        files: Optional[FilesArg] = ...,
        *,
        wait: Literal[False],
        timeout: Optional[float] = ...,
        poll_interval: float = ...,
    ) -> Job: ...

    def run(
        self,
        slug: str,
        input: Optional[Mapping[str, Any]] = None,
        files: Optional[FilesArg] = None,
        *,
        wait: bool = True,
        timeout: Optional[float] = DEFAULT_TOOL_TIMEOUT,
        poll_interval: float = 1.0,
    ) -> Union[ToolResult, Job]:
        """
        Run a tool Cargo and return its result.

        Args:
            slug: The tool's Cargo slug, such as "resize"
            input: The tool's other input fields (see the Tool Reference)
            files: Files to send, base64-encoded into their fields; see
                ``build_input``
            wait: False to return the submitted Job without waiting
                (then call ``wait``)
            timeout: Most seconds to wait (None: no limit)
            poll_interval: Seconds between checks of the Job

        Raises:
            InputTooLargeError: the input is over 6 MB of JSON (not sent)
            JobFailedError: the Job failed (``message`` is the tool's error),
                was cancelled or expired
            TimeoutError: the Job did not finish within ``timeout``
        """
        job = self._client.create_job(slug, build_input(slug, input, files))
        if not wait:
            return job
        return self.wait(job, timeout=timeout, poll_interval=poll_interval)

    def wait(
        self,
        job: Union[Job, str],
        *,
        timeout: Optional[float] = DEFAULT_TOOL_TIMEOUT,
        poll_interval: float = 1.0,
    ) -> ToolResult:
        """Wait for a tool Job (or its ID) to finish and return its result."""
        job_id = job if isinstance(job, str) else job.id
        done = self._client.wait_for_job(job_id, poll_interval=poll_interval, timeout=timeout)
        deadline = time.time() + RESULT_WAIT
        while True:
            result = _result_of(done)
            if result is not None:
                return ToolResult(done, result)
            if time.time() >= deadline:
                raise _no_result(done)
            time.sleep(RESULT_POLL)
            done = self._client.get_job(job_id)


class AsyncTools:
    """Run tool Cargos; available as ``async_client.tools``. See ``Tools``."""

    def __init__(self, client: "AsyncClient"):
        self._client = client

    @overload
    async def run(
        self,
        slug: str,
        input: Optional[Mapping[str, Any]] = ...,
        files: Optional[FilesArg] = ...,
        *,
        wait: Literal[True] = ...,
        timeout: Optional[float] = ...,
        poll_interval: float = ...,
    ) -> ToolResult: ...

    @overload
    async def run(
        self,
        slug: str,
        input: Optional[Mapping[str, Any]] = ...,
        files: Optional[FilesArg] = ...,
        *,
        wait: Literal[False],
        timeout: Optional[float] = ...,
        poll_interval: float = ...,
    ) -> Job: ...

    async def run(
        self,
        slug: str,
        input: Optional[Mapping[str, Any]] = None,
        files: Optional[FilesArg] = None,
        *,
        wait: bool = True,
        timeout: Optional[float] = DEFAULT_TOOL_TIMEOUT,
        poll_interval: float = 1.0,
    ) -> Union[ToolResult, Job]:
        """Run a tool Cargo and return its result; see ``Tools.run``."""
        job = await self._client.create_job(slug, build_input(slug, input, files))
        if not wait:
            return job
        return await self.wait(job, timeout=timeout, poll_interval=poll_interval)

    async def wait(
        self,
        job: Union[Job, str],
        *,
        timeout: Optional[float] = DEFAULT_TOOL_TIMEOUT,
        poll_interval: float = 1.0,
    ) -> ToolResult:
        """Wait for a tool Job (or its ID) to finish and return its result."""
        job_id = job if isinstance(job, str) else job.id
        done = await self._client.wait_for_job(job_id, poll_interval=poll_interval, timeout=timeout)
        deadline = time.time() + RESULT_WAIT
        while True:
            result = _result_of(done)
            if result is not None:
                return ToolResult(done, result)
            if time.time() >= deadline:
                raise _no_result(done)
            await asyncio.sleep(RESULT_POLL)
            done = await self._client.get_job(job_id)


__all__ = [
    "AsyncTools",
    "DEFAULT_TOOL_TIMEOUT",
    "InputTooLargeError",
    "TOOL_FILE_FIELDS",
    "TOOL_INPUT_LIMIT",
    "ToolFile",
    "ToolResult",
    "Tools",
    "build_input",
]
