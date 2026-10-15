# glide — developer commands.
#
# uv is the toolchain (see AGENTS.md). Every recipe goes through `uv run`, so
# there is no virtualenv to activate and no second way to do the same thing.
#
# Run `make` or `make help` for the list.

UV          := uv
RUN         := $(UV) run
PY_SRC      := src
TESTS       := tests
EXAMPLES    := examples
DOCS        := docs
LINE_LIMIT  := 350

.DEFAULT_GOAL := help
.PHONY: help install sync lint fmt fmt-check typecheck typecheck-strict \
        test test-verbose coverage coverage-html \
        lines prose leakscan noexecscan check verify example-dryrun example-selftest \
        selftest fuzz autoexit workers build clean distclean

help: ## Show this help
	@printf 'glide developer commands\n\n'
	@grep -hE '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'
	@printf '\nLine limit: %s lines per Python file. Full gate: make check\n' '$(LINE_LIMIT)'

# ---------------------------------------------------------------- setup ----

install: ## Install the glide CLI on this machine (uv tool install)
	$(UV) tool install --force .

sync: ## Sync the environment from uv.lock
	$(UV) sync

# ----------------------------------------------------------------- code ----

lint: ## Lint (ruff check)
	$(RUN) ruff check .

fmt: ## Format (ruff format)
	$(RUN) ruff format .

fmt-check: ## Fail if formatting would change anything
	$(RUN) ruff format --check .

typecheck: ## Type-check the package (mypy, strict)
	$(RUN) mypy $(PY_SRC)

# mypy treats an `Any` as a deliberate, trusted escape hatch. pyright treats
# the same `Any` as unknown, so a value of that type flowing into a `.get()`
# reports a partially unknown member instead of passing quietly. The two
# disagree, and only mypy was a gate, so a boundary that hands untyped CLI or
# JSON data to the rest of the engine could be called clean by `make verify`
# while a strict checker reported hundreds of errors.
#
# The whole tree is now clean under this gate, so it runs over `src` and
# `tests` together. Do not relax the strictness to make it pass: narrow the
# boundary value instead, with the helpers in `glide.jsonio`.
#
# This supersedes the harness-only gate from PR #7 (merged); no separate
# boundary config remains. `field(default_factory=lambda: {})` and the narrow
# `cast("list[object]", ...)` forms are the pyright-strict-preferred way to
# hand a typed empty default to the helpers: runtime-identical, type-precise.
typecheck-strict: ## Type-check the package and the suite (pyright, strict)
	$(RUN) pyright --project pyright.json

# ---------------------------------------------------------------- tests ----

test: ## Run the test suite
	$(RUN) pytest -q

test-verbose: ## Run the test suite with per-test names
	$(RUN) pytest -v

coverage: ## Run the suite and print a line-coverage report
	$(RUN) pytest -q --cov=glide --cov-report=term-missing

coverage-html: ## Run the suite and write an HTML report to htmlcov/
	$(RUN) pytest -q --cov=glide --cov-report=term-missing --cov-report=html
	@printf '\nHTML report: htmlcov/index.html\n'

# ---------------------------------------------------------------- gates ----

lines: ## Enforce the per-file line limit (AGENTS.md)
	@printf 'checking every Python file against the %s-line limit\n' '$(LINE_LIMIT)'
	@files=$$(find $(PY_SRC) $(TESTS) -name '*.py' -type f 2>/dev/null); \
	if [ -z "$$files" ]; then printf 'no Python files found\n'; exit 1; fi; \
	printf '%s\n' "$$files" | xargs wc -l | awk -v lim=$(LINE_LIMIT) \
		'$$NF == "total" { next } $$1 > lim { over = over $$0 "\n"; n++ } \
		 END { if (n) { printf "OVER LIMIT:\n%s", over; \
		 printf "%d file(s) exceed the %s-line limit. Split before adding.\n", n, lim; \
		 exit 1 } \
		 printf "all files within %s lines\n", lim }'

# The prose rule (agent-rules/line-breaks.md): one paragraph per line, so the
# reader's viewer does the wrapping. A new line is only for a new paragraph, a
# list item, a heading, or a code block. This target fails on indented
# continuation lines and on consecutive prose lines outside fenced code blocks,
# HTML comments, and YAML frontmatter. It scans tracked markdown files, so
# LICENSE (not markdown) is never scanned and no directory layout is assumed.
prose: ## Fail on hard-wrapped prose (one paragraph per line)
	@printf 'checking prose for hard-wrapped paragraphs\n'
	@files=$$(git ls-files '*.md' --cached --others --exclude-standard); \
	if [ -z "$$files" ]; then printf 'no markdown files found\n'; exit 1; fi; \
	set -- $$files; \
	awk 'FNR==1 { fence=0; comment=0; prev=""; front=($$0=="---"); next } \
		front && $$0=="---" { front=0; prev=""; next } \
		front { next } \
		/<!--/ && !/-->/ { comment=1; prev=""; next } \
		comment && /-->/ { comment=0; prev=""; next } \
		comment { next } \
		/^```/ || /^~~~/ { fence=!fence; prev=""; next } \
		fence { next } \
		/^[[:space:]]*$$/ { prev=""; next } \
		{ struct=($$0~/^#{1,6}[[:space:]]/)||($$0~/^[[:space:]]*([-*+>]|[0-9]+[.)])[[:space:]]/)||($$0~/^\|/)||($$0~/^(---|___|\*\*\*)[[:space:]]*$$/)||($$0~/^=+[[:space:]]*$$/)||($$0~/^\[[^\]]*\]:/)||($$0~/^<[^>]*>$$/) } \
		/^[[:space:]]/ && !struct { print FILENAME":"FNR": indented continuation"; bad++; prev=""; next } \
		!struct && prev { print FILENAME":"FNR": wrapped paragraph continues here"; bad++; prev=""; next } \
		{ prev=struct?"":$$0 } \
		END { if (bad) { print bad" hard-wrapped prose line(s) found. Rejoin each paragraph to one line."; exit 1 } print "prose is one paragraph per line" }' "$$@"

# What the leak tests enforce, in one place: host paths shaped like
# private/<tree>, phase numbers shaped like phase-NNNNNN, and credential
# assignments such as api keys, tokens, secrets, or passwords. The tests are
# the rulebook; this target just runs them before a commit.
leakscan: ## Run the leak tests: host paths, phase numbers, credential assignments
	@printf 'running the leak tests (the single source of truth for the rules)\n'
	@$(RUN) pytest -q tests/test_no_host_leak.py tests/test_no_host_policy.py tests/test_leak_patterns.py
	@printf 'clean\n'

# The noexec rule: a host may mount its temporary storage so it cannot run files,
# so a test must use pytest's probed `tmp_path`, never its own temp directory or a
# hardcoded `/tmp`. The test is the rulebook; this target runs it before a commit.
noexecscan: ## Fail if a test bypasses the probed (noexec-safe) temporary storage
	@printf 'checking tests for temporary storage the host may refuse to execute\n'
	@$(RUN) pytest -q tests/test_noexec_policy.py
	@printf 'clean\n'

check: lint fmt-check typecheck typecheck-strict lines prose test ## The full local gate
	@printf '\ncheck: lint, format, types, strict types, line limit, and tests all passed\n'

verify: check leakscan noexecscan ## The full gate plus the leak and noexec scans
	@printf '\nverify: everything passed. Committing is a separate, explicit step.\n'

# -------------------------------------------------------------- example ----

example-dryrun: ## Validate the example pipeline and render every prompt
	$(RUN) glide run --pipeline $(EXAMPLES)/pipeline.yaml \
		--input run_number=1 --input task=README.md --dry-run

example-selftest: ## Static harness checks against the example pipeline
	$(RUN) glide selftest --pipeline $(EXAMPLES)/pipeline.yaml \
		--input run_number=1 --input task=README.md

selftest: example-selftest ## Alias for example-selftest

fuzz: ## Randomized router property trials
	$(RUN) glide fuzz --trials 50

autoexit: ## Scripted auto-exit checks with a fake harness (no inference spend)
	$(RUN) glide autoexit

workers: ## Static worker-contract check, derived from the example pipeline
	$(RUN) glide check-workers --pipeline $(EXAMPLES)/pipeline.yaml

# ---------------------------------------------------------------- build ----

build: ## Build the wheel and sdist
	$(UV) build

clean: ## Remove caches and build artefacts
	rm -rf .pytest_cache .pytest-tmp .mypy_cache .ruff_cache dist build
	find . -name '__pycache__' -type d -prune -exec rm -rf {} +

distclean: clean ## Also remove the local environment
	rm -rf .venv
