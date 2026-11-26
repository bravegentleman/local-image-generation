# Contributing

Thanks for trying the package. Keep changes small and testable.

## Ground rules

- Do not commit model weights, generated images, API keys, or machine-specific
  paths (see `.gitignore`).
- Keep the scripts dependency-free apart from optional Pillow. A new required
  dependency needs a clear reason.
- Do not add agent-specific tool names to `SKILL.md`; the package must stay
  usable from any shell-capable agent.
- Preserve the discovery-first design: never hard-code a port, model name, or
  install path as a requirement.

## Test locally

Offline unit tests (no ComfyUI required):

```bash
python -m unittest discover -s tests -p "test_*.py" -v
```

End-to-end smoke test (requires a running ComfyUI):

```bash
python tests/smoke.py
```

Please run both when your change touches `scripts/comfy.py` or the workflow
builders. The smoke test may be skipped if no server is available, but say so in
the pull request.

## Pull requests

- Describe the failure mode you observed and how the change fixes it.
- Include the exact command and the error text for bug fixes.
- Keep documentation and `--help` text in sync with behavior.
- Avoid reformatting unrelated lines.
