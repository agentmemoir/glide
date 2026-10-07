# Glide: Pipeline Engine for Claude, Codex, OpenCode, Hermes, and Coding CLIs

![Glide Workflow Runner](docs/images/glide.png)

A deterministic pipeline engine for coding-agent CLIs.

```bash
pip install glide
```

`glide` renders stage prompts, launches a coding-agent CLI attached, reads its
final-line signal, and routes to the next stage with no operator friction. It
is generic: it knows nothing about any host project's phases, roadmaps, or
issue trackers.

# License

Apache-2.0. See `LICENSE`.
