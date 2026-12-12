"""
Tests for Jobs, image generation, streaming and the other REST calls,
against the responses the Coordinator sends.
"""

import json

import pytest

import archipelag.client as client_module
from archipelag import AsyncClient, Client
from archipelag.client import DEFAULT_BASE_URL
from archipelag.exceptions import ArchipelagError, JobFailedError, NotFoundError, ValidationError
from archipelag.models import JobState, StreamEventType

JOBS = f"{DEFAULT_BASE_URL}/api/v1/jobs"
PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC"


def job(state="queued", output=None, error=None, workload="diffusers-stable-diffusion"):
    return {
        "id": "job-1",
        "state": state,
        "workload": workload,
        "input": {"prompt": "a red square"},
        "output": output,
        "error": error,
        "created_at": "2026-12-12T10:00:00Z",
        "started_at": None,
        "completed_at": None,
    }


IMAGE_OUTPUT = {
    "text": "",
    "result": {
        "type": "result",
        "image": PNG,
        "format": "png",
        "width": 512,
        "height": 512,
        "seed": 42,
    },
}


@pytest.fixture(autouse=True)
def fast_polls(monkeypatch):
    monkeypatch.setattr(client_module, "IMAGE_POLL", 0.0)
    monkeypatch.setattr(client_module, "IMAGE_WAIT", 0.05)


def sent_json(httpx_mock, index=-1):
    return json.loads(httpx_mock.get_requests()[index].content)


class TestJobs:
    def test_create_and_get(self, httpx_mock):
        httpx_mock.add_response(method="POST", url=JOBS, status_code=201, json=job())
        httpx_mock.add_response(method="GET", url=f"{JOBS}/job-1", json=job("started"))

        with Client(api_key="ak_test") as client:
            created = client.create_job("gguf-qwen3.5-4b", {"prompt": "hi"})
            assert created.id == "job-1"
            assert created.state == JobState.QUEUED
            assert created.workload == "diffusers-stable-diffusion"
            assert client.get_job("job-1").state == JobState.STARTED

        assert sent_json(httpx_mock, 0) == {
            "workload": "gguf-qwen3.5-4b",
            "input": {"prompt": "hi"},
        }

    def test_list_jobs(self, httpx_mock):
        httpx_mock.add_response(
            url=f"{JOBS}?limit=5", json={"jobs": [job("succeeded", {"text": "x"})], "count": 1}
        )
        with Client(api_key="ak_test") as client:
            jobs = client.list_jobs(limit=5)
        assert [j.text for j in jobs] == ["x"]

    def test_cancel_job(self, httpx_mock):
        httpx_mock.add_response(
            method="DELETE",
            url=f"{JOBS}/job-1",
            json={"id": "job-1", "state": "cancelled", "message": "Job cancelled"},
        )
        httpx_mock.add_response(
            method="DELETE",
            url=f"{JOBS}/job-2",
            status_code=409,
            json={"error": "already_terminal", "message": "Job has already completed"},
        )
        with Client(api_key="ak_test") as client:
            assert client.cancel_job("job-1").state == JobState.CANCELLED
            with pytest.raises(ArchipelagError, match="already completed") as err:
                client.cancel_job("job-2")
        assert err.value.status_code == 409

    def test_wait_for_job_until_succeeded(self, httpx_mock):
        httpx_mock.add_response(url=f"{JOBS}/job-1", json=job("streaming"))
        httpx_mock.add_response(url=f"{JOBS}/job-1", json=job("succeeded", {"text": "done"}))
        with Client(api_key="ak_test") as client:
            done = client.wait_for_job("job-1", poll_interval=0)
        assert done.text == "done"

    @pytest.mark.parametrize("state", ["failed", "cancelled", "expired"])
    def test_wait_for_job_raises_for_other_ends(self, httpx_mock, state):
        httpx_mock.add_response(
            url=f"{JOBS}/job-1", json=job(state, error="boom" if state == "failed" else None)
        )
        with Client(api_key="ak_test") as client:
            with pytest.raises(JobFailedError) as err:
                client.wait_for_job("job-1", poll_interval=0)
        assert err.value.error_code == state
        assert err.value.job_id == "job-1"

    def test_errors_read_the_message(self, httpx_mock):
        httpx_mock.add_response(
            url=f"{JOBS}/nope",
            status_code=404,
            json={"error": "not_found", "message": "Job not found"},
        )
        httpx_mock.add_response(
            method="POST",
            url=JOBS,
            status_code=400,
            json={"error": "validation_error", "details": {"input": ["is invalid"]}},
        )
        with Client(api_key="ak_test") as client:
            with pytest.raises(NotFoundError, match="Job not found"):
                client.get_job("nope")
            with pytest.raises(ValidationError) as err:
                client.create_job("x", {})
        assert err.value.errors == {"input": ["is invalid"]}


class TestGenerateImage:
    def test_image_from_the_result(self, httpx_mock):
        httpx_mock.add_response(method="POST", url=JOBS, status_code=201, json=job())
        httpx_mock.add_response(url=f"{JOBS}/job-1", json=job("succeeded", IMAGE_OUTPUT))

        with Client(api_key="ak_test") as client:
            image = client.generate_image("a red square", seed=42)

        assert image.image_data == PNG
        assert (image.image_format, image.width, image.height, image.seed) == ("png", 512, 512, 42)
        assert image.job_id == "job-1"
        assert sent_json(httpx_mock, 0) == {
            "workload": "diffusers-stable-diffusion",
            "input": {
                "prompt": "a red square",
                "width": 512,
                "height": 512,
                "steps": 20,
                "guidance_scale": 7.5,
                "seed": 42,
            },
        }

    def test_image_stored_just_after_succeeded(self, httpx_mock, monkeypatch):
        monkeypatch.setattr(client_module, "IMAGE_WAIT", 5.0)
        httpx_mock.add_response(method="POST", url=JOBS, status_code=201, json=job())
        httpx_mock.add_response(url=f"{JOBS}/job-1", json=job("succeeded", {"text": ""}))
        httpx_mock.add_response(url=f"{JOBS}/job-1", json=job("succeeded", IMAGE_OUTPUT))

        with Client(api_key="ak_test") as client:
            assert client.generate_image("a red square").image_data == PNG

    def test_no_image(self, httpx_mock):
        httpx_mock.add_response(method="POST", url=JOBS, status_code=201, json=job())
        httpx_mock.add_response(
            url=f"{JOBS}/job-1", json=job("succeeded", {"text": ""}), is_reusable=True
        )
        with Client(api_key="ak_test") as client:
            with pytest.raises(JobFailedError) as err:
                client.generate_image("a red square")
        assert err.value.error_code == "no_image"

    def test_failed_job(self, httpx_mock):
        httpx_mock.add_response(method="POST", url=JOBS, status_code=201, json=job())
        httpx_mock.add_response(
            url=f"{JOBS}/job-1", json=job("failed", error="Diffusers error: OOM")
        )
        with Client(api_key="ak_test") as client:
            with pytest.raises(JobFailedError, match="OOM"):
                client.generate_image("a red square")

    async def test_async(self, httpx_mock):
        httpx_mock.add_response(method="POST", url=JOBS, status_code=201, json=job())
        httpx_mock.add_response(url=f"{JOBS}/job-1", json=job("started"))
        httpx_mock.add_response(url=f"{JOBS}/job-1", json=job("succeeded", IMAGE_OUTPUT))

        async with AsyncClient(api_key="ak_test") as client:
            # wait_for_job polls once a second by default; this one finishes on the second poll
            image = await client.generate_image("a red square")
        assert image.image_data == PNG


SSE = (
    'event: state\ndata: {"state":"started"}\n\n'
    'event: progress\ndata: {"step":1,"total":20}\n\n'
    'event: chunk\ndata: {"content":"hi"}\n\n'
    f'event: image\ndata: {{"image":"{PNG}","format":"png","width":512,"height":512,"seed":42}}\n\n'
    'event: result\ndata: {"type":"result","definition":"x"}\n\n'
    'event: complete\ndata: {"state":"succeeded"}\n\n'
)


class TestStreamJob:
    def test_named_events(self, httpx_mock):
        httpx_mock.add_response(
            url=f"{JOBS}/job-1/stream",
            content=SSE.encode(),
            headers={"content-type": "text/event-stream"},
        )
        with Client(api_key="ak_test") as client:
            events = list(client.stream_job("job-1"))

        assert [e.type for e in events] == [
            StreamEventType.STATUS,
            StreamEventType.PROGRESS,
            StreamEventType.TOKEN,
            StreamEventType.IMAGE,
            StreamEventType.RESULT,
            StreamEventType.DONE,
        ]
        status, progress, token, image, result, done = events
        assert status.state == "started"
        assert (progress.step, progress.total) == (1, 20)
        assert token.content == "hi"
        assert (image.image_data, image.width, image.seed) == (PNG, 512, 42)
        assert result.result == {"type": "result", "definition": "x"}
        assert done.state == "succeeded"

    def test_finished_job_carries_its_output(self, httpx_mock):
        complete = json.dumps({"state": "succeeded", "output": IMAGE_OUTPUT})
        body = (
            f'event: state\ndata: {{"state":"succeeded"}}\n\nevent: complete\ndata: {complete}\n\n'
        )
        httpx_mock.add_response(
            url=f"{JOBS}/job-1/stream",
            content=body.encode(),
            headers={"content-type": "text/event-stream"},
        )
        with Client(api_key="ak_test") as client:
            done = list(client.stream_job("job-1"))[-1]
        assert done.output.result["image"] == PNG

    def test_timeout_is_an_error_event(self, httpx_mock):
        httpx_mock.add_response(
            url=f"{JOBS}/job-1/stream",
            content=b'event: timeout\ndata: {"message":"Stream timeout"}\n\n',
            headers={"content-type": "text/event-stream"},
        )
        with Client(api_key="ak_test") as client:
            [event] = list(client.stream_job("job-1"))
        assert (event.type, event.error) == (StreamEventType.ERROR, "Stream timeout")

    def test_unknown_job(self, httpx_mock):
        httpx_mock.add_response(
            url=f"{JOBS}/nope/stream",
            status_code=404,
            json={"error": "not_found", "message": "Job not found"},
        )
        with Client(api_key="ak_test") as client:
            with pytest.raises(NotFoundError):
                list(client.stream_job("nope"))

    async def test_async_stream(self, httpx_mock):
        httpx_mock.add_response(
            url=f"{JOBS}/job-1/stream",
            content=SSE.encode(),
            headers={"content-type": "text/event-stream"},
        )
        async with AsyncClient(api_key="ak_test") as client:
            events = [event async for event in client.stream_job("job-1")]
        assert events[-1].type == StreamEventType.DONE
        assert httpx_mock.get_requests()[0].headers["accept"].startswith("text/event-stream")


class TestOtherCalls:
    def test_account(self, httpx_mock):
        httpx_mock.add_response(
            url=f"{DEFAULT_BASE_URL}/api/v1/account",
            json={
                "id": 7,
                "email": "c@example.com",
                "name": None,
                "credits": "12.50",
                "role": "user",
            },
        )
        with Client(api_key="ak_test") as client:
            assert client.get_account().credits == 12.5

    def test_workloads(self, httpx_mock):
        cargo = {
            "slug": "gguf-qwen3.5-4b",
            "name": "Qwen3.5-4B",
            "description": None,
            "runtime_type": "llmcpp",
            "requirements": {"vram_mb": None, "cpu_cores": None, "ram_mb": 4000},
            "pricing": {"per_job": "0.3", "per_token": "0", "per_second": "0"},
        }
        httpx_mock.add_response(
            url=f"{DEFAULT_BASE_URL}/api/v1/workloads", json={"workloads": [cargo], "count": 1}
        )
        httpx_mock.add_response(
            url=f"{DEFAULT_BASE_URL}/api/v1/workloads/gguf-qwen3.5-4b", json=cargo
        )
        with Client(api_key="ak_test") as client:
            [listed] = client.list_workloads()
            one = client.get_workload("gguf-qwen3.5-4b")
        assert (listed.required_ram_mb, listed.price_per_job) == (4000, 0.3)
        assert one.runtime_type == "llmcpp"

    def test_api_keys(self, httpx_mock):
        key = {
            "id": 3,
            "name": "ci",
            "key_prefix": "ak_abc",
            "scopes": ["jobs"],
            "created_at": "2026-12-12T10:00:00Z",
        }
        url = f"{DEFAULT_BASE_URL}/api/v1/api-keys"
        httpx_mock.add_response(
            url=url, json={"api_keys": [{**key, "last_used_at": None}], "count": 1}
        )
        httpx_mock.add_response(
            method="POST",
            url=url,
            status_code=201,
            json={"api_key": {**key, "key": "ak_abc_secret"}, "message": "Save this key"},
        )
        with Client(api_key="ak_test") as client:
            [listed] = client.list_api_keys()
            created, secret = client.create_api_key("ci")
        assert listed.prefix == "ak_abc"
        assert (created.id, secret) == (3, "ak_abc_secret")
