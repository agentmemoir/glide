# Glide Defensive Audit Playbook

Repeatable checklist for a defensive audit of glide. Every check reads something that already exists: a test result, a guard, a scanner log, a setting, a diff or a line of code. Nothing in this file attacks glide. The revision history is at the end.

## 1. Purpose

glide runs a pipeline of coding agents. A pipeline file names the steps, the command line tools that may run them, and where each step leads. glide starts one agent at a time in the terminal of the operator, waits for one line in the run log, and decides from that line what comes next. A model writes that line, and most agents run with their permission prompts switched off. So a text that glide trusts too much could end a step that is not done, start a command, or change a file outside the run. The engine is the Python package `glide` in `src/glide/`.

The audit answers one question: **which protections against a forged result, a command that nobody declared, a secret in a record and lost or wrong records are shown to be in place at this commit, which are not, and which did nobody check?**

A person or an agent session can run this file. It needs a clone of the repository with its whole history, `git`, `awk`, `sed`, and `gh` with a login. Some settings can be read only by a repository administrator.

A Test row names a file of `tests/`, such as `test_signals.py`, a class of a file, such as `test_signals.py::TestNonce`, or one test, such as `test_run_lock.py::test_a_second_process_is_refused_while_the_run_is_held`. `tests_in <name>` (4.3) finds it. A path that starts with `harness/` or names a single module, such as `signals.py`, is under `src/glide/`.

## 2. Rules

| Rule | Requirement |
|---|---|
| No attack | No exploit, attack run, proof of concept, crafted attack input or new fuzz run. A fail needs no reproduction: the output of the check is the evidence. |
| Fixed checks | The checks are the rows of section 5. Nobody adds, drops or rewords a check during a run. A missing check goes into the report under Proposed Checks and enters this file through a pull request. |
| Read-only | No commit, push, tag, workflow run or setting change. Builds and tests run in a separate clean worktree. |
| Secrets | Never open, request, print or copy a token, the configuration of an agent, the hook override file of a real host or a CI secret. Secrets are checked by name only. |
| Live runs | No pipeline, no agent and no hook runs. `glide selftest --live` costs money and is never used. The audit does not read the run directory of a real project. |
| Results | Results stay outside the repository. |
| Disclosure | A fail that may be a vulnerability is reported in private, as `SECURITY.md` says. It appears in no issue, pull request, commit message, branch name or test before its fix is public. |
| Stop | A question that only an attack, a real agent, a second host or a loss of power could answer is `not checked`. Record it and go on. |

## 3. Results and Evidence

### 3.1 The Three Results

| Result | When |
|---|---|
| `pass` | The check ran to its end at `COMMIT`, what its row states holds, and the evidence is recorded. |
| `fail` | The check ran to its end at `COMMIT`, and what its row states does not hold. |
| `not checked` | Everything else: the check was not run, stopped with an error or a time limit, lacked a tool or a permission, could not find the place it names, has a result from another commit (4.2), got different answers from two readers, or does not apply. The report gives the reason. |

- No other word is used. `not checked` never counts as a pass, and a report always shows its number next to the passes.
- An area passes only when every check in it passes. One fail makes the area fail. Any other area is `not checked`. A critical path (6.2) follows the same rule.
- A pass shows what the row states and nothing more (section 7).

### 3.2 Evidence by Kind

| Kind | Where the answer comes from | Evidence to record | Passes when |
|---|---|---|---|
| Test | Test files in `tests/`, and classes or single tests of a file, as run by CI | The run ID, its commit, and the lines that the functions of 4.3 print | Every name in the row has at least one test, none of these tests was skipped, and TST-01 and TST-02 pass |
| Guard | A script, a scanner, a CI job or a search | The command, its exit code, and its last line or full output | It exits 0, or prints what the row states |
| Setting | The GitHub API | The API path, the field, its value and the time | The field has the value the row states |
| Diff | What changed from `BASE` to `COMMIT` | The command, the number of lines, and one verdict per line with the pull request that explains it | Every line is explained |
| Review | A closed question about a named place in the code | One `file:line` per answer | The answer is yes for every place the question covers |

Review answers come from the code, not from its comments. In the areas SIG, EXE, TYP, PTH, SEC, REC and DEL a second reader answers each question without seeing the first answer.

## 4. Running the Audit

### 4.1 Inputs

| Input | Required | Meaning |
|---|---|---|
| `COMMIT` | Yes | Full SHA of the commit under audit, on `origin/main`. Take the head commit of the newest successful run of `ci.yml`: `gh run list --workflow ci.yml --branch main --status success --limit 1 --json headSha,databaseId`. |
| `BASE` | Yes | `COMMIT` of the last audit made with this file. On the first run, the commit that `git rev-list -1 --first-parent --before='30 days ago' origin/main` prints, because no audit has been made with this file yet. |
| `RUN_DATE` | Yes | `yyyy-mm-dd`. |
| `REPORT_DIR` | Yes | A directory outside the repository. |
| `AREAS` | No | Area codes from section 5. Default: all. An area left out is reported as `not checked`. |

### 4.2 Evidence Runs

CI has already run the tests and the scanners. The checks read those runs; nobody starts one for the audit.

| Run | Where | What it shows |
|---|---|---|
| R1 | `ci.yml`, run for `main` | Job `verify`, once for each of five Python versions: the whole test suite, the static gates, the example pipeline, 50 random pipelines, scripted endings of a session and scripted reminders. Job `noexec temp root`: the suite in a place that starts no program, where a fixed list of tests must fail. |
| R2 | CodeQL, set up in the repository settings | The analysis of the Python code and of the workflows. |
| R3 | `dependency-submission.yml`, run for `main` | The libraries of the lock file go to GitHub. It runs when `uv.lock` changed, or when a person starts it. |

`run_of <workflow>` prints each finished run of `COMMIT` on `main`: ID, event and result. `analysed` prints the CodeQL analyses of `COMMIT`: language, time and error. No output means that nothing covers `COMMIT`, and every check that reads it is `not checked`.

```bash
run_of() {
  gh run list --workflow "$1" --branch main --commit "$COMMIT" --status completed \
    --json databaseId,event,conclusion --jq '.[] | [.databaseId, .event, .conclusion] | @tsv'
}
analysed() {
  gh api "repos/:owner/:repo/code-scanning/analyses?ref=refs/heads/main&per_page=100" \
    --jq ".[] | select(.commit_sha == \"$COMMIT\") | [.category, .created_at, .error] | @tsv"
}
steps_of() {  # steps_of <run id>: job, step and result.
  gh run view "$1" --json jobs --jq '.jobs[] | .name as $job | .steps[] | [$job, .name, .conclusion] | @tsv'
}
```

- A skipped or cancelled job or step did not run. A row that names a step of the job `verify` needs it five times, once for each Python version.
- The log that the checks read: `gh run view <id> --log > "$REPORT_DIR/R1.log"`.
- A log is deleted after some months. A check whose log is gone is `not checked`.

### 4.3 Reading Test Results

R1 prints the name of a test only when it failed or was skipped. Three facts together replace the names of the tests that passed: the suite succeeded on every Python version (TST-01), the skipped tests are known (TST-02), and the file, class or test of the row exists. `tests_in <name>...` shows the third fact. It prints one line for each name: its number of tests at `COMMIT`.

`suite` prints the log of the test suite in the five jobs `verify`. It leaves out the job `noexec temp root`, because some tests must fail there (TST-05). `gh` can label a line `UNKNOWN STEP`, so `suite` does not read the step name. It starts at the line that opens the step `Test suite` in the log, `##[group]Run uv run pytest -q`, and stops where the next command starts. `skipped` prints each test that the suite skipped. A row that names such a test, its class or its whole file is `not checked`. `said <text>...` counts the Python versions on which the log holds a text.

```bash
tests_in() {  # tests_in <file, file::Class, file::test or file::Class::test>...
  local n f want
  for n in "$@"; do
    f="${n%%::*}"; want="${n#"$f"}"; want="${want#::}"
    echo "$n $(git show "${COMMIT}:tests/$f" 2> /dev/null | awk -v want="$want" '
      /^class / { class = $2; sub(/[(:].*/, "", class) }
      /^(async )?def / { class = "" }
      /^ *(async )?def test_/ {
        name = $0; sub(/^ *(async )?def /, "", name); sub(/\(.*/, "", name)
        id = (class == "" ? name : class "::" name)
        if (want == "" || want == id || want == class) count++
      }
      END { print count + 0 }')"
  done
}
suite() {
  awk -F'\t' '$1 != job { job = $1; on = 0 }
    $3 ~ /^[^ ]+ ##\[group\]Run / { on = ($1 ~ /^verify / && $3 ~ /\]Run uv run pytest -q$/) }
    on' "$REPORT_DIR/R1.log"
}
skipped() { suite | grep -oE 'SKIPPED \[[0-9]+\] .*' | sort | uniq -c; }
said() { local n; for n in "$@"; do echo "$(grep '^verify ' "$REPORT_DIR/R1.log" | grep -F -- "$n" | cut -f1 | sort -u | grep -c .) $n"; done; }
```

### 4.4 Named Searches

Rows in section 5 name these searches. `s <name>` prints what a search finds at `COMMIT`. `grown <name>` prints only what `BASE` did not have. Both read Git objects and change nothing. The default scope is the package and `scripts/`, without the modules that only test the package: `autoexit.py`, `faketui.py`, `fuzz.py`, `fuzzgen.py` and `nudgecheck.py`. EXE-21 reads those modules. Comment lines are left out.

```bash
find_at() {  # find_at <commit> <name>
  local re; local -a in
  in=('src/glide/*.py' 'scripts/*.py' ':(exclude)*/autoexit.py' ':(exclude)*/faketui.py' ':(exclude)*/fuzz*.py' ':(exclude)*/nudgecheck.py')
  case "$2" in
    spawn)      re='subprocess\.(run|Popen|call|check_[a-z]+)\(|run_bounded\(|os\.(system|popen|exec[a-z]*|spawn[a-z]*|posix_spawn[a-z]*|fork[a-z]*)\(|pty\.(spawn|fork)\(' ;;
    shell)      re='shell *= *True|os\.(system|popen)\(|shlex|"(ba|da|z)?sh", *"-' ;;
    approve)    re='"-[a-z-]*(dangerously|yolo|auto|trust)[a-z-]*"|auto_approves_permissions' ;;
    type)       re='os\.write\((master|fd)|TIOCSTI|send_keys|[^_]submit\(|[^_]deliver\(' ;;
    signal)     re='(find_signal|find_console_signal|mirror_signal|match_signal|log_done)\(' ;;
    record)     re='(note_completion|write_pending|apply_pending|proven_pending|append_signal)\(' ;;
    load)       re='yaml\.[a-z_]+\(|(json|tomllib)\.loads?\(|pickle|marshal|literal_eval|(^|[^a-z_.])(exec|eval|compile|__import__)\(|import_module\(' ;;
    network)    re='urllib|http\.client|requests\.|socket\.|urlopen|(^|[^a-z_.])ssl\.' ;;
    env)        re='os\.environ|os\.getenv' ;;
    link)       re='is_symlink\(|islink\(|O_NOFOLLOW|nofollow|require_inside\(|run_relative_path\(|is_relative_to\(|\.resolve\(' ;;
    write)      re='write_(text|bytes|json)[a-z_]*\(|[^a-z]open\([^)]*"[rb]*[wax+][^"]*"|os\.(open|replace|rename|link)\(|(tmp|scratch|stage|staged)\.replace\(|mk[ds]temp|TemporaryDirectory\(|shutil\.' ;;
    remove)     re='unlink\(|os\.(remove|rmdir)\(|rmtree\(|\.rmdir\(|shutil\.move\(' ;;
    read)       re='read_(text|bytes)\(|\.read\(|[^a-z]open\([^)]*"rb?"|tail_text\(|os\.read\(' ;;
    limit)      re='(MAX|LIMIT|BYTES|TIMEOUT|DEADLINE|GUARD|NESTING|ATTEMPTS|LINES|_S)[A-Z_]* *(: *[a-z]+ *)?= *[0-9(]' ;;
    swallow)    re='except (Exception|BaseException)|except:|suppress\(' ;;
    suppress)   re='# noqa|type: ignore|pyright: ?ignore|per-file-ignores|codeql\[|nosec|pragma: no cover'; in=(src scripts pyproject.toml pyright.json Makefile) ;;
    skip)       re='pytest\.(skip|xfail|importorskip)|mark\.(skip|xfail)|skipif|unittest\.skip|SkipTest|--deselect|--ignore|continue-on-error'; in=(tests scripts Makefile pyproject.toml .github/workflows) ;;
    workflows)  re='pull_request_target|issue_comment|workflow_run|workflow_call|permissions:|[a-z-]+: write|secrets[.:]|environment:|actions/cache|enable-cache|upload-artifact|github\.token|persist-credentials'; in=(.github/workflows) ;;
    event-text) script_text "$1"; return ;;
    unpinned)   re='uses: +[^ .][^ @]*@[0-9a-f]{0,39}([^0-9a-f]|$)'; in=(.github/workflows) ;;
    *) echo "no search named $2" >&2; return 2 ;;
  esac
  git grep -nE -e "$re" "$1" -- "${in[@]}" | sed "s/^$1://" | awk '!/^[^:]*:[0-9]+: *#/'
}
script_text() {  # script_text <commit>: the lines of a run script or a script input that hold outside text
  # A value runs from its key to the first line that is neither blank nor deeper than the key.
  git ls-tree -r --name-only "$1" -- .github/workflows | while IFS= read -r f; do
    git show "$1:$f" | awk -v f="$f" '
      # github.event, github.head_ref, github.base_ref and inputs count as whole names: toJSON(github.event) too.
      function indent(s) { match(s, /^ */); return RLENGTH }
      {
        if (val && ($0 ~ /^ *$/ || indent($0) > key)) { inside = 1 } else {
          inside = val = 0
          if ($0 ~ /^[ -]*(run|script):/) { match($0, /^[ -]*/); key = RLENGTH; inside = val = 1 }
        }
        if (inside && $0 ~ /[$][{][{][^}]*(github[.](event|head_ref|base_ref)([^A-Za-z0-9_]|$)|[^A-Za-z0-9_.]inputs([^A-Za-z0-9_]|$))/) print f ":" FNR ":" $0
      }'
  done
}
s() { find_at "$COMMIT" "$1"; }
grown() { comm -13 <(find_at "$BASE" "$1" | sed -E 's/:[0-9]+:/:/' | sort -u) <(s "$1" | sed -E 's/:[0-9]+:/:/' | sort -u); }
```

## 5. Checks

Each row is one check. The third column states what must hold; for a Review row it is a question, and yes passes. A Test row names test files, classes or single tests for `tests_in` (4.3). A path without a folder is under `src/glide/`. Inside a table, `\|` is how Markdown writes a pipe: type it without the backslash.

### 5.1 INV: The Commit and What Changed

| ID | Kind | What must hold | Answer from |
|---|---|---|---|
| INV-01 | Guard | `COMMIT` is on `main`, and the worktree is clean. | `git merge-base --is-ancestor "$COMMIT" origin/main` exits 0; `git status --porcelain` prints nothing |
| INV-02 | Guard | This file fits `COMMIT`: every path, test, search and check ID exists. | The commands of section 9 print nothing |
| INV-03 | Diff | Every change since `BASE` came through a merged pull request. | `git log --first-parent --no-merges --format='%h %s' "$BASE..$COMMIT"` prints nothing |
| INV-04 | Guard | CI and CodeQL covered `COMMIT` and succeeded. | `run_of ci.yml` prints a line that ends in `success`; `analysed` prints a line for `/language:python` and one for `/language:actions`, both without an error |
| INV-05 | Diff | Every new line that a named search finds since `BASE` is explained. | `grown <name>` for each search in 4.4 |
| INV-06 | Diff | No suppression, allowed exception or locked library changed without a reason in its pull request. | `grown suppress`; `git diff --stat "$BASE" "$COMMIT" -- uv.lock tests/test_no_host_policy.py tests/test_in_place_writes.py` |
| INV-07 | Diff | No guard, workflow step or test gate was removed or weakened since `BASE`. | `git diff "$BASE" "$COMMIT" -- .github Makefile scripts pyproject.toml pyright.json tests/conftest.py tests/test_ci_workflow.py tests/test_no_host_leak.py tests/test_no_host_policy.py tests/test_noexec_policy.py` |

### 5.2 GOV: Repository Settings

| ID | Kind | What must hold | Answer from |
|---|---|---|---|
| GOV-01 | Setting | Workflow tokens are read-only by default, and Actions cannot approve a pull request. | `gh api repos/:owner/:repo/actions/permissions/workflow`: `default_workflow_permissions` is `read`, `can_approve_pull_request_reviews` is `false` |
| GOV-02 | Setting | `main` takes no change without a pull request and a green `pr-ok`, no force push and no deletion. | `gh api repos/:owner/:repo/rules/branches/main`: the types `pull_request`, `required_status_checks` (it names `pr-ok`), `non_fast_forward` and `deletion` |
| GOV-03 | Setting | Nobody passes the rules of GOV-02 and GOV-04 without a record. | `gh api repos/:owner/:repo/rulesets/<id>` for each ruleset of the two rows: `enforcement` is `active`, and every entry of `bypass_actors` has a written reason |
| GOV-04 | Setting | A release tag cannot be moved or deleted, also before the first release. | `gh api repos/:owner/:repo/rulesets`, then the active tag ruleset by its ID: it covers `v*` with the rules `update`, `deletion` and `non_fast_forward` |
| GOV-05 | Setting | GitHub refuses a workflow with an action that is not pinned by commit. | `gh api repos/:owner/:repo/actions/permissions`: `sha_pinning_required` is `true` |
| GOV-06 | Setting | No workflow needs a stored secret, so none is stored. | `gh secret list` prints nothing. Names only |
| GOV-07 | Setting | Secret scanning and push protection are on. | `gh api repos/:owner/:repo`: `security_and_analysis.secret_scanning` and `secret_scanning_push_protection` are `enabled` |
| GOV-08 | Setting | A vulnerability can be reported in private, and `SECURITY.md` says how. | `gh api repos/:owner/:repo/private-vulnerability-reporting`: `enabled` is `true`; `SECURITY.md` |
| GOV-09 | Setting | Every open code scanning, secret scanning and Dependabot alert has a recorded decision. | The three alert lists. Counts and content go into the private report only |
| GOV-10 | Setting | A workflow run for the pull request of a new contributor waits for a person. | `gh api repos/:owner/:repo/actions/permissions/fork-pr-contributor-approval`: `approval_policy` is `first_time_contributors` or `all_external_contributors` |
| GOV-11 | Guard | The code owners file in `.github/` names an owner for every path. | `git grep -c '^\* ' "$COMMIT" -- .github` prints one line, and it ends in `:1` |

### 5.3 SCN: Guards and Scanners

| ID | Kind | What must hold | Answer from |
|---|---|---|---|
| SCN-01 | Guard | The lint rules, two strict type checkers and the policy scans find nothing. | R1 job `verify`: step `Static gates and policy scans` succeeded |
| SCN-02 | Test | No file of the repository holds a path of a host, a credential or run state, and the example names no host. The patterns find a sample of each. | `test_no_host_leak.py`, `test_leak_patterns.py`, `test_example_is_generic.py` |
| SCN-03 | Guard | CodeQL analysed the Python code and the workflows of `COMMIT`. | `analysed`: one line for each of the two, without an error |
| SCN-04 | Setting | Every dismissed code scanning alert has a written reason that still holds. | `gh api --paginate 'repos/:owner/:repo/code-scanning/alerts?state=dismissed'`: `dismissed_reason` and `dismissed_comment` of each alert |
| SCN-05 | Review | Does every line of search `suppress` switch off one named rule, and does its reason still hold? | Search `suppress` |
| SCN-06 | Setting | GitHub knows the libraries of the lock file and has its dependency alerts on, so that it reports a known vulnerability in one. | `gh api repos/:owner/:repo/dependency-graph/sbom --jq '[.sbom.packages[].externalRefs[]?.referenceLocator] \| map(select(startswith("pkg:pypi"))) \| length'` is not zero; `gh api repos/:owner/:repo/vulnerability-alerts` exits 0 |
| SCN-07 | Test | The engine holds no rule of a single host, imports no Git helper and needs no folder with a fixed name. | `test_no_host_policy.py::TestNoHostPolicyInCode::test_engine_sources_carry_no_host_policy`, `test_no_host_policy.py::TestNoHostPolicyInCode::test_the_engine_does_not_import_a_git_helper`, `test_no_host_policy.py::TestNoHostPolicyInCode::test_no_directory_name_is_required_by_the_engine` |
| SCN-08 | Review | Do the lines added since `BASE` name no person and no private project, apart from copyright, licence and contact lines and the coordinate of a pinned dependency? | `git diff "$BASE" "$COMMIT"` |

### 5.4 SUP: Supply Chain and Workflows

| ID | Kind | What must hold | Answer from |
|---|---|---|---|
| SUP-01 | Guard | Every library file in the lock file has a checksum, and every library comes from PyPI. | `git show "${COMMIT}:uv.lock" \| grep 'url = ' \| grep -vc 'hash = "sha256:'` prints `0`; `git show "${COMMIT}:uv.lock" \| grep -oE 'registry = "[^"]*"' \| sort -u` prints one line, with `https://pypi.org/simple` |
| SUP-02 | Guard | CI installs the project with the lock file as it is. | `git grep -n 'uv sync' "$COMMIT" -- .github/workflows \| grep -v -- --locked` prints nothing |
| SUP-03 | Guard | The package needs one library when it runs, PyYAML. | `git show "${COMMIT}:pyproject.toml" \| grep '^dependencies'` names only `pyyaml` |
| SUP-04 | Diff | Every library that was added or changed since `BASE` is explained by its pull request. | `git diff "$BASE" "$COMMIT" -- uv.lock pyproject.toml` |
| SUP-05 | Guard | Every action is pinned by commit. | Search `unpinned` prints nothing |
| SUP-06 | Guard | No `run` script and no `script` input of a workflow holds outside text: a `github.event`, `github.head_ref`, `github.base_ref` or `inputs` expression. Other keys, such as a concurrency group, are not scripts. | Search `event-text` prints nothing |
| SUP-07 | Review | Is the job `submit uv.lock` the only one with a write token, and does it run no code of a pull request? | Search `workflows`; `.github/workflows/dependency-submission.yml` |
| SUP-08 | Review | Does every checkout drop its token before a later step runs? | `git grep -n -A6 'actions/checkout@' "$COMMIT" -- .github/workflows` |
| SUP-09 | Guard | The package builds, and it holds the files of `src/glide/` and nothing else. | R1 job `verify`: step `Build wheel and sdist` succeeded; `git show "${COMMIT}:pyproject.toml" \| grep '^packages = '` names only `src/glide` |
| SUP-10 | Guard | The tool that builds the package has a fixed version. | `git show "${COMMIT}:pyproject.toml" \| grep '^requires = '` names one version with `==` |
| SUP-11 | Guard | Dependabot proposes updates for the libraries and for the actions. | `git show "${COMMIT}:.github/dependabot.yml" \| grep 'package-ecosystem:'` prints a line for `uv` and one for `github-actions` |
| SUP-12 | Review | Is code of a pull request run only with a read-only token and no secret, and never by a `pull_request_target` or `workflow_run` workflow? | Search `workflows`; `.github/workflows/` |

### 5.5 SIG: How a Step Is Judged Done

| ID | Kind | What must hold | Answer from |
|---|---|---|---|
| SIG-01 | Test | Only a line with the token of this start ends a step. A bare echo of the word, an old token and a token with text stuck to it do not count, in plain text and in JSON. | `test_signals.py::TestNonce`, `test_signals.py::TestJsonSignal` |
| SIG-02 | Test | A signal is the first word of one of the last lines of the run log. A time or a short journal cell may stand before it, other text may not. A line that the read limit cuts is not read. | `test_signals.py::TestBareSignal`, `test_signals.py::TestScanBack`, `test_signals.py::TestJournalPrefix`, `test_signals.py::TestTimestampTolerance`, `test_signal_scan.py::TestTheCostOfOneLook::test_a_line_cut_by_the_tail_is_not_read` |
| SIG-03 | Test | The word for blocked stops the run without a token, and it never leads to a next step. A word that only ends the same way is plain text. | `test_signal_scan.py::TestBlockedIsTheWordItself`, `test_routing.py::TestBlocked`, `test_signals.py::TestHeads` |
| SIG-04 | Test | On the screen a signal counts only with its token beside it, also between the codes of a terminal. The word for blocked never counts there. | `test_mirror.py`, `test_autoexit_console.py` |
| SIG-05 | Test | The part that closes a session and the part that picks the next step read the same signal. A session closes only after two quiet looks. | `test_signals.py::TestLogDone`, `test_session.py::TestAutoExitStability` |
| SIG-06 | Test | Bytes that are not text stop nothing, and they never become a signal. | `test_session.py::TestUndecodableLogBytes`, `test_run_containment.py::TestUndecodableArtifact` |
| SIG-07 | Test | The token stands at the end of the task file, and it is cut off before the text goes to a later step. A token that the text quotes does not replace it. A resumed session keeps the token of its own start. | `test_authority.py::TestNonceFooter`, `test_strip_nonce_footer.py`, `test_resume_nonce.py`, `test_repair_nonce_footer.py::test_footer_nonce_wins_over_a_nonce_quoted_in_the_prompt` |
| SIG-08 | Test | A step without a signal, without a run log or without the file it had to write has failed. The capture of the screen is not a run log. | `test_routing.py::TestMissingSignal`, `test_routing.py::TestArtifactGate`, `test_launch_failures.py::test_missing_run_log_is_a_failure`, `test_session.py::TestRunLogSelection` |
| SIG-09 | Test | A step leads only where the pipeline file says. A target that nobody declared is refused when the file is loaded. | `test_routing.py::TestEdges`, `test_pipeline_format.py::TestPipelineValidation` |
| SIG-10 | Guard | In 50 random pipelines every run took only declared edges and ended in a declared state. The scripted endings of a session passed. | `said '"fuzz_trials": 50' '"autoexit": "pass"'` prints `5` for each |
| SIG-11 | Test | A step that finished without its record is repaired only from a signal with the token of its task file. Without the token or the task file nothing is repaired. | `test_repair.py::TestNoEvidence`, `test_repair_faults.py::test_a_signal_without_the_task_nonce_is_not_evidence`, `test_repair_faults.py::test_a_missing_task_snapshot_is_not_evidence` |
| SIG-12 | Test | After a crash the journal counts only when the run log, the capture of the screen or the ledger proves it. One function decides that. | `test_journal_proof.py`, `test_journal_in_ledger.py` |
| SIG-13 | Test | A saved state cannot say that a run is finished. Only a ledger entry that leads to the end proves it. | `test_resume_end_state.py`, `test_resume_fields.py` |
| SIG-14 | Test | A run that starts at a later step knows which steps every path must pass, and it refuses a ledger that does not hold their order. | `test_routing.py::TestDominators`, `test_audit_routing.py::TestFromStep::test_from_step_refuses_a_ledger_with_unordered_steps` |
| SIG-15 | Test | Every value that goes into the text of a stage is declared in the stage and in the pipeline. A name without a declaration is refused before the run. | `test_stage_format.py::TestBindingAgreement`, `test_stage_format.py::TestBindingSources` |
| SIG-16 | Review | Does every line of search `signal` use the token of its own start, or stand in a command that the operator gave? | Search `signal` |
| SIG-17 | Review | Does every line of search `record` come after a proof, or after a command of the operator? | Search `record` |
| SIG-18 | Review | Is a placeholder filled only once, so that a value with a placeholder in it stays as it is? | `render.py`, `stage.py` |
| SIG-19 | Review | Does a start at a later step stop when a step of SIG-14 has no proof? | `runprep.py` |
| SIG-20 | Diff | Every change since `BASE` in how a step is judged is explained by its pull request. | `grown signal`; `git diff "$BASE" "$COMMIT" -- src/glide/signals.py src/glide/runlog.py src/glide/authority.py src/glide/repair.py src/glide/journalproof.py` |
| SIG-21 | Review | Does every parser or path added since `BASE` that reads log or console text have a test that gives it hostile input? | `git diff "$BASE" "$COMMIT" -- src/glide tests` |

### 5.6 EXE: Which Command Runs

| ID | Kind | What must hold | Answer from |
|---|---|---|---|
| EXE-01 | Review | Does every line of search `spawn` pass a list of arguments, and does it end after a time limit or with the session of the agent? | Search `spawn` |
| EXE-02 | Guard | No command goes through a shell. | Search `shell` prints nothing |
| EXE-03 | Test | Each agent starts with the argument list that its module declares. An agent without a module is refused. | `test_launch.py::TestLaunchShapes`, `test_staticcheck.py` |
| EXE-04 | Test | The name of an agent, model or effort that is malformed or unknown is refused before the run. | `test_harness.py::TestParsing`, `test_stage_format.py::TestStageFrontmatter` |
| EXE-05 | Test | A saved or edited choice picks only an agent that the pipeline or its overlay declares. A damaged choice stops the run. | `test_declared_harness.py`, `test_saved_edit.py`, `test_saved_plan_shape.py` |
| EXE-06 | Test | The overlay of a pipeline is checked like the pipeline. A broken or missing one stops the run, and no other list takes its place. | `test_overlay.py`, `test_overlay_cli.py`, `test_overlay_runtime.py` |
| EXE-07 | Guard | Only the module of an agent switches off its permission prompts. `staticcheck.py` names the options too, to compare them. | `git grep -nE '"--?(dangerously[a-z-]*\|yolo\|auto[a-z-]*\|trust)"' "$COMMIT" -- src/glide ':(exclude)src/glide/harness/providers' ':(exclude)src/glide/staticcheck.py'` prints nothing |
| EXE-08 | Review | Does every module of search `approve` that switches the prompts off also say so in `auto_approves_permissions`, and no other? | Search `approve`; `harness/providers/` |
| EXE-09 | Test | The set of hook points is closed. A declaration or an override that is malformed, unreadable or for an unknown point stops the run. | `test_hooks.py`, `test_unreadable_folder.py::test_an_unreadable_hook_override`, `test_unusable_inputs.py::test_a_hook_override_the_parser_cannot_decode` |
| EXE-10 | Test | A gate that refuses, is missing or cannot start stops the run, also in a repair, in the replay of a journal and for `--mark-done`. Nothing is recorded before it agrees. | `test_hookrun.py::TestRunning`, `test_gate_refusal.py`, `test_markdone_hooks.py`, `test_journal_proof.py::test_a_refusing_hook_records_nothing_and_keeps_the_journal` |
| EXE-11 | Test | A hook that only reports cannot change the outcome of a run. | `test_hookrun.py::TestRecordedFailures`, `test_hookrun.py::TestInterruptHook`, `test_hook_outcomes.py` |
| EXE-12 | Test | A command that is stopped leaves no process behind. | `test_bounded_command.py`, `test_autoexit_group.py` |
| EXE-13 | Test | The record of a run shows the program of a hook, a hash of its whole command, and whether an override chose it. | `test_hookrecord.py` |
| EXE-14 | Test | A preview writes no record and runs no hook, and it refuses an option that changes a run. | `test_dry_run_writes.py`, `test_stdout_contract.py::TestDryRunOutput` |
| EXE-15 | Test | The name of the program comes from the module of the agent. When no declared agent is installed, nothing starts. | `test_harness.py::TestBinaryMapping`, `test_harness.py::TestAvailability`, `test_harness.py::TestSelection::test_none_available_returns_none` |
| EXE-16 | Review | Is every argument of a command free of text from a run log, the screen or a file that an agent wrote? | `harness/launch.py`, `harness/providers/`, `hookrun.py` |
| EXE-17 | Review | Do the model, the provider and the effort always stand after an option, never alone? | `harness/providers/`, `harness/registry.py` |
| EXE-18 | Review | Is a program looked up only in `PATH` and in the fixed folders of `harness/registry.py`, and an override of a hook only in the configuration folder of the user or at the path that the operator gives? | `harness/registry.py`, `hooks.py`, `cli.py` |
| EXE-19 | Review | Does every line of search `load` read plain data, so that a file never becomes code? | Search `load` |
| EXE-20 | Diff | Every new command, option or hook rule since `BASE` is explained by its pull request. | `grown spawn`; `grown approve`; `git diff "$BASE" "$COMMIT" -- src/glide/harness src/glide/hooks.py src/glide/hookrun.py` |
| EXE-21 | Review | Do the commands that test the package (`fuzz`, `autoexit`, `nudgecheck`) start only stand-in programs that the package writes, with a list of arguments and no shell, and write only in a temporary directory of their own? | `autoexit.py`, `faketui.py`, `fuzz.py`, `fuzzgen.py`, `nudgecheck.py` |

### 5.7 TYP: What Is Typed into a Session

| ID | Kind | What must hold | Answer from |
|---|---|---|---|
| TYP-01 | Test | glide types a reminder only for an agent that runs without permission prompts. | `test_launch.py::TestLaunchShapes::test_prompting_clis_are_excluded_from_the_reminder`, `test_launch.py::TestLaunchShapes::test_auto_approved_clis_are_reminder_eligible` |
| TYP-02 | Test | The reminder cannot end a step, holds no token, and is not typed at a question. | `test_reminder_safety.py::TestReminderSafety` |
| TYP-03 | Test | While the operator types, glide types nothing. Keys that a script or the terminal sends do not count as typing. | `test_operator_hold.py`, `test_session.py::TestReminderSchedule::test_recent_operator_typing_suppresses_it` |
| TYP-04 | Test | The screen of this moment shows whether the agent works. A text that scrolled away does not count, and a screen that stands still does not hide a stop. | `test_reminder_console.py`, `test_screen_window.py`, `test_reminder_gates.py::TestBusyTail` |
| TYP-05 | Test | The number of reminders is limited, and the wait between two of them grows. | `test_session.py::TestReminderSchedule`, `test_reminder_gates.py::TestBudgets` |
| TYP-06 | Test | Each decision about a reminder is written to a file of its own, never to the run log. | `test_reminder_gates.py::TestAuditTrail`, `test_reminder_gates.py::TestDecisionReasons`, `test_reminder_safety.py::TestReminderAudit`, `test_terminal_contract.py` |
| TYP-07 | Guard | The scripted reminders passed. | `said '"nudgecheck": "pass"'` prints `5`; R1 job `verify`: step `Idle reminder checks` succeeded |
| TYP-08 | Review | Does every line of search `type` write only keys of the operator, the Enter key or the fixed reminder? | Search `type` |
| TYP-09 | Diff | Every change since `BASE` in what glide types is explained by its pull request. | `grown type`; `git diff "$BASE" "$COMMIT" -- src/glide/nudge.py src/glide/pumpreminder.py src/glide/ptypump.py src/glide/reminder.py src/glide/operatorinput.py` |

### 5.8 PTH: Paths, Links and the Run Directory

| ID | Kind | What must hold | Answer from |
|---|---|---|---|
| PTH-01 | Test | The run directory is inside the project or inside the run root that the operator gives. It is never the project itself, a folder above or beside it, another checkout or a folder of Git. | `test_run_dir_containment.py`, `test_run_dir_choice.py`, `test_run_root.py`, `test_run_root_checkouts.py` |
| PTH-02 | Test | An input fills only its own place in the name of the run directory. A broken template is refused by its name. | `test_run_dir_choice.py::test_an_input_cannot_leave_its_place_in_run_dir`, `test_run_dir_choice.py::test_inputs_cannot_join_into_a_parent_segment`, `test_template_errors.py` |
| PTH-03 | Test | A file that a step reads, writes or copies stays inside the run directory, also through a link. | `test_run_containment.py::TestRunPathsStayInsideRunDir`, `test_authority.py::TestAuthoritativeAttempt::test_a_snapshot_outside_the_run_directory_is_refused` |
| PTH-04 | Test | The name of a step is a plain name, so it cannot be a path. | `test_run_containment.py::TestStepIdsArePlainNames` |
| PTH-05 | Test | glide follows no link when it writes to a file in place. | `test_in_place_writes.py` |
| PTH-06 | Test | A state file is written whole or not at all. The file and its folder are synced to the disk. | `test_jsonio.py`, `test_atomic_copies.py`, `test_staged_plan_atomic.py` |
| PTH-07 | Test | State stays with the project, not in the home folder. | `test_state.py::TestStateDir`, `test_hookrun.py::TestNoHostKnowledge` |
| PTH-08 | Test | An input that must be a file and is none stops the run before its first step. | `test_inputs.py::TestPathInputs`, `test_missing_task_file.py` |
| PTH-09 | Test | A folder that glide may not read stops the run with its name. It never counts as an empty folder. | `test_unreadable_folder.py` |
| PTH-10 | Review | Does every line of search `write` write inside the run directory, the state folder, a private temporary folder, a folder or file that glide names beside the run directory, or a place that the operator chose? | Search `write` |
| PTH-11 | Review | Is a path judged after its links are followed, and before it is used? | Search `link`; `rundir.py` |
| PTH-12 | Review | Is every temporary file made with a name that nobody can guess? | Search `write`, the lines with `mkstemp` and `TemporaryDirectory` |
| PTH-13 | Diff | Every new write since `BASE` is explained by its pull request. | `grown write` |
| PTH-14 | Guard | glide changes the rights of no file or folder that is already there. A new file gets mode 0600 and a new folder 0700. | `git grep -nE 'chmod\|umask' "$COMMIT" -- src/glide` prints nothing |

### 5.9 SEC: Secrets in Prompts, Logs and Child Processes

| ID | Kind | What must hold | Answer from |
|---|---|---|---|
| SEC-01 | Test | A hook gets named values of the run, and never the inputs. | `test_hookrun.py::TestContext`, `test_hook_outcomes.py::TestInterruptHookContext` |
| SEC-02 | Test | The arguments of a command stand in no record and in no error. | `test_bounded_command.py::test_the_arguments_are_in_no_record_and_no_error` |
| SEC-03 | Test | The standard output holds one JSON document. Prompts and the screen go to the error output. | `test_stdout_contract.py` |
| SEC-04 | Test | The usage numbers come only from the session of this run, not from another one on the host. | `test_usage_integration.py::TestOpencodeDirectoryFilter`, `test_usage_integration.py::TestCmdTranscriptGuards` |
| SEC-05 | Guard | glide opens no network connection of its own. | Search `network` prints nothing |
| SEC-06 | Review | Is no value of search `env` printed or stored? A path built from the environment may be printed in an error message, never stored. | Search `env` |
| SEC-07 | Review | Do records, events, errors, `run_id` and `run_dir` hold a value of an input or of the environment only where the pipeline file puts it? A message that refuses an input before a run exists may repeat the refused value. | `errors.py`, `outcomerecord.py`, `routelog.py`, `hookrun.py`, `run.py` |
| SEC-08 | Diff | Every new value for a hook, a record or an error since `BASE` is explained by its pull request. | `grown env`; `git diff "$BASE" "$COMMIT" -- src/glide/hookrun.py src/glide/outcomerecord.py src/glide/errors.py` |

### 5.10 REC: The Record of Completed Work

| ID | Kind | What must hold | Answer from |
|---|---|---|---|
| REC-01 | Test | One process at a time works on a run, also when the run starts over. | `test_run_lock.py` |
| REC-02 | Test | A damaged ledger, resume record, journal, rotation file or saved choice of an agent stops the run with its name. It never counts as empty. | `test_corrupt_parity.py`, `test_state_shape.py`, `test_deep_json.py`, `test_unusable_inputs.py`, `test_journal_shape.py`, `test_resume_element_shape.py`, `test_authority.py::TestLedgerShape` |
| REC-03 | Test | A record counts only while the task file and the output still have the hashes that it holds. | `test_verify.py`, `test_authority.py::TestAuthoritativeAttempt`, `test_authority.py::TestOutputMatching` |
| REC-04 | Test | After a crash between two writes the next start finishes the record or runs the step again. It skips nothing. | `test_crashjournal.py`, `test_final_commit_crash.py`, `test_resume_rerun_visit.py` |
| REC-05 | Test | A repair has a limited number of tries, and the next start proves it before the run goes on. | `test_repair.py`, `test_repair_faults.py`, `test_repair_bounded.py`, `test_repair_cli.py` |
| REC-06 | Test | A step whose task file changed, is missing or cannot be read after a stop runs again from its start. | `test_recovery.py::TestResumeChangedTaskHash` |
| REC-07 | Test | A start or a command that is refused leaves the result of the run as it was. | `test_refused_rerun.py`, `test_refused_start_outcome.py`, `test_refused_start_after_block.py`, `test_markdone_finished.py` |
| REC-08 | Test | Two runs that share a rotation file lose no count, and a damaged file stops the run. | `test_rotation_merge.py`, `test_rotation_floor.py`, `test_state.py::TestRotationIsFailClosed` |
| REC-09 | Test | When two processes start together, only one of them makes the choice of agents. | `test_plan_claim.py`, `test_fresh_keep.py::TestStartUpRace` |
| REC-10 | Test | A ledger of an older version is refused by name. The command that updates it guesses nothing and deletes nothing. | `test_migration.py`, `test_authority.py::TestAuthoritativeAttempt::test_a_pre_authority_entry_is_refused_by_name` |
| REC-11 | Test | A signal that ends the process takes the same way out as an interrupt by the operator, with the hook for it. | `test_interrupt_signals.py` |
| REC-12 | Test | The result file says what happened, also after `--mark-done`. | `test_result_json.py`, `test_markdone_record.py` |
| REC-13 | Test | A start at a named step says which open repair it sets aside, and a stop before that step loses no repair. | `test_from_step_over_marker.py` |
| REC-14 | Review | Is the journal written before the ledger and the resume record, and cleared only after both? | `commit.py`, `routelog.py` |
| REC-15 | Diff | Every change since `BASE` in how a record is written or read is explained by its pull request. | `git diff "$BASE" "$COMMIT" -- src/glide/ledger.py src/glide/commit.py src/glide/runlock.py src/glide/jsonio.py src/glide/rundir.py src/glide/routelog.py src/glide/recovery.py src/glide/rotation.py` |

### 5.11 DEL: Moved and Deleted Files

| ID | Kind | What must hold | Answer from |
|---|---|---|---|
| DEL-01 | Test | A run that starts over moves only files that a glide run wrote, and it can go on after a stop in the middle. | `test_run_dir_choice.py::test_fresh_moves_no_file_that_glide_did_not_write`, `test_run_dir_choice.py::test_only_the_archive_moves_a_directory_entry`, `test_run_dir_choice.py::test_a_stopped_archive_can_be_started_over`, `test_run_root.py::test_fresh_keeps_files_that_no_glide_run_wrote` |
| DEL-02 | Test | A change that the operator made to the choice of agents is kept, and glide does not write over it. | `test_fresh_keep.py`, `test_live_edit.py` |
| DEL-03 | Test | The cleanup before a step removes only files of that step, inside the run directory. | `test_run_containment.py::TestRunPathsStayInsideRunDir`, `test_mismatch_cleanup.py`, `test_recovery.py::TestResumeChangedTaskHash` |
| DEL-04 | Test | A copy that fails leaves the original as it was. | `test_atomic_copies.py`, `test_staged_plan_atomic.py` |
| DEL-05 | Guard | glide only reads from Git. | `git grep -nE '"git", *"' "$COMMIT" -- src/glide \| grep -vE '"(status\|rev-parse)"'` prints nothing |
| DEL-06 | Review | Does every line of search `remove` delete only a file that glide made, or an unpinned artifact of the step that runs again, after a check of its place? | Search `remove` |
| DEL-07 | Diff | Every new line that moves or deletes a file since `BASE` is explained by its pull request. | `grown remove`; `git diff "$BASE" "$COMMIT" -- src/glide/scratch.py src/glide/runprep.py src/glide/plankeep.py src/glide/recovery.py` |
| DEL-08 | Test | A start with `--fresh` together with `--resume` or `--from-step` stops and leaves the run directory as it was. | `test_fresh_saved_run.py` |

### 5.12 RES: Limits and Failures

| ID | Kind | What must hold | Answer from |
|---|---|---|---|
| RES-01 | Test | One look at a long line, a long log or a large file reads a fixed amount. | `test_signal_scan.py::TestTheCostOfOneLook` |
| RES-02 | Test | A loop in a pipeline ends after a fixed number of rounds. | `test_routing.py::TestMissingSignal::test_the_step_guard_is_finite`, `test_routing.py::TestLoopExhaustion`, `test_inputs.py::TestRoundCap`, `test_audit_routing.py::TestDefaultRounds` |
| RES-03 | Test | A state file with very deep nesting stops the run with its name. | `test_deep_json.py` |
| RES-04 | Test | Every command with a time limit uses the same runner, which stops the command and its children. | `test_bounded_command.py::test_every_command_with_a_deadline_uses_the_same_runner`, `test_bounded_command.py` |
| RES-05 | Test | An agent that cannot start fails its step. When the host gives no terminal, the agent runs without one. | `test_launch_failures.py`, `test_pty_fallback.py` |
| RES-06 | Test | The usage of a failed step is still written, and a number that is not finite reaches no record. | `test_invoke_usage.py`, `test_usage_edge.py` |
| RES-07 | Test | `glide doctor` ends with an error when a step has no installed agent. | `test_doctor_exit.py` |
| RES-08 | Review | Does every line of search `swallow` handle the error so that nothing after it reads the failure as a success? | Search `swallow` |
| RES-09 | Review | Does every line of search `read` that reads the screen or a file of an agent have a limit? | Search `read`, search `limit` |
| RES-10 | Diff | Every limit that was raised or removed since `BASE` is explained by its pull request. | `grown limit` |

### 5.13 TST: The Tests Themselves

| ID | Kind | What must hold | Answer from |
|---|---|---|---|
| TST-01 | Guard | The whole suite ran on each of five Python versions, and no test failed. | `suite \| grep -oE '([0-9]+ [a-z]+, )*[0-9]+ passed.* in ' \| sort \| uniq -c` prints one line. It starts with `5` and has no `failed` and no `error` |
| TST-02 | Guard | Only a test with a written reason is skipped. | `skipped` prints only lines of `tests/test_no_host_policy.py`; that test reads a file that Git ignores |
| TST-03 | Review | Does every line of search `skip` have a reason that still holds? | Search `skip` |
| TST-04 | Guard | The example pipeline and its worker files pass their checks, and so do the random pipelines and the scripted sessions. | R1 job `verify`: step `Example and contract checks` and step `Idle reminder checks` succeeded |
| TST-05 | Guard | In a place that starts no program, exactly the tests of a fixed list fail. | R1 job `noexec temp root`: step `Prove the mount refuses execution` and step `Run the suite on the noexec temp root` succeeded |
| TST-06 | Test | CI runs the suite on every Python version, and the gate passes only when every job succeeded. | `test_ci_workflow.py` |
| TST-07 | Test | The run of random pipelines fails when it checked nothing. | `test_fuzz_gate.py` |
| TST-08 | Test | A test starts a program only in a place that was tried first, and a host that refuses is reported. | `test_noexec_policy.py`, `test_hostprobe.py`, `test_exec_tempdir.py` |
| TST-09 | Diff | No test was deleted or made weaker since `BASE` without a reason. | `git diff --diff-filter=D --name-only "$BASE" "$COMMIT" -- tests`; `git diff "$BASE" "$COMMIT" -- tests \| grep -E '^-.*(assert\|raises)'` |
| TST-10 | Diff | Every fix that the change log names since `BASE` has a test. | `git diff "$BASE" "$COMMIT" -- CHANGELOG.md` |

### 5.14 DOC: The Documents Match the Code

| ID | Kind | What must hold | Answer from |
|---|---|---|---|
| DOC-01 | Review | Is every sentence of "Untrusted Input" in `SECURITY.md` backed by a check of this file that passed? | `SECURITY.md` with the SIG, TYP, PTH and REC rows |
| DOC-02 | Review | Is each of the five "Rules for Changes" in `SECURITY.md` backed by a check of this file that passed? | `SECURITY.md` with the EXE, TYP, SEC and SIG rows |
| DOC-03 | Review | Do "Agent Permissions" in `SECURITY.md` and the page about agents name every agent that runs without permission prompts? | `SECURITY.md`, `docs/harnesses.md`; search `approve` |
| DOC-04 | Review | Does the code do what the pages about hooks and about the ledger promise? | `docs/hooks.md`, `docs/ledger.md` with the EXE and REC rows |
| DOC-05 | Review | Do the other documents promise no protection that the code does not have? | `README.md`, `docs/running.md`, `docs/cli.md`, `docs/pipeline-format.md`, `docs/stage-format.md`, `docs/result-json.md`, `docs/worker-contract.md`, `docs/adding-a-harness.md`, `docs/harnesses.md`, `docs/troubleshooting.md`, `docs/install.md`, `docs/philosophy-eval.md` |
| DOC-06 | Test | The example pipeline loads, and the documents name every key, hook point, agent and exit code of the code. | `test_shipped_example.py` |
| DOC-07 | Test | Any package index install in the `README.md` (`uv tool install glide-code` or `uv add glide-code`) has the text `release` in its line or the three lines above it. The README has the checkout install `uv tool install --force .`, and its one line that says `CI runs the gate` lists exactly the Python versions of the CI `verify` matrix, in order. | `test_readme_install.py` |
| DOC-08 | Review | Do `CONTRIBUTING.md` and the `Makefile` describe the checks that CI runs? | `CONTRIBUTING.md`, `Makefile`, `.github/workflows/ci.yml` |

## 6. Coverage

### 6.1 Areas

In each area the checks look at four things. `not checked` stands where no check exists, with the reason.

| Area | Authorization | Input validation | Dependencies and configuration | Scanner and policy results |
|---|---|---|---|---|
| Repository gate (INV, SCN, TST) | INV-01, INV-03 | `not checked`: the gate reads only files of the repository | INV-02, INV-05, INV-06, INV-07, TST-03, TST-05, TST-06, TST-07, TST-08, TST-09 | INV-04, SCN-01, SCN-02, SCN-03, SCN-05, SCN-07, SCN-08, TST-01, TST-02, TST-04, TST-10 |
| Signals: text of a model that decides the outcome of a step (SIG) | SIG-01, SIG-04, SIG-07, SIG-11, SIG-12, SIG-13, SIG-14, SIG-16, SIG-17, SIG-19 | SIG-02, SIG-03, SIG-05, SIG-06, SIG-08, SIG-15, SIG-18, SIG-21 | SIG-09, SIG-20 | SIG-10, SCN-03 |
| Commands, arguments and typed text (EXE, TYP) | EXE-05, EXE-07, EXE-08, EXE-10, TYP-01, TYP-02, TYP-03 | EXE-03, EXE-04, EXE-16, EXE-17, EXE-19, TYP-04, TYP-08 | EXE-06, EXE-09, EXE-11, EXE-12, EXE-13, EXE-14, EXE-15, EXE-18, EXE-20, EXE-21, TYP-05, TYP-06, TYP-09 | EXE-01, EXE-02, TYP-07, SCN-03 |
| Paths, links and the run directory (PTH, DEL) | PTH-03, PTH-05, DEL-01, DEL-02, DEL-03, DEL-08 | PTH-01, PTH-02, PTH-04, PTH-08, PTH-09, PTH-11 | PTH-06, PTH-07, PTH-10, PTH-12, PTH-13, DEL-04, DEL-06, DEL-07 | PTH-14, DEL-05, SCN-03 |
| Secrets in prompts, logs and child processes (SEC) | SEC-01, SEC-04 | SEC-02, SEC-03, SEC-07 | SEC-06, SEC-08 | SEC-05, SCN-02 |
| State, several processes and crashes (REC) | REC-01, REC-03, REC-05, REC-07 | REC-02 | REC-04, REC-06, REC-08, REC-09, REC-10, REC-11, REC-12, REC-13, REC-14, REC-15 | `not checked`: no tool here judges a record |
| Limits (RES) | `not checked`: a limit holds for everyone | RES-01, RES-03, RES-06 | RES-02, RES-04, RES-05, RES-07, RES-08, RES-09, RES-10 | SCN-01 |
| Supply chain, CI and repository settings (SUP, GOV, SCN) | SUP-07, SUP-08, SUP-12, GOV-01, GOV-02, GOV-03, GOV-04, GOV-10, GOV-11 | SUP-06 | SUP-01, SUP-02, SUP-03, SUP-04, SUP-05, SUP-09, SUP-10, SUP-11, GOV-05, GOV-06, GOV-08 | GOV-07, GOV-09, SCN-04, SCN-06. A release is `not checked` (LIM-13) |
| Documents match the code (DOC) | DOC-03 | DOC-01, DOC-06, DOC-07 | DOC-02, DOC-04, DOC-05, DOC-08 | `not checked`: a tool reads the prose, not its facts |

The INV and TST rows serve every other area too: they show that the evidence is for this commit and that it is whole.

### 6.2 Critical Paths

A path passes only when every check in its row passes. One failed check fails the path.

| Critical path | Files | Checks | Of these, a test or a CI job |
|---|---|---|---|
| Which command runs, and with which permissions | `harness/providers/`, `harness/launch.py`, `harness/overlay.py`, `harness/registry.py`, `hooks.py`, `hookrun.py`, `procgroup.py`, `planentry.py` | EXE-01, EXE-02, EXE-03, EXE-04, EXE-05, EXE-06, EXE-07, EXE-08, EXE-09, EXE-10, EXE-11, EXE-12, EXE-13, EXE-14, EXE-15, EXE-16, EXE-17, EXE-18, EXE-19, EXE-20 | EXE-03, EXE-04, EXE-05, EXE-06, EXE-09, EXE-10, EXE-11, EXE-12, EXE-13, EXE-14, EXE-15 (R1) |
| What is typed into the session of an agent | `ptypump.py`, `pumpreminder.py`, `nudge.py`, `reminder.py`, `operatorinput.py` | TYP-01, TYP-02, TYP-03, TYP-04, TYP-05, TYP-06, TYP-07, TYP-08, TYP-09 | TYP-01, TYP-02, TYP-03, TYP-04, TYP-05, TYP-06, TYP-07 (R1) |
| How a step is judged done | `signals.py`, `authority.py`, `runlog.py`, `routedecide.py`, `repair.py`, `journalproof.py`, `markdone.py`, `render.py` | SIG-01, SIG-02, SIG-03, SIG-04, SIG-05, SIG-06, SIG-07, SIG-08, SIG-09, SIG-10, SIG-11, SIG-12, SIG-13, SIG-14, SIG-15, SIG-16, SIG-17, SIG-18, SIG-19, SIG-20, SIG-21 | SIG-01, SIG-02, SIG-03, SIG-04, SIG-05, SIG-06, SIG-07, SIG-08, SIG-09, SIG-10, SIG-11, SIG-12, SIG-13, SIG-14, SIG-15 (R1) |
| The record of completed work, also after a crash | `ledger.py`, `commit.py`, `runlock.py`, `jsonio.py`, `rundir.py`, `routelog.py`, `recovery.py`, `rotation.py` | REC-01, REC-02, REC-03, REC-04, REC-05, REC-06, REC-07, REC-08, REC-09, REC-10, REC-11, REC-12, REC-13, REC-14, REC-15, PTH-01, PTH-02, PTH-03, PTH-05, PTH-06, PTH-11 | REC-01, REC-02, REC-03, REC-04, REC-05, REC-06, REC-07, REC-08, REC-09, REC-10, REC-11, REC-12, REC-13, PTH-01, PTH-02, PTH-03, PTH-05, PTH-06 (R1) |
| What is moved aside or deleted | `scratch.py`, `runprep.py`, `plankeep.py`, `recovery.py` | DEL-01, DEL-02, DEL-03, DEL-04, DEL-05, DEL-06, DEL-07, DEL-08 | DEL-01, DEL-02, DEL-03, DEL-04, DEL-08 (R1) |

### 6.3 Checks That Are Easy to Leave Out

An audit that asks only how a signal could be forged misses these rows. The table says what each group adds.

| Checks | What they add |
|---|---|
| INV-01, INV-02, INV-03, INV-04, INV-05, INV-06, INV-07 | The commit itself: every change came through a green pull request, and no guard was loosened on the way |
| GOV-05, GOV-06, GOV-10, GOV-11 | Actions pinned by a setting of GitHub, no stored secret, runs for new contributors, an owner for every path |
| SCN-04, SCN-05, SCN-07 | The reason for every dismissed alert and every suppression, an engine without rules of one host |
| SUP-01, SUP-02, SUP-03, SUP-04, SUP-08 | Checksums, locked installs in CI, the one library of the package, changed libraries, the token of a checkout |
| SIG-05, SIG-08, SIG-12, SIG-13, SIG-14, SIG-19 | Two readers that must agree, a step without a result, and a journal, a saved state or a start at a later step that would pass a step without proof |
| EXE-05, EXE-06, EXE-13, EXE-14, EXE-15, EXE-18 | A saved or local choice of an agent, the record of an override, a preview that changes nothing, where a program is looked up |
| TYP-03, TYP-04, TYP-05, TYP-06 | An operator who types at the same moment, old text on the screen, a reminder that comes again and again, the record of each decision |
| PTH-07, PTH-08, PTH-09 | State that stays with the project, a missing input file, a folder that glide may not read |
| SEC-02, SEC-03, SEC-04, SEC-05 | Arguments in records, the two output streams, usage of another session, network connections |
| REC-06, REC-07, REC-09, REC-10, REC-11, REC-12, REC-13 | Changed task files, refused starts, two starts at once, old ledgers, signals of the system, the result file |
| DEL-02, DEL-04, DEL-05 | Edits of the operator, copies that fail, the history of the project |
| RES-05, RES-06, RES-07, RES-08 | An agent or a terminal that is missing, numbers that are not finite, errors that are swallowed |
| SIG-20, EXE-20, TYP-09, PTH-13, SEC-08, REC-15, DEL-07, RES-10 | What changed since the last audit, one area at a time |
| TST-01, TST-02, TST-03, TST-04, TST-05, TST-06, TST-07, TST-08, TST-09, TST-10 | The evidence itself: tests that ran, none switched off, a random run that must check something |
| DOC-05, DOC-06, DOC-07 | What the other documents promise, and whether they name what the code has |

## 7. What These Checks Cannot Prove

A pass shows that a named protection was in place at `COMMIT` and gave the stated result. It does not show that nobody can get past it: this audit attacks nothing. A report with only passes does not mean that glide is secure, and the report says so in its first lines. Each question below stays `not checked` in every report. `SECURITY.md` says what is out of scope for glide.

| ID | What stays open | Why |
|---|---|---|
| LIM-01 | That no defect exists, and that no protection can be passed. | A test covers the cases someone wrote. Only an attack could show more |
| LIM-02 | That a guard or a named search sees every form of a pattern. | Both match text. A renamed helper or generated code can pass |
| LIM-03 | What a model does with the text of a prompt. | The checks show which text glide puts into a prompt. What follows from it depends on the model |
| LIM-04 | What an agent does in its shell, in the project and in the run directory. | An agent has the rights of the operator. "Agent Permissions" in `SECURITY.md` describes them |
| LIM-05 | How a real agent program behaves in a real terminal. | The tests use stand-ins. A real start costs money |
| LIM-06 | Whether an agent writes a secret into its run log or into a file. | glide does not read these texts for secrets |
| LIM-07 | Who else on the host can read the files of a run. | glide gives a new folder mode 0700 and a new file 0600. A folder that was already there, and what an agent or a hook creates, depend on the settings of the operator |
| LIM-08 | The behaviour on macOS or Windows. | CI runs on Linux only |
| LIM-09 | A crash at every possible point, and a loss of power. | The tests stop a run at points that someone chose. No test takes the power away |
| LIM-10 | Two runs in every possible order. | The tests run the orders that someone thought of |
| LIM-11 | That the libraries, the actions, the tools of CI and the agent programs are honest and free of defects. | A checksum shows that a file is the expected one, not its quality |
| LIM-12 | That no library has a vulnerability. | A scanner knows only published ones, and only for the libraries it is told about (SCN-06) |
| LIM-13 | Anything about a release. | The `v0.1.0` release is a GitHub tag and release only: there is no package index upload, no signer and no uploaded files, and no workflow makes a release. The audit does not check the release, except that GOV-04 checks the ruleset of its tag. |
| LIM-14 | Any setting before or after the moment it was read. | An administrator can change it at any time |
| LIM-15 | That a reader saw everything. | A Review check depends on who reads. The second reader makes a mistake less likely, not impossible |

## 8. Report

The report stays in `REPORT_DIR`, outside the repository.

```text
# Glide Defensive Audit Report

Commit: <COMMIT>          Base: <BASE>          Date: <RUN_DATE>
Playbook revision: <n>    Areas: <AREAS>
Reader: <person, or agent and model>    Second reader: <person, or agent and model>

## Result
Pass <n>, fail <n>, not checked <n>, total <rows of section 5 in AREAS>.
This audit attacked nothing. A pass does not show that a protection cannot be broken.

| Area | Pass | Fail | Not checked | Area passes |
| Critical path | Failed checks | Checks not checked | Path passes |

## Failed Checks
| ID | What was found | Evidence | What it puts at risk | Where else (search and result) | Reported as |

## Not Checked
| ID | Reason | What would answer it |

## Changes Since BASE
One line for each changed allow-list, guard, suppression, dependency and setting.

## Passed Checks
| ID | Evidence |

## Limits
Each limit of section 7 that applies, with the passed checks it applies to.

## Proposed Checks
| Question | Kind | Evidence that would answer it | Why no existing row covers it |
```

- The three counts add up to the number of rows. A missing row is `not checked`, never left out.
- A failed check that could help an attacker is reported in private, as `SECURITY.md` says. Any other failed check becomes an issue.
- The report does not use the words secure, safe or proven for Glide. It names the check and its result.
- A fix ships with a test that fails without it. The next audit runs the failed check again at the new commit.

## 9. Self-Check

Run this at the start of each audit (INV-02) and in every pull request that changes this file. It needs the functions of section 4 and `COMMIT`. Every line it prints is a mistake in this file.

```bash
P=docs/auditing-glide-defensive.md
ids() { grep -owE '[A-Z]{3}-[0-9]{2}' | sort -u; }
checks() { sed -n '/^## 5\./,/^## 6\./p' "$P"; }

# Every path exists: from the root, from src/glide/, from tests/ or from .github/workflows/.
grep -oE '(^|[ `"])((\.github|docs|examples|harness|scripts|src|tests)/[A-Za-z0-9_.*/-]*|[A-Za-z0-9_.-]+\.(py|sh|md|ya?ml|toml|jsonc?|lock))' "$P" | sed -E 's/^[ `"]//; s/[.]$//' | sort -u |
  while IFS= read -r p; do [ -n "$(git ls-files -- "$p" "src/glide/$p" "tests/$p" ".github/workflows/$p" | head -1)" ] || echo "no such path: $p"; done

# Every named test file, class and single test has tests.
checks | grep -oE '`test_[A-Za-z0-9_]+\.py(::[A-Za-z0-9_]+){0,2}`' | tr -d '`' | sort -u |
  while IFS= read -r n; do tests_in "$n" | grep -qE ' [1-9][0-9]*$' || echo "no such test: $n"; done

# Every workflow, job and step that this file names exists.
grep -oE '`[a-z-]+\.yml`' "$P" | tr -d '`' | sort -u | while IFS= read -r w; do [ -e ".github/workflows/$w" ] || echo "no such workflow: $w"; done
grep -oE '([Jj]ob|step) `[^`]+`' "$P" | sed 's/^[A-Za-z]* //' | tr -d '`' | sort -u | while IFS= read -r n; do
  re="$(printf %s "$n" | sed 's/[^A-Za-z0-9 ]/./g')"
  grep -qE "^ +(- )?name: \"?$re|^  $re:\$" .github/workflows/*.yml || echo "no such job or step: $n"
done

# Every used ID is defined once, and every check appears in section 6.
rows() { sed '/^## 6\./,/^## 7\./d' "$P" | grep -oE '^\| [A-Z]{3}-[0-9]{2} \|'; }
rows | sort | uniq -d | sed 's/^/defined twice: /'
comm -23 <(ids < "$P") <(rows | ids) | sed 's/^/not defined: /'
comm -13 <(sed -n '/^### 6\.1/,/^### 6\.2/p' "$P" | ids) <(rows | ids) | grep -v '^LIM' | sed 's/^/not in section 6.1: /'

# Every named search exists and runs. One that finds nothing (1) is no mistake.
checks | grep -oE '[Ss]earch `[^`]+`' | sed 's/^[^`]*//' | tr -d '`' | sort -u | while IFS= read -r n; do find_at "${COMMIT:-HEAD}" "$n" > /dev/null || [ $? -eq 1 ] || echo "no such search: $n"; done
```

## 10. Maintenance

- A pull request that renames or removes a test, script, workflow job or setting named here updates the row in the same pull request.
- A new provider, hook point, command, parser of agent text, write, deleting line, value for a hook, limit or workflow trigger needs a row, or a named search or a guard test that finds it.
- A fixed finding gets its regression test first. It gets a row here only when no row covers its class. The row names the test and describes no attack.
- An ID is never given to another check. A removed check stays in the revision history with its reason.
- This file is public. It holds no audit result, no unfixed finding, no advisory text and no input that breaks something.

### Revision History

| Revision | Date | Change |
|---|---|---|
| 1 | 2026-12-27 | First version |
| 2 | 2026-12-29 | Added SCN-08, SUP-12 and EXE-21. SCN-06 also reads that dependency alerts are on. DOC-05 also reads the pages about agents and installing and the philosophy scenarios. |
| 3 | 2026-12-29 | SUP-06 and the search `event-text` read only `run` scripts and `script` inputs of a workflow, not other keys such as a concurrency group. A whole `github.event` name, as in `toJSON(github.event)`, counts too. |
| 4 | 2026-12-30 | `suite` finds the test step by the command line that opens it in the log, not by the step name, which `gh` can give as `UNKNOWN STEP`. TST-01, TST-02 and `skipped` read it. |
| 5 | 2026-12-30 | PTH-10, SEC-06, SEC-07, DEL-06 and SCN-08 name the cases that are by design. Added SIG-21 and DEL-08. |
