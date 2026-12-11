# Second Brain: controlled writing

## Mandatory project-root contract

The only brain source is project-root/.projekt-brain. PROJECT_BRAIN_PATH may only alias the exact canonical root; an external Second-Brain or vault copy is invalid. The brain is in-project, Git-tracked, and writable under the controlled write protocol; it is not a static or globally read-only directory. Only sources/raw/ is immutable, and Queries are read-only.

Before every project-related answer or action, run exactly:

    python .projekt-brain/tools/brain-preflight.py --project-root .

Then read in this order: brain.yaml -> index.yaml -> schema.yaml -> agents/protocol.yaml -> last log event. Perform an index-first search, then open the matching evidence YAML. Candidates are not citations until the evidence YAML is opened. Answers name Knowledge-ID, Source-ID, and locator and distinguish source statements from inference.

### Controlled writes

Writes atomically acquire .write-lock/. If it exists, stop and report contention. Record the actor, session, timestamp, and purpose; re-read every affected file after acquiring the lock. Write records -> index/inbox -> log last. Validate YAML, IDs, paths, evidence, privacy, and index coverage. Remove only the lock owned by this writer; retain it and report partial state after an uncertain failure.

The .projekt-brain/ directory is Git-tracked. Commit it together and push to the GitHub upstream. A missing remote or failed push is reported as incomplete; never imply that local success equals upstream delivery.

Projections are generated and synchronize only on explicit user request. Never hand-edit projections or cite them as machine knowledge. No provider, model, MCP, or network is required in file mode; optional integrations must not replace the canonical in-project brain or the standard-library preflight.

## File-mode procedure

1. Run the preflight and startup read sequence from the shared contract.
2. Atomically acquire .write-lock/ with mkdir without -p. If it exists, stop; write owner.yaml with actor, session, timestamp, host, and purpose.
3. Re-read every affected file after acquiring the lock.
4. Write records -> index/inbox -> log last; do not reserialize unrelated YAML.
5. Validate YAML, IDs, paths, evidence, privacy, and index coverage.
6. Remove only the lock owned by this writer. On partial failure retain it and report the inconsistent files.

Queries are read-only and do not acquire a lock or append a log event. sources/raw/ is immutable; add a new snapshot instead of editing an existing one.
