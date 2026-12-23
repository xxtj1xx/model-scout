# Model Scout

Model Scout is a bar widget and panel for Omarchy 4.6. It runs in the host shell.
It compares public Hugging Face GGUF repositories and complete local media
pipelines with the memory and server software available on the current machine.

![Model Scout image pipelines](preview.png)

## NPU and speech in 2.1.0

Select **NPU** to see Intel OpenVINO Qwen3 INT4 options. The panel checks
OpenVINO device enumeration and GenAI availability. It ranks models that
fit first, then prefers downloads already on disk and larger models. The
5, 7 and 10 GiB thresholds for 0.6B, 1.7B and 4B are estimates for shared
system memory. The first prompt can take several minutes to compile.
**Ask NPU** runs a single local prompt with up to 512 new tokens. The
adapter explicitly selects NPU. GPU server settings remain unchanged.

The adapter checks the existing `~/Work/pi-model-stack/npu/.venv` first
and otherwise uses system Python. OpenVINO GenAI and an accessible NPU
driver are required. Pinned configurations and weights are verified before
inference. Scout looks in the stack NPU directory, `data/npu`, and matching
Hugging Face snapshots. It caches compiled models in
`~/.cache/model-scout/openvino`. New weights download only on Install.

**Speech** uses existing Kokoro and whisper.cpp installations under
`~/Work/pi-model-stack`. Save WAV writes to ~/Music. Transcribe takes a
local audio path. Both actions run locally on CPU without opening a server.
If neither tool is available, Speech returns to catalog browsing.

**Library** shows downloaded local models as well as GPU servers. GGUF
entries match by size and SHA-256 across revisions and renamed files.
A downloaded variant is selected first. When a bundle adds a projector,
**Add** shows the estimated missing bytes. Verified weights are shared
through hard links on the same filesystem. Different quantizations remain
separate. Browsing checks sizes and recorded hashes. Starting a model
verifies the actual contents.

## Install

Place the repository contents directly under
`~/.config/omarchy/plugins/io.github.xxtj1xx.model-scout/`. With the standard Omarchy installation,
run the following commands as the desktop user.

```sh
cd "$HOME/.config/omarchy/plugins/io.github.xxtj1xx.model-scout" || exit 1
omarchy plugin validate "$PWD"
omarchy-shell shell rescanPlugins
omarchy bar put io.github.xxtj1xx.model-scout --section right
mkdir -p "$HOME/.local/share/applications"
sed "s|@PLUGIN_DIR@|$PWD|g" launcher.desktop.in > "$HOME/.local/share/applications/io.github.xxtj1xx.model-scout.desktop"
```

Requirements include the Omarchy shell, Python 3.11 or later and Linux procfs.
For inference, install Omarchy local AI with its runtime and recipe TOMLs,
rootless Podman, appropriate GPU drivers and the corresponding pinned runtime
images. Scout never pulls a container while browsing. A machine without a
verified GPU server can still browse. The optional pi extension from the
original installation is separate from this repository.

## Use

- Click the telescope to toggle the panel, or find **Model Scout** in Apps.
  Escape, the close button and a click outside dismiss it. The IPC command is
  `omarchy-shell shell toggle io.github.xxtj1xx.model-scout`.
- Type to filter locally. Enter or **Search HF** sends the query to Hugging
  Face. Clear it to return to popular results. Results are bounded, with up
  to 25 search hits plus matching packaged pipelines. The 24-hour local cache
  retains stale results if a refresh fails. The metadata scan contacts the
  public Hub for repo, revision, file and base configuration metadata.
- Select a quant or **Pipeline** to inspect files, exact byte-derived download
  sizes and estimated memory. **Fits my machine** limits results to eligible
  choices, including those that could run after freeing memory. Clear it to
  browse unsupported tasks and restricted models.
- Only **Install** fetches weights. It checks every pinned source again,
  requires public, ungated MIT or Apache metadata, checks space including
  1 GiB of spare disk, and hashes each file against the Hub SHA-256. A failed
  transfer leaves no new library entry. Repeat Install to reuse verified parts
  and restart the incomplete file. Disk estimates credit complete-size files.
  Install verifies their hashes and rechecks free space before downloading. Availability can change after a scan.
- Installation tries to start the server if there is room. **Library** shows
  the local port and Start/Stop controls. Select **Installed** or **Running**
  in the catalog to open it. If Podman status is unknown, use **Retry**
  to check again before starting or stopping a server. Shell hot reload can dismiss the
  panel when the installation is committed. The worker runs independently.
  Reopen the panel to see its result. Closing the panel leaves servers running.
- Servers publish only on 127.0.0.1. Send the contents of `data/key` as a
  Bearer token, never share it. Containers have a read-only root and weight
  mount, dropped capabilities, no new privileges and the required devices.
  Startup tests rejection without the key and API-specific readiness with it.
  Metadata, signatures and memory estimates cannot guarantee model quality,
  parser safety, architecture support or generation speed.

## Live recommendations

Each category opens with the highest ranked eligible file set. A pick uses
the same install action as its row. Current fit wins over a potential fit.
For language models the picker skips extreme one- and two-bit quants,
prefers Q4 or better over Q3 and rewards at least 15% spare memory in the
required pools. Among comparable choices it prioritizes Q4, then scores
log-scaled downloads (70%) and likes (30%), with newer updates breaking ties.
Media picks require complete matching bundles. Scores are popularity and
memory heuristics, not performance measurements. No eligible pick means an
explanation with no Install action. Typing a local filter hides the cards
until you clear it or run the new Hub search.

## Inference paths

| Group | Server and model requirements |
| --- | --- |
| Text / Coding | llama-server, OpenAI-compatible `/v1/chat/completions`. The optional existing pi provider reads `data/library.json`. Use `/reload` then `/model`. |
| Vision / Multimodal | llama-server with a compatible same-revision projector passed via `--mmproj`. Use a multimodal API client for images. The original pi extension advertises text input only. Missing or ambiguous projectors block installation. |
| Image | sd-server and an Omarchy image recipe such as FLUX.2 Klein or Z-Image Turbo. Includes diffusion weights, text encoder and VAE. Use `/v1/images/generations`. |
| Music / Audio | ace-server with the complete ACE-Step recipe including LM, DiT, embedding model and VAE. Inspect `/props`, then use the server's `/lm` and `/synth` protocol. |
| Speech | Local Kokoro synthesis and Whisper transcription when installed. Other speech repositories are browse-only. |

Media entries use `data/media.json`, separate from pi chat models. Other media
GGUFs remain visible with weight-only estimates. A standalone component is
insufficient to run a pipeline. Runtime and recipe selection comes from
`/usr/share/omarchy-local-ai/`. A compatible image must pass a real device probe.
The optional local `data/engines` cache can provide hash-pinned media executables
from the matching Omarchy OCI layers on a verified identical base. These local
binaries, licenses and patch archives stay out of the published source tree.

## Memory estimates

The scanner reads `omarchy-models profile` and `/proc/meminfo`. It considers
local GPUs individually, preferring a device with more verified runtime
paths, then measurable headroom and capacity. It never adds multiple cards.
Runtime TOMLs specify compatible GPU classes, compute capabilities, device
nodes and server arguments. Probes cover Vulkan render nodes, CUDA via CDI
and compatible ROCm images with KFD. Device counters come from sysfs,
GPUActive, nvidia-smi or the Omarchy xe helper when available. Missing
telemetry is not assumed to mean all device memory is free.

- Text and vision use actual shard bytes plus the selected projector plus
  an F16 KV estimate. The latter is 32,768 tokens × full attention layers ×
  KV heads × head dimension × 2 tensors × 2 bytes. Missing dimensions use a
  rough parameter-count estimate marked **rough**. The server context is
  capped at the advertised context length if it is shorter.
- Shared memory counts these bytes once. llama.cpp can place layers on the
  CPU when the GPU-addressable subset is smaller. Device-only media workloads
  must also fit the detected GPU limit. The shared recipe peak is at least
  the bundle size. GPU memory is never added to RAM on a shared system.
- For a discrete device, the chat estimate budgets up to 90% of available
  VRAM for offload and puts the remainder plus 512 MiB of working space in
  host memory. The later-fit estimate uses total VRAM. These are planning
  assumptions. llama.cpp chooses the actual layer split. Media uses each
  recipe's distinct host and device peak values and its matching offload
  arguments. Scout picks the best feasible variant.
- **Fits now** requires the host allocation below available RAM and required
  GPU allocation within current headroom. **Fits if you free RAM** requires
  the host allocation below total RAM minus 4 GiB and GPU allocation within
  device capacity. This can require freeing VRAM too. **Won't fit** blocks
  installation. Without a working runtime, browsing remains available.

## Development and publishing

```sh
python -B test_scout.py
omarchy plugin validate "$PWD"
python -B lint.py
omarchy-shell shell rescanPlugins && omarchy plugin list --json
```

The lint helper calls Qt's qmllint with the installed shell import path and
a temporary copy of its actual Ui and Commons modules under the virtual
`qs` namespace. It checks all plugin QML with no warning suppressions or symlinks.
The test suite uses synthetic weights. No account, model download or server
start is required. Publishing requires a public repository and marketplace
review. Never commit `data/`, credentials, weights or bytecode. The Python
worker keeps refreshable metadata, temporary transfers, progress and runtime
IDs under `data/__pycache__/` so Quattro's code watcher ignores routine writes.

## Remove completely

1. Let an active download finish or interrupt its worker and stop each server
   from Library. Check `podman ps --filter label=io.github.xxtj1xx.model-scout` for remaining
   Scout containers. Stop only those containers.
2. Remove the Model Scout widget in bar settings or remove just its
   `{"id":"io.github.xxtj1xx.model-scout"}` entry from the bar layout in
   `~/.config/omarchy/shell.json`.
3. Delete `~/.local/share/applications/io.github.xxtj1xx.model-scout.desktop` and
   `~/.config/omarchy/plugins/io.github.xxtj1xx.model-scout/`. This deletes all downloaded
   weights, the private key, cached servers and metadata.
4. If installed separately, remove `~/.pi/agent/extensions/model-scout.ts`
   and reload pi. Run `omarchy-shell shell rescanPlugins`.

The MIT license covers the plugin source. Third-party engines and models
retain their respective licenses.

