# Lifecycle Hooks

glide knows nothing about any host's phases, roadmaps, reservations, issue tracker, or publication. Everything a host needs to do enters through **hooks**: an external command at a named lifecycle point.

A host's own concerns—claiming a unit of work before a run starts, syncing a checkout, notifying a chat, publishing a result, checking a policy file—are hook commands. None of them is engine behaviour.

## The Closed Set of Points

| point | when | failure effect |
|---|---|---|
| `pre_run` | once, before the first step | stops the run; nothing has started |
| `pre_step` | before each step invocation | that step does not run |
| `post_step` | after a step's accepted signal, before routing | that step's completion is blocked |
| `post_run` | once, after the terminal state | recorded; never changes the outcome |
| `on_blocked` | on a blocked state, or any other terminal state that is not `completed`, such as `rejected` or an `on_exhausted` state | recorded; never changes the outcome |
| `on_interrupt` | on Ctrl-C or a signal | recorded; can never change the exit code |

A signal means SIGINT, SIGTERM or SIGHUP. The last two are what a kill or a closed terminal sends; they take the Ctrl-C path.

The set is **closed**. Adding a point is an engine change, not a config edit. An open-ended set would let a host invent a moment the engine never promised to honour, and a typo in a point name would disable a gate silently. Both are why an unknown point is refused.

`post_step` also runs before `--mark-done` records a step, before automatic repair records one, and before a resume replays the crash journal, so a step is recorded done only after its hook passes.

Which points *gate* and which are only *recorded* is fixed by the engine, not chosen by the host. A gate is a promise: a run that continued past `pre_run` would be doing something the host did not permit, and a step recorded complete before its own `post_step` ran has been recorded on incomplete evidence. A recorded point cannot change the outcome—a notification that failed did not un-complete the run —but it is still recorded, so a broken notification is visible rather than silent.

## Declaring Hooks

In the versioned pipeline, so they are reviewed, diffed, and move with the pin:

```yaml
hooks:
  pre_run: ["scripts/claim.sh"]
  post_run: ["scripts/announce.sh", "finished"]
  on_blocked: ["scripts/announce.sh", "blocked"]
  pre_step: []          # explicitly disabled for this pipeline
```

Each hook is an argument list. A bare string is accepted as a one-element command: it names a program, and glide does not split it into words. Write a command that has arguments as a list. An empty list is a real declaration—“no hook here”—and is recorded as a difference from the versioned declaration.

## A Host-Local Override

A host may need different hooks on a server than on a laptop, without editing git. That is supported as an **override, not a source of truth**:

```toml
# ~/.config/glide/hooks.toml   (or $XDG_CONFIG_HOME/glide/hooks.toml)
[hooks]
pre_run = ["scripts/claim-server.sh"]
on_blocked = []
```

The override may replace or disable any point. A point it does not name keeps whatever the pipeline declared.

The default file is read when it exists. A file named with `--hooks-override` must exist: a path that names no file is a config error, so a mistyped path cannot drop the hooks it holds.

The reason it is not the *only* declaration is drift: a host-local registry as the sole source of truth would make the same pinned commit behave differently on two machines with no diff and no record. So a hook record names where its command came from. `Recording` below says which starts write the records.

## The Contract

- **The exit code is the contract.** Zero proceeds; nonzero fails at that point, per the table above. A hook that fails is never retried and never ignored, because a gate that can be talked past is not a gate.
- **A declared hook that cannot be executed at all is an error**, distinct from one that ran and refused. “Not installed” and “ran and said no” need different fixes.
- **Context travels in the environment**, under a `GLIDE_` prefix: `GLIDE_RUN_DIR`, `GLIDE_RUN_ID`, `GLIDE_PIPELINE`, `GLIDE_STEP`, `GLIDE_ATTEMPT`, `GLIDE_HARNESS`, `GLIDE_SIGNAL`, `GLIDE_ROUTED_TO`, `GLIDE_STATE`, `GLIDE_HOOK_POINT`.
- **Inputs are not forwarded wholesale.** A hook is a program the engine runs, and an input may hold a path, an identifier, or a secret the host did not mean to hand to every command it invokes. Only the named context crosses.
- **Hooks may write evidence into the run directory.** That is the run's own directory, and it is where a receipt belongs.
- **A hook has a deadline**: 300 seconds, and 10 seconds for `on_interrupt`. A hook that passes it is stopped together with its process group and its descendants at that moment. A hook that ends by itself may leave a process running on purpose.
- **A hook has no terminal.** It runs in its own session, so it cannot ask the operator a question.
- **`on_interrupt` is bounded** by a much shorter deadline than every other point, and its failure is swallowed. The operator has already cancelled; recovery is owned by the crash journal and by `--mark-done`, and a hook that could interfere with them would be a way to lose a run.

## Recording

A hook record holds the point, the program, a hash of the whole command, whether the declaration came from the pipeline or from an override, and the exit status. A point that was reached with no runnable hook is recorded as skipped, so the record shows the point was reached. Where the records of a start go, under `hooks`, depends on how it ends:

| how the start ends | where its hook records are written |
|---|---|
| an end state or `blocked`, also by `--mark-done` | `run.json` and the stdout payload |
| a repair tick (`repair_pending`), or a `--mark-done` that moves the run on (`advanced`) | the stdout payload only |
| Ctrl-C or a signal | the stdout payload only, with the hooks that had finished and `on_interrupt` |
| a config error, a failed gating hook included, or a traceback | nowhere |

`result.json` holds no hook record. A dry run, a declined harness plan, and a start refused because the run already finished or another process holds it run no hook. `run.json` holds the records of the start that wrote it, not those of earlier starts, and stays until another start writes a new one or `--fresh` moves it away.

A recorded point whose hook could not run, was refused, or passed its deadline keeps its record with a non-empty `error`. Its `exit_code` is `null` when the command never ran, and `124` when it was stopped at its deadline. The run's outcome is unchanged.

That hash is what makes an override *visible* after the fact: the record shows the command that ran differs from the one the pipeline declared, without the record having to store the full command. The arguments are left out of the record and of every error, because an argument can hold a token. For a string that holds spaces and names no existing program, the record and the error give its first word only, and the error says that the name was cut. A first word such as `NAME=value` is given as `NAME=...`, also in a list.

```json
{"point": "pre_run",
 "command": ["scripts/claim.sh"],
 "command_sha256": "9f2c1a0b7d3e4f55",
 "source": "override",
 "exit_code": 0,
 "duration_ms": 214,
 "skipped": false,
 "error": null}
```

## The Engine Keeps No State of Its Own

There is no glide home-directory registry. Any state a hook needs lives with its owner—for a host with a shared coordination board, that is the host's own versioned state, not something glide maintains on its behalf.

The only cross-run state the engine keeps is the harness rotation counter, and it lives in the pipeline's declared `state_dir` inside the project — or under the `--run-root DIR` folder, when a run keeps its run folder outside the repository (`cli.md` has the rules). That is what makes rotation span executions without the engine owning anything.
