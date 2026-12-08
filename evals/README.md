# Evals

Behavioral evals for the voice agent, run with [Pipecat Evals](https://docs.pipecat.ai/pipecat/evals/overview).
They talk to a live LLM and a running agent, so they are not deterministic and are not part of
`pytest` (`tests/`).

## How it works

`local.py` serves the agent with Pipecat's dev runner. The `pipecat eval` harness connects to it
at `ws://localhost:7860/ws`, plays the caller, and checks what the agent does. Everything here is
text mode: the caller's turns are sent as text and TTS is skipped. A judge LLM (OpenAI
`gpt-6.1-terra`, medium reasoning) grades the natural-language `eval:` criteria. Runs are traced
to the `justin-clone-dev` Braintrust project, since they go through `local.py`.

There are two kinds of scenario. A scripted one writes the caller's turns out and checks what the
agent does after each. A simulated one gives an LLM (`gpt-6-luna`, medium reasoning) a persona
and a goal; it talks to the agent in its own words until it hangs up, and the judge then reads
the whole conversation, tool calls included, and decides whether the agent got the job done.

## Layout

```
evals/
  services.py      # the LLM factory the blocks reference
  blocks/          # !include fragments: the judge's and the simulated caller's LLMs
  common/          # evals for any call, whatever the line; they get the default call profile
    suite.yaml     # suite manifest: one entry, the default call profile
    scripted/      # the caller's turns are written out
    simulated/     # an LLM plays the caller
  per_line/        # evals for one phone line's call profile
    suite.yaml     # suite manifest: one entry per line
    scripted/      # one file per line
    simulated/     # one file per line
  runs/            # output: traces and logs, one folder per suite; gitignored, disposable
```

A scenario's kind lives in its file: `turns:` makes it scripted, `persona:` simulated. Each
scope folder keeps the kinds apart in `scripted/` and `simulated/`, and its suite runs both.
Scenario files pull in a block with e.g. `judge: !include ../../blocks/judge.yaml`. Only files
that use the judge need it: those with an `eval:` criterion, and every simulation. Simulations
also include `simulator: !include ../../blocks/simulator.yaml`.

| `common/` file | Covers |
|---|---|
| `scripted/greeting.yaml` | The agent speaks first and says it is an AI clone; it answers a hello. |
| `scripted/persona.yaml` | Admits to being an AI clone and holds up under pressure; replies are fit to be spoken. |
| `scripted/movies.yaml` | A `discover_movies` call from plain speech; a graceful not-found. |
| `scripted/movie_chains.yaml` | Questions that need two tool calls, in order. **Fails today**: the agent answers some movie facts from memory. Kept as a baseline for tuning. |
| `scripted/mid_conversation.yaml` | Single-step evals: `context:` seeds a conversation under way, and only the next step is graded (reply, tool choice, tool arguments). |
| `simulated/movies.yaml` | A caller wants a movie like Arrival, then where to stream it: `get_recommendations`, then `get_watch_options`. Every reply must be plain speech and at most 80 words. Runs 3 times. |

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
PYTHONPATH=. pipecat eval run evals/common/scripted/ -v -t 15 --logs-dir evals/runs/adhoc
```

- `PYTHONPATH=.` lets the harness import `evals/services.py`.
- `-t` is the per-expectation timeout in seconds (default 60). `-v` prints each turn.
- Pass one file instead of the directory to run just that file. For another port, run
  `local.py --port <port>` and pass `--bot-url ws://localhost:<port>/ws`.
- Each scenario writes a `<file>__<scenario>.eval.log` decision trace to `evals/runs/adhoc/`.

## Common suite

`common/suite.yaml` runs every `common/` scenario once (the simulation 3 times, from its
`runs:`), on the default call profile (its entry has no runner body).

```bash
PYTHONPATH=. pipecat eval suite evals/common/suite.yaml
```

- No need to start `local.py`: the suite starts its own agent for each run, from port 7900 up.
  Run one suite at a time, or their agents collide on those ports.
- It has no `repeat`, so it exits non-zero when a run fails. `movie_chains` fails today, so
  this suite does too.
- Each suite run writes `evals/runs/common/<timestamp>/`.

## Per-line suite

Each phone number has its own call profile (`app/session/call_profiles.py`): the mode the call
starts in, and its STT, LLM and TTS. `per_line/suite.yaml` tests each line against its own
profile. An entry's `runner_body` sets the line's `to_number`, so the agent it starts gets that
profile, and the entry runs the line's files from `per_line/`. Both scripted files make the
same movie request, and both simulated files send the same caller after a 1990s sci-fi pick:
the movies line searches right away, and the weather line switches to movies mode first.

```bash
PYTHONPATH=. pipecat eval suite evals/per_line/suite.yaml
```

- No need to start `local.py`: the suite starts its own agent for each run, from port 7900 up.
  Run one suite at a time, or their agents collide on those ports.
- `-p weather_line` runs one line only.
- `repeat: 3` runs each scenario 3 times. The suite then reports a pass rate per scenario (e.g.
  2/3) and always exits 0, even when a run fails. `-r <n>` overrides it.
- Each suite run writes `evals/runs/per_line/<timestamp>/`: `results.jsonl`, and in `logs/`
  each attempt's agent log (`.log`, which shows the profile it got), decision trace
  (`.eval.log`) and runner body (`.body.json`), numbered `__001` to `__003`.
- `-k script` or `-k simulation` runs one kind only.
- To add a line, add its number to `PROFILES`, a file to `per_line/scripted/` and to
  `per_line/simulated/`, and an entry to the manifest.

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
- In a simulation, give the persona every fact the agent might ask for, or it makes them up or
  stalls. The goal is what the caller wants; the harness already tells it to hang up once it has
  it. `success` is the agent's side of the goal, and can name the tool calls it must make.
- The caller gets a turn whenever the agent pauses, including after "let me look that up". Make
  the persona patient, or it may hang up before the answer arrives.
- A failed simulation's conversation is in its run folder, in `logs/*.conversation.json`. Check
  whether the agent or the caller went wrong before changing the agent.

## Not built yet

Audio mode. The weather tool is a stub and has no evals.
