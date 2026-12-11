# Tools

All tools here are optional. The core brain is YAML plus index-driven
reading and works without any of them.

- `brain-search.py` - keyword search over the YAML records. Python
  standard library only, no packages. Recommended whenever grep/ripgrep is
  unavailable.
- `sync-projections.rb` / `test-sync-projections.rb` - generate and
  test the optional human-facing projections under `projections/`.
  Requires Ruby.
- `semantic.py` + `requirements.txt` - optional semantic search via
  Qdrant (Docker) and Ollama embeddings. Requires python3, PyYAML,
  qdrant-client, and running services.
- `test-brain/run-tests.js` - Node.js test suite for the brain
  installation: manifest, YAML validity, index consistency, reference
  resolution, required fields, snapshot and locator integrity, log
  integrity, privacy scan, index-first plus keyword search emulation,
  fingerprint KATs, supersede semantics, write-lock state (read-only),
  protocol regression, and an in-memory negative battery. Usage:
  `node tools/test-brain/run-tests.js <project-root>`. Node.js only;
  uses js-yaml when resolvable, otherwise degrades to structural checks.
  See `test-brain/README.md`.
