# Documentation standard

Document the promise a caller can rely on, then explain the reason a maintainer needs to preserve it. Source docstrings hold the detailed contracts. The [API reference](API.md) supplies a module map, data shapes, and runnable examples. The [README](../README.md), [design notes](DESIGN.md), [taxonomy](../TAXONOMY.md), and [sync guide](../SYNC.md) explain use and policy.

## Contract before implementation

This project applies the contract discipline of Oracle's [How to Write Doc Comments for the Javadoc Tool](https://www.oracle.com/java/technologies/javase/writing-doc-comments.html) to Python docstrings. It does not use Java syntax or require a Javadoc generator. Oracle emphasizes a concise first sentence, caller-visible behavior, boundary conditions, parameter and return descriptions, exceptions, and assertions that support conformance tests.

Start each module, class, and function with a short purpose statement. Use proportionate `Args`, `Returns`, `Raises`, and `Notes` sections for substantive APIs. A one-line helper needs only the information its name and signature leave out. Document these questions where they apply:

| Question | Contract content |
| --- | --- |
| What does it do? | One purpose, eligibility rules, and the scope of the operation. |
| What enters? | Accepted types and shapes, required fields, defaults, ranges, date interpretation, and whether input objects can change. |
| What leaves? | Actual return type and fields, ordering, empty results, stdout, and exit behavior. |
| What can fail? | Refusals versus raised exceptions, invalid inputs, dependency failures, and what remains after a failure. |
| What changes? | Files, logs, projections, external commands, resource ownership, locks, flush/fsync boundaries, and non-atomic steps. |
| What stays true? | Partition selection, retained history, retry identity, standing rules, and explicitly limited concurrency guarantees. |
| Why this choice? | Reasons, trade-offs, and constraints that a reader cannot infer from the statements alone. |

State implementation-independent promises first. Mark platform restrictions and current implementation limits separately. Never infer authentication from a local actor label, cryptographic authenticity from a checksum, or automatic workflow enforcement from a brief. Describe owner-ordered redaction as the exception that rewrites history. Do not turn an intended policy into a claim that code enforces it.

A contract must describe observable behavior accurately, including a known limitation that affects safe use. If behavior and policy differ, label the difference and link to the relevant source. Do not silently strengthen the promise in a guide. A future capability belongs in a clearly marked design proposal until implemented and tested.

## Readable code and useful comments

The public preview of Steve McConnell's [Code Complete, 2nd Edition, Chapter 32: Self-Documenting Code](https://www.oreilly.com/library/view/code-complete-2nd/0735619670/ch32.html) identifies external documentation, programming style as documentation, and effective commenting as related concerns. The preview is the source used here; this standard does not claim access to the full paid chapter or book. The following are this repository's practical rules.

Names and straightforward control flow should explain the operation. Docstrings explain its contract. Inline comments explain intent, ordering constraints, a non-obvious assumption, or why an alternative was rejected. Do not narrate each assignment, repeat the signature, or add a pattern name that provides no useful explanation. Prefer one relevant comment at a risky boundary to many comments on ordinary statements.

Keep documentation close to the behavior it describes. Link to source docstrings instead of copying exhaustive algorithms into several guides. Preserve useful rationale and examples when updating a document. Change only a confirmed conflicting claim; avoid an unrelated style rewrite. Examples use fictional facts and disposable roots, never real host names, personal paths, identities, or credentials.

## Review and tests

For a behavior change, update the source contract, relevant guide, and tests together. Test observable promises: exact return shapes, empty and boundary inputs, ordering, input mutation, refusal versus exception, retry behavior, and durable state after a later failure. Test claimed concurrency guarantees at the appropriate process/filesystem boundary. A passing happy-path check is not evidence of crash atomicity, authentication, or a consistent snapshot.

For a documentation-only change, verify signatures and examples against the parser and implementation. Compile Python to a disposable cache, run `git diff --check`, and compare executable ASTs after stripping leading docstrings. Review comments and non-docstring literals separately. Check relative links and image references. Report the tests actually run, with any mocks and missing dependencies; do not imply that a focused check covered the integration suite.

The [contributor checklist](../CONTRIBUTING.md) covers installation, test execution, privacy, and pull-request evidence. Run stateful verification only against a disposable or deliberately selected writable root, and inspect its JSON results rather than relying on the process exit status.
