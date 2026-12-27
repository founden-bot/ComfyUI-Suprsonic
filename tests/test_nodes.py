"""Unit tests for ComfyUI-Suprsonic custom nodes."""

from __future__ import annotations

import io
import json
import os
import sys
import types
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


@pytest.fixture
def comfy_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """ComfyUI's own output folder, as its `folder_paths` module names it."""
    output = tmp_path / "ComfyUI" / "output"
    output.mkdir(parents=True)
    monkeypatch.setitem(
        sys.modules, "folder_paths", types.SimpleNamespace(get_output_directory=lambda: str(output))
    )
    return output.resolve()


@pytest.mark.parametrize(
    "bad",
    [
        "/etc/cron.d",
        "~/x",
        "~root",
        "..",
        "../x",
        "a/../../x",
        "a\\..\\..\\x",
        "C:\\Windows",
        "C:x",
        "\\\\host\\share",
        "\\x",
        "a:stream",
        "a\0b",
    ],
)
def test_output_dir_never_leaves_the_output_folder(bad: str, comfy_output: Path) -> None:
    with mock.patch("urllib.request.urlopen") as urlopen, pytest.raises(ValueError, match="output_dir"):
        nodes.SuprsonicVideoDownload().download(url="https://youtu.be/x", output_dir=bad, api_key="omk_test")
    urlopen.assert_not_called()  # Refused before a credit is spent.
    assert list(comfy_output.rglob("*")) == []  # And before a folder is made.


def test_output_dir_refuses_a_link_that_leads_outside(tmp_path: Path, comfy_output: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (comfy_output / "suprsonic").mkdir()
    (comfy_output / "suprsonic" / "link").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="outside"):
        nodes._output_path("link/new", "a.mp4")
    (comfy_output / "suprsonic" / "a.mp4").symlink_to(outside / "a.mp4")
    with pytest.raises(ValueError, match="outside"):
        nodes._output_path("", "a.mp4")
    assert list(outside.iterdir()) == []


def test_output_dir_is_a_folder_inside_output_suprsonic(comfy_output: Path) -> None:
    assert nodes._output_path("", "a.mp4") == comfy_output / "suprsonic" / "a.mp4"
    assert nodes._output_path("clips/today", "a.mp4") == comfy_output / "suprsonic" / "clips" / "today" / "a.mp4"
    assert nodes._safe_filename("../../x", "mp4/../../sh") == "x.mp4sh"


def test_video_download_polls_and_saves_file(comfy_output: Path) -> None:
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
            output_dir="clips",
            api_key="omk_test",
        )
    saved = Path(video_path)
    assert saved == comfy_output / "suprsonic" / "clips" / "Demo_Clip.mp4"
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
