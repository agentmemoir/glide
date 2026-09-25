# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Scripted auto-exit checks, with a fake harness and no inference spend.

A fake harness stands in for a real CLI. It writes a run log, then either idles or
exits, and the engine's job is to do the right thing about it. Six cases, each a
failure that has actually happened:

* **A signal, then a long sleep.** The session must be closed, not left idling.
* **A blocked signal.** Same, and it must be found without a nonce.
* **No signal, nonzero exit.** This must stay a *failure*. A harness that gave up
  is not a harness that finished.
* **A trailing summary after the signal.** The signal must still be found.
* **An end-step signal with no routing map.** A ``*_DONE`` token must be accepted.
* **A bare signal with no nonce.** This must be *ignored*, even though the word is
  right, because it could be an echo from earlier in the same session.
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

from glide.ptyrun import run_attached
from glide.signals import last_line, log_done

# The token every case's signal must carry. A real run generates a fresh one per
# invocation; here it is pinned so the case is reproducible.
NONCE = "a1b2c3d4"

# How long a faked "still working" harness idles before giving up on its own, so a
# stuck case cannot hold the check open.
IDLE_S = 3.0

# A ceiling on how long any case may take. A session that is not closed after this
# is a failure, not a slow pass.
MAX_ELAPSED_S = 45.0

# Each case is a name, the step's routing map, and a fake harness body.
_CASES: list[tuple[str, list[str] | None, str]] = [
    (
        "signal-then-sleep-closed",
        ["DEVELOPER_DONE"],
        "import sys, time\n"
        f"time.sleep({IDLE_S})\n"
        "open(sys.argv[1], 'w').write("
        f"'2026-09-18T00:00:00+05:30 DEVELOPER_DONE {NONCE}\\n')\n"
        "time.sleep(300)\n",
    ),
    (
        "blocked-signal-closed",
        ["DEVELOPER_DONE"],
        "import sys, time\n"
        "open(sys.argv[1], 'a').write("
        "'2026-09-18T00:00:00Z DEVELOPER_BLOCKED: nope\\n')\n"
        "time.sleep(300)\n",
    ),
    (
        "no-signal-nonzero-stays-failure",
        ["DEVELOPER_DONE"],
        "import sys\n"
        "open(sys.argv[1], 'w').write('still working\\n')\n"
        "raise SystemExit(3)\n",
    ),
    (
        "end-step-done-closed",
        None,
        "import sys, time\n"
        f"open(sys.argv[1], 'w').write('FINALIZE_DONE {NONCE}\\n')\n"
        "time.sleep(300)\n",
    ),
    (
        "signal-plus-trailing-summary-closed",
        ["DEVELOPER_DONE"],
        "import sys, time\n"
        f"open(sys.argv[1], 'w').write("
        f"'DEVELOPER_DONE {NONCE}\\ncleaned up, exiting\\n')\n"
        "time.sleep(300)\n",
    ),
    (
        "bare-signal-without-nonce-ignored",
        ["DEVELOPER_DONE"],
        "import sys, time\n"
        "open(sys.argv[1], 'w').write('DEVELOPER_DONE\\n')\n"
        f"time.sleep({IDLE_S})\n",
    ),
]


def _verdict(
    name: str, code: int, elapsed: float, text: str, when: list[str] | None
) -> bool:
    """Decide whether one case behaved correctly.

    Args:
        name: The case name.
        code: The child's return code.
        elapsed: How long the case took.
        text: The run log text.
        when: The step's routing map keys.

    Returns:
        Whether the case held.
    """
    if "no-signal-nonzero" in name:
        # The child exited 3 having written no signal. That must surface as a
        # failure, and the log must still not look done.
        return code == 3 and not log_done(text, when, NONCE)
    if "without-nonce" in name:
        # The right word, the wrong invocation. The child exits on its own, and
        # the log must not look done.
        return code == 0 and not log_done(text, when, NONCE)
    # Every other case must be closed by the engine: a nonzero child exit (the
    # engine closed the session) within the ceiling, with a usable signal.
    return code != 0 and elapsed < MAX_ELAPSED_S and log_done(text, when, NONCE)


def run_autoexit() -> int:
    """Run every scripted auto-exit case.

    Returns:
        ``0`` when every case held, ``1`` otherwise.
    """
    results: list[dict[str, object]] = []
    with tempfile.TemporaryDirectory(prefix="glide-autoexit-") as tmp:
        root = Path(tmp)
        for index, (name, when, body) in enumerate(_CASES):
            log = root / f"case{index}-task-r1.log"
            script = root / f"case{index}.py"
            script.write_text("import sys, time\n" + body)
            started = time.time()
            try:
                text, code, _info = run_attached(
                    [sys.executable, str(script), str(log)],
                    log,
                    when,
                    NONCE,
                    cwd=str(root),
                )
            except Exception as err:  # noqa: BLE001 - a case must report, not crash
                results.append({"case": name, "ok": False, "error": str(err)})
                continue
            elapsed = round(time.time() - started, 2)
            results.append(
                {
                    "case": name,
                    "ok": _verdict(name, code, elapsed, text, when),
                    "elapsed_s": elapsed,
                    "rc": code,
                    "last_line": last_line(text)[:80],
                }
            )
    ok = all(bool(item["ok"]) for item in results)
    print(
        json.dumps({"autoexit": "pass" if ok else "fail", "cases": results}, indent=2)
    )
    return 0 if ok else 1


__all__ = ["IDLE_S", "MAX_ELAPSED_S", "NONCE", "run_autoexit"]
