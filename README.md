# Agent Evaluation Framework

[![Offline checks](https://github.com/ColeLohman/agent-evaluation-framework/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/ColeLohman/agent-evaluation-framework/actions/workflows/tests.yml)

[Project map](https://github.com/ColeLohman) · [Engineering Notes](https://colelohman.github.io/loh-down-command-center/case-studies/) · [Release history](CHANGELOG.md)

**When does a previous review stop counting?**

A supplier corrects its pilot count from 12 to 8. The agent's summary hasn't changed. Neither has the reviewer’s sign-off. But the source that supported both is different.

I designed this evaluation around a recurring problem in my research workspace: a successful run tells me that a process finished. I also need to know which version someone reviewed, where they saw it, and what has changed since.

## Try it offline

Use Python 3.10+ on macOS or Linux. No dependencies, model calls or credentials. Run from this directory:

```sh
python3 -B -S demo.py
python3 -B -S -m unittest discover -s tests
```

The [demo](demo.py) makes independent changes in a temporary directory. The original [review record](example/record.json) stays intact.

| Scenario | Expected result | What changed |
| --- | --- | --- |
| Original review | Valid | All three file hashes and the review scope agree. |
| Supplier corrects the count | Review | The input changed even though the summary did not. |
| Internal note becomes public | Review | The audience no longer matches the recorded scope. |
| Cached note called live | Review | Reprocessing an old observation is not a new acquisition. |

## How the check works

```mermaid
flowchart LR
  A[Source] --> D[Revision hashes]
  B[Agent instructions] --> D
  C[Summary] --> D
  D --> G{Record consistent?}
  E[Observed output and audience] --> G
  F[Acquisition and replay status] --> G
  G -->|Yes| H[Valid record]
  G -->|No| I[Return specific errors]
```

The [validator](scripts/validate_revision_bound_acceptance.py) compares SHA-256 fingerprints and checks claim dependencies. The scope binds route, audience, filter, artifact type, row, selector and evidence type. A check for one filtered view does not automatically transfer to another.

To inspect the JSON result directly:

```sh
python3 -B -S scripts/validate_revision_bound_acceptance.py example/record.json --root example --verify-files
```

Exit codes: **0** consistent record, **1** validation errors, **2** unreadable JSON or command usage error. Without `--verify-files`, checks use record metadata only. With it, only revisions marked `measured` are read. Keep the example text files in LF format; line endings change hashes.

## Where the guarantee ends

A valid record is not a judgment about writing quality, financial accuracy or authorization to publish. The record may explicitly contain unverified claims. The example simulates a review and uses no real provider or browser. The tool does not sign records, independently authenticate reviewers, compare acquisition IDs across runs or scan content for secrets.

Use trusted records in an isolated, static fixture directory. Measured file checks reject absolute paths, parent traversal and links resolving outside the root. This is not a sandbox for hostile submissions.

**Tests:** [record rules](tests/test_revision_bound_acceptance.py) and [revision and scope cases](tests/test_revision_bound_acceptance_matrix.py).

## Engineering in practice

[Who Tests the Tests?](https://colelohman.github.io/loh-down-command-center/case-studies/who-tests-the-tests.html) · How I verified that removing synthetic records preserved the rest of a real ledger.

These notes describe the private system. This repository uses fictional examples.
