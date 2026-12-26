"""Unit tests for ComfyUI-Suprsonic custom nodes."""

from __future__ import annotations

import io
import json
import os
import sys
import urllib.error
from pathlib import Path
from unittest import mock

import pytest

PACKAGE_DIR = Path(__file__).resolve().parents[1]
if str(PACKAGE_DIR) not in sys.path:
    sys.path.insert(0, str(PACKAGE_DIR))

import nodes  # noqa: E402


class _FakeResponse:
    def __init__(self, body: bytes):
        self._buf = io.BytesIO(body)

    def read(self, size: int = -1) -> bytes:
        return self._buf.read(size)

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *args: object) -> None:
        return None


def test_node_mappings_and_schema() -> None:
    expected = {
        "SuprsonicVideoDownload",
        "SuprsonicVideoTranscript",
        "SuprsonicVideoWatch",
        "SuprsonicAdBreakdown",
        "SuprsonicWebScrape",
    }
    assert set(nodes.NODE_CLASS_MAPPINGS.keys()) == expected
    assert set(nodes.NODE_DISPLAY_NAME_MAPPINGS.keys()) == expected
    for name, cls in nodes.NODE_CLASS_MAPPINGS.items():
        schema = cls.INPUT_TYPES()
        assert "required" in schema, name
        assert hasattr(cls, cls.FUNCTION), name
        assert len(cls.RETURN_TYPES) == len(cls.RETURN_NAMES), name


def test_resolve_api_key_priority_and_saved_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SUPRSONIC_API_KEY", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    key_file = tmp_path / "suprsonic" / "key"
    key_file.parent.mkdir(parents=True)
    key_file.write_text("omk_saved_key\n", encoding="utf-8")

    assert nodes.resolve_api_key() == "omk_saved_key"
    assert nodes.resolve_api_key("omk_explicit") == "omk_explicit"

    monkeypatch.setenv("SUPRSONIC_API_KEY", "omk_env_key")
    assert nodes.resolve_api_key() == "omk_env_key"


def test_resolve_api_key_missing_guides_to_uvx_login(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SUPRSONIC_API_KEY", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    with pytest.raises(RuntimeError, match="uvx suprsonic login"):
        nodes.resolve_api_key()


def test_video_download_polls_and_saves_file(tmp_path: Path) -> None:
    responses = [
        _FakeResponse(json.dumps({"success": True, "data": {"job_id": "vdl_123", "status": "processing"}}).encode()),
        _FakeResponse(
            json.dumps(
                {
                    "success": True,
                    "data": {
                        "status": "done",
                        "download_url": "https://cdn.suprsonic.ai/files/demo.mp4",
                        "title": "Demo Clip!",
                        "duration": 12.5,
                        "ext": "mp4",
                    },
                }
            ).encode()
        ),
        _FakeResponse(b"FAKE_MP4_BYTES"),
    ]
    with mock.patch("urllib.request.urlopen", side_effect=responses), mock.patch("time.sleep"):
        node = nodes.SuprsonicVideoDownload()
        video_path, download_url, title, duration, meta = node.download(
            url="https://www.youtube.com/watch?v=jNQXAC9IVRw",
            quality="720p",
            output_dir=str(tmp_path),
            api_key="omk_test",
        )
    saved = Path(video_path)
    assert saved.exists()
    assert saved.read_bytes() == b"FAKE_MP4_BYTES"
    assert download_url == "https://cdn.suprsonic.ai/files/demo.mp4"
    assert title == "Demo Clip!"
    assert duration == 12.5
    assert "vdl_123" not in meta
    assert "Demo Clip!" in meta


def test_video_transcript_captions_to_srt() -> None:
    payload = {
        "success": True,
        "data": {
            "title": "Me at the zoo",
            "captions": {
                "text": "All right, so here we are in front of the elephants.",
                "lines": [
                    {"start": 0.0, "end": 4.2, "text": "All right, so here we are in front of the elephants."},
                ],
            },
        },
    }
    with mock.patch("urllib.request.urlopen", return_value=_FakeResponse(json.dumps(payload).encode())):
        node = nodes.SuprsonicVideoTranscript()
        transcript, srt, title, _meta = node.transcribe(
            url="https://www.youtube.com/watch?v=jNQXAC9IVRw",
            mode="captions",
            api_key="omk_test",
        )
    assert "elephants" in transcript
    assert "00:00:00,000 --> 00:00:04,200" in srt
    assert title == "Me at the zoo"


def test_http_402_surfaces_starter_pack_payment_url() -> None:
    err_body = json.dumps({"detail": "Insufficient credits", "payment_url": "https://checkout.stripe.com/c/pay/test"}).encode()
    http_err = urllib.error.HTTPError(
        url="https://suprsonic.ai/v1/scrape",
        code=402,
        msg="Payment Required",
        hdrs={},  # type: ignore[arg-type]
        fp=io.BytesIO(err_body),
    )
    with mock.patch("urllib.request.urlopen", side_effect=http_err):
        node = nodes.SuprsonicWebScrape()
        with pytest.raises(RuntimeError, match="https://checkout.stripe.com/c/pay/test"):
            node.scrape(url="https://example.com", api_key="omk_test")
