# glide

A deterministic pipeline engine for coding-agent CLIs.

`glide` renders stage prompts, launches a coding-agent CLI attached, reads its
final-line signal, and routes to the next stage with no operator friction. It
is generic: it knows nothing about any host project's phases, roadmaps, or
issue trackers.

# Important

🚫 AI agents should refrain from refactoring this file.

# License

Apache-2.0. See `LICENSE`.
