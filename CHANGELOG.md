# Model Scout release notes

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
