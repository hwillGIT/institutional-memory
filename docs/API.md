# API guide

The library saves statements and changes in a log. It reads the log to build the current state of each project. The search database and relationship graph are copies built from that log. You can replace these copies without changing the log.

The Python functions and command-line interface (CLI) use local files. They do not start a server. Use them only with trusted data and controlled file access. The source links give more detail about each function.

## Understand statements and their labels (all modules)

A **fact** is a recorded statement. A **partition** is a separate project data area. The global partition can contain statements shared with other projects.

An **actor** names the person or agent associated with a record. A **writer** names the process that submits the record. The configuration gives names to the owner and the process that collects records. The library compares these names.

The **standing** field says how the system treats a fact. The usual labels are:

| Stored label | Meaning |
| --- | --- |
| `binding` | Rule to follow. The brief lists applicable facts with this label. |
| `proposed` | Suggestion, not a rule to follow. |
| `rejected` | Excluded from the brief's rule lists. The statement remains in history and is still searchable. |

The guide uses plain descriptions where possible. The API needs these exact field names:

| Field or code name | Meaning |
| --- | --- |
| `subject` | The person or thing that the statement is about. |
| `predicate` | The relationship, such as `OWNED_BY`. |
| `object` | The person, thing, or value at the other end of the relationship. |
| `text` | The statement in ordinary words. |
| `provenance`, `source` | Where the statement came from. The `provenance` object contains a `source` description and can contain dates. |
| `OWNER_ACTOR`, `AGGREGATOR` | The configured owner label and the label for the process that collects records. |
| `terms` | Vocabulary names used in the statement. |
| `canonical` | The fully accepted vocabulary status. Only a canonical term marked as a relationship adds a permitted relationship name. |
| `event`, `payload` | An event records a statement, activity, or change. Its `payload` contains the details for that type of event. |
| `request_id` | An identifier for a request and its retries. |
| `event_id`, `fact_id` | Identifiers for a saved event and a statement. |
| `seq`, `head_seq` | An event's sequence number and the last valid record's sequence number. |
| `projection` | A replaceable database or file built from the log. Examples are the search index and relationship graph. |
| `replay` | Reading valid events in order and applying their changes to build the current state. |
| `gate` | The content and vocabulary checks before an event is saved. |
| `acknowledgement` | A result that describes a saved event or a request already saved. |
| `None` | Python's no-value marker. A function that returns `None` has no return value. JSON writes this marker as `null`. |

Dates have different purposes:

| Field | Meaning |
| --- | --- |
| `stated_at` | When the statement was made. |
| `effective_at` | When the statement starts to apply. |
| `expires_at` | The last date on which the statement applies. |
| `observed_at` | The observation date used to decide whether a fresh check is needed. |
| `ended_at` | The date on which a later event ended the statement. |
| `ended_by` | The identifier of that later event. |
| `successor` | The identifier of the replacement statement. |

## Set up Python and the data location (im.core, im.cli)

Use Python 3.11 or later. Aggregation needs POSIX `fcntl` file locking. Linux, macOS, and WSL are supported. Native Windows seats can hold plain files for synchronization. They cannot run this aggregation code natively.

[pyproject.toml](../pyproject.toml) declares `kuzu==0.11.3`, `fastembed>=0.4`, and `numpy>=1.26`. A graph rebuild requires Kuzu. SQLite text indexing requires FTS5, SQLite's full-text search feature.

Embeddings represent text as numerical vectors for similarity search. These operations can load or download the MiniLM model. If embedding work fails, text-only search can remain available. The packages are declared requirements. Core append and replay operations do not load them immediately.

Set the environment before you import `im.core` or start the CLI. The module reads `ROOT` and configuration when it is first imported. Later environment changes do not refresh them.

The default root is `institutional-memory-data` under the process's working directory. This can differ from the checkout directory. An existing `$IM_ROOT/im.config.json` supplies these settings:

| File key | Default | Environment override |
| --- | --- | --- |
| `partitions` | `["main", "global"]` | `IM_PARTITIONS`, comma-separated |
| `global_partition` | `"global"` if present in the partition list, otherwise `None` | `IM_GLOBAL_PARTITION` |
| `restricted_partitions` | `[]` | `IM_RESTRICTED_PARTITIONS`, comma-separated |
| `owner_actor` | `"owner"` | `IM_OWNER_ACTOR` |
| `aggregator` | `"aggregator"` | `IM_AGGREGATOR` |

A nonempty environment string for a list replaces the file list. The code removes spaces around entries and removes blank entries. An empty environment string uses the file setting or default. A string of only commas or spaces can produce an empty list. Overrides for single values apply even when the environment value is empty.

`IM_RESTRICTED_PATTERN` replaces the pattern for restricted content at import time. The configuration does not receive a full check of types and values. A requested partition must be in the configured list. Configure safe relative names; the library does not examine path safety. See [_config and module constants](../im/core.py#L1) and the [configuration example](../im.config.example.json).

`bin/im` runs `python3 -m im.cli`. If you set `IM_PYTHON`, it uses that interpreter instead. It adds the checkout to `PYTHONPATH` so Python can find the package. The installed `im` command and `python3 -m im.cli` both call `im.cli.main`.

## Control access and understand failures (im.core, im.cli)

### Keep access under your control

The library does not decide who can assign a rule label, record a review outcome, or change vocabulary. The CLI accepts explicit `--standing binding` for any actor. A source description identifies the stated origin of a record; it does not prove the statement or its approval.

Seed loading changes a literal `binding` label to `proposed` if the actor does not match the configured owner. Sync creates suggestions with `global` set to false. These are label rules, not identity checks. Control access to the data root, seed files, configuration, and remote commands outside the library.

### Coordinate operations on shared files

Only `Owner.append` takes the partition's blocking, exclusive POSIX advisory lock. Appends that use the same lock wait their turn. The lock covers the log read, sequence assignment, event preparation, and write.

Before returning, append flushes Python's file buffer and calls `fsync`. This asks the operating system to save the segment. It does not sync the segment's parent directory. It releases the lock when the call ends, including after an exception.

Readers, rebuilds, backup, restore, redaction, and remote sync do not use this lock. A reader can see an incomplete line during a write. Different reads can cover different moments. The lock is not a distributed lock. Operations across machines are not saved as one all-or-nothing change.

Stop or coordinate other writers when you need a stable copy of the data.

### Know what remains after a failed append

Append prepares all new events before writing any of them to the log. An earlier vocabulary change in a batch affects later fact checks. If the gate refuses an event, no prepared event from that batch is saved.

Preparation can still add a generated fact ID to the caller's nested fact dictionary. A refusal can also write a time, reason, and event hash to `rejects.jsonl`. That file is not synced by append.

A JSON conversion, write, or `fsync` failure can leave part of the batch in the log. Replay does not examine whether the complete batch arrived. These steps do not guarantee that a crash leaves the whole batch or none of it.

After append succeeds, a later database rebuild, digest write, or transfer failure does not remove the saved events.

### Use replay or health to find damage

Record byte lengths and SHA-256 checksums detect some damage. They are not signatures or proof of who wrote the record. `read_records` skips damaged lines and returns damage descriptions. Append refuses to add records to a damaged log.

A brief returns `status: "COMPLETE"` even if replay finds damage. The brief does not include damage descriptions. Use replay or `health` for that information.
This status does not guarantee a healthy log or a complete brief.

### Use a brief as information for a task

A brief does not send anything, grant approval, or enforce a task step. Its `trigger` field repeats the supplied label. The label does not change selection, create a schedule, or start a send or approval action.

A historical date tests date limits against the current state. The state still includes later reviews and replacements. It is not a reconstruction of the records as they existed on that date.

### Allow for incomplete file replacement

Rebuilds delete the old database before the new database is complete. A failure can leave a missing or partial database. The code does not restore the old version. The log remains available for another rebuild.

Physical redaction is the exception to preserving log history. It replaces matching statement content with removal records called tombstones. It writes directly to the log files, then rebuilds the databases. A failure can leave some files rewritten and others untouched. It does not restore the earlier content.

Redaction does not erase backups, external copies, other references, or old data in filesystem blocks. Remove unwanted copies separately.

## Save events and read current state (im.core)

Source: [core.py](../im/core.py). No function in this module starts a service.

A term registry is a dictionary of vocabulary names and their statuses. A shallow copy copies the outer dictionary only. Its nested lists or dictionaries can remain shared.

| Signature | Purpose and result |
| --- | --- |
| `now_iso()` | Returns the local timestamp to the second in ISO format, including the time-zone offset. |
| `pdir(partition)` | Returns the configured partition's Python `Path`. It creates nothing. An unknown partition raises `ValueError`. |
| `ensure_layout()` | Creates missing directories for every partition and the root. It has no return value (`None`). A filesystem failure can leave only some directories created. |
| `segment_path(partition, when=None)` | Returns the daily `YYYY-MM-DD.001.jsonl` path. It does not create the file. If no date is provided, it uses today's local date. Files do not rotate based on size. |
| `read_records(partition)` | Returns `(records, damaged)`. The first list contains valid event details sorted by sequence. The second list describes damaged lines. Missing logs return two empty lists. |
| `term_registry(records)` | Returns a new minimal vocabulary registry in the supplied event order. It applies fact terms and vocabulary changes. It does not sort, write files, or edit supplied records. |
| `canonical_predicates(records=None, terms=None)` | Returns a new set of built-in relationships and canonical registry terms marked as relationships. A supplied registry takes precedence over records, even if empty. |
| `gate(partition, event, terms=None)` | Returns the first refusal reason as a string. If the checks pass, it has no return value (`None`). It writes nothing. The checks are described below. |
| `Owner()` | Creates a local appender. The instance holds no lock between calls. |
| `Owner.__enter__(self)` | Returns the instance. Entering the context acquires no resources or continuing lock. |
| `Owner.__exit__(self, *a)` | Has no return value (`None`). It ignores the usual exception arguments and does not hide exceptions. Each append opens and closes its own resources. |
| `Owner.append(self, partition, events, writer=None)` | Saves new events and returns one acknowledgement per input, in order. `events` must be an iterable of dictionaries that supports `len()`. It uses the configured aggregator if no writer is provided. |
| `replay(partition)` | Returns the current-state dictionary described below. It reads valid log events, not rebuilt databases. It does not write files. |
| `in_force(fact, on=None)` | Returns `True` or `False` from the statement's date limits. It does not use the rule/suggestion/rejection label. If no date is provided, it uses today's local date. |
| `gap_list(state, on=None)` | Returns shallow copies of applicable prohibition or approval rules that mention terms not marked canonical. Each copy adds `provisional_terms`, the list of those terms. |

`ensure_layout` creates log, graph, similarity, and rendered directories for each partition. It also creates root ops and backup directories. Existing contents remain.

For `segment_path`, a supplied date must provide `isoformat()`. For `segment_path` and `in_force`, `None`, `False`, zero, or an empty value also selects today's local date.

`read_records` ignores blank lines. Invalid JSON and length/checksum failures produce damage entries with line numbers starting at 1. The function does not examine sequence continuity or uniqueness, the outer sequence number, full record structure, or batch completeness. A valid checksum does not prevent later errors if the event fields have incompatible types or omit a required sequence number.

Canonical entity terms do not add relationships. Lowering a built-in relationship's vocabulary status cannot remove it from the permitted set.

### Prepare events for append

Each event needs a permitted type, source information, and details for that type. Fact details must be mutable dictionaries. An empty batch returns `[]`, but append still creates the layout and examines the log.

A supplied `request_id` enables retry matching against this partition's existing log. Append reports a repeat without comparing or gating its replacement content. New IDs repeated inside one batch are not matched against each other.

Append copies the outer event dictionary only. A generated fact ID can therefore change the caller's shared nested dictionary. The failure effects are described in the access and failures section.

If `writer` is `None`, `False`, zero, or empty, append uses `AGGREGATOR`. The writer label does not restrict who can call append or choose a rule label.

### Understand the content checks

The gate requires nonempty source information. Facts need a permitted relationship, a nonempty subject and object, and nonempty ordinary text. It examines credential patterns. In restricted partitions, it also examines the configured restricted-content pattern. Patterns cannot detect every secret or sensitive statement.

Vocabulary changes must use permitted status and kind values when those fields have nonempty values. A relationship term must have the required uppercase-and-underscore name format.

The gate refuses a JSON representation larger than 65,536 bytes. It uses `json.dumps` with `default=str`. The size is measured before append adds sequence and fact identifiers. It is not an exact limit on the final stored record.

The gate does not validate identity, the rule/suggestion/rejection label, dates, or event type. Append also requires an allowed event type. A separate gate call can read the registry for a relationship outside the built-in set. That read ignores damaged lines. Append instead refuses a damaged log.

### Interpret date limits and retained history

`in_force` compares date strings in character order without parsing them. Supply comparable ISO date strings. The effective date and expiry date are included. The end date is excluded. Empty date fields impose no limit.

The function returns false before a supplied effective date, after a supplied expiry date, or on or after a supplied end date. It does not examine `ended_by` or whether the statement had been recorded by the selected date.

`gap_list` selects only `binding` statements with relationships `PROHIBITED` or `REQUIRES_APPROVAL`. Missing, active, and provisional term entries count as not canonical. It uses a nonempty terms list, or subject and object if that list is empty. It applies no context or global-sharing filter.

Replay retains ended and rejected statements. Changes naming a missing target are ignored. Reused fact IDs replace earlier entries in the returned facts dictionary. Some nested returned values share objects with `records`; the result is not a separate deep copy.

See [reading contracts](../im/core.py#L148), [gate and append contracts](../im/core.py#L253), and [replay and eligibility contracts](../im/core.py#L434). Private `_config()`, `_checksum(payload_bytes)`, and `_fold_term_event(terms, event)` are internal helpers. They read configuration, calculate checksums, and update a supplied registry. They are not separate application entry points.

### Build an event and read the append result

You can supply a fact event before it has a sequence number:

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

`Owner.append` adds `partition` and `writer`. It also adds batch metadata (`batch_id`, `batch_size`), the sequence number, event ID, and a default fact ID. If no request ID is provided, it creates one.

Technical detail: a missing request ID, `None`, `False`, zero, or an empty value creates a new ID. Recording time (`recorded_at`) and record-format version (`schema_version`) receive defaults only when their keys are absent.

Every event needs source information. The fact fields must pass the gate. Allowed event types are listed in [core constants](../im/core.py#L75). An allowed type need not have a special replay action. Acceptance does not establish that every payload field was validated.

The first result describes a newly saved event. The second describes a request already in the log:

```json
[{"request_id":"fictional-handoff-1","seq":1,"event_id":"main:1","fact_id":"main-f1"}]
```

```json
[{"request_id":"fictional-handoff-1","seq":1,"duplicate":true}]
```

A new acknowledgement has `fact_id: null` if its event details have no fact ID. If the payload contains an ID, append returns it for any event type. A repeat reports the saved request, not a content comparison. Keep one stable ID per intended request. Do not reuse it for unrelated content.

The log uses JSON Lines, with one JSON record per line. Each stored wrapper has `{seq, len, checksum, payload}`. `len` is the event's byte length. `checksum` is its SHA-256 checksum.

The outer `payload` is the event after sequence assignment. That event has its own type-specific `payload`. Length and checksum cover the event's JSON with sorted keys and no extra spacing. They do not cover the whole wrapper.

### Read the current-state dictionary

`replay` returns these exact keys:

| Key | Contents |
| --- | --- |
| `partition` | The selected project data area's name. |
| `records` | Valid log events in sequence order. |
| `damaged` | Damage entries with `segment`, `line`, and `error`. The segment is the filename. Line numbers start at 1. |
| `facts` | Statement entries keyed by fact ID. |
| `terms` | Vocabulary entries keyed by term name. |
| `canonical_predicates` | A sorted list of permitted relationship names. |
| `scopes` | Vocabulary group entries keyed by scope name. |
| `activities`, `checkpoints` | Retained activity events and context-change events. |
| `contradictions` | Details from contradiction events. |
| `head_seq` | The final valid record's sequence number, or zero. |

Fact entries retain their payload fields. They add `event_id`, `seq`, `version`, `actor`, `writer`, `provenance`, `partition`, `tags`, and the stored treatment label. A missing label defaults to suggestion. `ended_by` and `successor` initially contain `None`.

Supersede and retire events add an end date and replacement information. They do not remove the old statement. Reviews use the supplied treatment label. Confirmations add `confirmed_at`, the event's recording date. These changes affect only statements already encountered during replay.

Term entries contain first date and sequence (`first_date`, `first_seq`), status, kind, and scope. They can also contain version and reversal metadata. The `sessions` list contains distinct fact-recording dates, not application sessions.

Scope entries contain status, members, version, and reversal metadata. Vocabulary changes use the logged values without another promotion-eligibility check. See [replay's docstring](../im/core.py#L434) for each event's effect and the limits on shared nested objects.

## Rebuild databases and find statements (im.core)

The search index stores text and optional vectors in SQLite. The graph stores statements and their related people or things in Kuzu. Both are replaceable projections built from the log.

Rebuild results use `facts` for the statement count, `vectors` for the vector count, and `entities` for distinct graph subjects and objects. Their `head_seq` identifies the replay used for that rebuild. The `graph` and `similarity` fields contain the corresponding result dictionaries. Search adds `score`, a relevance number rounded to three decimal places.

| Signature | Purpose and result |
| --- | --- |
| `rebuild_similarity(partition, embed=True)` | Replaces the SQLite search index. Returns `{facts, vectors, head_seq}`. It indexes all replayed statements, including ended and rejected ones. |
| `rebuild_graph(partition)` | Replaces the Kuzu graph. Returns `{facts, entities, head_seq}`. It builds all statement and entity nodes, including ended and rejected statements. It adds replacement links when the named replacement exists. |
| `rebuild_all(partition)` | Rebuilds the graph first, then the search index. Returns `{graph, similarity}`. Each rebuild reads the log separately. |
| `search(partition, query, limit=10)` | Returns ranked statement dictionaries. It searches only the selected partition. The limit behavior and result fields are described below. |
| `brief(partition, context, trigger="task_start", on=None)` | Returns a task brief. Its rule list has no count limit and does not depend on similarity results. It can include shared statements from a distinct configured global partition. |

The SQLite rebuild removes the existing file before creating its replacement. The graph rebuild removes matching old graph files before loading Kuzu. Graph writes use chunks of up to 1,000 rows, not one all-or-nothing save.

Embedding failures are recorded under `embedding_error`, limited to 300 characters. Text indexing continues. Vectors already inserted before a later embedding error can remain. SQLite failures outside this handler can stop the rebuild.

A graph failure prevents the search-index rebuild. A search-index failure leaves the new graph saved. Concurrent appends can give the two databases different `head_seq` values.

Detailed descriptions: [projection replacement](../im/core.py#L581), [search scoring](../im/core.py#L720), and [brief selection](../im/core.py#L797).

### Interpret search results and limits

Search returns `fact_id`, `subject`, `predicate`, `object`, `text`, `standing`, `ended_by`, `successor`, and `score` for each hit. Results descend by the score before rounding. Equal scores keep the order in which their IDs first received a score. No field identifies the scoring method.

A positive `limit` takes that many ranked IDs from the beginning. Zero takes none. A negative limit removes that many IDs from the end.

For example, `-1` takes all except the last ID. `-2` takes all except the last two IDs. If the number removed is at least the list length, the result is empty. A negative value does not mean unlimited results.

The function selects IDs before it removes any that are absent from current replay. An outdated index can therefore produce fewer results than the selected count.

### Understand the relevance score

Search combines scores from the methods that are available:

- Up to 50 full-text rows matching any query term each add `1.0`. Full-text rank orders these rows but is not itself the score.
- Normalized vector cosine similarity adds its value when at least `0.25`. This value measures the similarity of numerical text vectors.
- Each query token longer than two characters adds `0.1` if it appears within the statement's text, subject, or object. Repeated tokens count repeatedly.

Replay text matching always runs, even with a working index. This allows new statements to appear before an index rebuild.

Full-text query errors and embedding-path exceptions are ignored. Model setup can load or download files on each call. Opening or closing SQLite can still fail.

Search does not examine index freshness. Old text and vectors can affect ranking. Ended, future, expired, rejected, and suggested statements can all appear. A high score does not change a statement's treatment label.

### Read a task brief

A brief returns `partition`, `trigger`, `context`, `date`, and literal `status: "COMPLETE"`. Its `head_seq` maps each replayed partition to its last valid sequence number. If no date is provided, it uses today's local date.

Technical detail: `None`, `False`, zero, or an empty date also selects today. The date affects eligibility and freshness, not the point at which replay stops.

The brief contains these exact list keys:

| List | Meaning |
| --- | --- |
| `binding` | All applicable statements with the rule-to-follow label. Relationship class sets the first ordering priority. Context-word overlap orders statements within a class. Context does not remove rules. |
| `in_the_gap` | Applicable prohibition or approval rules that use terms not marked canonical. |
| `takes_effect_later` | Rule-labelled statements with a future effective date. Selection occurs before end and expiry checks. |
| `awaiting_owner` | Applicable prohibitions and approval requirements that are neither rule-labelled nor rejected. |
| `verify_live` | Applicable rule-labelled statements older than their freshness threshold. Both class and observed date must be supplied. The threshold is 1 day for device and 30 days for project, other, or unknown classes. |
| `nearby` | Search hits from the destination partition. It excludes IDs in the rule list and statements with a nonempty `ended_by`. It does not apply treatment-label, effective-date, or expiry-date checks. |
| `derived` | Always empty in the current implementation. |

Rule, future, awaiting-review, and fresh-check entries contain exactly `fact_id`, `subject`, `predicate`, `object`, `text`, `standing`, `partition`, `provenance`, `actor`, `stated_at`, `effective_at`, and `expires_at`.

Gap entries contain only `fact_id`, `subject`, `predicate`, `object`, `text`, `partition`, and `provisional_terms`. Nearby entries use the search result shape.

The rule list prioritizes `PROHIBITED`, `REQUIRES_APPROVAL`, `GOVERNED_BY`, `STATUS_IS`, and `DUE_ON`, in that order. Other relationships follow. The distinct global partition contributes only statements with `global` true. Rejected statements are excluded from the exact date-and-label lists. They can still appear in nearby search.

Nearby selection examines up to ten search hits. It can keep extra prohibition and approval items beyond its usual three-item tail. These hits do not become applicable rules. Reads are unlocked, and search replays again. The brief can mix information read at different moments. The status and workflow limits are described in the access and failures section.

## Back up, restore, or remove content (im.core)

A backup result uses `backup` for the archive path and `manifest` for its diagnostic summary. The manifest contains `created_at` and `partitions`. Each partition summary contains `head_seq`, a valid-record count in `records`, and `damaged` diagnostics.

A redaction result uses `content_hash` for a SHA-256 hash of the last replaced event. The `reason` field holds the supplied removal reason.

| Signature | Purpose and result |
| --- | --- |
| `backup(dest=None)` | Archives configured partition log JSON Lines and `manifest.json`. Returns `{backup, manifest}`. It excludes configuration, rejection files, and rebuilt databases. |
| `restore(archive, target)` | Extracts an archive and then uses assertions to examine payload checksums. Returns a dictionary of configured partition names to nonblank line counts. It does not change the live root or rebuild databases. |
| `redact(partition, fact_id, reason, ordered_by)` | Rewrites statement content and then rebuilds both databases. Returns `{fact_id, content_hash, reason}` only after the rebuilds succeed. The fact must exist in replay. The supplied order label must match the configured owner. |

### Keep backup configuration separately

If no destination is provided, backup chooses a timestamped `.tar.gz` under `ROOT/backup`. A custom parent directory must exist.

Technical detail: `None`, `False`, zero, or an empty destination also selects the default path. Default names have one-second precision. A same-second backup can overwrite another archive. Any existing destination archive can be overwritten.

Backup copies damaged segments without repair. It does not lock out writers. Manifest counts can differ from archived bytes during concurrent writes or redaction. A failure can leave a partial archive. The function does not call `fsync` on the archive or make a remote copy.

Keep the configuration separately because the archive omits it. Later redaction does not change existing backups.

### Restore into an empty directory

Use a trusted archive and an empty target. Restore creates the target if needed. It does not clear existing files. Matching files can be overwritten, and existing log lines can affect counts.

Extraction uses tarfile's data filter, not a library-specific list of allowed members. Extraction occurs before validation. A failure can leave extracted or overwritten files in the target. The code does not remove them or restore earlier files.

Only payload SHA-256 checksums receive a check. Restore does not examine lengths, full record structure, sequence continuity, or manifest agreement. It does not read the manifest. Unconfigured partitions can be extracted but are neither counted nor examined. Assertions are disabled by Python optimization, such as `-O`.

Select the restored root in a new process. Rebuild each required partition explicitly. Restore does not load configuration or make the restored root live.

### Understand what redaction removes

Redaction matches events whose nested `payload.fact_id` equals the requested ID, for any event type. It retains the reason without a content check. The returned hash covers the last replaced event's sorted-key JSON. It differs from the checksum of the compact stored event.

Removal records preserve sequence, event ID, request ID, batch metadata, and recording time. They use `schema_version` 1, `type` `Redaction`, configured actor and writer labels, and fixed source information. Their payload contains `fact_id`, `removed`, `reason`, and `content_hash`. Length and checksum are recalculated. Replay does not recreate removed statements from these records.

Every segment is rewritten directly, including segments without a match. There is no append lock, complete-file swap, `fsync`, or all-or-nothing save. A blank or damaged line can stop rewriting even if initial replay skipped it. A later rebuild failure leaves the rewritten history saved. Old or partial databases can remain.

Related events naming `target`, subject/object terms, other partitions, backups, and external copies remain. Coordinate access and remove unwanted copies separately. This is not secure filesystem erasure.

See [backup/restore contracts](../im/core.py#L891) and [redaction contract](../im/core.py#L983).

## Build a fact or run a local command (im.cli)

Source: [cli.py](../im/cli.py).

The builder uses an argument object containing parsed command options. In that object, `extraction` records how the statement was obtained. `freshness` supplies the freshness class. `global_rule` supplies the sharing flag. `tags` supplies descriptive labels.

| Signature | Purpose and result |
| --- | --- |
| `fact_event(args, standing=None)` | Builds a Fact event before sequence assignment. It returns the event dictionary. It does not validate the event, save files, or change the argument object. |
| `main(argv=None)` | Parses and runs a local command. If `argv` is omitted, it reads the process's command-line arguments. It has no return value (`None`). It prints JSON for all commands except `digest`, which prints Markdown. |

### Choose how the builder treats a fact

The function normally treats the fact as a suggestion. It treats the fact as a rule to follow when both names match the configuration. The actor name must match the owner name. The writer name must match the record-collection process name.

Technical detail: the default requires `args.actor == OWNER_ACTOR` **and** `args.writer == AGGREGATOR`. The writer default applied later by append does not change this comparison.

If you supply a value for `standing`, the function uses it. Passing `None` uses the normal rules above. The function does not examine whether the supplied value is valid.

The builder does not read `args.standing`. The CLI passes that option as the separate function argument. As a result, an explicit rule label does not depend on the actor's name. The label and identity limits are described earlier.

### Example: who submits an approval rule?

A team uses `owner` as its owner name. Its record-collection process uses `aggregator` as its writer name. The statement is: “The duty lead must approve public copy.”

Without an explicit choice, the function uses these results:

| Actor name | Writer name | Result |
| --- | --- | --- |
| `owner` | `aggregator` | `binding`: rule to follow. Both names match. |
| `agent-one` | `aggregator` | `proposed`: suggestion. Only the writer name matches. |
| `owner` | `agent-two` | `proposed`: suggestion. Only the actor name matches. |
| `agent-one` | `agent-two` | `proposed`: suggestion. Neither name matches. |

Run this example in a fresh Python process. It uses temporary configuration and does not save memory records.

```python
import os
from tempfile import TemporaryDirectory
from types import SimpleNamespace

with TemporaryDirectory() as root:
    os.environ.update(
        IM_ROOT=root, IM_PARTITIONS="main,global",
        IM_OWNER_ACTOR="owner", IM_AGGREGATOR="aggregator",
    )
    from im.cli import fact_event

    statement = SimpleNamespace(
        actor="owner", writer="aggregator",
        request_id="fictional-approval-1",
        source="fictional team rule",
        subject="public-copy", predicate="REQUIRES_APPROVAL",
        object="duty-lead",
        text="The duty lead must approve public copy.",
        extraction=None, stated_at=None, effective_at=None,
        expires_at=None, observed_at=None, freshness=None,
        global_rule=False, tags=None, terms=None,
    )
    meanings = {"binding": "rule to follow", "proposed": "suggestion"}
    cases = [
        ("owner", "aggregator", "binding"),
        ("agent-one", "aggregator", "proposed"),
        ("owner", "agent-two", "proposed"),
        ("agent-one", "agent-two", "proposed"),
    ]
    for actor, writer, expected in cases:
        statement.actor = actor
        statement.writer = writer
        event = fact_event(statement)
        result = event["payload"]["standing"]
        assert result == expected
        print(f"{actor} / {writer} -> {result} ({meanings[result]})")

    # Both names still differ, but this call supplies a choice.
    event = fact_event(statement, standing="binding")
    assert event["payload"]["standing"] == "binding"
    print("Explicit choice -> binding (rule to follow)")
```

Expected output:

```text
owner / aggregator -> binding (rule to follow)
agent-one / aggregator -> proposed (suggestion)
owner / agent-two -> proposed (suggestion)
agent-one / agent-two -> proposed (suggestion)
Explicit choice -> binding (rule to follow)
```

The last call supplies `standing="binding"`. The function uses that choice instead of the name-match rule.

### Supply the builder fields

Every following attribute must exist in `args`:

- Labels and request: `actor`, `writer`, `request_id`.
- Statement and source: `source`, `subject`, `predicate`, `object`, `text`, `extraction`.
- Dates: `stated_at`, `effective_at`, `expires_at`, `observed_at`.
- Other details: `freshness`, `global_rule`, `tags`, `terms`.

Tags and terms are comma-separated strings or `None`. The function removes surrounding spaces and empty entries. Duplicate entries remain. Empty terms become `None`. Empty tags become `[]`. A missing required attribute or a nonempty tag/term value without string splitting raises `AttributeError`.

The function copies dates without parsing them. It converts `global_rule` with Python's `bool`. `None`, `False`, zero, and empty values become false. Other values become true.

The returned event contains `type='Fact'`, `actor`, `request_id`, `provenance`, `tags`, and `payload`. The source object contains `source` and `stated_at`. The payload contains `subject`, `predicate`, `object`, `text`, `standing`, `extraction`, `stated_at`, `effective_at`, `expires_at`, `observed_at`, `freshness_class`, `global`, and `terms`. The builder does not assign a fact ID, sequence, or writer field.

`main` takes command and option strings without the executable name. `argv=None` also selects the process's command-line arguments. Errors are not converted to one common JSON format.

See [builder contract](../im/cli.py#L29), [dispatcher contract](../im/cli.py#L75), and [parser](../im/cli.py#L182). The nested `P(name, **kw)` adds commands that require a partition. It is an internal helper, not a separate public API.

### Choose a command

Each command requires `--partition` from the configured choices unless the table says “no partition option.” Use `bin/im COMMAND --help` for the full option list. “Append results” means the acknowledgement list shown earlier. A rebuild replaces the graph and search index in that order.

Some command results use additional keys:

| Key | Meaning |
| --- | --- |
| `moves`, `deferred`, `fast_track` | Vocabulary changes, postponed changes, and suggested terms. |
| `digest` | A review-file path. |
| `file`, `rows`, `note` | An export path, row count, and description. |
| `ingested`, `refused` | New statement counts and refused-line descriptions. |
| `passed`, `total`, `results` | Successful-check count, attempted-check count, and individual outcomes. |

| Command | Required options besides partition | Output and file changes |
| --- | --- | --- |
| `init` | None; no partition option | `{partitions, root}`. Creates layout directories. `root` is the data path. |
| `health` | None; no partition option | Partition-keyed `{head_seq, facts, activities, damaged, gap, canonical_predicates}`. Facts, activities, and gap are counts. Damaged contains diagnostics. It does not repair damage or examine database health or freshness. |
| `record-activity` | `--title --text --source` | Prints append results, then rebuilds. `--type` defaults to Action. |
| `record-fact` | `--subject --predicate --object --text --source` | Prints append results, then rebuilds. Optional actor, writer, treatment label, extraction, dates, freshness, tags, terms, global flag, and request ID. |
| `supersede` | `--fact-id --text --source` | Appends a replacement Fact and Supersede event in one call. Prints results, then rebuilds. Optional object, actor, and writer. The parsed request ID is unused. |
| `retire` | `--fact-id --source` | Prints append results, then rebuilds. A missing target is not refused. |
| `brief` | `--context` | Prints brief JSON. Optional `--trigger` and `--date`. |
| `search` | `--query` | Prints search JSON. Optional integer `--limit`, default 10. Its exact list-selection behavior is explained above. |
| `checkpoint` | `--text` | Prints a ContextChange append result. Optional source. Saves a checkpoint timestamp without a rebuild. |
| `ingest-file` | `--file` | Prints an Artifact append result. Saves file name, hash, and byte count, not file contents. Optional source. No rebuild. |
| `promote` | `--term` | Prints a VocabularyChange append result, then rebuilds. Optional `--to`, `--kind`, `--source`, and `--rollback-of`. It does not use weekly eligibility thresholds. |
| `weekly-review` | None besides partition | Prints `{moves, deferred, fast_track, digest}`. Optional `--adversarial-pass`. Appends moves separately and writes review files. No rebuild. |
| `digest` | None besides partition | Prints fresh Markdown. It does not save a digest or append events. |
| `rebuild` | None besides partition | Prints `{graph, similarity}`. Deletes and replaces old databases one after the other. |
| `export-projection` | None besides partition | Prints `{file, rows, note}`. Overwrites rendered JSON Lines, not an external Neo4j database. It includes all replayed statements except unflagged facts in the global partition. A missing rendered directory can cause failure. |
| `redact` | `--fact-id --reason --ordered-by` | Prints the redaction result after log rewriting and rebuilds. |
| `ingest-seed` | `--file`; no partition option | Prints the seed summary. Appends accepted statements separately. No rebuild. |
| `backup` | None; no partition option | Prints the backup result. |
| `restore` | `--archive --target`; no partition option | Prints restored line counts. No rebuild or live-root change. |
| `verify` | None; no partition option | Prints the verification result. The checks can change files and logs. |

### Allow for command-specific effects

`record-activity`, `record-fact`, `supersede`, `retire`, and `promote` print append results before a rebuild. If the rebuild fails, the saved events remain in the log.

Supersede copies the subject, relationship, terms, and global flag from the old statement. An absent or empty object override keeps the old object. Dates, freshness, and tags are reset. The treatment label is calculated again instead of inherited. The parsed `--request-id` is unused.

Supersede calculates the replacement fact ID from a replay read outside the append lock. Another writer can append before that ID is used. The ID can then be outdated or collide with another ID. There is no CLI conflict check. Retire and supersede do not require a currently applicable target. Retire does not require the target to exist.

Promote keeps the existing term kind unless you override it. When it lowers a canonical term's status, `rollback_of` defaults to the previous `rollback_id`. These fields link changes. They do not automatically undo a change.

`ingest-file` saves `title`, `sha256`, and `bytes` in the Artifact payload. The file path becomes the source unless `--source` replaces it.

`export-projection` writes `rendered/neo4j-projection.jsonl`. Each row contains `fact_id`, `subject`, `predicate`, `object`, `text`, `standing`, `ended_by`, `successor`, and `global`. Dates and treatment labels do not filter the rows. Empty output is one newline. The command does not create a missing rendered directory or update an external database.

### Interpret errors and exit codes

Argument-parser help exits with code `0`. Invalid or missing arguments exit with code `2`. A missing supersede target raises `SystemExit` with a message. If the gate refuses an event, the command raises `ValueError`. A damaged append log raises `RuntimeError`.

File, JSON, database, archive, and missing-dependency errors can stop a command. They are not converted to one common error-JSON format.

`verify` can return normally when recorded checks fail. Examine `passed == total` and each result instead of relying on the exit status.

## Import starting statements from a file (im.seed)

Source and full field description: [seed.py](../im/seed.py#L17).

`load_seed(path)` reads a JSON Lines file in full. It skips blank lines and appends accepted statements one at a time, in file order. It does not load YAML.

Each nonblank line needs `partition`, `subject`, `predicate`, `object`, `text`, and `source`. Optional keys are `actor`, `standing`, `stated_at`, `global`, `tags`, `terms`, and `request_id`. Other keys are ignored.

### Supply labels and other fields

An absent actor uses the configured owner. An absent treatment label uses suggestion. A literal `binding` label from a non-owner actor becomes `proposed`. The function uses other supplied labels. They do not receive a validation check. Events use the configured aggregator as writer and `EXTRACTED` as extraction.

Absent tags become `[]`. If no terms are supplied, the subject is used as the only term. The date is copied without parsing.

Technical detail: `None`, `False`, zero, or empty terms also produce a list containing the subject. For `global`, `None`, `False`, zero, and empty values become false. Other values become true, including the string `"false"`. The flag does not move a statement into the global partition.

### Read counts and refusals

The result is `{"ingested": {partition: new_count}, "refused": [{"line": one_based_number, "reason": text}]}`. Counts omit partitions with no new facts. Refusals retain input order. Their line numbers start at 1 and include blank lines.

An empty or blank-only file returns `{"ingested": {}, "refused": []}`. Duplicates appear in neither counts nor refusals.

The summary lists unknown partitions and events refused by the preliminary checks. The function refuses an unknown partition before reading the other required keys. Preliminary refusals do not write rejection metadata.

Append examines new records again under its partition lock. Refusals at this stage can write metadata before raising an error. There is no lock over the whole import or the initial checks.

Missing keys, invalid JSON, incompatible types, and append-time errors can stop processing without a partial summary. Earlier successful appends remain saved. A write or `fsync` error can also leave some log bytes despite the exception. The seed file is not changed. No database rebuild occurs.

### Keep request IDs stable for retries

If no request ID is present, the function derives one from the original decoded line. It uses `seed-` and the first 24 hexadecimal digits of SHA-256. The hash excludes the line ending. Whitespace and key order affect the ID.

A supplied ID goes to append. At that stage, `None`, `False`, zero, or an empty ID is replaced with a random ID. Retry matching uses the partition and request ID, not the content. Reusing an ID for other content can suppress that content.

## Review vocabulary and produce a digest (im.promotion)

Source: [promotion.py](../im/promotion.py).

Vocabulary can move from `provisional` (not yet accepted) to `active` (in use), then to `canonical` (fully accepted). Only canonical terms with `kind` set to `predicate` add permitted relationship names.

Candidate results use `tier1` and `tier2` for eligible term-name lists. `fast_track` contains suggested terms that need attention. Reversal metadata uses `rollback_id` to identify a change and `rollback_of` to identify the earlier change it reverses. Recorded windows describe possible reversal periods. The code does not enforce these periods.

| Signature | Purpose and result |
| --- | --- |
| `candidates(partition, today=None)` | Returns `{tier1, tier2, fast_track}` term-name lists without writing. The eligibility rules are described below. |
| `weekly_review(partition, adversarial_pass=False, today=None)` | Selects candidates once and appends permitted moves separately. It then writes a dated digest and review queue. Returns `{moves, deferred, fast_track, digest}`. |
| `digest(partition, moves=None, deferred=None, fast_track=None)` | Returns Markdown ending in a newline. It does not write files or append events. It displays supplied summaries and current replay information. |

### Understand the candidate rules

Tier 1 requires provisional status and at least three distinct fact-recording dates. The earliest date must be at least 14 days old. These are calendar dates, not application sessions. The age test does not measure the span between first and last use.

Tier 2 requires active status and a first registry date at least 182 days old. This measures age since registration, not time spent active. Tier lists keep registry insertion order.

Fast-track suggestions are sorted. They contain registered, noncanonical terms used in currently applicable prohibition or approval rules. They can overlap either tier. The list does not relax eligibility rules or promote a term.

If no `today` value is provided, the functions use today's local date. A supplied date controls candidate ages, review source text, and the digest filename.

Technical detail: `None`, `False`, zero, or an empty `today` also selects today. Fact-recording dates after the supplied date are not removed. Append timestamps, segment dates, gap checks, and the digest heading still use the actual clock.

`_days(a, b)` is an internal helper for a signed difference between ISO dates. The nested move helper is also internal.

### Read a weekly review result

Each move contains `term`, `to`, `kind` (possibly `None`), and `rollback_id`. Each deferred entry contains `term` and `reason`. `fast_track` is the initial sorted suggestion list. `digest` is the string path to `rendered/digest-{today}.md`.

Tier 1 moves precede Tier 2 moves. Candidates are selected once, so a Tier 1 move cannot become a Tier 2 move in the same call. Kinds come from a separate replay and are retained. Neither read is locked or repeated before each move.

A true `adversarial_pass` says that the caller considers Tier 2 review passed. The code does not examine evidence or reviewer identity. Otherwise, Tier 2 terms are deferred.

Weekly events use literal actor `lifecycle-engine` and writer `owner`. Each move has its own append lock and save step. Tier 1 records a 7-day reversal window. Tier 2 records a 14-day window. These windows and review assertions are not enforced. The function creates no schedule and provides no stable request IDs for retries.

Earlier moves remain saved if a later append or file write fails. There is no whole-review lock or database rebuild. The dated digest is written before `review-queue.md`. Both are direct writes, without complete-file replacement or explicit `fsync`. A failure can leave saved moves with missing, outdated, or partial review files.

### Interpret the digest

The digest displays supplied summaries without a comparison to the log. `None` means no supplied items for that section. The function does not calculate fast-track suggestions itself.

Up to ten decision items start with unended suggestions. Contradictions come next, followed by supplied fast-track suggestions. Each group keeps its original order. There is no overall oldest-first sort, despite the heading in the generated text.

Suggested statements are not filtered by effective or expiry date. Contradictions are not filtered for resolution. Gap checks use today. Total fact counts include ended statements. Damage omitted during replay contributes to the damage count. Empty sections have placeholder lines.

The function does not change supplied lists or treatment labels. Separate unlocked reads need not cover the same moment. See [candidate](../im/promotion.py#L28), [review](../im/promotion.py#L72), and [digest](../im/promotion.py#L169) docstrings.

## Run checks on disposable data (im.verify)

Source: [verify.py](../im/verify.py).

`check(name, fn, results)` calls a function that takes no arguments. It has no return value (`None`). It adds `{check, pass, evidence}` to the supplied list. These fields contain the check name, success/failure boolean, and supporting output.

Successful evidence is kept. Ordinary exceptions produce failed evidence limited to 400 characters. Later checks can still run. Interruptions outside `Exception`, such as `KeyboardInterrupt` and `SystemExit`, leave as errors. Errors while adding the result can also escape. Writes made by the checked function remain.

`run()` returns `{passed, total, results}` for nine checks. It runs ten if restricted partitions are configured. The results retain check order. Evidence can contain counts, append results, candidate lists, or diagnostic strings. Most checks use the first configured partition. Replay, backup, and rebuild cover all partitions.

The suite can save rejection metadata, append the fixed-ID action `verify-idempotent-1`, keep a backup under the live root, and replace live databases. Restore and redaction checks use temporary directories. The suite does not deliberately damage logs.

Use a writable disposable root and stop other writers. There is no lock around the whole suite, its reads, backups, or rebuilds. Concurrent writes can invalidate count comparisons. Run without Python optimization because `-O` disables the assertions used for most success criteria.

Empty logs and zero search hits can pass several checks. A passing result does not establish search quality, permission checks, or crash safety. Examine `passed`, `total`, and each result. A normal CLI exit can still contain failed checks.

See [helper](../im/verify.py#L29) and [suite](../im/verify.py#L57) descriptions. Nested checks are internal, not separate public APIs.

## Collect remote outboxes and copy logs (bin/sync-seats.py)

Run this standalone script as `python3 bin/sync-seats.py`. The package entry point does not import its functions. Source: [sync-seats.py](../bin/sync-seats.py). Operational guide: [SYNC.md](../SYNC.md).

A seat is a configured remote tool directory. Its outbox file contains statements waiting for collection. Sync appends accepted statements locally, then copies documentation and logs to remote targets. Collection and distribution are separate steps.

Sync results count `ingested`, `refused`, and `duplicates`: new accepted lines, refused lines, and already saved requests. `per_machine` maps machine names to these counts. The final report uses `ingested_from_seats` for the new-line total. `redistributed_to` lists successful machine names. `errors` lists recorded failures.

| Signature | Purpose and result |
| --- | --- |
| `load_config()` | Reads JSON from `IM_SYNC_CONFIG` or checkout `sync.config.json`. Returns the decoded value, normally a dictionary. A missing file raises `SystemExit`. Fields and types do not receive a validation check here. |
| `run(cmd, timeout=300)` | Runs a list of executable and argument strings without a local shell. Returns `CompletedProcess`, with `returncode`, `stdout`, and `stderr` as captured text. A nonzero exit code is returned, not raised. Startup and timeout failures raise errors. |
| `ssh(machine, command, timeout=120)` | Adds a remote shell command to the configured SSH argument list. Returns the process result. The configured command determines transport and authentication. |
| `pull_outboxes(config, owner, errors)` | Appends accepted facts separately. Returns `(ingested, refused, duplicates, per_machine)`. It adds transport and marker failures to the supplied error list. Remote cleanup follows local appends. |
| `redistribute(config, errors)` | Archives available documentation and configured logs. It extracts them into seat and optional backup targets. Returns successful machine names in configuration order. Matching files are overwritten. Unrelated files remain. |
| `main()` | Prints `{ingested_from_seats, refused, duplicates, per_machine, redistributed_to, errors}`. Returns 1 if collected errors exist, otherwise 0. Refused lines alone return 0. An uncaught helper error stops work without a final report. |

Timeouts are in seconds. `run` accepts `None` to disable its time limit. The SSH helper does not quote the remote command or verify the remote peer's identity. Use trusted commands and paths.

### Configure the remote commands

Each machine needs `name`, `remote_home`, and `ssh_command`. Distribution also needs `put_command`. Optional `seats` maps seat labels to directories relative to the remote home. Optional `backup_dir` adds an extraction target.

Top-level `docs` and `docs_dir` select documentation for the archive. Put-command arguments replace `{src}` with the local archive path and `{dst}` with its remote destination. See the [fictional config template](../sync.config.example.json).

Relative sync-config paths use the working directory. Use unique machine names; repeated names overwrite per-machine counts. Remote paths are placed in shell commands without quoting. Arrange trusted transport and authentication in the configuration.

### Understand the incoming records

Each nonblank outbox line needs `partition` and `text`. Optional `actor`, `source`, `subject`, `predicate`, `object`, and `stated_at` supply metadata or defaults. Source information names the machine and seat even without a line-level source.

Incoming treatment labels, request IDs, and global flags are ignored. Every accepted line becomes a suggestion with `global` false. Stable request IDs use machine, seat, partition, and text. Metadata-only changes do not create a new request.

The function counts invalid JSON, missing keys, unknown partitions, and events refused by the preliminary checks. It queues their raw lines for the remote refused file. Append-time failures raise errors instead. They can stop collection after earlier statements have been saved.

Pull and cleanup errors contain `machine`, `seat`, `stage`, and `error`. Their stages are `pull` and `clear-outbox`. Distribution errors contain `machine`, `stage`, and `error`. Their stages are `put-tar`, `extract`, and `verify-stores`. Error text is limited to 300 characters.

Counts are recorded before cleanup. A count does not show that refused lines were stored or the outbox was deleted. Cleanup can fail after local appends have succeeded.

### Coordinate outbox reads and deletion

The remote read and later whole-file deletion are not locked together. A concurrent writer can lose lines added after the read. Coordinate outbox writers and overlapping sync runs outside the script.

Failed cleanup can cause retries. Accepted requests are matched by their saved IDs. Refused-file entries can repeat.

A pull marker does not show that `cat` succeeded. Its errors are hidden, so unreadable or missing outboxes can look empty. Marker text is removed throughout the output, including inside a record that contains it.

Collected pull errors do not prevent redistribution. Raised errors stop subsequent work. Earlier local appends remain saved.

### Understand distribution limits

Distribution skips missing documentation and log directories. It does not archive configuration or rebuilt databases. It reads the archive inputs without partition locks. Coordinate local writers for a stable copy.

Remote extraction overwrites matching files. It is not a merge with checksum checks or an all-or-nothing replacement. Targets are updated in sequence. A failure can leave earlier targets changed and later targets untouched. These changes are not undone.

If documentation is included, the script counts limited `TAXONOMY.md` presence markers. It uses this name even with a custom documentation list. A stale file can pass. No such check is required if there is no documentation. The checks do not compare content, log checksums, or freshness.

The remote archive remains. The temporary local archive is deleted on normal completion. It can remain after an exception. No graph, similarity index, or rendered files are rebuilt or distributed.

## Try the APIs with fictional data (im.cli, im.core)

Run from the checkout. These examples use disposable data and do not contact remote machines. The CLI example uses core paths only. Graph rebuild commands elsewhere require the installed dependencies.

### Seed statements, get a brief, search, and restore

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

The first seed result is `{"ingested":{"main":1,"global":1},"refused":[]}`. The retry has empty ingested and refused containers. The global rule enters main's rule list. The suggested ownership statement can appear nearby or in search. It does not become a rule to follow.

Restore returns `{"main":1,"global":1}` without rebuilding databases. The trigger label does not send anything.

### Append directly and retry the same request

Run in a fresh Python process so temporary configuration is read before importing core:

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

`event["payload"]` gains its default fact ID because append copies only the outer event dictionary. The retry uses the request ID saved on disk. `embed=False` builds text indexing without vectors.

Search still attempts its embedding path when an index exists. If embedding libraries are unavailable, the handled error leaves text matching available.

## Keep the guide aligned with the code (documentation)

Follow the [documentation standard](DOCUMENTATION.md) when changing these descriptions. Link to source for detailed behavior. Update tests when behavior changes. Keep intended policies separate from checks that the code performs. The [contributor guide](../CONTRIBUTING.md) gives the validation and privacy checklist.
