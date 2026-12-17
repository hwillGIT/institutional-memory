# API reference

The partition log is authoritative. Python APIs operate on trusted local data; the CLI wraps those APIs without a server or an authentication boundary. This reference maps the callable surface and the data crossing it. Detailed parameter, error, and side-effect contracts live in the linked source docstrings.

## Runtime and configuration

Python 3.11 or later and POSIX `fcntl` are required for the aggregation. Linux, macOS, and WSL are supported; native Windows seats can hold plain files for sync. [pyproject.toml](../pyproject.toml) declares `kuzu==0.11.3`, `fastembed>=0.4`, and `numpy>=1.26`. Graph rebuild requires Kuzu. SQLite similarity indexing requires FTS5 support. Embedding paths can load or download the MiniLM model; embedding failures can leave text-only retrieval. The dependencies are declared package requirements even though core append/replay paths do not import them eagerly.

`im.core` captures `ROOT` and configuration at import time. Set the environment before importing it or starting the CLI. The default root is `institutional-memory-data` under the process working directory, not necessarily the checkout. An existing `$IM_ROOT/im.config.json` supplies the following keys:

| File key | Default | Environment override |
| --- | --- | --- |
| `partitions` | `["main", "global"]` | `IM_PARTITIONS`, comma-separated |
| `global_partition` | `"global"` if present in the partition list, otherwise `None` | `IM_GLOBAL_PARTITION` |
| `restricted_partitions` | `[]` | `IM_RESTRICTED_PARTITIONS`, comma-separated |
| `owner_actor` | `"owner"` | `IM_OWNER_ACTOR` |
| `aggregator` | `"aggregator"` | `IM_AGGREGATOR` |

Nonempty list overrides replace the file list; empty list environment values fall back to the file/default. Scalar overrides apply even when empty. `IM_RESTRICTED_PATTERN` replaces the restricted-content regex at import time. Configuration is not comprehensively schema-validated. Partition membership is checked, but configured names must be safe relative paths. See [_config and module constants](../im/core.py#L1) and the [configuration example](../im.config.example.json).

`bin/im` runs `python3 -m im.cli`, or the interpreter named by `IM_PYTHON`, with the checkout on `PYTHONPATH`. The installed `im` entry point calls `im.cli.main`; `python3 -m im.cli` calls the same dispatcher.

## Authority, durability, and concurrency

`OWNER_ACTOR`, event actors, and writer names are caller-supplied labels. A label match is not authentication or proof of approval. Core does not authorize binding standing, review outcomes, or vocabulary changes. The CLI accepts explicit `--standing binding` regardless of actor. Seed ingestion downgrades literal binding from a non-owner label; sync always constructs proposed, non-global facts. Control access to the root, seed files, configuration, and remote commands outside this library.

Only `Owner.append` holds a blocking exclusive POSIX advisory lock for a partition. It reads the log, assigns sequence numbers, prepares events, writes, flushes, and fsyncs the segment before returning. Cooperating appends share that order. Readers, projection rebuilds, backup, restore, redaction, and remote sync do not share the lock. They provide neither a consistent snapshot nor a distributed transaction.

All new events pass the gate before prepared log events are written. A gate refusal writes no prepared events, but can write rejection metadata and mutate a shared fact payload during preparation. Serialization, write, or fsync failure can leave part of a batch on disk. Replay does not validate batch completeness. The segment is fsynced, not its parent directory. A successful append survives any later projection, digest, or transport failure.

Record length and SHA-256 checksum checks detect some corruption. They are not signatures or cryptographic authenticity. `read_records` checks compact sorted-key payload bytes, skips damaged lines, and returns diagnostics. Append refuses a damaged log. Brief still returns literal `COMPLETE` and omits damage diagnostics, so use replay or health to inspect damage separately.

Briefs are advisory pulls. `trigger` is echoed metadata, not a selector, scheduler, or automatic send/approval gate. Historical date arguments test date bounds against fully folded current state; they do not undo later decisions or reconstruct a historical snapshot.

Owner-ordered physical redaction is the explicit history-rewriting exception. It checks a local label, rewrites matching fact-ID payloads into tombstones, and then rebuilds projections. It has no append lock, atomic swap, or rollback. Backups, external copies, other references, and underlying filesystem blocks are not scrubbed.

## `im.core`: storage and replay

Source: [core.py](../im/core.py). No API in this module starts a service.

| Signature | Inputs, output, and important contract |
| --- | --- |
| `now_iso()` | Returns a local timezone-aware ISO timestamp to the second. |
| `pdir(partition)` | Returns a configured partition's `Path`; creates nothing. Unknown membership raises `ValueError`. |
| `ensure_layout()` | Returns `None`; creates missing partition log/graph/similarity/rendered directories and root ops/backup directories. Filesystem failure can leave partial layout. |
| `segment_path(partition, when=None)` | Returns the daily `YYYY-MM-DD.001.jsonl` path without creating the file. If `when` is omitted, `None`, or empty, uses today's local date. `False` and zero also select this default. Segment files do not rotate based on size. |
| `read_records(partition)` | Returns `(records, damaged)`; valid payloads sort by payload sequence. Missing logs return empty lists. Length/checksum failures produce one-based line diagnostics. Sequence continuity, schema, and batch completeness are unchecked. |
| `term_registry(records)` | Returns a fresh minimal registry in supplied event order; does not sort or write. Fact terms and vocabulary changes are folded. |
| `canonical_predicates(records=None, terms=None)` | Returns a new seed-plus-canonical-predicate set. A supplied registry, even empty, takes precedence. Canonical entity terms do not expand the set; seed predicates cannot be removed by demotion. |
| `gate(partition, event, terms=None)` | Returns the first refusal string or `None`. Checks provenance, content patterns, required fact fields, controlled vocabulary, and a pre-envelope JSON size bound. Writes nothing and does not validate identity, standing, dates, or event type. |
| `Owner()` | Stateless local appender; construction holds no lock. |
| `Owner.__enter__(self)` | Returns the instance; acquires no resources or persistent lock. |
| `Owner.__exit__(self, *a)` | Returns `None`; ignores standard exception arguments and does not suppress exceptions. Each append owns its resources independently. |
| `Owner.append(self, partition, events, writer=None)` | Takes a sized iterable of event dicts and returns one acknowledgement per input in order. If writer is omitted, `None`, `False`, zero, or empty, uses `AGGREGATOR`. Existing request IDs deduplicate within a partition; new IDs repeated inside one batch do not. New fact IDs can mutate the caller's nested payload. |
| `replay(partition)` | Returns the state shape below from valid log events without reading projections or writing files. Retains ended/rejected history. Missing targets are ignored; reused fact IDs overwrite earlier map entries. Some nested returned objects share records. |
| `in_force(fact, on=None)` | Returns a boolean using lexical date comparisons. Effective/expiry bounds are inclusive; end date is exclusive. Does not check standing or whether the fact existed on that date. |
| `gap_list(state, on=None)` | Returns shallow copies of in-force binding `PROHIBITED`/`REQUIRES_APPROVAL` facts mentioning noncanonical terms, with `provisional_terms`. No context/global filter is applied here. |

See [reading contracts](../im/core.py#L148), [gate and append contracts](../im/core.py#L253), and [replay and eligibility contracts](../im/core.py#L434). Private `_config()`, `_checksum(payload_bytes)`, and `_fold_term_event(terms, event)` support these APIs; their docstrings explain configuration, hashing, and in-place registry folding. They are implementation helpers, not independent application entry points.

### Event and acknowledgement shapes

An unsequenced fact event can be supplied as follows:

```json
{
  "type": "Fact",
  "actor": "owner",
  "request_id": "fictional-handoff-1",
  "provenance": {"source": "fictional planning note, date unknown"},
  "payload": {
    "subject": "release-notes",
    "predicate": "OWNED_BY",
    "object": "duty-lead",
    "text": "The duty lead owns the release notes.",
    "standing": "proposed",
    "terms": ["release-notes", "duty-lead"]
  }
}
```

`Owner.append` assigns partition, writer, batch metadata, sequence, event ID, and a default fact ID. It creates a request ID if the supplied ID is missing, `None`, `False`, zero, or empty. Recorded time and schema version default only when absent. Source is required for every event. Fact subject, object, predicate, and plain text must pass the gate. The controlled event-type set is in [core constants](../im/core.py#L75); acceptance of an event type does not imply a special replay handler or full payload validation.

New and duplicate acknowledgements differ:

```json
[{"request_id":"fictional-handoff-1","seq":1,"event_id":"main:1","fact_id":"main-f1"}]
```

```json
[{"request_id":"fictional-handoff-1","seq":1,"duplicate":true}]
```

New acknowledgements have `fact_id: null` when the event payload has no `fact_id`; a supplied payload ID is returned regardless of event type. A duplicate acknowledges the previously recorded request without comparing or gating replacement content. Keep stable IDs per intended request and do not reuse them for unrelated content.

Stored JSON Lines use an envelope `{seq, len, checksum, payload}`. `payload` is the sequenced event, and itself contains a type-specific `payload`. The checksum and byte length cover compact sorted-key JSON of the sequenced event, not the whole envelope.

### Replay state

`replay` returns `partition`, `records`, `damaged`, `facts`, `terms`, `canonical_predicates`, `scopes`, `activities`, `checkpoints`, `contradictions`, and `head_seq`. Facts are keyed by fact ID; terms and scopes by name. `head_seq` is the final valid record's sequence, or zero. Damage entries have `segment`, one-based `line`, and `error`.

Fact entries retain payload fields and add event ID, sequence/version, actor, writer, provenance, partition, tags, standing, `ended_by`, and `successor`. Supersede/retire add end metadata. Reviews use supplied standing; confirms add confirmation dates. Term entries include first date/sequence, distinct recording-date `sessions`, status/kind/scope, and vocabulary rollback metadata. See [replay's docstring](../im/core.py#L434) for each fold and sharing limit.

## `im.core`: projections and retrieval

| Signature | Output and operational contract |
| --- | --- |
| `rebuild_similarity(partition, embed=True)` | Returns `{facts, vectors, head_seq}`. Unlinks the existing SQLite projection and indexes all replayed facts, including ended/rejected ones. Embedding exceptions become truncated metadata and text indexing continues. SQLite failures outside that handler propagate. |
| `rebuild_graph(partition)` | Returns `{facts, entities, head_seq}`. Removes matching old graph files before importing Kuzu. Builds all fact/entity nodes and present successor edges; failure can leave no graph or a partial graph. |
| `rebuild_all(partition)` | Returns `{graph, similarity}` from sequential independent rebuilds. Graph failure prevents similarity work; similarity failure leaves the new graph. Heads can differ under concurrent appends. |
| `search(partition, query, limit=10)` | Returns ranked fact dicts with `fact_id`, subject/predicate/object/text, standing, end/successor metadata, and a rounded score. Searches only that partition. `limit` is a Python slice bound, including zero/negative semantics. |
| `brief(partition, context, trigger="task_start", on=None)` | Returns the brief shape below. Exact binding selection is uncapped and independent of similarity. Includes globally flagged facts from a distinct configured global partition. No execution workflow is enforced. |

Detailed contracts: [projection replacement](../im/core.py#L581), [search scoring](../im/core.py#L720), and [brief selection](../im/core.py#L797).

Search combines available scores: up to 50 OR-matched FTS rows contribute `1.0` each, normalized vector cosine scores at least `0.25` are added, and replay substring matches always contribute `0.1` per query token longer than two characters. FTS errors and embedding-path exceptions are ignored. Store head freshness is not checked. Ended, future, expired, rejected, and proposed facts can all appear in search. Scores are retrieval hints, not authority.

Brief returns `partition`, `trigger`, `context`, `date`, literal `status: "COMPLETE"`, partition-keyed `head_seq`, and these lists:

| List | Meaning |
| --- | --- |
| `binding` | All eligible binding facts, ordered by predicate class then context overlap. |
| `in_the_gap` | Binding prohibitions/approval rules using noncanonical terms. |
| `takes_effect_later` | Future-effective binding facts; selected before other end/expiry checks. |
| `awaiting_owner` | In-force nonbinding/nonrejected prohibitions and approval rules. |
| `verify_live` | Binding facts older than their freshness threshold when class and observed date are supplied. Thresholds are 1 day for device and 30 for project/other/unknown classes. |
| `nearby` | Destination-partition search tail, excluding binding IDs and facts marked as ended by a nonempty `ended_by`; standing and effective/expiry eligibility are not checked. |
| `derived` | Always empty in the current implementation. |

Binding, later, awaiting-owner, and verify-live entries include fact ID, subject/predicate/object/text, standing, partition, provenance, actor, and stated/effective/expiry dates. Gap entries contain only `fact_id`, subject/predicate/object/text, partition, and `provisional_terms`; nearby entries use the search shape. `COMPLETE` is not a health or authenticity verdict.

## `im.core`: backup, restore, and redaction

| Signature | Output and failure boundary |
| --- | --- |
| `backup(dest=None)` | Returns `{backup, manifest}`. Archives configured partition log JSON Lines and `manifest.json`, not configuration, rejection files, or projections. Manifest contains creation time and per-partition valid head/count/damage diagnostics. Existing destination archives can be overwritten; writes and manifest reads are unlocked. |
| `restore(archive, target)` | Extracts with tarfile's data filter, then returns configured-partition nonblank line counts after checksum assertions. Extraction precedes validation and is not rolled back. Does not check lengths, schema, continuity, manifest agreement, or unconfigured logs; does not switch root or rebuild projections. Assertions can be disabled. |
| `redact(partition, fact_id, reason, ordered_by)` | After direct log rewrites and successful rebuilds, returns `{fact_id, content_hash, reason}`. Requires a fact in replay and an owner-label match. Reason is retained without gate validation. A later rebuild failure leaves rewritten history in place. |

See [backup/restore contracts](../im/core.py#L891) and [redaction contract](../im/core.py#L983). Use a trusted archive and an empty restore target. Keep configuration separately, select the restored root in a new process, and rebuild each required partition explicitly. Coordinate writers before backup or redaction; remove unwanted copies separately.

## `im.cli`: dispatcher and fact builder

Source: [cli.py](../im/cli.py).

| Signature | Contract |
| --- | --- |
| `fact_event(args, standing=None)` | Returns an unsequenced Fact event without validating, persisting, or mutating the namespace. Requires all namespace attributes listed in its docstring. Splits/strips comma-separated tags/terms; copies dates unparsed. Default standing is binding only when actor and writer match configured owner/aggregator. A non-`None` override is copied verbatim. |
| `main(argv=None)` | Parses arguments excluding executable name; `None` reads process argv. Returns `None`, printing results. All commands emit JSON except digest, which emits Markdown. Exceptions generally propagate; there is no uniform error-JSON contract. |

See [builder contract](../im/cli.py#L29), [dispatcher contract](../im/cli.py#L75), and [parser](../im/cli.py#L182). The nested `P(name, **kw)` registers partition-scoped subparsers; it is not a separately callable public API.

### CLI commands

Every command below marked partition-scoped requires `--partition` from the configured choices. Use `bin/im COMMAND --help` for the full option list.

| Command | Required options besides partition | Output / side effects |
| --- | --- | --- |
| `init` | None; not partition-scoped | `{partitions, root}`; creates layout. |
| `health` | None; not partition-scoped | Partition-keyed `{head_seq, facts, activities, damaged, gap, canonical_predicates}`; no repair or projection-health check. |
| `record-activity` | `--title --text --source` | Append acknowledgements, then rebuild. `--type` defaults to Action. |
| `record-fact` | `--subject --predicate --object --text --source` | Append acknowledgements, then rebuild. Optional actor/writer/standing, extraction, date, freshness, tags/terms, global flag, and request ID. |
| `supersede` | `--fact-id --text --source` | Replacement Fact plus Supersede in one append call, then rebuild. Optional object/actor/writer; parsed request ID is unused. |
| `retire` | `--fact-id --source` | Append acknowledgement, then rebuild; missing target is not rejected. |
| `brief` | `--context` | Brief JSON; optional `--trigger` and `--date`. |
| `search` | `--query` | Search JSON; optional integer `--limit` defaults to 10. |
| `checkpoint` | `--text` | ContextChange acknowledgement; optional source; no rebuild. |
| `ingest-file` | `--file` | Artifact acknowledgement containing name/hash/byte-count metadata, not file content; optional source; no rebuild. |
| `promote` | `--term` | VocabularyChange acknowledgement, then rebuild. Optional `--to`, `--kind`, `--source`, `--rollback-of`; bypasses weekly eligibility thresholds. |
| `weekly-review` | None besides partition | `{moves, deferred, fast_track, digest}`; optional `--adversarial-pass`; separate move appends and review-file writes, no projection rebuild. |
| `digest` | None besides partition | Fresh Markdown on stdout; no saved digest or append. |
| `rebuild` | None besides partition | `{graph, similarity}`; destructive sequential replacement. |
| `export-projection` | None besides partition | `{file, rows, note}`; overwrites rendered JSON Lines, not an external Neo4j store. Includes all replayed facts, except unflagged facts in the global partition. Missing rendered directory can fail. |
| `redact` | `--fact-id --reason --ordered-by` | Redaction result after rewrite/rebuild. |
| `ingest-seed` | `--file`; not partition-scoped | Seed summary; individual appends, no rebuild. |
| `backup` | None; not partition-scoped | Backup result. |
| `restore` | `--archive --target`; not partition-scoped | Restored line counts; no rebuild/root switch. |
| `verify` | None; not partition-scoped | Verification result; stateful probes, not a read-only check. |

Append commands can print a durable acknowledgement before rebuild fails. Supersede copies subject, predicate, terms, and global flag, but resets date/freshness/tag metadata and recomputes standing. Its successor ID is derived from an unlocked replay head; concurrent appenders can make it stale or colliding. Retire and supersede do not require an in-force target.

Argparse help exits `0`; invalid/missing arguments exit `2`. A missing supersede target raises `SystemExit` with a message. Gate refusals raise `ValueError`; damaged append logs raise `RuntimeError`. File, JSON, database, archive, and unavailable-dependency errors can propagate. `verify` can return normally even when recorded checks fail: inspect `passed == total` and individual results.

## `im.seed`: incremental seed ingestion

Source and complete field contract: [seed.py](../im/seed.py#L17).

`load_seed(path)` reads a JSON Lines file in full, skips blank lines, and appends accepted facts one at a time. Required keys are `partition`, `subject`, `predicate`, `object`, `text`, and `source`. Optional keys are actor, standing, stated_at, global, tags, terms, and request_id; other keys are ignored. Absent actor defaults to owner, absent standing to proposed. If terms are missing, `None`, `False`, zero, or empty, the subject is used instead. Dates pass through unparsed. For global, `None`, `False`, zero, and empty values mean false; other values mean true, including the string `"false"`.

Returns `{"ingested": {partition: new_count}, "refused": [{"line": one_based_number, "reason": text}]}`. Unknown partitions and preliminary gate refusals are collected. Duplicates are omitted from both counts and refusals. Missing keys, invalid JSON, and append-time exceptions can abort with no partial summary while earlier appends remain durable.

Absent request IDs hash the original decoded line, without its line ending; whitespace and key order affect identity. Explicit IDs deduplicate by partition, not content. Initial gate refusals are returned without rejection-log writes; append-time refusals can log rejection metadata. No projection rebuild occurs.

## `im.promotion`: lifecycle and digests

Source: [promotion.py](../im/promotion.py).

| Signature | Contract |
| --- | --- |
| `candidates(partition, today=None)` | Read-only `{tier1, tier2, fast_track}` term-name lists. Tier 1 requires provisional status, at least three distinct fact-recording dates, and earliest date age at least 14 days. Tier 2 requires active status and first registry date age at least 182 days, not time spent active. Fast-track is a sorted suggestion list and can overlap either tier. |
| `weekly_review(partition, adversarial_pass=False, today=None)` | Selects candidates once, appends each permitted move separately, then writes dated digest and review queue. Returns moves/deferred/fast-track/path. When enabled, `adversarial_pass` signals the caller's assertion that Tier 2 review passed; the code does not verify review evidence. Fast-track listing does not promote. |
| `digest(partition, moves=None, deferred=None, fast_track=None)` | Returns read-only Markdown with trailing newline. Lists supplied move/deferral summaries and current replay health/gap. Ten decision slots prioritize proposed facts, then contradictions, then supplied suggestions; no global age sort is performed. |

`today` controls age comparisons, review provenance, and digest filename, not actual append timestamps, log segment dates, gap effective-date checks, or the digest heading. `_days(a, b)` is a private signed ISO-date difference helper. The nested move helper is internal to weekly review.

Weekly moves retain registry kind, use literal local actor `lifecycle-engine` and writer `owner`, and record rollback IDs with 7/14-day windows. Neither review evidence nor rollback windows are enforced. No schedule is created. Earlier moves survive a later append/digest/queue failure; no whole-review lock or projection rebuild exists. See [candidate](../im/promotion.py#L28), [review](../im/promotion.py#L72), and [digest](../im/promotion.py#L169) docstrings.

## `im.verify`: stateful checks

Source: [verify.py](../im/verify.py).

`check(name, fn, results)` calls a zero-argument probe and appends `{check, pass, evidence}` to the supplied list. Successful evidence is preserved. Ordinary exceptions produce failed evidence truncated to 400 characters and do not stop later checks; `BaseException` interruptions propagate. Probe writes are not undone.

`run()` returns `{passed, total, results}` for nine checks, or ten with restricted partitions. It can persist gate rejection metadata, append a fixed-ID action, retain a backup, and replace live projections. Restore/redaction probes use temporary directories. Use a writable disposable root, quiesce other writers, and run without Python optimization because assertions supply pass criteria. Empty logs and zero search hits can pass several probes. This is not proof of search quality, authorization, or crash safety. See [helper](../im/verify.py#L29) and [suite](../im/verify.py#L57) contracts; nested probes are documented there rather than exposed as separate APIs.

## `bin/sync-seats.py`: remote outboxes

This standalone script is run as `python3 bin/sync-seats.py`; its functions are not imported by the package entry point. Source: [sync-seats.py](../bin/sync-seats.py). Operational guide: [SYNC.md](../SYNC.md).

| Signature | Contract |
| --- | --- |
| `load_config()` | Decodes `IM_SYNC_CONFIG` or checkout `sync.config.json`; missing file raises SystemExit. No schema validation. |
| `run(cmd, timeout=300)` | Runs an argument vector without a local shell; returns CompletedProcess with captured text. Nonzero status is returned; startup/timeout exceptions propagate. |
| `ssh(machine, command, timeout=120)` | Adds a remote shell command to configured SSH arguments. Transport template controls authentication; paths/commands must be trusted. |
| `pull_outboxes(config, owner, errors)` | Returns `(ingested, refused, duplicates, per_machine)` while appending facts individually. Collects transport/marker errors in the mutable errors list. Remote refusal storage and whole-outbox deletion happen afterward and can fail without undoing appends. |
| `redistribute(config, errors)` | Archives available docs and configured logs, extracts into seat/optional backup targets, and returns successful machine names. Matching files overwrite; unrelated files remain. No checksummed or atomic remote-log merge. |
| `main()` | Prints `{ingested_from_seats, refused, duplicates, per_machine, redistributed_to, errors}`. Returns 1 for accumulated errors, otherwise 0; refused-only runs return 0. Uncaught helper exceptions abort without a final report. |

Machines require name, remote_home, ssh_command, and put_command for distribution; optional seats map labels to home-relative directories, and backup_dir adds a target. Docs/docs_dir select archive documentation. Put-command arguments substitute `{src}` and `{dst}`. See the [fictional config template](../sync.config.example.json).

Outbox lines require partition and text; optional actor/source/subject/predicate/object/stated_at supply metadata. Incoming standing, request IDs, and global flags are ignored. Stable request IDs derive from machine, seat, partition, and text; metadata-only edits do not create a new request. Per-machine counts contain ingested/refused/duplicates. Error records contain machine, stage, error, and seat for pull/cleanup stages.

The remote read/delete interval and overlapping sync runs need external coordination; a concurrent outbox writer can lose newly added lines. Pull markers do not establish that `cat` succeeded. Distribution checks only limited TAXONOMY.md presence markers, not content equality or log integrity. Collected pull errors do not prevent redistribution. No graph, similarity, or rendered projections are rebuilt or distributed.

## Runnable fictional examples

Run from the checkout. These examples use disposable data and do not contact remote machines. The CLI example needs only the core paths; graph rebuild commands elsewhere require the installed dependencies.

### Seed, brief, search, and restore

```sh
set -eu
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
export IM_ROOT="$work/data"
export IM_PARTITIONS="main,global" IM_GLOBAL_PARTITION="global"
export IM_OWNER_ACTOR="owner" IM_AGGREGATOR="aggregator"
export IM_RESTRICTED_PARTITIONS=""
cat > "$work/seed.jsonl" <<'JSONL'
{"partition":"main","subject":"release-notes","predicate":"OWNED_BY","object":"duty-lead","text":"The duty lead owns the release notes.","source":"fictional planning note, date unknown","standing":"proposed","request_id":"fictional-notes-1"}
{"partition":"global","subject":"public-copy","predicate":"REQUIRES_APPROVAL","object":"duty-lead","text":"The duty lead must approve public copy before sending.","source":"fictional owner ruling, date unknown","actor":"owner","standing":"binding","global":true,"request_id":"fictional-rule-1"}
JSONL
bin/im init
bin/im ingest-seed --file "$work/seed.jsonl"
bin/im ingest-seed --file "$work/seed.jsonl"  # Exact retries add no facts.
bin/im brief --partition main --trigger send_or_draft --context "release notes"
bin/im search --partition main --query "release notes owner"
bin/im backup > "$work/backup.json"
archive="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["backup"])' "$work/backup.json")"
bin/im restore --archive "$archive" --target "$work/restored"
# The archive omits configuration; environment above preserves these choices.
IM_ROOT="$work/restored" bin/im health
# To use projections, explicitly run rebuild per partition with dependencies installed.
```

The first seed result is `{"ingested":{"main":1,"global":1},"refused":[]}`; the retry has empty ingested/refused containers. The global rule enters main's binding list. The proposed ownership fact can be nearby/searchable but does not become binding. Restore returns `{"main":1,"global":1}` and does not rebuild stores. The trigger label does not send anything.

### Direct append and retry

Run in a fresh Python process so temporary configuration is resolved before importing core:

```python
import os
import tempfile

with tempfile.TemporaryDirectory() as root:
    os.environ.update(
        IM_ROOT=root, IM_PARTITIONS="main,global",
        IM_GLOBAL_PARTITION="global", IM_OWNER_ACTOR="owner",
        IM_AGGREGATOR="aggregator", IM_RESTRICTED_PARTITIONS="",
    )
    from im.core import Owner, replay, rebuild_similarity, search

    event = {
        "type": "Fact", "actor": "agent-one",
        "request_id": "fictional-direct-1",
        "provenance": {"source": "fictional handoff, date unknown"},
        "payload": {
            "subject": "release-notes", "predicate": "STATUS_IS",
            "object": "draft", "text": "The release notes are a draft.",
            "standing": "proposed",
        },
    }
    first = Owner().append("main", [event])
    retry = Owner().append("main", [event])
    assert first[0]["fact_id"] == "main-f1"
    assert retry == [{"request_id": "fictional-direct-1", "seq": 1,
                      "duplicate": True}]
    assert replay("main")["head_seq"] == 1
    projection = rebuild_similarity("main", embed=False)
    assert projection == {"facts": 1, "vectors": 0, "head_seq": 1}
    assert search("main", "release notes")[0]["standing"] == "proposed"
    print(first, retry)
```

`event["payload"]` gains its default fact ID because append copies only the top-level event. The retry checks the on-disk request identity. `embed=False` builds text indexing without creating vectors. Search still attempts its optional embedding path when a projection exists; unavailable embedding libraries are handled by its fallback.

## Documentation maintenance

Follow the [documentation standard](DOCUMENTATION.md) when changing these contracts. Link to source for detailed behavior, update tests alongside a behavior change, and keep intended policies distinct from implemented enforcement. The [contributor guide](../CONTRIBUTING.md) records the validation and privacy checklist.
