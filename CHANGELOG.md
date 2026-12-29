# Model Scout release notes

## 3.2.0

- Discover Pi NPU bundles relocated to external storage while keeping them read-only.

- Save a project task from search, typing, dictation, a recording or a pipeline. Resume from Home or queue a local draft. Choose source files and inspect the exact excerpts.
- Run original and proposed checks in isolated copies. Review a diff, select files, confirm the write and keep a private undo copy. Recheck when project files change. Inspect interrupted writes before recovery.
- Compare two local models using five structured questions or the original files from an accepted fix. Direct CPU mode can run a verified GGUF via llama-completion. Use a result for a single new task.
- Read project status in Pi with an optional token for one project. Follow local activity, paused jobs and disconnected storage from Home.
- Transcribe recordings in one-minute segments and search timestamps. Edit up to five local pipeline steps and preview each input.
- Find GGUF models anywhere in the home folder and on mounted drives. Read each file's header to size memory without lookup tables that llama.cpp streams from disk, check that the runtime supports the model, and rank general models by parameter count. Show models already running in another app.
- Test every installed text model with one button. Record speed and nine answer checks, keep the reason when a model fails, and stop suggesting models that fail, answer poorly or are under 1B parameters.
- Home names the best model for the machine even when it is already running or needs memory freed, next to what fits right now.
- See the models trending on Hugging Face that this machine can run, on Home. Re-uploads count once, memory needs come from file headers, and models that cannot run are listed with the reason.
- Open the panel as an ordinary window that tiles with other apps. Window Q&A uses the last window focused beside it.
- Report the llama.cpp build and flag the known Inkling conflict on build 12359. Report NPU compilation fallback as CPU and exclude it from NPU verification.

- Restore original files if a repair fails during replacement. Keep partial downloads independent of shared weights.
- Launch split models with consistent shard names even when the lookup table comes from another quantization in the same directory.
- Add local chat, project indexing, runtime diagnostics, calibration, a persistent work queue and optional integrations for Pi and paired machines.

## 3.0.0

- Discover recommends installed models for a task and device. Auto checks current memory, heat, power, runtime availability and compatible benchmark history.
- Library combines Scout, Pi, Omarchy, Ollama, Hugging Face and loose model files. External weights stay read-only. Complete matches can run in place. Verify, repair, update review and reversible removal are available for managed installations.
- Downloads adds a persistent queue, progress, speed, ETA, pause, validated byte-range resume and cancellation. Repairs stage replacements before committing.
- Playground runs local text, code, summaries, image understanding and speech tasks. CPU and GPU text responses stream. Compare runs A and B in sequence. A temporary worker releases its device after the run.
- Benchmarks records throughput, latency, load time, peak process memory, available GPU buffer data, sample battery draw, CPU temperature and three short checks. Prompts and answers stay outside the stored measurements.
- Hardware adds live device readings, runtime checks, explicit repair choices, a global offline switch, opt-in metadata checks and local diagnostic export.
- Intel AI Boost adds Whisper Tiny INT8 transcription alongside the three Qwen3 INT4 options. Existing Kokoro and CPU Whisper support remains available.
- A manual release command runs regression tests and produces a verified, reproducible archive and checksum. The archive contains no model weights or private state.

### Upgrading from 2.1.0

Keep the plugin's existing `data/` folder. The managed library records, private server key and downloaded weights remain usable. Existing Pi integration continues to point at the same library. New downloads finish in Library. Choose **Start** explicitly if you need a persistent server. Review older partial files individually in **Library → Storage**.

## 2.1.0

- Added Intel AI Boost detection, OpenVINO model recommendations and Ask NPU.
- Detected downloaded quantizations across revisions and reused existing weights.
- Added Kokoro speech synthesis and Whisper transcription.
- Showed installed and running state in the catalog and recommendation card.
- Preserved unknown server status on failed lookups and credited completed files during disk-space checks.

See the [published v2.1.0 release](https://github.com/xxtj1xx/model-scout/releases/tag/v2.1.0) and [verification request](https://github.com/xxtj1xx/model-scout/issues/2).
