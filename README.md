# Model Scout 3.0

Model Scout is an Omarchy panel for finding local AI models, choosing a device, and comparing performance on your own machine. Start with **Discover** for a recommendation or **Library** to use files you already have.

![Discover with a local recommendation and a catalog of models that fit the machine](preview.png)

## Get started

1. Open **Model Scout** from Apps or click the telescope in the bar.
2. Choose **Auto**, **CPU**, **GPU**, or **NPU**. Under **Optimize for**, choose a goal such as Coding, Battery saver, Fastest measured, Vision, or Transcription.
3. Select **Try model** for a local pick. A downloaded catalog entry opens its Library details. Choose **Download** only when you want a new model.
4. In **Playground**, type a prompt and press **Ctrl+Enter**. Turn on **Compare** to run the same prompt on two models or devices in sequence.
5. Open **Benchmarks** for a repeatable comparison. **Hardware** shows memory, device activity, runtime status, privacy settings, and repair choices.

**Ctrl+1** through **Ctrl+5** select the five tabs. **Ctrl+6** opens Downloads. **Esc** backs out of a confirmation or variant selector before closing the panel.

## Installation and upgrades

Use Omarchy 4.6 with Python 3.11 or newer. The Python control panel uses the standard library. Individual inference engines have separate requirements in the [compatibility guide](COMPATIBILITY.md).

For a packaged build, put the archive and its checksum in the same directory and run these commands there. Stop any active installation or repair first. The archive contains just the plugin directory and its release files. Extracting it over a v2.1.0 installation preserves the existing `data/` directory.

```sh
sha256sum --check model-scout-v3.0.0.tar.gz.sha256 &&
  mkdir -p "$HOME/.config/omarchy/plugins" &&
  tar -xzf model-scout-v3.0.0.tar.gz -C "$HOME/.config/omarchy/plugins"
```

From source, use the checkout as a development directory and build an archive with `python3 -B release.py build`. The default output directory is the parent of the checkout.

To enable the panel and Apps entry on a new installation, run the following as the desktop user.

```sh
cd "$HOME/.config/omarchy/plugins/io.github.xxtj1xx.model-scout" || exit 1
omarchy plugin validate "$PWD" || exit 1
omarchy-shell shell rescanPlugins
omarchy bar put io.github.xxtj1xx.model-scout --section right
mkdir -p "$HOME/.local/share/applications"
sed "s|@PLUGIN_DIR@|$PWD|g" launcher.desktop.in > "$HOME/.local/share/applications/io.github.xxtj1xx.model-scout.desktop"
```

Reopen with `omarchy-shell shell summon io.github.xxtj1xx.model-scout`. On an upgrade, the existing widget placement is preserved.

## Finding and reusing models

**Discover** shows two kinds of recommendations. The top pick comes from the local library. Catalog picks use the hardware profile, current and potential memory fit, quantization, download counts, likes, and release date. A local benchmark is required for **Fastest measured**. The other goals can use estimates. Coding and reasoning picks use model names as hints and label a general-purpose fallback when needed.

Type to filter cached results. **Search HF** or **Enter** submits a public Hugging Face search while online. A blank search returns to popular results. **Fits my machine** includes choices that could fit after freeing memory. The variant menu lists files, size, estimated memory, and any blockers. Scout favors an available local quantization before suggesting another one.

![Library with a source filter and device-specific measurements](docs/library.png)

The library reads Scout installations, Pi models, Omarchy local models, Ollama manifests, the Hugging Face Hub cache, llama.cpp caches, and `~/models` or `~/Models`. The [compatibility guide](COMPATIBILITY.md) lists paths and supported formats. Files owned by other apps stay read-only.

- **Downloaded ✓** uses known file sizes and SHA-256 values across names and repository revisions. A managed entry can also show **Installed ✓** or **Running ✓**. A failed server lookup shows **Status unknown** and a retry action.
- **Verify** reads the files. For loose files with no manifest, it records a local fingerprint. The first run also checks unverified weights. Matching loose GGUFs are checked by size and hash before an explicit download. When a complete external model can run in place, Scout uses it without copying it.
- **Add** shows the estimated missing bytes for an incomplete match such as a missing vision projector. Managed weights can share hard links. External components needed for a separate managed bundle are copied independently after verification.
- **Updates** checks the original managed repositories. Review the revision, quantization, and estimated transfer before installing alongside the existing model. An optional daily check runs only when the panel opens. It never installs automatically.
- **Repair** requests the original pinned files and replaces damaged or missing components after verification. **Remove** moves a managed installation to **Storage**. Restore it there or confirm permanent deletion to reclaim unshared disk space. Old unclaimed partial files require separate confirmation.

## Downloads

Downloads run one at a time in a background worker. The panel can be closed while the queue runs. Each job shows progress, transfer rate and estimated time when available. **Pause** keeps the partial data. **Resume** requests the remaining bytes and checks the returned range. If the server only supports full transfers, the current file restarts. Interrupted jobs can be resumed after restarting the shell.

The worker checks pinned sources, remaining disk space with a 1 GiB margin, exact byte counts, SHA-256, and GGUF headers where applicable. Cached estimates can change after verification. A failed transfer never adds an incomplete GGUF installation to the library. **Cancel** discards the job's unfinished data. **Clear** removes a finished queue entry.

## Playground and device routing

![Comparison of the same prompt on Intel NPU and Vulkan GPU](docs/playground.png)

Each submission rechecks availability, power, temperature, RAM, and GPU memory. Auto considers recorded throughput and the selected goal. **Summarize** requests three bullets and favors a compatible Intel NPU. A busy device is reserved until its worker exits. Short tests use separate processes and do not change the settings of a running server. A and B run in sequence to reduce peak memory.

- **Text and code** use a temporary, authenticated llama.cpp session or OpenVINO GenAI. The native CPU and GPU sessions stream text into the panel.
- **Vision** accepts a local PNG or JPEG up to 8 MiB and a model with a matching projector.
- **NPU** offers pinned Qwen3 INT4 bundles and Whisper Tiny INT8. The first NPU session may spend time compiling. Select **Use** for a local bundle. **Ask NPU** sends a text prompt. **Transcribe** accepts a local audio file.
- **Speech** uses Kokoro for local WAV synthesis in `~/Music`. Whisper Large v3 Turbo runs on CPU. The optional NPU Whisper Tiny route accepts clips up to five minutes. Supported inputs are WAV, MP3, FLAC and OGG, subject to the installed decoder.
- **Image generation and music** use separately installed, compatible Omarchy server recipes. Start them from Library and use their local APIs. They require their complete model bundles.

![NPU selector with local models and pinned OpenVINO choices](docs/npu.png)

## Measurements

![Stored benchmark runs with throughput, first-token delay, load time and memory](docs/benchmark.png)

Each benchmark runs a fixed prompt with a 64-token maximum and three short answer checks. Compare generation rate, first-token delay, load time, peak process RSS, GPU buffers when reported, CPU temperature and optional whole-machine battery draw. The checks distinguish an answer from an exact-format response. Three questions cannot measure overall model quality.

Select A or B and then a history row to change that side. Only matching hardware, runtime and model signatures inform current suggestions. The history retains up to 250 measurements. See [how the metrics work](COMPATIBILITY.md#interpreting-results) before comparing backends.

## Privacy and local storage

**Hardware → Offline mode** disables Hub searches, refreshes, runtime downloads and model update checks. Pause active transfers first. Already installed models and cached catalog entries remain usable. The private/offline recommendation goal favors an available local run. The global network switch lives in Hardware.

The default online catalog fetches public model metadata on demand and caches it for 24 hours. Explicit search terms and repository lookups go to Hugging Face. Prompts, audio and local images are processed on the machine. Scout sends prompts to local workers through standard input and keeps the current answer in the panel. It saves benchmark measurements without prompts or answers. **Clear** clears the current Playground session.

**Export diagnostics** writes a JSON report to `~/Downloads` after confirmation. It contains runtime flags, memory and disk totals, thermal status and model or transfer counts. It excludes model names, paths, prompt content, credentials, and environment variables.

| Location | Contents |
| --- | --- |
| `data/` inside the plugin | Managed weights, library records, server key, pinned NPU files and recovery folders |
| `data/__pycache__/` | Rebuildable metadata, file fingerprints, locks and partial managed transfers, outside the shell's reload watcher |
| `$XDG_STATE_HOME/model-scout`, normally `~/.local/state/model-scout` | Settings, persistent transfer queue and benchmark history |
| `~/.cache/model-scout/openvino` | Compiled NPU cache |

Keep the plugin data directory private. Replacing or deleting it can remove model weights, server credentials and recoverable files. A development checkout uses its own state. The runtime archive excludes all user data.

## Development

```sh
python3 -B -m unittest discover
python3 -B tests/panel_test.py
python3 -B tests/panel_test.py --compact --light
python3 -B lint.py
omarchy plugin validate "$PWD"
python3 -B release.py check
python3 -B release.py build --output ../packages
```

The release command runs the offline acceptance checks, including the real QML components with simulated process events in Qt Test. Tests use temporary files, small synthetic weights and loopback HTTP. Qt checks need the installed Omarchy shell modules, `qmllint` and `qmltestrunner`. The builder uses an explicit file list, compares two archive writes, verifies all files after extraction, and imports the packaged Python entry points. See [release notes](CHANGELOG.md).

To retire the plugin, stop its servers and finish or cancel active transfers. Remove the widget through Omarchy's bar settings and remove the Apps entry. Back up any managed weights and private data you need before removing the plugin folder. Models discovered from other tools stay in their original locations.

The MIT license covers the plugin source. Models, runtimes and auxiliary software retain their respective licenses.
