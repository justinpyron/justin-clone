# justin-clone
Voice AI agent clone of Justin

## Pipecat context for coding agents

Pipecat changes fast, so coding agents need current docs, not their training data.

**Prereq:** the Pipecat CLI as a uv tool, at the `pipecat-ai` version in `uv.lock` (currently 1.15.0):
```bash
uv tool install "pipecat-ai[cli]==1.15.0"
```

**[`AGENTS.md`](AGENTS.md)**: Pipecat's guide for coding agents, copied from the CLI. Cursor reads it; [`CLAUDE.md`](CLAUDE.md) imports it for Claude Code. It's a snapshot, so re-copy it after upgrading Pipecat:
```bash
cp ~/.local/share/uv/tools/pipecat-ai/lib/python3.*/site-packages/pipecat/cli/agent_templates/AGENTS.md .
```

**Pipecat Context Hub**: a local search index of Pipecat's docs, source code, and examples (`~/.pipecat-context-hub`, ~750 MB). It comes with the CLI. Agents query it over MCP, configured in [`.mcp.json`](.mcp.json) (Claude Code) and [`.cursor/mcp.json`](.cursor/mcp.json) (Cursor).
```bash
pipecat context-hub refresh --framework-version v1.15.0   # build or update the index (first run: 5-10 min)
pipecat context-hub status                                # check health and last refresh
```
- Agents connect when a session starts, so open a new session after building the index.
- The MCP files hold an absolute path under `/Users/justinpyron/`. Edit it on another machine.

**Upgrading Pipecat:** rerun the install and refresh commands with the new version, then re-copy `AGENTS.md`.
