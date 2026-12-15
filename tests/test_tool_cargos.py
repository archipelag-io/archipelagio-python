"""
Tests for tool Cargos (client.tools) and for reading the API's error bodies.
"""

import base64
import json

import pytest

import archipelag.tool_cargos as tool_module
from archipelag import (
    TOOL_INPUT_LIMIT,
    AsyncClient,
    Client,
    InputTooLargeError,
    ToolResult,
    build_input,
)
from archipelag.client import DEFAULT_BASE_URL
from archipelag.exceptions import (
    ArchipelagError,
    AuthenticationError,
    JobFailedError,
    NotFoundError,
    ValidationError,
)
from archipelag.models import Job

JOBS = f"{DEFAULT_BASE_URL}/api/v1/jobs"

# A 1x1 PNG, a tiny PDF and some MP3 frame bytes
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC"
)
PDF = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def job(state="queued", result=None, error=None, workload="resize"):
    return {
        "id": "job-1",
        "state": state,
        "workload": workload,
        "input": {},
        "output": {"text": "", "result": result} if result is not None else None,
        "error": error,
        "created_at": "2026-12-15T10:00:00Z",
    }


RESIZE_RESULT = {
    "type": "result",
    "image": b64(PNG),
    "width": 1,
    "height": 1,
    "original_width": 2,
    "original_height": 2,
    "format": "png",
}


@pytest.fixture(autouse=True)
def fast_polls(monkeypatch):
    monkeypatch.setattr(tool_module, "RESULT_POLL", 0.0)
    monkeypatch.setattr(tool_module, "RESULT_WAIT", 0.05)


def sent_json(httpx_mock, index=0):
    return json.loads(httpx_mock.get_requests()[index].content)


class TestBuildInput:
    def test_default_field_from_bytes(self):
        data = build_input("resize", {"width": 320}, JPEG)
        assert data == {"width": 320, "image": b64(JPEG)}

    def test_path_and_file_object(self, tmp_path):
        path = tmp_path / "doc.pdf"
        path.write_bytes(PDF)
        assert build_input("pdf-extract", None, str(path)) == {"pdf": b64(PDF)}
        with open(path, "rb") as f:
            assert build_input("pdf-extract", None, f) == {"pdf": b64(PDF)}

    def test_list_field(self):
        data = build_input("pdf-merge", {"operation": "merge"}, [PDF, PDF])
        assert data == {"operation": "merge", "files": [b64(PDF), b64(PDF)]}

    def test_named_fields(self):
        data = build_input("image-diff", {"threshold": 5}, {"image_a": PNG, "image_b": JPEG})
        assert data == {"threshold": 5, "image_a": b64(PNG), "image_b": b64(JPEG)}

    def test_unknown_tool_needs_field(self):
        with pytest.raises(ValueError, match="pass files as"):
            build_input("svg-to-png", None, b"<svg/>")

    def test_text_mode_file_refused(self, tmp_path):
        path = tmp_path / "a.txt"
        path.write_text("hi")
        with open(path) as f, pytest.raises(TypeError, match="binary mode"):
            build_input("resize", None, f)

    def test_size_limit(self):
        # 4.8 MB of file is 6.4 MB as base64: over the 6 MiB limit
        big = b"\x00" * 4_800_000
        with pytest.raises(InputTooLargeError) as info:
            build_input("resize", {"width": 10}, big)
        err = info.value
        assert isinstance(err, ValidationError)
        assert err.code == "input_too_large"
        assert err.limit == TOOL_INPUT_LIMIT == 6 * 1024 * 1024
        assert err.size > err.limit
        assert "over the 6 MB limit" in err.message
        assert "4.5 MB" in err.message

    def test_size_limit_counts_json_like_the_server(self):
        # Just under the limit as compact JSON passes
        overhead = len('{"text":""}')
        build_input("language-detect", {"text": "a" * (TOOL_INPUT_LIMIT - overhead)})
        with pytest.raises(InputTooLargeError):
            build_input("language-detect", {"text": "a" * (TOOL_INPUT_LIMIT - overhead + 1)})
        # Non-ASCII text counts in UTF-8 bytes
        with pytest.raises(InputTooLargeError):
            build_input("language-detect", {"text": "é" * (TOOL_INPUT_LIMIT // 2)})


class TestRun:
    def test_encodes_submits_and_decodes(self, httpx_mock, tmp_path):
        httpx_mock.add_response(method="POST", url=JOBS, status_code=201, json=job("submitted"))
        httpx_mock.add_response(method="GET", url=f"{JOBS}/job-1", json=job("started"))
        httpx_mock.add_response(
            method="GET", url=f"{JOBS}/job-1", json=job("succeeded", RESIZE_RESULT)
        )

        with Client(api_key="ak_test") as client:
            result = client.tools.run(
                "resize", {"width": 1, "format": "png"}, files=JPEG, poll_interval=0
            )

        assert sent_json(httpx_mock) == {
            "workload": "resize",
            "input": {"width": 1, "format": "png", "image": b64(JPEG)},
        }
        assert isinstance(result, ToolResult)
        assert result.job_id == "job-1"
        assert result["width"] == 1
        assert result.raw["original_width"] == 2
        assert list(result.files) == ["image"]
        image = result.file("image")
        assert image.data == PNG
        assert (image.mime, image.ext) == ("image/png", "png")
        assert result.file().data == PNG

        saved = result.save("image", tmp_path / "out.png")
        assert saved.read_bytes() == PNG
        paths = result.save_all(tmp_path / "all")
        assert [p.name for p in paths] == ["resize-image.png"]

    def test_nested_files_and_explicit_decode(self, httpx_mock):
        result = {
            "type": "result",
            "thumbnails": [
                {"timestamp": 0.0, "image": b64(JPEG)},
                {"timestamp": 1.5, "image": b64(PNG)},
            ],
            "pages": [{"page": 0, "images": [{"image": b64(PNG), "format": "png"}]}],
            "data": b64(b"\x00\x01\x02 unknown bytes here"),
            "language": "de",
            "svg": "<svg xmlns='http://www.w3.org/2000/svg'/>",
        }
        httpx_mock.add_response(method="POST", url=JOBS, status_code=201, json=job())
        httpx_mock.add_response(url=f"{JOBS}/job-1", json=job("succeeded", result))

        with Client(api_key="ak_test") as client:
            out = client.tools.run("video-thumbnail", {"count": 2}, {"video": b"x"})

        assert set(out.files) == {
            "thumbnails[0].image",
            "thumbnails[1].image",
            "pages[0].images[0].image",
        }
        assert out.files["thumbnails[0].image"].ext == "jpg"
        # Unknown type: not in files, but file() decodes it on request
        assert out.file("data").data.startswith(b"\x00\x01\x02")
        assert out.file("data").mime is None
        assert out.file("thumbnails[1].image").data == PNG
        with pytest.raises(ValueError):
            out.file("svg")
        with pytest.raises(KeyError):
            out.file("nope")
        with pytest.raises(KeyError):
            out.file()  # several files: name one

    def test_waits_for_result_stored_after_success(self, httpx_mock):
        httpx_mock.add_response(method="POST", url=JOBS, status_code=201, json=job())
        httpx_mock.add_response(url=f"{JOBS}/job-1", json=job("succeeded"))
        httpx_mock.add_response(url=f"{JOBS}/job-1", json=job("succeeded", RESIZE_RESULT))
        with Client(api_key="ak_test") as client:
            assert client.tools.run("resize", files=PNG).files["image"].data == PNG

    def test_no_result(self, httpx_mock):
        httpx_mock.add_response(method="POST", url=JOBS, status_code=201, json=job())
        httpx_mock.add_response(url=f"{JOBS}/job-1", json=job("succeeded"), is_reusable=True)
        with Client(api_key="ak_test") as client:
            with pytest.raises(JobFailedError) as info:
                client.tools.run("resize", files=PNG)
        assert info.value.error_code == "no_result"

    def test_failed_job_carries_tool_error(self, httpx_mock):
        httpx_mock.add_response(method="POST", url=JOBS, status_code=201, json=job())
        httpx_mock.add_response(
            url=f"{JOBS}/job-1", json=job("failed", error="cannot identify image file")
        )
        with Client(api_key="ak_test") as client:
            with pytest.raises(JobFailedError, match="cannot identify image file") as info:
                client.tools.run("resize", files=b"not an image")
        assert info.value.error_code == "failed"

    def test_no_wait_returns_job(self, httpx_mock):
        httpx_mock.add_response(method="POST", url=JOBS, status_code=201, json=job())
        with Client(api_key="ak_test") as client:
            submitted = client.tools.run("language-detect", {"text": "Hallo"}, wait=False)
        assert isinstance(submitted, Job)

    def test_too_large_is_not_sent(self, httpx_mock):
        with Client(api_key="ak_test") as client:
            with pytest.raises(InputTooLargeError):
                client.tools.run("resize", files=b"\x00" * 5_000_000)
        assert httpx_mock.get_requests() == []

    async def test_async(self, httpx_mock):
        httpx_mock.add_response(method="POST", url=JOBS, status_code=201, json=job())
        httpx_mock.add_response(url=f"{JOBS}/job-1", json=job("succeeded", RESIZE_RESULT))
        async with AsyncClient(api_key="ak_test") as client:
            result = await client.tools.run("resize", {"width": 1}, PNG, poll_interval=0)
        assert sent_json(httpx_mock)["input"] == {"width": 1, "image": b64(PNG)}
        assert result.file("image").data == PNG


class TestErrorShapes:
    def _raise(self, httpx_mock, status, body):
        httpx_mock.add_response(method="POST", url=JOBS, status_code=status, json=body)
        with Client(api_key="ak_test") as client:
            with pytest.raises(ArchipelagError) as info:
                client.create_job("resize", {})
        return info.value

    def test_code_message_details(self, httpx_mock):
        err = self._raise(
            httpx_mock,
            400,
            {
                "error": "invalid_request",
                "message": "Input is 7 MB, over the maximum of 6 MB for this Cargo",
                "details": {"size": 7340032},
            },
        )
        assert isinstance(err, ValidationError)
        assert err.code == "invalid_request"
        assert err.message.startswith("Input is 7 MB")
        assert err.details == {"size": 7340032}
        assert err.status_code == err.status == 400
        assert err.response_body["error"] == "invalid_request"

    def test_bare_code_with_details(self, httpx_mock):
        err = self._raise(
            httpx_mock,
            422,
            {"error": "validation_error", "details": {"workload": ["can't be blank"]}},
        )
        assert isinstance(err, ValidationError)
        assert err.code == "validation_error"
        assert err.message == "Validation error"
        assert err.errors == err.details == {"workload": ["can't be blank"]}

    def test_text_only(self, httpx_mock):
        err = self._raise(httpx_mock, 401, {"error": "Invalid API key"})
        assert isinstance(err, AuthenticationError)
        assert err.message == "Invalid API key"
        assert err.code is None
        assert err.details == {}
        assert str(err) == "[401] Invalid API key"

    def test_openai_shape(self, httpx_mock):
        err = self._raise(
            httpx_mock,
            404,
            {
                "error": {
                    "message": "The model 'nope' does not exist",
                    "type": "invalid_request_error",
                    "code": "model_not_found",
                }
            },
        )
        assert isinstance(err, NotFoundError)
        assert err.message == "The model 'nope' does not exist"
        assert err.code == "model_not_found"
        assert err.details == {"type": "invalid_request_error"}

    def test_openai_shape_without_code(self, httpx_mock):
        err = self._raise(
            httpx_mock, 500, {"error": {"message": "Island went away", "type": "server_error"}}
        )
        assert type(err) is ArchipelagError
        assert err.code == "server_error"
        assert err.status_code == 500

    def test_not_json(self, httpx_mock):
        httpx_mock.add_response(method="POST", url=JOBS, status_code=502, text="Bad Gateway")
        with Client(api_key="ak_test") as client:
            with pytest.raises(ArchipelagError) as info:
                client.create_job("resize", {})
        assert info.value.message == "Bad Gateway"
        assert info.value.code is None
