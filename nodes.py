"""ComfyUI custom nodes powered by Suprsonic's unified media & web APIs.

Built for cloud GPU ComfyUI servers (RunPod, Modal, Vast.ai, AWS, Docker) where
datacenter IP addresses are blocked by YouTube ("Sign in to confirm you're not a bot"),
TikTok, Instagram, and Cloudflare-protected websites.

Zero third-party Python dependencies required: uses Python stdlib only so it
installs cleanly into any ComfyUI Python/CUDA environment without dependency conflicts.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

DEFAULT_BASE_URL = "https://suprsonic.ai"
CLIENT_USER_AGENT = "ComfyUI-Suprsonic/0.1.1"
KEY_URL = "https://suprsonic.ai/get-api-key?utm_source=github&utm_medium=comfyui"
PACK_URL = "https://suprsonic.ai/get-api-key?buy_pack=starter_500&sent_by=api_402&utm_source=github&utm_medium=comfyui"
DEFAULT_TIMEOUT_SECONDS = 90
VIDEO_POLL_INTERVAL_SECONDS = 3.0
VIDEO_POLL_MAX_SECONDS = 210.0


def _saved_key() -> str:
    """Read key saved by `uvx suprsonic login` or `npx suprsonic login`."""
    try:
        root = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        return (root / "suprsonic" / "key").read_text(encoding="utf-8").strip()
    except (OSError, ValueError, RuntimeError):
        return ""


def resolve_api_key(explicit_key: str = "") -> str:
    """Resolve API key from node input, SUPRSONIC_API_KEY env var, or ~/.config/suprsonic/key."""
    key = (explicit_key or "").strip() or os.environ.get("SUPRSONIC_API_KEY", "").strip() or _saved_key()
    if not key:
        raise RuntimeError(
            "Suprsonic API key is required. Run `uvx suprsonic login` on this machine "
            "(25 free credits, no card, saves ~/.config/suprsonic/key), set SUPRSONIC_API_KEY, "
            f"or paste your omk_ key into the node input. Get a free key at {KEY_URL}"
        )
    return key


def _base_url() -> str:
    return (os.environ.get("SUPRSONIC_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")


def _api_request(
    path: str,
    *,
    api_key: str,
    method: str = "POST",
    payload: dict[str, Any] | None = None,
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Call a Suprsonic /v1 endpoint and return the parsed JSON body."""
    url = f"{_base_url()}{path}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {
        "Authorization": f"Bearer {api_key}",
        "User-Agent": CLIENT_USER_AGENT,
        "Accept": "application/json",
    }
    if data is not None:
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as exc:
        body_text = exc.read().decode("utf-8", errors="replace")
        detail = body_text[:400]
        payment_url = PACK_URL
        try:
            parsed = json.loads(body_text)
            if isinstance(parsed, dict):
                raw_err = parsed.get("error")
                err_obj: dict[str, Any] = raw_err if isinstance(raw_err, dict) else parsed
                detail = str(err_obj.get("detail") or err_obj.get("message") or parsed.get("detail") or detail)
                err_pay = err_obj.get("payment_url")
                top_pay = parsed.get("payment_url")
                if isinstance(err_pay, str) and err_pay.startswith("https://"):
                    payment_url = err_pay
                elif isinstance(top_pay, str) and top_pay.startswith("https://"):
                    payment_url = top_pay
        except ValueError:
            pass
        if exc.code == 402:
            raise RuntimeError(
                f"Suprsonic credits exhausted (HTTP 402): {detail}. "
                f"Buy a $9 Starter Pack (500 non-expiring credits, no subscription): {payment_url}"
            ) from exc
        if exc.code == 401:
            raise RuntimeError(
                f"Suprsonic API key rejected (HTTP 401): {detail}. "
                f"Run `uvx suprsonic login` or create a free key at {KEY_URL}"
            ) from exc
        raise RuntimeError(f"Suprsonic API error (HTTP {exc.code}): {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Could not reach Suprsonic at {url}: {exc.reason}") from exc


def _extract_data(envelope: dict[str, Any]) -> dict[str, Any]:
    if envelope.get("success") is False:
        err = envelope.get("error") or {}
        detail = err.get("detail") or err.get("message") or "Suprsonic request failed."
        raise RuntimeError(str(detail))
    data = envelope.get("data")
    return data if isinstance(data, dict) else envelope


def _safe_filename(title: str | None, ext: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9._-]+", "_", (title or "suprsonic_video").strip()).strip("._")
    clean = (clean or "suprsonic_video")[:80]
    ext_clean = re.sub(r"[^a-z0-9]+", "", ext.lower())[:8] or "mp4"
    return f"{clean}.{ext_clean}"


def _output_root() -> Path:
    """The one folder this node writes under: ComfyUI's own output folder."""
    try:
        import folder_paths  # type: ignore[import-not-found]
    except ImportError:  # Imported outside ComfyUI (a script, the tests).
        return Path(tempfile.gettempdir()).resolve() / "comfyui-output"
    return Path(folder_paths.get_output_directory()).resolve()


def _output_path(subfolder: str, filename: str) -> Path:
    """Where a file is saved: <ComfyUI output>/suprsonic/<subfolder>/<filename>, never anywhere else.

    A workflow is somebody else's file, so its `subfolder` is untrusted: absolute paths, drive letters, `~` and
    parent segments are refused by name, for both POSIX and Windows, and the resolved path (links followed) has to be
    inside the output folder. Creates nothing: the folder is made when the file is written.
    """
    wanted = (subfolder or "").strip()
    parts = PureWindowsPath(wanted).parts  # Splits on both / and \\, on every system.
    if (
        PurePosixPath(wanted).is_absolute()
        or PureWindowsPath(wanted).anchor
        or wanted.startswith("~")
        or ".." in parts
        or any(ch in wanted for ch in (":", "\0"))
    ):
        raise ValueError(
            "output_dir must be a folder name inside ComfyUI's output/suprsonic folder, such as `clips` or "
            f"`clips/today`. Absolute paths and `..` are refused: {wanted!r}"
        )
    root = _output_root()
    target = root.joinpath("suprsonic", *parts, filename).resolve()
    if not target.is_relative_to(root):
        raise ValueError(f"output_dir leads outside ComfyUI's output folder: {wanted!r}")
    return target


def _download_file(download_url: str, target_path: Path, timeout: int = 180) -> Path:
    req = urllib.request.Request(download_url, headers={"User-Agent": CLIENT_USER_AGENT})
    target_path.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(req, timeout=timeout) as resp, target_path.open("wb") as fh:
        while True:
            chunk = resp.read(1024 * 256)
            if not chunk:
                break
            fh.write(chunk)
    return target_path


def _format_srt_timestamp(seconds: float) -> str:
    total_ms = max(0, int(round(seconds * 1000)))
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1_000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def _lines_to_srt(lines: list[dict[str, Any]]) -> str:
    blocks: list[str] = []
    for idx, line in enumerate(lines, start=1):
        start = float(line.get("start") or 0.0)
        end = float(line.get("end") or (start + 2.0))
        text = str(line.get("text") or "").strip()
        if not text:
            continue
        blocks.append(f"{idx}\n{_format_srt_timestamp(start)} --> {_format_srt_timestamp(end)}\n{text}")
    return "\n\n".join(blocks)


class SuprsonicVideoDownload:
    """Download a public YouTube, TikTok, Instagram, Facebook, or X video into ComfyUI's output/suprsonic folder."""

    CATEGORY = "Suprsonic/Video"
    RETURN_TYPES = ("STRING", "STRING", "STRING", "FLOAT", "STRING")
    RETURN_NAMES = ("video_path", "download_url", "title", "duration_seconds", "metadata_json")
    FUNCTION = "download"

    @classmethod
    def INPUT_TYPES(cls) -> dict[str, Any]:
        return {
            "required": {
                "url": ("STRING", {"default": "", "multiline": False, "placeholder": "https://www.youtube.com/watch?v=..."}),
                "quality": (["720p", "1080p", "480p", "audio"], {"default": "720p"}),
            },
            "optional": {
                "output_dir": (
                    "STRING",
                    {
                        "default": "",
                        "multiline": False,
                        "placeholder": "clips",
                        "tooltip": "A folder inside ComfyUI's output/suprsonic folder. Absolute paths and .. are refused.",
                    },
                ),
                "api_key": ("STRING", {"default": "", "multiline": False}),
            },
        }

    def download(
        self,
        url: str,
        quality: str = "720p",
        output_dir: str = "",
        api_key: str = "",
    ) -> tuple[str, str, str, float, str]:
        target_url = (url or "").strip()
        if not target_url:
            raise ValueError("Provide a public video URL (YouTube, TikTok, Instagram, Facebook, X, etc.).")
        _output_path(output_dir, "check.mp4")  # A refused folder fails here, before a credit is spent.
        key = resolve_api_key(api_key)
        body: dict[str, Any] = {"url": target_url}
        if quality == "audio":
            body["audio_only"] = True
        else:
            body["quality"] = quality

        envelope = _api_request("/v1/video/download", api_key=key, payload=body)
        data = _extract_data(envelope)

        # Poll async jobs transparently when Suprsonic prepares longer videos.
        job_id = data.get("job_id")
        started = time.monotonic()
        while (
            not data.get("download_url")
            and isinstance(job_id, str)
            and job_id
            and data.get("status") in ("queued", "processing", "pending")
        ):
            if time.monotonic() - started > VIDEO_POLL_MAX_SECONDS:
                raise RuntimeError(f"Video download job {job_id} is still processing. Retry with the same URL shortly.")
            time.sleep(VIDEO_POLL_INTERVAL_SECONDS)
            poll_env = _api_request("/v1/video/download", api_key=key, payload={"job_id": job_id})
            data = _extract_data(poll_env)

        download_url = str(data.get("download_url") or "")
        if not download_url.startswith("https://"):
            raise RuntimeError(f"Suprsonic did not return a download_url: {json.dumps(data)[:300]}")

        ext = "mp3" if quality == "audio" else str(data.get("ext") or "mp4")
        title = str(data.get("title") or "suprsonic_video")
        duration = float(data.get("duration") or data.get("duration_seconds") or 0.0)
        file_path = _download_file(download_url, _output_path(output_dir, _safe_filename(title, ext)))
        return (str(file_path), download_url, title, duration, json.dumps(data, ensure_ascii=False))


class SuprsonicVideoTranscript:
    """Fetch clean transcripts and SRT subtitles from YouTube, TikTok, Instagram Reels, or audio URLs."""

    CATEGORY = "Suprsonic/Video"
    RETURN_TYPES = ("STRING", "STRING", "STRING", "STRING")
    RETURN_NAMES = ("transcript", "srt", "title", "metadata_json")
    FUNCTION = "transcribe"

    @classmethod
    def INPUT_TYPES(cls) -> dict[str, Any]:
        return {
            "required": {
                "url": ("STRING", {"default": "", "multiline": False, "placeholder": "https://www.youtube.com/watch?v=..."}),
                "mode": (["captions", "transcribe"], {"default": "captions"}),
            },
            "optional": {
                "language": ("STRING", {"default": "", "multiline": False}),
                "api_key": ("STRING", {"default": "", "multiline": False}),
            },
        }

    def transcribe(
        self,
        url: str,
        mode: str = "captions",
        language: str = "",
        api_key: str = "",
    ) -> tuple[str, str, str, str]:
        target_url = (url or "").strip()
        if not target_url:
            raise ValueError("Provide a public video or audio URL.")
        key = resolve_api_key(api_key)

        if mode == "captions":
            payload: dict[str, Any] = {"url": target_url, "captions": "original", "caption_times": True}
            data = _extract_data(_api_request("/v1/video/info", api_key=key, payload=payload))
            raw_caps = data.get("captions")
            captions: dict[str, Any] = raw_caps if isinstance(raw_caps, dict) else {}
            raw_lines = captions.get("lines")
            lines: list[dict[str, Any]] = raw_lines if isinstance(raw_lines, list) else []
            transcript = str(captions.get("text") or " ".join(str(x.get("text", "")).strip() for x in lines)).strip()
            srt = _lines_to_srt(lines) if lines else ""
            title = str(data.get("title") or "")
            return (transcript, srt, title, json.dumps(data, ensure_ascii=False))

        payload = {"audio_url": target_url}
        if language.strip():
            payload["language"] = language.strip()
        data = _extract_data(_api_request("/v1/audio/transcribe", api_key=key, payload=payload))
        transcript = str(data.get("transcript") or data.get("text") or "").strip()
        raw_segs = data.get("segments")
        raw_tlines = data.get("lines")
        tlines: list[dict[str, Any]] = (
            raw_segs if isinstance(raw_segs, list) else (raw_tlines if isinstance(raw_tlines, list) else [])
        )
        srt = str(data.get("srt") or (_lines_to_srt(tlines) if tlines else ""))
        title = str(data.get("title") or "")
        return (transcript, srt, title, json.dumps(data, ensure_ascii=False))


class SuprsonicVideoWatch:
    """Extract timestamped visual contact-sheet frames and spoken transcript for VLM workflows."""

    CATEGORY = "Suprsonic/Video"
    RETURN_TYPES = ("STRING", "STRING", "STRING", "STRING")
    RETURN_NAMES = ("markdown", "transcript", "frame_sheets_json", "metadata_json")
    FUNCTION = "watch"

    @classmethod
    def INPUT_TYPES(cls) -> dict[str, Any]:
        return {
            "required": {
                "url": ("STRING", {"default": "", "multiline": False, "placeholder": "https://www.youtube.com/watch?v=..."}),
            },
            "optional": {
                "api_key": ("STRING", {"default": "", "multiline": False}),
            },
        }

    def watch(self, url: str, api_key: str = "") -> tuple[str, str, str, str]:
        target_url = (url or "").strip()
        if not target_url:
            raise ValueError("Provide a public video URL.")
        key = resolve_api_key(api_key)
        data = _extract_data(_api_request("/v1/video/watch", api_key=key, payload={"url": target_url}))
        markdown = str(data.get("markdown") or data.get("summary") or "")
        transcript = str(data.get("transcript") or "")
        sheets = data.get("contact_sheets") or data.get("sheets") or data.get("frames") or []
        return (
            markdown,
            transcript,
            json.dumps(sheets, ensure_ascii=False),
            json.dumps(data, ensure_ascii=False),
        )


class SuprsonicAdBreakdown:
    """Extract structured hooks, script, pacing metrics, and scene storyboards from TikTok/Reels/YouTube ads."""

    CATEGORY = "Suprsonic/Video"
    RETURN_TYPES = ("STRING", "STRING", "STRING", "STRING")
    RETURN_NAMES = ("hook", "script", "scenes_json", "breakdown_json")
    FUNCTION = "breakdown"

    @classmethod
    def INPUT_TYPES(cls) -> dict[str, Any]:
        return {
            "required": {
                "url": ("STRING", {"default": "", "multiline": False, "placeholder": "https://www.tiktok.com/@.../video/..."}),
            },
            "optional": {
                "api_key": ("STRING", {"default": "", "multiline": False}),
            },
        }

    def breakdown(self, url: str, api_key: str = "") -> tuple[str, str, str, str]:
        target_url = (url or "").strip()
        if not target_url:
            raise ValueError("Provide a TikTok, Instagram Reel, or YouTube ad URL.")
        key = resolve_api_key(api_key)
        data = _extract_data(_api_request("/v1/video/ad-breakdown", api_key=key, payload={"url": target_url}))
        hook = str(data.get("hook") or (data.get("hooks") or [""])[0] or "")
        script = str(data.get("script") or data.get("transcript") or "")
        scenes = data.get("scenes") or []
        return (
            hook,
            script,
            json.dumps(scenes, ensure_ascii=False),
            json.dumps(data, ensure_ascii=False),
        )


class SuprsonicWebScrape:
    """Convert any public or JS/anti-bot protected webpage into clean LLM-ready Markdown."""

    CATEGORY = "Suprsonic/Web"
    RETURN_TYPES = ("STRING", "STRING", "STRING")
    RETURN_NAMES = ("markdown", "title", "metadata_json")
    FUNCTION = "scrape"

    @classmethod
    def INPUT_TYPES(cls) -> dict[str, Any]:
        return {
            "required": {
                "url": ("STRING", {"default": "", "multiline": False, "placeholder": "https://example.com"}),
                "mode": (["standard", "fast", "stealth"], {"default": "standard"}),
            },
            "optional": {
                "api_key": ("STRING", {"default": "", "multiline": False}),
            },
        }

    def scrape(self, url: str, mode: str = "standard", api_key: str = "") -> tuple[str, str, str]:
        target_url = (url or "").strip()
        if not target_url:
            raise ValueError("Provide a public webpage URL.")
        key = resolve_api_key(api_key)
        data = _extract_data(
            _api_request(
                "/v1/scrape",
                api_key=key,
                payload={"url": target_url, "mode": mode, "output": "markdown", "main_content_only": True},
            )
        )
        markdown = str(data.get("content") or data.get("markdown") or "")
        title = str(data.get("title") or "")
        return (markdown, title, json.dumps(data, ensure_ascii=False))


NODE_CLASS_MAPPINGS: dict[str, Any] = {
    "SuprsonicVideoDownload": SuprsonicVideoDownload,
    "SuprsonicVideoTranscript": SuprsonicVideoTranscript,
    "SuprsonicVideoWatch": SuprsonicVideoWatch,
    "SuprsonicAdBreakdown": SuprsonicAdBreakdown,
    "SuprsonicWebScrape": SuprsonicWebScrape,
}

NODE_DISPLAY_NAME_MAPPINGS: dict[str, str] = {
    "SuprsonicVideoDownload": "Suprsonic: Download Video (No Server Blocks)",
    "SuprsonicVideoTranscript": "Suprsonic: Video Transcript & Subtitles",
    "SuprsonicVideoWatch": "Suprsonic: Watch Video (Frames + Transcript)",
    "SuprsonicAdBreakdown": "Suprsonic: Ad Creative Breakdown",
    "SuprsonicWebScrape": "Suprsonic: Scrape Webpage to Markdown",
}
