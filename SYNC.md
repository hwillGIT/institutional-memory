# Agent Stores and Aggregation

Each agent keeps its own store. The aggregation is the union.
No agent reads another agent's store directly.
Why: one writer per store ends write conflicts.
Why not one shared store: a shared store needs a live service,
and every agent then depends on that service being up.

## Where each store lives

An agent store sits inside that agent's own home folder:

- Claude: `~/.claude/institutional-memory/`
- Codex: `~/.codex/institutional-memory/`
- agy: `~/.gemini/institutional-memory/`

The same agents can run on several machines.
Each machine holds its own copy of each agent store.
The aggregation lives in the data root, `$IM_ROOT`.
A second copy can live on another machine as backup.

Each agent store holds the same partition logs.
Each agent store holds `TAXONOMY.md` and this file.
The logs are the truth. Derived stores rebuild by replay.

## Sync direction

1. An agent records new facts in its own store outbox.
   The outbox file is `outbox.jsonl` in the agent store root.
   Each line is one fact with partition, text, and source.
2. The aggregation pulls every agent outbox on every machine.
   Provenance names the agent and the machine.
3. The aggregation redistributes the logs to every agent store.
   No agent drifts from the others after a sync.
4. The backup copy refreshes in the same sync.
5. A refused or malformed outbox line is not dropped.
   It moves to `outbox-refused.jsonl` in that agent store.
   The sync report counts it. It is never forced in.

Run it on demand, or on a schedule:

```sh
cp sync.config.example.json sync.config.json
# Edit sync.config.json: your machines, ssh and copy commands, paths.
python3 bin/sync-seats.py
```

Host names and paths live in `sync.config.json` only.
That file is in `.gitignore`. It never enters the repository.
Why: a public repository must hold no private machine names.
Why not environment variables: one file is easier to audit.

## Conflict rule

Aggregation is union with provenance. Nothing is overwritten.
Two facts that clash both stay in the log.
A correction is a new fact that supersedes the old fact.
The old fact ends. History keeps both.
Standing does not rise in sync. Agent facts enter as proposed,
whatever the outbox claims. Only the owner's words, or the weekly
review, make a fact binding. The restricted-partition gate and the
credential gate run on every ingest. A refused fact is counted and
reported, never forced in.
