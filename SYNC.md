# Agent Stores and Aggregation

Each agent keeps its own store. The aggregation is the union.
No agent reads another agent's store directly.
Why: one writer per outbox reduces write conflicts when sync is coordinated.
Why not one shared store: a shared store needs a live service,
and every agent then depends on that service being up.
The script appends accepted facts locally; redistribution is a file copy,
not a merge of remote logs. See the [API reference](docs/API.md) and
[source contracts](bin/sync-seats.py) for exact shapes and failure boundaries.

## Where each store lives

An agent store sits inside that agent's own home folder:

- Claude: `~/.claude/institutional-memory/`
- Codex: `~/.codex/institutional-memory/`
- agy: `~/.gemini/institutional-memory/`

The same agents can run on several machines.
Each machine holds its own copy of each agent store.
The aggregation lives in the data root, `$IM_ROOT`.
A second copy can live in an optional configured remote backup directory.

Successful redistribution is intended to give each store the aggregate logs.
The default archive also includes `TAXONOMY.md`, `README.md`, and this file.
The logs are the truth. Derived stores rebuild by replay.
The script does not rebuild or distribute graph, similarity, or rendered stores.

## Sync direction

1. An agent records new facts in its own store outbox.
   The outbox file is `outbox.jsonl` in the agent store root.
   Each line is one fact with partition, text, and source.
2. The aggregation pulls every agent outbox on every machine.
   Provenance names the agent and the machine.
3. The aggregation redistributes the logs to every agent store.
   Extraction overwrites matching files and leaves unrelated files in place.
   Earlier targets can update even when a later target fails.
4. A configured backup directory receives the same archive in that sync.
5. A preliminary refused or malformed line is counted and queued for
   `outbox-refused.jsonl` in its agent store. The remote cleanup command
   appends those raw lines before deleting the whole outbox. Cleanup can
   fail; the counts do not prove the refusal file was written or deleted.
   An append-time refusal raises instead of entering this remote queue.

Run it on demand, or on a schedule:

```sh
cp sync.config.example.json sync.config.json
# Edit sync.config.json: your machines, ssh and copy commands, paths.
python3 bin/sync-seats.py
```

Scheduling is external; this script creates no schedule. Set `IM_ROOT`
and core configuration before the process starts. `IM_SYNC_CONFIG` can
select another sync JSON file. The [example configuration](sync.config.example.json)
shows machine argument vectors, remote home paths, seats, and backup targets.
Names and command templates are trusted local configuration, not an
authentication check implemented by this script. SSH or another configured
transport handles its own authentication. Paths are interpolated into remote
shell commands without quoting, so use safe trusted values.

Host names and paths live in `sync.config.json` only.
That file is in `.gitignore`. It never enters the repository.
Why: a public repository must hold no private machine names.
Why not environment variables: one file is easier to audit.

## Conflict rule

Local aggregation appends with provenance. Accepted request retries deduplicate.
Two facts that clash both stay in the log.
A correction is a new fact that supersedes the old fact.
The old fact ends. History keeps both.
Standing does not rise in sync. Agent facts enter as proposed,
whatever the outbox claims, and the global flag is forced false.
Owner approval is the intended policy for binding facts. This script does
not promote facts; weekly vocabulary review does not change fact standing.
Core accepts supplied review standing without authenticating an owner.
The restricted-partition gate and the
credential gate run on every ingest. A refused fact is counted and
reported when the preliminary gate catches it, never forced in.

Outbox lines need `partition` and `text`; optional actor, source, subject,
predicate, object, and stated_at supply metadata. Missing predicate defaults
to `RELATED_TO`. Incoming standing, request IDs, and global flags are ignored.
Generated request IDs use machine, seat, partition, and text. A metadata-only
edit can therefore deduplicate even if its provenance or relationship changed.

## Coordination and report limits

Only each local `Owner.append` takes a partition advisory lock and fsyncs
the log before returning. Outbox reads, refusal storage, deletion, archive
creation, and extraction have no shared lock. Stop or coordinate outbox
writers and overlapping syncs: deleting the whole outbox can lose lines
written after the pull. Failed cleanup can repeat refused lines on a retry;
accepted requests still deduplicate. Earlier appends survive later failures.

The pull marker establishes command completion, not that `cat` read the
outbox successfully. Marker removal can also alter text containing that marker.
Redistribution checks only limited `TAXONOMY.md` presence markers when docs
are included. It does not verify log checksums, freshness, or content equality.
Keep independent backups; redistribution can overwrite a divergent remote log.
Remote archives remain, and exceptional exits can leave local temporary archives.

The final JSON contains `ingested_from_seats`, `refused`, `duplicates`,
`per_machine`, `redistributed_to`, and `errors`. Per-machine counts track
ingested/refused/duplicate lines. Collected transport errors permit later
work, including redistribution; an uncaught helper failure aborts without
a final report. Exit status is 1 for accumulated errors, otherwise 0.
Refused lines alone do not cause a nonzero status. Neither a successful
status nor a redistributed machine name proves a consistent snapshot.
