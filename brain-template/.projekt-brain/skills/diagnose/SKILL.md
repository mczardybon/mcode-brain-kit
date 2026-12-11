---
name: diagnose
description: Diagnosis loop for hard bugs and regressions. Use when something is broken, failing, throwing, flaky, or slow and the cause is not obvious.
disable-model-invocation: false
---

# Diagnose

0. **Look it up** first ([second-brain-errors](../second-brain-errors/SKILL.md)): a verified solution may end the diagnosis. For Rust borrow-checker and lifetime errors, the ranked repairs are in [rust-borrows.md](rust-borrows.md).
1. **Build a feedback loop before any theory.** One command you have already run that goes **red on this exact symptom**, deterministically, in seconds: a failing test at the right seam, a curl against the dev server, a CLI fixture diff, a Playwright script, a replayed payload, a bisect script. If you catch yourself reading code to form a theory without this command, stop. If no loop is possible, say what you tried and ask for access or a captured artifact.
2. **Reproduce and minimise**: confirm it is the user's symptom, then cut inputs and steps one at a time until everything left is load-bearing.
3. **Hypothesise**: 3-5 ranked, falsifiable hypotheses ("if X, then changing Y makes it pass"). Show them to the user before testing when they are around.
4. **Instrument** one variable at a time; tag temporary logs `[DEBUG-<4 hex>]`. For performance, measure a baseline before changing anything.
5. **Fix with a regression test** at a seam that reproduces the real call pattern: watch it fail, fix, watch it pass, rerun the original loop. If no correct seam exists, record that as an architecture finding.
6. **Clean up**: remove tagged logs, delete throwaway harnesses, state the confirmed hypothesis in the commit message.
7. **Record it** as in [second-brain-errors](../second-brain-errors/SKILL.md). Redact secrets everywhere.

<!-- Adapted for the shared workflow from mattpocock/skills (MIT, (c) 2026 Matt Pocock). See ../ATTRIBUTION-mattpocock-skills.md -->
