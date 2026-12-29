# ComfyUI-Suprsonic

Custom nodes for **ComfyUI** that download YouTube, TikTok, Instagram Reels, Facebook, and X videos, extract transcripts/SRT subtitles, watch video frames, break down video ads, and scrape JavaScript/anti-bot protected webpages on cloud GPU servers without datacenter IP blocks.

## Why this exists

When you run ComfyUI on **RunPod, Modal, Vast.ai, AWS, or Docker**, `yt-dlp` and standard web fetchers get blocked by YouTube (`Sign in to confirm you're not a bot`), TikTok, Instagram, and Cloudflare. **ComfyUI-Suprsonic** routes those fetches through Suprsonic's API and drops the local `.mp4` / `.mp3` file into ComfyUI's `output/suprsonic` folder (never anywhere else on the server) so you can connect `video_path` straight into VideoHelperSuite (`VHS_LoadVideoPath`), Wan, LivePortrait, MuseTalk, Wav2Lip, or LLM prompt nodes.

Zero extra Python dependencies: uses Python stdlib only, so it never conflicts with your PyTorch or CUDA environment.

## Install

**Option 1 (recommended): 1-click via ComfyUI Manager**
Open **ComfyUI Manager -> Custom Nodes Manager**, search for **`Suprsonic`**, click **Install**, and restart ComfyUI. (Officially listed in `Comfy-Org/ComfyUI-Manager`.)

**Option 2: Git clone (RunPod, Modal, Vast.ai, AWS, Docker, or local)**

```bash
cd ComfyUI/custom_nodes
git clone https://github.com/founden-bot/ComfyUI-Suprsonic.git
```

Restart ComfyUI. No `pip install` needed.

## Authenticate (25 free credits, no card)

Run one command on the server or paste your key into any node's `api_key` field:

```bash
uvx suprsonic login
```

Or export `SUPRSONIC_API_KEY=omk_...` from [suprsonic.ai/get-api-key](https://suprsonic.ai/get-api-key?utm_source=github&utm_medium=comfyui).

## Included Nodes

| Node | Category | Outputs | Credits |
| --- | --- | --- | --- |
| **Suprsonic: Download Video (No Server Blocks)** | `Suprsonic/Video` | `video_path`, `download_url`, `title`, `duration_seconds`, `metadata_json` | 3 cr |
| **Suprsonic: Video Transcript & Subtitles** | `Suprsonic/Video` | `transcript`, `srt`, `title`, `metadata_json` | 1 cr (captions) / 3 cr (audio transcribe) |
| **Suprsonic: Watch Video (Frames + Transcript)** | `Suprsonic/Video` | `markdown`, `transcript`, `frame_sheets_json`, `metadata_json` | 5 cr |
| **Suprsonic: Ad Creative Breakdown** | `Suprsonic/Video` | `hook`, `script`, `scenes_json`, `breakdown_json` | 8 cr |
| **Suprsonic: Scrape Webpage to Markdown** | `Suprsonic/Web` | `markdown`, `title`, `metadata_json` | 1-2 cr |

Failed calls cost **0 credits**. Start free with 25 credits, or buy one-time packs, valid for 12 months, starting at **$9 for 500 credits** (~166 video downloads) at [suprsonic.ai/integrations/comfyui](https://suprsonic.ai/integrations/comfyui).

## License

MIT. Independent integration by Suprsonic; not affiliated with ComfyUI or YouTube.
