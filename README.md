# Model Scout 3.2.0

Find models that fit your hardware, download weights, chat locally and benchmark CPU, GPU or Intel NPU performance. Use **Work** to review a proposed code change, run isolated checks and undo an accepted edit.

![Model Scout Home with sample data](preview.png)

[Get started](#get-started) · [Installation and upgrades](#installation-and-upgrades) · [Runtime requirements](COMPATIBILITY.md) · [Release notes](CHANGELOG.md)

## Try a project fix

1. Open **Work → Projects**, index a project folder and preview a question. Choose **Start task**. You can also start in **Work → Review** and type or dictate a goal.
2. **Files** lets you choose up to eight paths. Auto search uses relevant indexed excerpts. Choose **Save & preview** and inspect exactly which text will be shared with the local model. Use **Check original** to see the failure. **Append failure to goal** adds the end of the report for you to edit before refreshing.
3. Pick a local runtime or **Direct CPU** with a verified, single-file GGUF and a matching llama-completion binary. **Draft changes** runs now. **Queue draft** schedules the saved plan locally. Open Home to continue after closing the panel.
4. Inspect the original and proposed files or switch to **Diff**. Select the files to include and **Run check**. Scout compares the project with the proposed changes in separate private snapshots. The snapshots contain eligible files only. Excluded files, hidden files, installed project environments and ignored dependencies are unavailable. Bubblewrap and prlimit must work. A blocked or skipped check leaves Apply disabled.
5. Review the result and confirm the file list before applying. Python syntax and QML lint check source validity. Use Python tests or Node tests for behavioral evidence. Changes to a source file or test selection require fresh checks. **Undo** restores the accepted files if they still match the proposal. **Finish** keeps the edits and deletes the review and undo copy.

Choose **Handoff** on a saved task to review the model, file selection, results and next action. The title is optional. **Copy handoff** puts the displayed summary on the clipboard. Code excerpts, full test logs and approval tokens are excluded.

## Compare local models

**Work → Compare** runs five small JSON tasks in sequence on two installed models. Results include startup time. Direct CPU reloads the model and saves progress for each task. A thermal or memory stop leaves the comparison incomplete. Resume with the same configuration or start again if it has changed.

For a task from your own project, choose **Compare this fix** on an applied review. Check the original files and goal in the preview, then choose **Run replay**. The original files must fit within 9,400 characters including file headings. Each candidate gets the same source and goal. Scout applies proposed replacements in memory and compares file digests to the accepted result. A different solution can still be correct. Replay never runs model output or writes project files. Undo or Finish makes the review unavailable for another replay.

**Use for a new task** selects a model and device for one blank task. Global defaults stay under your control.

## Recordings and pipelines

Use **Work → Queue → New job → Long recording** for up to two hours and 512 MiB of local audio. Scout uses FFmpeg and ffprobe to transcribe one minute at a time. Enable a playback link if you want to listen to the original later. In Details, search timestamps or text and choose **Use as task** on a segment. Review the text before saving.

**Work → Flows** edits local prompt and knowledge steps. Copy a built-in pipeline or start a new one. Use {{input}} for the initial text and {{prev}} for the previous result. Preview each step, retry it or use an optional text condition to skip it. A skipped step keeps the previous result.

## Workbench basics

**Work → Projects** indexes a selected folder under home. Review exclusions before indexing. Search uses the text of eligible files, with related code symbols and change history for time-based questions. Select a citation to open the indexed passage in context. Ask locally checks the evidence again. Watch refreshes every 20 seconds and resumes on next dashboard load. Remove index leaves source files untouched. Index budgets are 4,096 files, 96 MiB and 32,000 excerpts. Each text file may be at most 2 MiB and PDF extraction covers the first 150 pages.

**Work → Queue** supports up to 256 prompts per batch. Keep after reboot explicitly enables private disk storage. By default inputs and results live under /dev/shm and expire on reboot or after 24 idle hours on the next queue check. Completed inputs are removed. Indexes, training outputs and benchmark records have their own storage. Pause or cancel from the queue, even if the panel has been reopened. Recover marks interrupted items and restarts the dispatcher. Resume continues a batch at the first missing result. Restart reruns an interrupted single operation.

**Work → Calibration** measures the selected model on compatible devices. Auto tests all eligible devices. Only **Use profile** enables saved settings for that profile. Quiet weighs speed, threads, peak memory and heat. Battery uses measured discharge power when available and otherwise follows Quiet. The speech check uses a fixed local Kokoro sample. No microphone input or prompts are saved.

**Work → Runtime** checks feature compatibility and installed models. Choose a runtime, device and chat model, then use **Test & save** to run a fixed offline probe. **Restore** applies the tested runtime and inference settings. **Undo** restores the previous settings. No binaries are installed automatically.

## Get started

1. Open **Model Scout** from Apps or click the telescope in the bar.
2. Choose **Auto**, **CPU**, **GPU**, or **NPU**. Under **Optimize for**, choose a goal such as Coding, Battery saver, Fastest measured, Vision, or Transcription.
3. Select **Try model** for a local pick. A downloaded catalog entry opens its Library details. Choose **Download** to review the files, then **Queue download** to start.
4. In **Playground**, type a prompt and press **Ctrl+Enter**. Turn on **Compare** to run the same prompt on two models or devices in sequence.
5. Open **Benchmarks** for a repeatable comparison. **Hardware** shows memory, device activity, runtime status, privacy settings, and repair choices.

**Ctrl+1** through **Ctrl+9** switch pages. **Ctrl+6** opens Downloads, **Ctrl+7** Home, **Ctrl+8** Chat and **Ctrl+9** Arena. **Ctrl+0** opens Manage storage. **Esc** closes an open review, prompt library, confirmation, or variant selector before closing the panel.

## Installation and upgrades

Use Omarchy 4.6 with Python 3.11 or newer. The Python control panel uses the standard library. Individual inference engines have separate requirements in the [compatibility guide](COMPATIBILITY.md).

For a packaged build, put the archive and its checksum in the same directory and run these commands there. Stop any active installation or repair first. The archive contains just the plugin directory and its release files. Extracting it over an existing v2.1.0 or later installation preserves the existing `data/` directory.

```sh
sha256sum --check model-scout-v3.2.0.tar.gz.sha256 &&
  mkdir -p "$HOME/.config/omarchy/plugins" &&
  tar -xzf model-scout-v3.2.0.tar.gz -C "$HOME/.config/omarchy/plugins"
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

For a keyboard shortcut that opens Chat, add a line like this to `~/.config/hypr/bindings.lua`. Scout never edits your key bindings.

```lua
o.bind("SUPER + ALT + M", "Model Scout chat", [[omarchy-shell shell summon io.github.xxtj1xx.model-scout '{"action":"chat"}']])
```

In the bar, click the telescope to open the panel and middle-click it for Chat. Right-click it for **Summarize**, **Explain** and **Rewrite**, which turn the selected text into a draft that you review before sending. The bar also shows the CPU temperature and active Scout work.

## Finding and reusing models

**Discover** shows two kinds of recommendations. The top pick comes from the local library. Catalog picks use the hardware profile, current and potential memory fit, quantization, download counts, likes, and release date. A local benchmark is required for **Fastest measured**. The other goals can use estimates. Coding and reasoning picks use model names as hints and label a general-purpose fallback when needed.

Choose **Set default** beside a supported goal to pin a local model for that task. Choose **Auto pick** to remove the pin. Device filters, memory, availability and temperature still apply. Scout explains when it has to use a fallback. **Fastest measured** and **Battery saver** stay automatic. Click the star in a Library detail pane to bookmark a model, then use **★ Favorites** to narrow the list. Bookmarks are independent of ranking.

Type to filter cached results. **Search HF** or **Enter** submits a public Hugging Face search while online. A blank search returns to popular results. **Fits my machine** includes choices that could fit after freeing memory. The variant menu lists files, size, estimated memory, and any blockers. Scout favors an available local quantization before suggesting another one.

![Library with a source filter and device-specific measurements](docs/library.png)

The library reads Scout installations, Pi models, Omarchy local models, Ollama manifests, the Hugging Face Hub cache, llama.cpp caches, and `~/models` or `~/Models`. The [compatibility guide](COMPATIBILITY.md) lists paths and supported formats. Files owned by other apps stay read-only.

- **Downloaded ✓** uses known file sizes and SHA-256 values across names and repository revisions. A managed entry can also show **Installed ✓** or **Running ✓**. A failed server lookup shows **Status unknown** and a retry action.
- **Verify** reads the files. For loose files with no manifest, it records a local fingerprint. The first run also checks unverified weights. Matching loose GGUFs are checked by size and hash before an explicit download. When a complete external model can run in place, Scout uses it without copying it.
- **Add** shows the estimated missing bytes for an incomplete match such as a missing vision projector. Managed weights can share hard links. External components needed for a separate managed bundle are copied independently after verification.
- **Updates** checks the original managed repositories. Review the revision, quantization, and estimated transfer before installing alongside the existing model. An optional daily check runs only when the panel opens. It never installs automatically.
- **Repair** requests the original pinned files and replaces damaged or missing components after verification. **Remove** moves a managed installation to **Storage**. Restore it there or confirm permanent deletion to reclaim unshared disk space. Old unclaimed partial files require separate confirmation.

## Downloads

**Review download** separates network bytes, reusable weights, staged bytes and local copies. The space required includes the 1 GiB reserve for new data. A complete matching model opens in Library. A pending transfer opens in Downloads. **Back** closes the preview without starting a transfer.

![File-by-file preview of a pinned Qwen3 OpenVINO download](docs/review.png)

Use the up and down arrows to reorder waiting downloads. Active transfers and paused entries keep their places. Downloads run one at a time in a background worker. The panel can be closed while the queue runs. Each job shows progress, transfer rate and estimated time when available. **Pause** keeps the partial data. **Resume** requests the remaining bytes and checks the returned range. If the server only supports full transfers, the current file restarts. Interrupted jobs can be resumed after restarting the shell.

The worker checks pinned sources, remaining disk space with a 1 GiB margin, exact byte counts, SHA-256, and GGUF headers where applicable. Cached estimates can change after verification. A failed transfer never adds an incomplete GGUF installation to the library. **Cancel** discards the job's unfinished data. **Clear** removes a finished queue entry.

## Playground and device routing

![Blind comparison of real Intel NPU and Vulkan GPU responses](docs/playground.png)

For a blind comparison, turn on **Compare**, pick two different models, turn on **Blind**, then choose **Run both**. Scout shuffles the models and holds the answers until both finish. **Reveal** shows the names, devices and timings without voting. **Prefer A** or **Prefer B** records one choice for this task. The model may still identify itself in its answer.

Votes influence Best overall, Coding, Reasoning, Summarize, Vision and Private offline separately. Open Library to review the win counts on each model. An explicit default takes priority. **Hardware → Reset votes** clears votes and keeps the other preferences.

**Prompts** includes four examples. To save a prompt, type it in Playground, open **Prompts**, give it a name, and choose **Save current prompt**. **Use prompt** replaces the current text and waits for you to run it. Delete a saved entry from the same panel.

![Local prompt library with an example and built-in starters](docs/prompts.png)

Each submission rechecks availability, power, temperature, RAM, and GPU memory. Auto considers recorded throughput and the selected goal. **Summarize** requests three bullets and favors a compatible Intel NPU. A busy device is reserved until its worker exits. Short tests use separate processes and do not change the settings of a running server. A and B run in sequence to reduce peak memory.

- **Text and code** use a temporary, authenticated llama.cpp session or OpenVINO GenAI. The native CPU and GPU sessions stream text into the panel.
- **Vision** accepts a local PNG or JPEG up to 8 MiB and a model with a matching projector.
- **NPU** offers pinned Qwen3 INT4 bundles and Whisper Tiny INT8. The first NPU session may spend time compiling. Select **Use** for a local bundle. **Ask NPU** sends a text prompt. **Transcribe** accepts a local audio file.
- **Speech** uses Kokoro for local WAV synthesis in `~/Music`. Whisper Large v3 Turbo runs on CPU. The optional NPU Whisper Tiny route accepts clips up to five minutes. Supported inputs are WAV, MP3, FLAC and OGG, subject to the installed decoder.
- **Image generation and music** use separately installed, compatible Omarchy server recipes. Start them from Library and use their local APIs. They require their complete model bundles.

![NPU selector with local models and pinned OpenVINO choices](docs/npu.png)

## Chat

![Chat with a multi-turn conversation, shown with sample data](docs/chat.png)

**Chat** keeps the recent turns of a conversation and drops the oldest ones when the context budget is full. Choose a persona or write custom instructions. Attach PDF or text files to search them for relevant passages, or an image for a vision model. PDF search needs Poppler and a text layer. **Record** captures the microphone for the chosen number of seconds and puts the transcript in an editable draft. **Voice replies** reads answers aloud with Kokoro. A conversation is written to disk only when you save it.

## Arena

![Arena leaderboard, shown with sample data](docs/arena.png)

**Arena** runs up to four model and device pairs, one at a time, with a cooldown between them. Each task has four fixed checks. Reasoning and coding questions let a model explain itself and grade its final answer line. The score combines passed checks (50), speed (25), memory (15) and battery efficiency (10). A measure that is missing for one contender is left out for everyone. Four checks are a quick comparison and cannot measure overall quality. Generated code is never executed, and answers are not stored.

## Storage

**Library → Manage** imports a GGUF, moves a Scout-managed model to another drive, and finds duplicate files. A move verifies the copy before it removes the source. If the drive is disconnected, Scout asks you to reconnect it. Duplicate cleanup replaces identical Scout-managed files on one drive with hard links after you confirm. Files that belong to other apps are never changed.

## Local API and Pi

**Hardware → Start API** serves `/v1/models` and `/v1/chat/completions` on 127.0.0.1 with a private key. It is off by default, accepts text only, and rejects requests from web pages. The port changes on each start.

To use it in Pi, copy `model-scout-api.ts` to `~/.pi/agent/extensions/`, start the API and restart Pi. Select `model-scout-api/auto` for chat. Type `/scout-status <project-id>` using the ID under **Work → Review** to see task status, files, model, check outcome and next action. The local route is `GET /v1/projects/<project-id>/status`.

For status access to just one folder, create a **Project status** token in **Studio → Broker** with that exact project path. Store the token alone in a private file you own with mode 0600. Set `MODEL_SCOUT_STATUS_TOKEN_FILE` to its absolute path before starting Pi. This mode registers the status command only and never loads the master key. A revoked token or inaccessible file requires a new valid grant or file.

## Measurements

![Stored benchmark runs with throughput, first-token delay, load time and memory](docs/benchmark.png)

Choose one, three or five runs. **All devices** runs the chosen model sequentially on each supported device, rechecking availability between runs. A completed group keeps the median rate and range. If a later device fails or a series is interrupted, previously completed groups remain available. **Export CSV** saves model names, dates and measured values to `~/Downloads` after confirmation.

Each benchmark runs a fixed prompt with a 64-token maximum and three short answer checks. Compare generation rate, first-token delay, load time, peak process RSS, GPU buffers when reported, CPU temperature and optional whole-machine battery draw. The checks distinguish an answer from an exact-format response. Three questions cannot measure overall model quality.

Select A or B and then a history row to change that side. Only matching hardware, runtime and model signatures inform current suggestions. The history retains up to 250 measurements. See [how the metrics work](COMPATIBILITY.md#interpreting-results) before comparing backends.

## Managing heat

**Eco**, **Balanced** and **Performance** set the thread limit for text runs and the temperature at which new runs wait.

| Mode | Text threads | New runs wait at |
| --- | --- | --- |
| Eco (Cool mode) | 2 | 78 °C |
| Balanced | 4 | 85 °C |
| Performance | 6 | 90 °C |

The modes apply only to Scout and leave the system power profile unchanged. Home lists which of your processes used CPU during a sample. That shows activity and does not prove what caused the heat.

Turn on **Hardware → Cool mode** to limit llama.cpp text generation to at most two CPU threads, favor an available NPU and hold new Playground and benchmark runs when a reported device temperature reaches 78 °C. This is an optional start check. Active work continues, and temperature can still rise during inference. The switch leaves system power settings, other applications and persistent servers alone. It starts off.

## Privacy and local storage

**Hardware → Offline mode** disables Hub searches, refreshes, runtime downloads and model update checks. Pause active transfers first. Already installed models and cached catalog entries remain usable. The private/offline recommendation goal favors an available local run. The global network switch lives in Hardware.

The default online catalog fetches public model metadata on demand and caches it for 24 hours. The trending list on Home is cached for 6 hours and may read the header of a few public model files to size them. Explicit search terms and repository lookups go to Hugging Face. Prompts, audio and local images are processed on the machine. Scout sends prompts to local workers through standard input and keeps the current answer in the panel. It saves benchmark measurements without prompts or answers. **Clear** clears the current Playground session.

**Only prompts you explicitly save** are written to the prompt library. Up to 40 templates are stored in an owner-only, unencrypted JSON file. A vote stores the task and both model identifiers and signatures. The last 250 votes are kept. Scout excludes prompt and response text from votes and benchmark exports. Use **Delete** in Prompts to remove saved text. Clearing the current session leaves saved templates intact.

**Export diagnostics** writes a JSON report to `~/Downloads` after confirmation. It contains runtime flags, memory and disk totals, thermal status and model or transfer counts. It excludes model names, paths, prompt content, credentials, and environment variables.

| Location | Contents |
| --- | --- |
| `data/` inside the plugin | Managed weights, library records, server key, pinned NPU files and recovery folders |
| `data/__pycache__/` | Rebuildable metadata, file fingerprints, locks and partial managed transfers, outside the shell's reload watcher |
| `$XDG_STATE_HOME/model-scout`, normally `~/.local/state/model-scout` | Settings, transfer queue, benchmark history, favorites, defaults and votes in `choices.json`, and optional `prompts.json` |
| `chats/`, `arena.json`, `tuning.json`, `trend.json`, `usage.json` and `api/` in the same state folder | Saved chats, Arena results, modes, optional temperature and usage history, and the local API key |
| `~/.cache/model-scout/openvino` | Compiled NPU cache |
| `work/` under the state folder | Project index, saved task goals, review sources, check reports, queue metadata and optional persistent results |
| `work/model-trials.json` | Up to 20 comparisons with configuration fingerprints, scores, timing and review references. Delete a run in Compare. |

Keep the plugin data directory private. Replacing or deleting it can remove model weights, server credentials and recoverable files. A development checkout uses its own state. The runtime archive excludes all user data.

## Development

```sh
python3 -B -m unittest discover
python3 -B tests/review_demo.py
node tests/pi_status.mjs
python3 -B tests/upgrade_check.py ../model-scout-3.0.0
python3 -B tests/panel_test.py
python3 -B tests/panel_test.py --compact --light
python3 -B lint.py
omarchy plugin validate "$PWD"
python3 -B release.py check
python3 -B release.py preview
python3 -B release.py build --output ../packages
```

The check and build commands run offline acceptance checks, including real QML components with simulated process events in Qt Test. Tests use temporary files, small synthetic weights and loopback HTTP. Qt checks need the installed Omarchy shell modules, `qmllint` and `qmltestrunner`. The preview command packages a development snapshot with archive checks only. Both archive builders use an explicit file list, compare two writes, verify all files after extraction and import the packaged entry points. For an upgrade and rollback rehearsal, pass the path to a trusted v3.0.0 checkout to tests/upgrade_check.py. The rehearsal uses synthetic data. See [release notes](CHANGELOG.md).

The review demo uses a disposable project beside this checkout, which must be inside your home directory. It checks two failing tests, rejects a stale approval, rechecks, applies a known correction and verifies undo alongside an external change. It returns 2 when isolation is blocked. By default the correction is supplied by the demo. For a real local draft, run `python3 -B tests/review_demo.py --list` and pass a listed ID to `python3 -B tests/review_demo.py --model ID`. The optional model runs only after the isolated baseline reproduces the expected failure.

To retire the plugin, stop its servers and finish or cancel active transfers. Remove the widget through Omarchy's bar settings and remove the Apps entry. Back up any managed weights and private data you need before removing the plugin folder. Models discovered from other tools stay in their original locations.

The MIT license covers the plugin source. Models, runtimes and auxiliary software retain their respective licenses.
