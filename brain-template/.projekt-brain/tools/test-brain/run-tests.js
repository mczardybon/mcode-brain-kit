#!/usr/bin/env node
/* Projektbrain Test Runner v2
 * Validates a .projekt-brain installation: manifest, YAML validity, index
 * consistency, reference resolution, required fields, snapshot/locator
 * integrity, log integrity, privacy scan, search emulation, fingerprint
 * KATs, supersede semantics, lock state, protocol regression, and an
 * in-memory negative battery proving that defects are detected.
 * Node.js only. Uses js-yaml when resolvable; otherwise degrades to
 * structural checks and reports which checks were skipped.
 */
'use strict';
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');

let jsYaml = null;
try { jsYaml = require('js-yaml'); } catch (e) {
  try {
    const { createRequire } = require('module');
    jsYaml = createRequire(path.join(process.cwd(), 'noop.js'))('js-yaml');
  } catch (e2) { /* degraded mode: structural checks only */ }
}

if (!jsYaml) {
  /* No js-yaml: delegate to the bundled Python implementation instead of degrading. */
  const { spawnSync } = require("child_process");
  const python = process.env.PYTHON || (process.platform === "win32" ? "python" : "python3");
  const resolved = process.argv[2] ? path.resolve(process.argv[2]) : path.resolve(__dirname, '..', '..');
  const delegated = spawnSync(python, [path.join(__dirname, "run-tests.py"), resolved], { stdio: "inherit" });
  if (delegated.error) {
    console.log("PARSER_STATUS: unavailable");
    console.log("RESULT: FAIL (no js-yaml and no python interpreter; run setup.ps1 or setup.sh)");
    process.exit(1);
  }
  process.exit(typeof delegated.status === "number" ? delegated.status : 1);
}

function sha256hex(s) { return crypto.createHash('sha256').update(s, 'utf8').digest('hex'); }
function portableFingerprint(s) { return 'portable-v1-' + sha256hex(s); }
function rel(p) { return p.replace(/\\/g, '/'); }

function listYamlUnder(root, sub) {
  const base = path.join(root, sub);
  if (!fs.existsSync(base)) return [];
  const out = [];
  (function walk(d) {
    let entries;
    try { entries = fs.readdirSync(d, { withFileTypes: true }); } catch (e) { return; }
    for (const ent of entries) {
      const full = path.join(d, ent.name);
      if (ent.isDirectory()) walk(full);
      else if (ent.name.endsWith('.yaml') || ent.name.endsWith('.yml')) out.push(rel(path.relative(root, full)));
    }
  })(base);
  return out;
}

function collectRecordFiles(root) {
  return listYamlUnder(root, 'knowledge').concat(listYamlUnder(root, 'sources/records'));
}

function collectAllYaml(root) {
  const out = [];
  const skip = { '.write-lock': 1, 'projections': 1 };
  (function walk(d) {
    let entries;
    try { entries = fs.readdirSync(d, { withFileTypes: true }); } catch (e) { return; }
    for (const ent of entries) {
      if (ent.name === '.git' || skip[ent.name]) continue;
      const full = path.join(d, ent.name);
      if (ent.isDirectory()) walk(full);
      else if (ent.name.endsWith('.yaml') || ent.name.endsWith('.yml')) out.push(rel(path.relative(root, full)));
    }
  })(root);
  return out;
}

/* ---------- pure checkers (used by live tests and the negative battery) ---------- */

function checkIndexConsistency(entries, recordFiles, existsFn) {
  const issues = { missing: [], orphans: [], duplicateIds: [] };
  const seen = {};
  const indexed = new Set();
  for (const e of entries) {
    if (!e || typeof e.id !== 'string' || typeof e.path !== 'string') continue;
    if (seen[e.id]) issues.duplicateIds.push(e.id);
    seen[e.id] = true;
    indexed.add(e.path);
    if (!existsFn(e.path)) issues.missing.push(e.path);
  }
  for (const f of recordFiles) if (!indexed.has(f)) issues.orphans.push(f);
  return issues;
}

function checkReferences(knowledgeRecords, knownIds) {
  const dangling = [];
  for (const rec of knowledgeRecords) {
    const refs = [].concat(rec.sources || []).concat(rec.related || []);
    for (const c of (rec.claims || [])) {
      refs.push.apply(refs, c.evidence || []);
      refs.push.apply(refs, c.superseded_by || []);
      refs.push.apply(refs, c.contradicted_by || []);
      for (const loc of (c.locators || [])) if (loc && loc.evidence) refs.push(loc.evidence);
    }
    for (const r of refs) if (typeof r === 'string' && !knownIds.has(r)) dangling.push((rec.id || '?') + ' -> ' + r);
  }
  return dangling;
}

const SOURCE_REQUIRED = ['id', 'type', 'title', 'uri', 'status', 'captured_at', 'capture', 'privacy'];
const KNOWLEDGE_REQUIRED = ['id', 'type', 'title', 'summary', 'status', 'updated_at', 'sources', 'related', 'tags', 'claims', 'privacy'];
const CLAIM_REQUIRED = ['text', 'confidence', 'evidence'];

function missingFields(rec, required) {
  const out = [];
  for (const f of required) {
    if (rec[f] === undefined || rec[f] === null || rec[f] === '') out.push(f);
  }
  return out;
}

function checkLogIntegrity(logData) {
  const issues = { dupIds: [], badTimestamps: [], missing: [] };
  const evs = (logData && logData.events) || [];
  const seen = {};
  for (const ev of evs) {
    if (!ev || typeof ev.id !== 'string') { issues.missing.push('event without id'); continue; }
    if (seen[ev.id]) issues.dupIds.push(ev.id);
    seen[ev.id] = true;
    for (const f of ['timestamp', 'action', 'actor']) if (typeof ev[f] !== 'string') issues.missing.push(ev.id + '.' + f);
    if (typeof ev.timestamp === 'string' && !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}/.test(ev.timestamp)) issues.badTimestamps.push(ev.id);
  }
  return issues;
}

const SECRET_PATTERNS = [
  [/password\s*[:=]/i, 'password assignment'],
  [/passwd\s*[:=]/i, 'passwd assignment'],
  [/api[_-]?key\s*[:=]\s*\S+/i, 'api key assignment'],
  [/bearer\s+[A-Za-z0-9._-]{16,}/i, 'bearer token'],
  [/\bsk-[A-Za-z0-9]{16,}\b/, 'openai-style key'],
  [/\bAKIA[0-9A-Z]{16}\b/, 'aws access key id'],
  [/ghp_[A-Za-z0-9]{20,}/, 'github token'],
  [/-----BEGIN [A-Z ]*PRIVATE KEY-----/, 'private key material'],
];

function privacyScanText(text) {
  const hits = [];
  for (const p of SECRET_PATTERNS) {
    const m = text.match(p[0]);
    if (m) hits.push(p[1] + ' (match: ' + m[0].slice(0, 40) + ')');
  }
  return hits;
}

function checkSnapshots(sourceRecords, root) {
  const issues = [];
  for (const rec of sourceRecords) {
    if (rec.uri && typeof rec.uri === 'string' && rec.uri.indexOf('sources/') === 0) {
      if (!fs.existsSync(path.join(root, rec.uri))) issues.push((rec.id || '?') + ' uri missing: ' + rec.uri);
    }
    const sp = rec.capture && rec.capture.snapshot_path;
    if (sp && !fs.existsSync(path.join(root, sp))) issues.push((rec.id || '?') + ' snapshot missing: ' + sp);
    else if (sp && rec.capture && rec.capture.completeness === 'full') {
      const f = path.join(root, sp);
      if (fs.existsSync(f) && fs.statSync(f).size === 0) issues.push((rec.id || '?') + ' full snapshot is empty: ' + sp);
    }
  }
  return issues;
}

function checkLocators(knowledgeRecords, root) {
  const issues = [];
  for (const rec of knowledgeRecords) {
    for (const c of rec.claims || []) {
      for (const loc of c.locators || []) {
        if (!loc || typeof loc.locator !== 'string') continue;
        if (/^\S+:\d+$/.test(loc.locator)) {
          const i = loc.locator.lastIndexOf(':');
          const f = loc.locator.slice(0, i);
          const line = parseInt(loc.locator.slice(i + 1), 10);
          const full = path.join(root, f);
          if (!fs.existsSync(full)) { issues.push((rec.id || '?') + ' locator file missing: ' + f); continue; }
          const lines = fs.readFileSync(full, 'utf8').split(/\r?\n/).length;
          if (line < 1 || line > lines) issues.push((rec.id || '?') + ' locator line out of range: ' + loc.locator + ' (file has ' + lines + ' lines)');
        }
      }
    }
  }
  return issues;
}

function checkSupersede(knowledgeRecords, knownIds) {
  const issues = [];
  for (const rec of knowledgeRecords) {
    const claims = rec.claims || [];
    if (!claims.length) continue;
    let hasCurrent = false;
    for (const c of claims) {
      for (const s of c.superseded_by || []) if (typeof s === 'string' && !knownIds.has(s)) issues.push((rec.id || '?') + ' superseded_by dangling: ' + s);
      if (!(c.superseded_by && c.superseded_by.length)) hasCurrent = true;
    }
    if (!hasCurrent && rec.status !== 'archived' && rec.status !== 'stale') issues.push((rec.id || '?') + ' all claims superseded; record should be stale/archived');
  }
  return issues;
}

function checkTask4Summary(root) {
  const file = path.join(root, 'task-4-e2e-summary.json');
  if (!fs.existsSync(file)) return { missing: true, issues: [] };
  let value;
  try { value = JSON.parse(fs.readFileSync(file, 'utf8')); } catch (e) { return { missing: false, issues: ['invalid JSON: ' + e.message] }; }
  const issues = [];
  if (!value || value.schema !== 'project-brain-task-4-e2e-v1' || value.status !== 'PASS') issues.push('schema/status mismatch');
  const categories = value && value.categories;
  for (const key of ['ingest_search', 'supersede_current', 'error_recovery', 'lock_guard']) {
    if (!categories || categories[key] !== 'PASS') issues.push('category ' + key + ' is not PASS');
  }
  const current = value.current || {};
  const history = value.history || {};
  const answer = value.answer || '';
  if (current.knowledge_id !== 'knowledge-gartenlicht-wartungsfenster-v2' || current.source_id !== 'source-gartenlicht-test-stand-2') issues.push('current knowledge/source ID mismatch');
  if (current.schedule !== 'Mittwoch 20 Uhr' || current.test_stand !== 'new-test-stand') issues.push('new test stand or changed schedule missing');
  if (history.knowledge_id !== 'knowledge-gartenlicht-wartungsfenster-v1' || history.source_id !== 'source-gartenlicht-maintenance-1') issues.push('historical knowledge/source IDs missing');
  if (history.locator !== 'sources/raw/gartenlicht-source-1.txt:1') issues.push('history locator mismatch');
  for (const marker of ['Dienstag um 19 Uhr', 'Mittwoch um 20 Uhr', 'Evidence-ID=source-gartenlicht-maintenance-1', 'Locator=sources/raw/gartenlicht-source-1.txt:1']) if (!answer.includes(marker)) issues.push('answer evidence missing: ' + marker);
  const recovery = value.error_recovery || {};
  for (const key of ['fingerprint', 'normalized_error', 'cause', 'correction_command']) if (!recovery[key]) issues.push('recovery field missing: ' + key);
  if (recovery.observed_success !== true || recovery.fresh_process !== true) issues.push('error recovery evidence incomplete');
  return { missing: false, issues: issues };
}

/* ---------- live checks ---------- */

function runTests(root) {
  let passed = 0, failed = 0, skipped = 0;
  function pass(name, detail) { console.log('  [PASS] ' + name + (detail ? '  (' + detail + ')' : '')); passed++; }
  function fail(name, detail) { console.error('  [FAIL] ' + name + (detail ? '  (' + detail + ')' : '')); failed++; }
  function skip(name, why) { console.log('  [SKIP] ' + name + '  (' + why + ')'); skipped++; }

  console.log('=== Projektbrain Test Runner v2 ===');
  console.log('Target root: ' + root);
  console.log('YAML parser: ' + (jsYaml ? 'js-yaml (full mode)' : 'NOT AVAILABLE (degraded structural mode)'));
  /* Accept either the project root (containing .projekt-brain) or the brain root itself. */
  let brainRoot = root;
  const nested = path.join(root, '.projekt-brain');
  if (fs.existsSync(nested) && fs.existsSync(path.join(nested, 'brain.yaml')) && !fs.existsSync(path.join(root, 'brain.yaml'))) brainRoot = nested;
  const exists = (f) => fs.existsSync(path.join(brainRoot, f));

  /* T01 manifest */
  console.log('\n-- T01 manifest & core files --');
  const MANIFEST = ['brain.yaml', 'schema.yaml', 'index.yaml', 'inbox.yaml', 'log.yaml', 'usage.yaml', 'AGENTS.md', 'CLAUDE.md', 'START.md', 'agents/protocol.yaml'];
  for (const f of MANIFEST) exists(f) ? pass('T01 ' + f + ' exists') : fail('T01 ' + f + ' missing');

  /* T02 yaml validity */
  console.log('\n-- T02 YAML validity --');
  const allYaml = collectAllYaml(brainRoot);
  if (jsYaml) {
    let bad = 0;
    for (const f of allYaml) {
      try { jsYaml.load(fs.readFileSync(path.join(brainRoot, f), 'utf8')); } catch (e) { bad++; fail('T02 ' + f + ' does not parse', e.message.split('\n')[0]); }
    }
    bad === 0 ? pass('T02 all ' + allYaml.length + ' YAML files parse') : fail('T02 ' + bad + ' YAML file(s) broken');
  } else skip('T02 YAML validity', 'js-yaml not resolvable');

  /* shared parsed data */
  let indexData = null, logData = null;
  if (jsYaml) {
    try { indexData = jsYaml.load(fs.readFileSync(path.join(brainRoot, 'index.yaml'), 'utf8')); } catch (e) {}
    try { logData = jsYaml.load(fs.readFileSync(path.join(brainRoot, 'log.yaml'), 'utf8')); } catch (e) {}
  }
  const indexEntries = indexData ? [].concat(indexData.knowledge || [], indexData.sources || []) : [];
  const recordFiles = collectRecordFiles(brainRoot);

  /* T03 index consistency */
  console.log('\n-- T03 index consistency --');
  if (jsYaml) {
    const iss = checkIndexConsistency(indexEntries, recordFiles, exists);
    const total = iss.missing.length + iss.orphans.length + iss.duplicateIds.length;
    total === 0 ? pass('T03 index <-> records consistent (' + indexEntries.length + ' indexed, ' + recordFiles.length + ' on disk)') : fail('T03 index inconsistencies', JSON.stringify(iss));
  } else skip('T03 index consistency', 'js-yaml not resolvable');

  /* T04 reference resolution */
  console.log('\n-- T04 reference resolution --');
  if (jsYaml) {
    const known = new Set(indexEntries.map((e) => e.id));
    const sourceRecords = [];
    const knowledgeRecords = [];
    for (const f of recordFiles) {
      let rec;
      try { rec = jsYaml.load(fs.readFileSync(path.join(brainRoot, f), 'utf8')); } catch (e) { fail('T04 ' + f + ' unreadable', e.message); continue; }
      if (!rec) continue;
      known.add(rec.id);
      if (f.indexOf('knowledge/') === 0) knowledgeRecords.push(rec); else sourceRecords.push(rec);
    }
    const dangling = checkReferences(knowledgeRecords, known);
    dangling.length === 0 ? pass('T04 all knowledge references resolve (' + knowledgeRecords.length + ' records)') : fail('T04 dangling references', dangling.join('; '));

    /* T05 required fields */
    console.log('\n-- T05 required fields --');
    const missing = [];
    for (const rec of sourceRecords) {
      const m = missingFields(rec, SOURCE_REQUIRED);
      if (m.length) missing.push((rec.id || '?') + ' source missing [' + m.join(', ') + ']');
    }
    for (const rec of knowledgeRecords) {
      const m = missingFields(rec, KNOWLEDGE_REQUIRED);
      if (m.length) missing.push((rec.id || '?') + ' knowledge missing [' + m.join(', ') + ']');
      for (const c of rec.claims || []) {
        const cm = missingFields(c, CLAIM_REQUIRED);
        if (cm.length) missing.push((rec.id || '?') + ' claim missing [' + cm.join(', ') + ']');
      }
    }
    missing.length === 0 ? pass('T05 all records carry required fields') : fail('T05 missing fields', missing.join('; '));

    /* T06 snapshot + locator integrity */
    console.log('\n-- T06 snapshot & locator integrity --');
    const snap = checkSnapshots(sourceRecords, brainRoot);
    const locs = checkLocators(knowledgeRecords, brainRoot);
    const s6 = snap.concat(locs);
    s6.length === 0 ? pass('T06 snapshots and locators intact') : fail('T06 integrity problems', s6.join('; '));

    /* T11 supersede semantics */
    console.log('\n-- T11 supersede semantics --');
    const sup = checkSupersede(knowledgeRecords, known);
    sup.length === 0 ? pass('T11 supersede chains resolve, current claims present') : fail('T11 supersede problems', sup.join('; '));

    /* T09 search emulation */
    console.log('\n-- T09 index-first + keyword search --');
    if (indexEntries.length > 0) {
      const first = indexEntries.find((e) => (e.title || '').length >= 8) || indexEntries[0];
      const kw = (first.title || 'x').split(/\s+/)[0].toLowerCase();
      const idxHits = indexEntries.filter((e) => ((e.title || '') + ' ' + (e.summary || '')).toLowerCase().indexOf(kw) !== -1);
      const hits = [];
      for (const f of recordFiles) {
        if (fs.readFileSync(path.join(brainRoot, f), 'utf8').toLowerCase().indexOf(kw) !== -1) hits.push(f);
      }
      const ok = idxHits.some((e) => e.id === first.id) && hits.length >= 1;
      ok ? pass('T09 keyword "' + kw + '" found by index filter (' + idxHits.length + ' entries) and keyword search (' + hits.length + ' records)') : fail('T09 search for "' + kw + '" failed', 'indexHits=' + idxHits.length + ', fileHits=' + hits.length);
    } else skip('T09 search', 'index is empty (clean kit)');
  } else { skip('T04 references', 'no yaml'); skip('T05 fields', 'no yaml'); skip('T06 snapshots', 'no yaml'); skip('T09 search', 'no yaml'); skip('T11 supersede', 'no yaml'); }

  /* T07 log integrity */
  console.log('\n-- T07 log integrity --');
  if (jsYaml && logData) {
    const li = checkLogIntegrity(logData);
    const t7 = li.dupIds.length + li.badTimestamps.length + li.missing.length;
    t7 === 0 ? pass('T07 ' + ((logData.events || []).length) + ' log events valid') : fail('T07 log problems', JSON.stringify(li));
  } else skip('T07 log integrity', 'log.yaml not parseable in this mode');

  /* T08 privacy scan */
  console.log('\n-- T08 privacy scan --');
  const privacyHits = [];
  const scanFiles = allYaml.concat(listYamlUnder(brainRoot, 'knowledge').map(function (f) { return f; }));
  const mdFiles = [];
  (function walkMd(d) {
    if (!fs.existsSync(d)) return;
    const ents = fs.readdirSync(d, { withFileTypes: true });
    for (const ent of ents) {
      if (ent.name === '.write-lock' || ent.name === 'projections' || ent.name === '.git') continue;
      const full = path.join(d, ent.name);
      if (ent.isDirectory()) walkMd(full);
      else if (ent.name.endsWith('.md')) mdFiles.push(rel(path.relative(brainRoot, full)));
    }
  })(brainRoot);
  for (const f of allYaml.concat(mdFiles)) {
    const hits = privacyScanText(fs.readFileSync(path.join(brainRoot, f), 'utf8'));
    for (const h of hits) privacyHits.push(f + ': ' + h);
  }
  privacyHits.length === 0 ? pass('T08 no secret-like patterns in ' + allYaml.length + ' yaml + ' + mdFiles.length + ' md files') : fail('T08 secret-like content found', privacyHits.join('; '));

  /* T10 fingerprint KAT */
  console.log('\n-- T10 fingerprint KAT --');
  const KAT = [
    ['abc', 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad'],
    ["FAIL: settings.maintenanceDay expected 'wednesday' but was 'monday'", 'f589fbc1b99d8086508a1fb4b39ec8b66ab410d86f342c5baf357d536469929b'],
  ];
  for (const k of KAT) {
    portableFingerprint(k[0]) === 'portable-v1-' + k[1] ? pass('T10 KAT ok (' + k[0].slice(0, 28) + '...)') : fail('T10 KAT mismatch', 'expected portable-v1-' + k[1]);
  }

  /* T12 lock state (read-only) */
  console.log('\n-- T12 write-lock state (read-only check) --');
  const lockDir = path.join(brainRoot, '.write-lock');
  if (!fs.existsSync(lockDir)) pass('T12 no write lock present (no stuck writer)');
  else {
    const owner = path.join(lockDir, 'owner.yaml');
    fail('T12 stuck .write-lock/ directory present' + (fs.existsSync(owner) ? ' with owner.yaml: ' + fs.readFileSync(owner, 'utf8').replace(/\n/g, ' | ') : ''));
  }

  /* T13 protocol regression */
  console.log('\n-- T13 protocol & autonomy regression --');
  if (exists('agents/protocol.yaml')) {
    const proto = fs.readFileSync(path.join(brainRoot, 'agents/protocol.yaml'), 'utf8');
    proto.indexOf('brain_first') !== -1 ? pass('T13 protocol mandates brain_first') : fail('T13 protocol missing brain_first');
    (proto.indexOf('autonomy') !== -1 && proto.indexOf('self_triggering') !== -1) ? pass('T13 protocol has autonomy block') : fail('T13 protocol missing autonomy/self_triggering');
  } else fail('T13 agents/protocol.yaml missing');
  for (const spec of [[ 'AGENTS.md', 'Brain-first' ], [ 'CLAUDE.md', 'Brain-first' ], [ 'START.md', 'Autonomes Verhalten' ]]) {
    const f = spec[0];
    if (exists(f)) {
      const t = fs.readFileSync(path.join(brainRoot, f), 'utf8');
      t.indexOf(spec[1]) !== -1 ? pass('T13 ' + f + ' contains "' + spec[1] + '"') : fail('T13 ' + f + ' missing "' + spec[1] + '"');
    } else fail('T13 ' + f + ' missing');
  }

  /* T14 negative battery (in-memory, no filesystem changes) */
  console.log('\n-- T14 negative battery (defects must be detected) --');
  const badYaml = 'a: [unclosed\nb: {';
  if (jsYaml) {
    let threw = false;
    try { jsYaml.load(badYaml); } catch (e) { threw = true; }
    threw ? pass('T14-N1 broken YAML rejected by parser') : fail('T14-N1 broken YAML accepted');
  } else skip('T14-N1 broken YAML', 'no parser');
  const n2 = checkIndexConsistency([{ id: 'x/a', path: 'knowledge/x/a.yaml' }], [], function () { return false; });
  n2.missing.length === 1 ? pass('T14-N2 missing record path detected') : fail('T14-N2 missing record path NOT detected');
  const n3 = checkIndexConsistency([], ['knowledge/orphan.yaml'], function () { return true; });
  n3.orphans.length === 1 ? pass('T14-N3 orphan record detected') : fail('T14-N3 orphan record NOT detected');
  const n4 = checkReferences([{ id: 'k/x', sources: ['source/unknown/none'], related: [], claims: [] }], new Set([ 'k/x' ]));
  n4.length === 1 ? pass('T14-N4 dangling reference detected') : fail('T14-N4 dangling reference NOT detected');
  const n5 = checkLogIntegrity({ events: [
    { id: 'e/1', timestamp: '2026-11-30T00:00:00Z', action: 'ingest', actor: 't' },
    { id: 'e/1', timestamp: '2026-11-30T01:00:00Z', action: 'ingest', actor: 't' },
  ] });
  n5.dupIds.length === 1 ? pass('T14-N5 duplicate log event id detected') : fail('T14-N5 duplicate event id NOT detected');
  const n6 = privacyScanText('api_key: sk-abcdef0123456789abcdef');
  n6.length >= 1 ? pass('T14-N6 secret material detected (' + n6.length + ' patterns)') : fail('T14-N6 secret material NOT detected');
  const clean = privacyScanText('Wartungsfenster Gartenlicht Mittwoch 20 Uhr.');
  clean.length === 0 ? pass('T14-N7 clean text passes privacy scan') : fail('T14-N7 clean text flagged', clean.join('; '));

  /* T15 Task-4 disposable E2E summary contract */
  console.log('\n-- T15 Task-4 E2E summary contract --');
  const task4 = checkTask4Summary(brainRoot);
  if (task4.missing) skip('T15 Task-4 E2E summary', 'task-4-e2e-summary.json not present (normal product fixture)');
  else task4.issues.length === 0 ? pass('T15 Task-4 E2E summary and categories valid') : fail('T15 Task-4 E2E summary invalid', task4.issues.join('; '));

  /* T16 language policy (brain German, code English) */
  console.log('\n-- T16 language policy --');
  const brainYamlText = exists('brain.yaml') ? fs.readFileSync(path.join(brainRoot, 'brain.yaml'), 'utf8') : '';
  if (brainYamlText.indexOf('language_policy') !== -1 && /brain_content:\s*de/.test(brainYamlText)) {
    const GERMAN_MARKERS = [' f\u00fcr ', ' muss ', ' wird ', ' und ', ' nicht ', ' ist '];
    const codeBad = [];
    (function walkCode(d) {
      if (!fs.existsSync(d)) return;
      for (const ent of fs.readdirSync(d, { withFileTypes: true })) {
        const full = path.join(d, ent.name);
        if (ent.isDirectory()) { if (ent.name !== 'test-brain') walkCode(full); continue; }
        if (!/\.(py|js|sh|ps1|rb)$/.test(ent.name)) continue;
        const t = fs.readFileSync(full, 'utf8');
        if (GERMAN_MARKERS.some((m) => t.indexOf(m) !== -1)) codeBad.push(rel(path.relative(brainRoot, full)));
      }
    })(path.join(brainRoot, 'tools'));
    const docBad = [];
    for (const docName of ['AGENTS.md', 'START.md']) {
      if (!exists(docName)) { docBad.push(docName + ' missing'); continue; }
      const t = fs.readFileSync(path.join(brainRoot, docName), 'utf8');
      if (!/muss|verbindlich|Projekt/.test(t)) docBad.push(docName + ' lacks German content');
    }
    (codeBad.length === 0 && docBad.length === 0) ? pass('T16 language policy: brain German, code English') : fail('T16 language policy violated', codeBad.concat(docBad).join('; '));
  } else {
    skip('T16 language policy', 'language_policy not declared in brain.yaml');
  }

  /* summary */
  const result = failed > 0 ? 'FAIL' : 'PASS';
  const degraded = !jsYaml;
  console.log('\n=== Test Summary ===');
  console.log('Passed: ' + passed + ', Failed: ' + failed + ', Skipped: ' + skipped);
  console.log('PARSER_STATUS: ' + (degraded ? 'degraded' : 'full'));
  console.log('SUMMARY_JSON: ' + JSON.stringify({ schema: 'project-brain-test-summary-v1', passed: passed, failed: failed, skipped: skipped, result: result, degraded: degraded, parser_status: degraded ? 'degraded' : 'full' }));
  if (failed > 0) { console.log('RESULT: FAIL'); process.exitCode = 1; }
  else if (degraded) console.log('RESULT: PASS (degraded parser, ' + skipped + ' checks skipped)');
  else if (skipped > 0) console.log('RESULT: PASS (' + skipped + ' checks skipped)');
  else console.log('RESULT: PASS (all checks green)');
}

const target = process.argv[2] ? path.resolve(process.argv[2]) : path.resolve(__dirname, '..', '..');
runTests(target);
