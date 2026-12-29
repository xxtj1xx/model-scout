# Model Scout compatibility and measurement guide

Open **Hardware** and select **Rescan** after changing a driver, installing a package, or connecting power. The dashboard can reuse a local NPU probe for 60 seconds. Rescan forces a new probe, and inference checks the runtime again before starting. Scout caches supported llama.cpp flags and the version until the executable changes. Available GPU memory is queried separately. A visible model may be inventory-only if a runner, compatible format, or memory is missing.

![Hardware status, shown with sample data](docs/hardware.png)

## Runtime matrix

| Workload | Requirements | How to run |
| --- | --- | --- |
| Chat, code, summaries | A local GGUF and a compatible `llama-server` with offline mode, API-key files and explicit device selection | Choose CPU, GPU or Auto in Playground |
| Vision | A GGUF with a compatible multimodal projector, plus llama.cpp multimodal support | Choose Vision and supply an image path |
| NPU text | Accessible Intel AI Boost, OpenVINO GenAI, and one of the pinned Qwen3 bundles | Select NPU in Discover and use Ask NPU |
| NPU transcription | OpenVINO GenAI with WhisperPipeline, FFmpeg and the pinned Whisper Tiny INT8 bundle | Select NPU and use Whisper Tiny with a clip up to five minutes |
| CPU speech | Kokoro ONNX with voices or whisper.cpp with Whisper Large v3 Turbo | Select Speech or Transcription |
| Persistent chat and vision | Omarchy Local AI, rootless Podman, a compatible installed runtime, a managed model and the matching projector for vision | Start in Library, then use `/v1/chat/completions` |
| Image generation | An eligible Omarchy image recipe, complete component bundle and sd-server | Start in Library, then use `/v1/images/generations` |
| Music | A complete ACE-Step recipe and ace-server | Start in Library, inspect `/props` and use the server's `/lm` and `/synth` interfaces |
| Other weights | Recognized Safetensors, ONNX, OpenVINO IR, embeddings, rerankers or unsupported formats | Inventory and file verification only |

The native GPU path enumerates devices from llama.cpp. It explicitly requests a detected Vulkan, CUDA, ROCm, HIP or SYCL device and checks the server log for offloaded layers. If the GPU cannot be confirmed, the run fails with guidance to try CPU. Intel AI Boost is the NPU inference backend tested here. An AMD XDNA driver may be detected, but its presence alone does not enable an OpenVINO run.

The panel looks for `~/Work/pi-model-stack/npu/.venv/bin/python`, then system Python. It probes device enumeration and the installed GenAI pipeline classes. The driver, compiler and Python packages must be compatible. See Intel's [OpenVINO GenAI on NPU guide](https://docs.openvino.ai/2026/openvino-workflow-generative/inference-with-genai/inference-with-genai-on-npu.html) for setup and driver guidance. Scout never installs Python packages while probing. The optional Whisper bundle is the [OpenVINO Whisper Tiny INT8 conversion](https://huggingface.co/OpenVINO/whisper-tiny-int8-ov).

### Pinned NPU bundles

| Bundle | Estimated minimum free system RAM |
| --- | --- |
| Qwen3 0.6B INT4 | 5 GiB |
| Qwen3 1.7B INT4 | 7 GiB |
| Qwen3 4B INT4 | 10 GiB |
| Whisper Tiny INT8 | 4 GiB |

The thresholds include a margin for system use and compilation. Driver and runtime versions can change real requirements. `npu-models.json` and `npu-speech.json` contain the exact repository revisions, file sizes and SHA-256 values. Qwen3 uses a 4096-token maximum prompt configuration and up to 512 generated tokens for ordinary requests. Initial compilation can be slow.

### Model locations

| Source | Paths or environment variables |
| --- | --- |
| Managed installations | `data/library.json`, `data/media.json` and `data/npu/` |
| Pi stack | `~/Work/pi-model-stack/models` and `~/Work/pi-model-stack/npu` |
| Omarchy | `~/.local/share/omarchy/agent-local/models` |
| Ollama | `OLLAMA_MODELS` or `~/.ollama/models`, plus readable stores in `/var/lib/ollama/.ollama/models` and `/usr/share/ollama/.ollama/models` |
| Hugging Face | `HF_HUB_CACHE`, otherwise `HF_HOME/hub` or the default Hugging Face Hub directory under `XDG_CACHE_HOME` |
| llama.cpp and loose files | `LLAMA_CACHE` or the llama.cpp directory under `XDG_CACHE_HOME`, plus `~/Models` and `~/models` |

Default cache paths use `~/.cache`. Discovery limits traversal and the number of entries. Split GGUFs are grouped. Missing shards make the model unavailable. Hugging Face snapshot links must point inside their repository. A complete weight match may appear once with additional sources listed. Verify a loose model to save its local digest. Checksums detect byte changes but cannot guarantee architecture support, or that a model is suitable for your task.

Kokoro uses `runtimes/kokoro-venv/bin/python` and `models/kokoro/{kokoro-v1.0.onnx,voices-v1.0.bin}` under the Pi stack. CPU transcription uses `runtimes/whisper.cpp/build/bin/whisper-cli` and `models/whisper/ggml-large-v3-turbo.bin`. Scout reports these integrations only when the corresponding files are present.

### Persistent servers

Scout's existing Omarchy servers listen on a loopback port shown in Library. Clients use the private `data/key` as a bearer token. Keep it out of chat, diagnostics, logs and version control. Startup checks rejection of an unauthenticated request and readiness of an authenticated request. A persistent server continues running when the panel closes. Stop it before repairing or removing its weights. The optional Pi extension reads the managed chat library separately. Reload Pi and select Model Scout when that extension is installed.

The temporary Playground server uses a private Unix socket where supported, otherwise loopback with a per-run key. It is closed at the end of a run. Server images and weight bundles are separate downloads. **Hardware → Repair** shows the action before opening Omarchy's package installer or fetching a pinned runtime image. Check disk space and connection limits before confirming. The release archive includes no container images or model weights.

## Interpreting results

- A native session uses a single 4096-token context. The persistent server uses the catalog context, capped at 32768. The catalog estimates KV memory from available architecture metadata or a labeled approximation. A container can therefore require a different amount of memory from Playground.
- Shared GPU memory is counted within system memory. On discrete GPUs Scout also checks the free VRAM budget. Native text estimates include weight overhead and workspace. With a measured run, reported process RSS and GPU buffers can raise the estimate. A compatible installed runtime is still required.
- At 85 °C, detected throttling or low battery, Auto favors economical routes. A reading of 92 °C or more, active thermal throttling, or a discharging battery at 5% or below blocks a new Playground or benchmark run. These are Scout's scheduling choices.
- **Cool mode** adds a 78 °C admission check using available CPU, GPU and NPU readings. The setting limits llama.cpp generation threads to two and also limits batch threads and disables polling when supported. The system power profile stays unchanged. This check cannot limit the temperature of an active run. Turning Cool mode on or off separates native CPU and GPU benchmark histories for routing.
- The fixed generation test measures response rate and first-token latency after loading. Native results use streaming response timing and the runtime token count. OpenVINO uses GenAI performance metrics. Backends tokenize differently. Repeated results vary with memory load, compilation cache, power and other applications.
- Peak process RAM is Linux high-water RSS. GPU buffers are reported allocations found in llama.cpp logs. These can share physical memory. Battery watts average whole-machine readings before and after a run while discharging. They are a rough efficiency hint. The temperature is a CPU reading after the test. Missing measurements are shown with a dash.
- **GT awake** is time outside graphics idle on a supported Intel device. Direct GPU busy counters have a separate **GPU load** label. NPU activity uses driver counters when available.
- Repeated runs reload the worker each time. Scout takes the median generation speed, first-token time, token count, duration, load time and reported wattage. It retains the highest process memory, GPU buffers and end-of-run temperature reading. Answer counts are summed. Only a complete series for an unchanged model, device and runtime enters history.
- A task default wins among eligible routes. Without a default, private comparison results add a bounded adjustment for that task. The votes use verified file signatures. Unverified or replaced weights cease to receive the stored adjustment. Fastest measured uses measured speeds, and Battery saver follows the efficiency policy.
- The three short answer checks score an expected conclusion and exact-format compliance separately. The small checks help spot obvious failures. Evaluate performance on your own prompts before choosing a daily model.

## Verification scope

The release was exercised on an Intel Core Ultra 7 356H system with shared graphics memory, Vulkan and Intel AI Boost. The working paths included CPU and GPU image input, GPU code generation, NPU text, Kokoro synthesis, CPU Whisper and NPU Whisper Tiny. Other GPU vendors, other NPU generations, every catalog architecture and every media bundle were not exhaustively tested. Ollama and Hugging Face discovery also have isolated test fixtures. Screenshots use a separate headless session with a cached catalog and local example prompts.
