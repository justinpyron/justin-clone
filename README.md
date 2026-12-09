# justin-clone

A voice AI clone of Justin that you can call on the phone.

The agent is a [Pipecat](https://docs.pipecat.ai) voice pipeline (speech-to-text → LLM → text-to-speech) with tools that look up movie details, recommendations and filmographies on [TMDB](https://www.themoviedb.org), where to watch them from [JustWatch](https://www.justwatch.com), and the current weather. Calls come in through [Telnyx](https://telnyx.com), and the server runs on Google Cloud Run.

## Installation

This project uses [uv](https://docs.astral.sh/uv/).

1. Install dependencies. The `dev` group, included by default, adds the local runner and test tools.
   ```bash
   uv sync
   ```
2. Copy `.env.example` to `.env` and fill in the keys.
   ```bash
   cp .env.example .env
   ```
   | Variable | Used for |
   |---|---|
   | `DEEPGRAM_API_KEY` | Speech-to-text |
   | `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` | LLMs. OpenAI also runs the evals' judge and simulated caller. |
   | `CARTESIA_API_KEY` | Text-to-speech in Justin's voice |
   | `ELEVENLABS_API_KEY` | Optional. Text-to-speech with ElevenLabs instead. |
   | `TMDB_API_TOKEN`, `OPENWEATHERMAP_API_KEY` | Movie and weather tools |
   | `TELNYX_API_KEY` | Hanging up phone calls |
   | `BRAINTRUST_API_KEY` | Tracing |
   | `CALL_RECORDS_DIR` | Optional. A folder to save each call's transcript in. |
3. For evals, install the Pipecat CLI at the project's Pipecat version (see `uv.lock`).
   ```bash
   uv tool install "pipecat-ai[cli]==1.15.0"
   ```

## Project organization

```
├── app/
│   ├── server.py              <- Production server: one WebSocket per Telnyx call
│   ├── bot.py                 <- bot(): the entry point for every session
│   ├── agent.py               <- The voice pipeline: STT → LLM → TTS
│   ├── prompts.py             <- System prompts: Justin's persona, plus one per mode
│   ├── session/
│   │   ├── call_profiles.py   <- Dialed number → call profile (starting mode, pipeline config)
│   │   ├── pipeline_config.py <- Which STT, LLM and TTS a session uses
│   │   ├── mode_config.py     <- Each mode's prompt and tools, and the switch_mode tool
│   │   ├── tool_deps.py       <- Per-session state and API clients the tools share
│   │   └── call_record.py     <- Saves a call's transcript and LLM messages
│   └── tools/
│       ├── movies.py          <- Movie tools (TMDB)
│       └── weather.py         <- Weather tool (OpenWeatherMap)
├── local.py                   <- Runs the agent locally, for the browser and evals
├── evals/                     <- Behavioral evals (Pipecat Evals); see evals/README.md
├── tests/                     <- Unit tests
├── Dockerfile                 <- Production image for Cloud Run
├── .github/workflows/         <- Build and deploy to Cloud Run
└── AGENTS.md                  <- Pipecat's guide for coding agents
```

## Usage

### Talk to it in your browser
```bash
uv run python local.py
```
Open http://localhost:7860/client and click **Connect**.

### Call it on the phone
Run the server and tunnel to it, each in its own terminal:
```bash
uv run uvicorn app.server:app --port 8000
```
```bash
ngrok http --domain=<your-domain> 8000
```
Point your Telnyx number's TeXML Bin at `wss://<your-domain>/ws`, then call the number. `app/server.py` lists the TeXML settings it needs.

## Architecture

```
   Phone call (Telnyx)                  Browser or eval harness
           │                                       │
           ▼                                       ▼
     app/server.py                             local.py
     FastAPI on Cloud Run                      Pipecat dev runner
           └───────────────────┬───────────────────┘
                               ▼  once per connection
                      bot()  ·  app/bot.py
           dialed number → call profile → PipelineConfig + ToolDeps
                               ▼
                    run_agent()  ·  app/agent.py
     ┌──────────────────────────────────────────────────────┐
     │   audio in → STT → LLM → TTS → audio out             │
     │                     ↕                                │
     │       tools: movies · weather · switch_mode          │
     └──────────────────────────────────────────────────────┘
```

1. **Hosts.** `app/server.py` serves phone calls in production. `local.py` serves your browser and the eval harness. Both hand each new connection to `bot()`.
2. **Session setup** (`app/bot.py`, `app/session/`). `bot()` is the only code that reads connection details. It looks up the call profile for the dialed number (other numbers and local sessions get the default), then builds two things: a `PipelineConfig`, which picks the STT, LLM and TTS, and `ToolDeps`, the session's state and the API clients its tools share.
3. **Agent** (`app/agent.py`). Builds the Pipecat pipeline and runs it until the call ends. It speaks first with a greeting, ends idle or overlong calls, traces every call to Braintrust, and can save a call record.
4. **Modes and tools** (`app/prompts.py`, `app/session/mode_config.py`, `app/tools/`). The system prompt is Justin's persona plus the current mode's instructions. Each mode (movies, weather) has its own tools. The LLM calls `switch_mode` to swap the prompt and tools mid-call, without the caller noticing.

Each phone number has its own call profile, in `PROFILES` in `app/session/call_profiles.py`. To add a line, add its number there.

## Evals

Behavioral evals, built on [Pipecat Evals](https://docs.pipecat.ai/pipecat/evals/overview), play a caller against a running agent and check what it does. Scripted scenarios write the caller's turns out. Simulated ones have an LLM play the caller toward a goal, then a judge LLM grades the conversation.

The evals come in two suites. **Common** evals cover behavior every call needs, like the greeting and the persona, so they run once on the default call profile. **Per-line** evals run against each phone number's own call profile, since a line can start in a different mode or use a different LLM.

```bash
PYTHONPATH=. pipecat eval suite evals/common/suite.yaml     # evals for any call
PYTHONPATH=. pipecat eval suite evals/per_line/suite.yaml   # each phone line's call profile
```

[`evals/README.md`](evals/README.md) covers the rest: running single scenarios and writing new ones.

## Coding agents

Pipecat changes fast, so coding agents should read current docs, not their training data.

- **[`AGENTS.md`](AGENTS.md)** is Pipecat's guide for coding agents, copied from the CLI. Cursor reads it, and [`CLAUDE.md`](CLAUDE.md) imports it for Claude Code.
- **Pipecat Context Hub** is a local search index of Pipecat's docs, source and examples (~750 MB), served to agents over MCP from [`.mcp.json`](.mcp.json) and [`.cursor/mcp.json`](.cursor/mcp.json). Those files hold an absolute path, so edit it on another machine. Agents connect when a session starts, so open a new one after building the index.

```bash
pipecat context-hub refresh --framework-version v1.15.0   # build or update the index (first run: 5-10 min)
pipecat context-hub status                                # check health and last refresh
```

**Upgrading Pipecat:** reinstall the CLI and refresh the index at the new version, then re-copy `AGENTS.md`:
```bash
cp ~/.local/share/uv/tools/pipecat-ai/lib/python3.*/site-packages/pipecat/cli/agent_templates/AGENTS.md .
```
