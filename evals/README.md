# Evals

Behavioral evals for the voice agent, run with [Pipecat Evals](https://docs.pipecat.ai/pipecat/evals/overview).
They talk to a live LLM and a running agent, so they are not deterministic and are not part of
`pytest` (`tests/`).

## How it works

`local.py` serves the agent with Pipecat's dev runner. The `pipecat eval` harness connects to it
at `ws://localhost:7860/ws`, plays the caller, and checks what the agent does. Everything here is
text mode: the caller's turns are sent as text and TTS is skipped. A judge LLM (OpenAI
`gpt-6-luna`) grades the natural-language `eval:` criteria. Runs are traced to the
`justin-clone-dev` Braintrust project, since they go through `local.py`.

## Layout

```
evals/
  services.py      # factories the scenario files reference (the judge LLM)
  scenarios/
    scripted/      # the caller's turns are written out
    shared/        # !include fragments (judge.yaml); no `name:`, so directory runs skip them
  runs/            # output: traces and logs; gitignored, disposable
```

| Scripted file | Covers |
|---|---|
| `greeting.yaml` | The agent speaks first and says it is an AI clone; it answers a hello. |
| `persona.yaml` | Admits to being an AI clone and holds up under pressure; replies are fit to be spoken. |
| `movies.yaml` | A `discover_movies` call from plain speech; a graceful not-found. |
| `movie_chains.yaml` | Questions that need two tool calls, in order. **Fails today**: the agent answers some movie facts from memory. Kept as a baseline for tuning. |
| `mid_conversation.yaml` | Single-step evals: `context:` seeds a conversation under way, and only the next step is graded (reply, tool choice, tool arguments). |

## Prerequisites

- The `pipecat` CLI as a uv tool, on the same version as the project's Pipecat:
  `uv tool install "pipecat-ai[cli]"` (`uv tool upgrade pipecat-ai` to update).
- A `.env` with `ANTHROPIC_API_KEY`, `DEEPGRAM_API_KEY`, `OPENAI_API_KEY` (the judge),
  `TMDB_API_TOKEN` (the movie tools) and `BRAINTRUST_API_KEY`.

## Running

Terminal 1, the agent:

```bash
uv run python local.py
```

Terminal 2, the scenarios:

```bash
PYTHONPATH=. pipecat eval run evals/scenarios/scripted/ -v -t 15 --logs-dir evals/runs/adhoc
```

- `PYTHONPATH=.` lets the harness import `evals/services.py`.
- `-t` is the per-expectation timeout in seconds (default 60). `-v` prints each turn.
- Pass one file instead of the directory to run just that file. For another port, run
  `local.py --port <port>` and pass `--bot-url ws://localhost:<port>/ws`.
- Each scenario writes a `<file>__<scenario>.eval.log` decision trace to `evals/runs/adhoc/`.

## Writing scenarios

- A file's `name:` matches its filename. A scenario's ID is `<file>/<scenario>`.
- Normal scenarios start with a turn that has no `user:`, which waits for the agent's greeting.
  Seeded (`context:`) scenarios do the opposite: no such turn, and every `response` carries an
  `eval:` or `text_contains`. The header of `mid_conversation.yaml` explains why.
- Separate `function_call` expectations match in order; several under one `calls:` match in any
  order. `args` match exactly, on the keys listed. `absent: true` asserts that nothing arrives.
- If the judge answers "continue" (the bot seems to still be working), a failing reply waits out
  the timeout instead of failing at once.
- After the first failure in a turn, later failures in that turn can be knock-on effects. Trust
  the first one.

## Not built yet

Simulated callers, audio mode, and a suite manifest (`pipecat eval suite`). The weather tool is a
stub and has no evals.
