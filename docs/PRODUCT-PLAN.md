# Model Scout test plan

Run the [release checks](../README.md#development) before packaging. Record hardware, runtime and model versions for each manual test.

- Start a local model, compare its answer and throughput on available devices and verify the reported backend.
- Use a disposable project to draft a fix with a real model. Inspect the sources, compare the failing and passing tests, apply once and undo.
- Record a short dictation during a comparison and verify the transcript and cancellation behavior.
- Disconnect a removable test library while idle. Confirm that the models become unavailable and return after reconnection.
- Check panel launch from the bar and Apps, keyboard navigation and theme changes in a running shell.
