# CLAUDE.md

Guidance for Claude Code (and other agents) working in this repository.

## Agent Pipeline

When the user asks you to build, fix, or modify code, **do not write code yourself**. Route the task through the multi-agent pipeline:

1. **Coder** — writes simple, maintainable Python code. Runs first.
2. **Code Reviewer** — checks for clarity, simplicity, and no over-engineering. Rejects or approves.
3. **QA** — runs tests, tries to break the code, verifies against the spec. Final approval gate.

**How to invoke:**
```
Agent(subagent_type="coder", prompt="...the task...")
```
Then send the output to:
```
Agent(subagent_type="code-reviewer", prompt="Review this: ...")
```
Then send the approved code to:
```
Agent(subagent_type="qa", prompt="QA this: ...")
```

The full pipeline is defined in `.claude/agents/`. Agents are available project-locally and globally. If a subagent rejects, fix the issues and resubmit through the full pipeline again.

> **Qwen 4 note:** Any coding agent running on a Qwen 4 backend does not support reasoning effort `medium` — the API rejects it with HTTP 400. All agents in `.claude/agents/` therefore pin `effort: high` in their frontmatter. Keep it that way (or pass `effort="high"` when launching); supported levels on that backend are `low`, `high`, `xhigh`.

> **Rule of thumb**: If you ask "would I be embarrassed if my name was on this?" and the answer is yes, it failed.

## What this project is

**G.A.I.A.** — *General AI Assistant* (v0.1.0). A **private, local, zero-telemetry
personal AI assistant** with a dark "cyberpunk" terminal UI. It is a **Textual**
TUI that talks to a **local LLM backend** (llama.cpp / `llama-server`, Ollama, or
any OpenAI-compatible endpoint) through **pydantic-ai**. The design goal is that
everything runs on the user's own machine — no cloud calls, no telemetry.

The UI copy leans into that identity ("PRIVATE. OPEN. YOURS.", "SQLCipher Vault",
"Zero-Telemetry Mode"). Treat the tone of user-facing strings as intentional.

- Language: **Python 3.14** (see `.python-version`)
- Package/dep manager: **uv** (`uv.lock` is committed)
- Build system: **hatchling** (see `pyproject.toml`)
- License: **Apache 2.0**

## Repository layout

```
gaia/
├── main.py                     # Minimal stub entrypoint — delegates to GaiaTUIApp
├── settings.json               # Runtime config (auto-created on first run)
├── spec.md                     # Project specification / requirements doc
├── qwen-fixed.jinja            # Qwen template (used by some local backends)
├── docs/                       # Documentation directory (reserved)
├── tests/                      # Test suite (pytest, see below)
├── pyproject.toml              # Project metadata + dependencies + hatchling build
├── uv.lock                     # Locked dependencies
├── README.md                   # One-liner: "G.A.I.A / General AI Assistant"
└── src/
    ├── gaia/                   # The "gaia" package (hatchling-managed)
    │   ├── __init__.py         # Re-exports: `GaiaTUIApp` from gaia_tui_app
    │   ├── cli.py              # CLI entry point — installed as `gaia` console script
    │   ├── config.py           # Config loading, endpoint checking, slash parsing
    │   ├── gaia_tui_app.py     # Main Textual app (GaiaTUIApp) — the TUI entrypoint
    │   ├── command_input.py    # CommandInput widget — slash-command autocomplete
    │   ├── help_modal.py       # HelpModal — F1/? keyboard shortcut reference
    │   └── settings_modal.py   # SettingsModal — /settings pop-up dialog
    │   ├── core/               # Core engine
    │   │   ├── __init__.py     # (empty)
    │   │   └── agent/
    │   │       ├── __init__.py # Re-exports: `Gaia` from base
    │   │       └── base.py     # `Gaia` class — pydantic-ai agent harness
    │   │   ├── memory/         # Memory layer — SCAFFOLDED BUT EMPTY (stubs)
    │   │   │   ├── __init__.py # (empty)
    │   │   │   ├── base.py
    │   │   │   ├── shortterm.py
    │   │   │   └── longterm.py
    │   │   └── base/           # Placeholder for shared base types (empty)
    ├── app/
    │   └── __init__.py         # STALE — empty file, left as a deletion candidate
    └── plugins/
        └── __init__.py         # Empty — reserved for a future plugin system
```

> **Important:** The entrypoint is `src/gaia/cli.py` (installed as the `gaia` console
> script via `pyproject.toml` → `[project.scripts]`). The root `main.py` is a 13-line
> stub that delegates to `GaiaTUIApp`. `src/app/__init__.py` is now empty — it was
> an older TUI iteration, superseded by the module-split in `src/gaia/`.

## How it fits together

- **Entry points:** `uv run python main.py` or `gaia` (installed console script) both
  launch `GaiaTUIApp()`.
- **Config flow:** `GaiaTUIApp.__init__` calls `load_config()` from `gaia.config`,
  which merges `settings.json` on disk over `DEFAULT_SETTINGS`.
- **User message:** `on_input_submitted` mounts a "You:" turn, then
  `run_agent_execution` (a `@work` task) streams the reply token-by-token by
  iterating `Gaia.ainteract(prompt)`.
- **Slash commands:** typed input starting with `/` is handled by `handle_slash_command`
  (`match`/`case`). The `SLASH_COMMANDS` list in `gaia.config` drives both the
  autocomplete in `CommandInput` and the help overlay in `HelpModal`.
- **`Gaia` agent** (`src/gaia/core/agent/base.py`) wraps a pydantic-ai `Agent` backed by
  an `OpenAIChatModel` pointed at a local OpenAI-compatible endpoint. `ainteract` is an
  async generator that yields text deltas via `run_stream` / `stream_text(delta=True)`.
- **Endpoint polling:** a background `@work` `ping_loop` polls the configured endpoint
  via `check_endpoint()` (pure function in `gaia.config`, no Textual dependency) and
  updates the `connection_status` `reactive` attribute, which triggers the badge colour
  change via `watch_connection_status`.

### Memory architecture

Memory is a **protocol** (`MemoryStore` in `src/gaia/core/memory/base.py`) with
**pluggable backends**:

- **`SQLiteMemoryStore`** — default. Single SQLite database with FTS5 virtual tables.
  Bundled with the app — no external service needed.
- **`ChromaMemoryStore`** — vector search via an **external ChromaDB HTTP server**.
  Optional dependency (`chromadb` package). Connects to a separate container or
  hosted service. Configure in settings:

  ```json
  {
    "memory": { "backend": "chroma", "endpoint": "http://chroma:8000" }
  }
  ```

To add a new backend: implement `MemoryStore` in a new file under
`src/gaia/core/memory/`, add it to the `match` in `GaiaTUIApp._init_memory()`,
and register it. The TUI, agent, and config don't need changes.

### Container deployment

The app connects to external services by URL — same pattern as the LLM endpoint:

| Service | Default host (Docker)    | Default host (Podman)  | Port  |
|---------|--------------------------|------------------------|-------|
| LLM     | `host.docker.internal`   | `host.containers.internal` | 11434 |
| ChromaDB| `host.docker.internal`   | `host.containers.internal` | 8000  |

In `docker-compose.yml`, services talk via Docker/Podman internal DNS (host = service name).
Use `make compose-up` or `gaia --compose` to start the full stack.

## How to run

**Option 1 — uv (local install, recommended for development)**

Dependencies are managed with **uv**. The package is built via **hatchling** and
installed in-editable by `uv sync`.

```bash
uv sync                 # install locked deps + editable gaia package
uv run python main.py   # launch the TUI
gaia                    # same — uses the installed console script
```

For end users, install globally instead:

```bash
uv tool install --python 3.14 .   # pip-equivalent: uv tool install .
gaia                              # launches the TUI
```

**Option 2 — Container (Podman or Docker)**

No local Python needed. The container bundles everything; settings and memory
persist in a bind mount at `~/.gaia`. Auto-detects Podman (preferred) or Docker.

```bash
# Build and run (auto-detects podman → docker)
podman run -it --rm --network=host \
  -v ~/.gaia:/home/gaia/data \
  -e LLM_ENDPOINT="http://host.containers.internal:11434" \
  -w /home/gaia \
  gaia:latest

# Install the wrapper script for convenience
cp scripts/gaia-docker /usr/local/bin/gaia
gaia                          # runs the container
gaia --build                  # rebuild image first
gaia --endpoint http://...    # override LLM endpoint
```

Docker equivalent (replaces `--network=host` with `--add-host`):

```bash
docker build -t gaia:latest .
docker run -it --rm \
  --add-host=host.docker.internal:host-gateway \
  -v ~/.gaia:/home/gaia/data \
  -e LLM_ENDPOINT="http://host.docker.internal:11434" \
  -w /home/gaia \
  gaia:latest
```

The `gaia` package resolves correctly inside the container — stage 1 builds a
wheel with `uv build`, stage 2 installs it via `pip install` from the pre-built
wheel (no editable install across stages).

The app needs a **local LLM endpoint already running** (see `settings.json`). The
header shows `CHECKING…` → `ONLINE` / `UNREACHABLE` based on the live ping.

## Configuration

`settings.json` (created with defaults if absent) drives the UI:

```json
{
  "model": "...",            // model name shown in the UI / passed to /model
  "endpoint": "http://...",  // base URL of the local LLM server
  "encrypted": true,         // SQLCipher vault toggle (see Current state)
  "system_prompt": "..."     // system prompt for the agent
}
```

- `DEFAULT_SETTINGS` and `AVAILABLE_MODELS` are defined in `gaia.config`.
- On load, `load_config()` merges `settings.json` on disk over `DEFAULT_SETTINGS`
  (disk values win).
- Editable at runtime via `/settings` (a modal) or `/model <name>`.

## Coding conventions

Match the existing style rather than introducing new patterns:

- **Modern Python 3.14.** Use `X | None` (not `Optional[X]`), f-strings, and
  `match`/`case` for command dispatch. Keep type hints on function/method
  signatures (e.g. `-> None`, `-> Dict[str, Any]`).
- **Naming:** `PascalCase` classes (`GaiaTUIApp`, `SettingsModal`, `Gaia`,
  `CommandInput`, `HelpModal`), `snake_case` functions/methods, `UPPER_SNAKE`
  module-level constants (`SETTINGS_FILE`, `DEFAULT_SETTINGS`, `AVAILABLE_MODELS`,
  `SLASH_COMMANDS`, `EXIT_COMMANDS`). Private state uses double-underscore name
  mangling (e.g. `self.__core_agent`).
- **Textual idioms:** build UI in `compose()` with `yield`; put styling in a
  class-level `CSS = """..."""` string; keybindings in a class-level `BINDINGS`
  list; lifecycle in `on_mount`; background/async work with `@work(exclusive=...,
  thread=...)`; UI state that should reactively update with `reactive(...)`.
- **Rich/Textual markup strings** are used inline for styled text, e.g.
  `"[bold #ff00ff]You:[/bold #ff00ff] ..."`. The palette is consistent:
  cyan `#00f0ff` (agent/positive), magenta `#ff007f` (user/accent),
  muted `#8b949e`, backgrounds `#0d1117`/`#161b22`/`#21262d`.
- **Async-first.** Streaming and I/O are `async`/`await`; blocking work (e.g. the
  `urllib` connection ping) is pushed to a thread via `loop.run_in_executor(...)`.
  `check_endpoint()` in `gaia.config` is **network-bound only** (no Textual import)
  so it can be unit-tested by patching `urllib.request.urlopen`.
- **Docstrings:** present on some public methods but sparse overall — keep them
  short and optional; don't feel obligated to add them to trivial helpers.
- **Slash commands** live in the `SLASH_COMMANDS` list (for autocomplete + the help
  overlay) and are dispatched in `GaiaTUIApp.handle_slash_command` (`match`/`case`).
  Keep the two in sync when adding a command. `EXIT_COMMANDS` is a `frozenset` helper
  that `is_exit_command()` checks against.

## Testing

Tests use **pytest** with `pytest-asyncio` (auto mode). Run them with:

```bash
uv run pytest         # from the repo root
uv run pytest -v      # verbose
```

Test files live in `tests/`:

- `test_config.py` — tests for `load_config`, `save_config`, `check_endpoint`,
  `parse_slash_command`, etc.
- `test_slash_commands.py` — slash command parsing and dispatch logic.
- `test_app.py` — Textual UI integration tests (screen rendering, widget queries).
- `test_agent.py` — agent harness tests.
- `conftest.py` — shared fixtures.

## Current state / known gaps

This is an early, mid-refactor codebase. Be aware before assuming features exist:

- **The agent is wired to settings.** The TUI passes `settings.model`,
  `settings.endpoint`, `system_prompt`, and `max_context_tokens` into `Gaia(...)`;
  `/model` and `/settings` call `Gaia.reconfigure()` and `save_config()`. Endpoint
  normalization via `normalize_llm_endpoint` (`gaia.config`) appends the `/v1` path
  suffix when a configured endpoint has none, so `settings.json` values without it
  (e.g. `http://127.0.0.1:8080`) work against OpenAI-compatible servers.
- **Memory is a stub.** `src/gaia/core/memory/` (base/shortterm/longterm) is
  scaffolded but empty — no persistence is implemented yet.
- **`src/gaia/core/base/` and memory `__init__.py` files are empty** — reserved for
  future shared types.
- **Encryption / SQLCipher is not implemented.** The `encrypted` toggle and
  "SQLCipher Vault" / "AES-256" copy exist in the UI and `/status`, but there is no
  actual encryption code. It's aspirational for now.
- **`src/app/__init__.py`** is now an empty file (was a stale TUI iteration). It's
  a candidate for deletion once confirmed unused.

## Suggested conventions for new work

- Add agent/memory functionality under `src/gaia/core/...` (that's the intended
  home), not in `gaia_tui_app.py`.
- Keep the TUI in `src/gaia/` modules; keep LLM logic in the `Gaia` agent.
- When adding a slash command, update both `SLASH_COMMANDS` and the `match` dispatch
  in `gaia_tui_app.py`.
- Prefer reading config from `settings.json` (via `gaia.config`) over hardcoding
  endpoint/model.
- Keep new functions free of Textual imports when possible (like `check_endpoint`) so
  they can be unit-tested independently.
