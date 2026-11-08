# Evals

Behavioral evals for the voice agent, run with [Pipecat Evals](https://docs.pipecat.ai/pipecat/evals/overview).
Unlike `tests/`, these talk to a live LLM and a running bot, so they are not deterministic and
are not part of `pytest`.

## Layout

```
evals/
  README.md
  manifest.yaml    # suite manifest (added when we build the suite)
  scenarios/
    scripted/      # the user's turns are written out; one file per behavior area
    simulated/     # an LLM plays the caller; one file per flow
    shared/        # !include fragments (judge, simulator, ...); no `name:`, so dir runs skip them
  runs/            # every artifact (logs, traces, results, recordings); gitignored, disposable
```

- Scenario files are specs: committed, reviewed. Each file's `name:` matches its filename, since a
  scenario's ID is `<file name>/<scenario name>`.
- `runs/` is output only. Nothing in it is kept, so it can be deleted at any time.
  Ad-hoc `pipecat eval run` output goes in `runs/adhoc/`; suites write `runs/<timestamp>/`.

The agent under test is the one `local.py` serves: Pipecat's dev runner, which also hosts the
browser playground. Its `"eval"` transport accepts the harness at `ws://localhost:7860/ws`.

## Prerequisites

- The `pipecat` CLI, installed as a uv tool: `uv tool install "pipecat-ai[cli]"`.
- [Ollama](https://ollama.com), which runs the judge (and the simulated caller) locally.
