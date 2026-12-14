# scribe (Python)

The processing side of DND Session Scribe: transcription, Claude recaps, Google Drive and the web UI.
See the [main README](../README.md) for setup.

## Optional extras

| Extra | Install | Use it when |
|---|---|---|
| `whisper` | `uv sync --extra whisper` | You want faster-whisper (`TRANSCRIPTION_ENGINE=whisper`): 99 languages and better at made-up names via the campaign vocabulary. |
| `gpu` | `uv sync --extra gpu` | You have an NVIDIA card with CUDA 12. Parakeet then runs on the GPU (`ASR_DEVICE=auto` or `cuda`). |
| `directml` | `uv sync --extra directml` | Windows with an AMD or Intel GPU (`ASR_DEVICE=directml`). |

Install only one of `gpu` and `directml`: each replaces the CPU build of ONNX Runtime.

## Commands

```bash
uv run scribe doctor               # check settings, models, disk, Discord recorder, Drive
uv run scribe serve                # web UI + background worker
uv run scribe campaigns            # list configured campaigns
uv run scribe process <session>    # (re)process one recorded session
uv run scribe drive-login          # one-time Google sign-in for DRIVE_MODE=api
```
