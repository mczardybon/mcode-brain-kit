# Übergabe: Projekt-Brain

## Pflichtinhalt jeder Übergabe an einen anderen Agenten

1. Preflight-Ergebnis (`PREFLIGHT: PASS`, kanonischer Root `<projektroot>/.projekt-brain`).
2. Bootstrap-Ergebnis inkl. aktiver Parser (`READY (full parsers)` oder ausdrücklich
   `fallback parser`).
3. Zitierte Knowledge-/Source-IDs mit Locatoren für alles, was aus dem Brain stammt.
4. Geänderte Pfade, Validierungsergebnis, Commit-Hash, Push-Status (oder „Push unvollständig").
5. Brain-Auffüllung: entweder die neuen Brain-Records (Pfade + IDs) oder der Marker
   `[brain-aeuffellung] keine neuen Entscheidungen` (Stop-Regel 6).

## Falschinstallation ist ausgeschlossen

Ein Brain außerhalb des Projekts wird vom Preflight hart abgelehnt (Exit 1,
`external PROJECT_BRAIN_PATH` / `canonical .projekt-brain directory is missing`).
Ein zweites Brain im Projekt wird ebenfalls abgelehnt. Es gibt genau einen gültigen Ort:
`<projektroot>/.projekt-brain/`, Git-getrackt und gepusht.

## Sprache

Brain-Inhalt Deutsch, Code Englisch — maschinell geprüft durch T16 in beiden Runnern.
Ausnahme: `handoff/` bleibt in der Sprache des Besitzers.

## Wenn das Brain noch leer ist

Erst Onboarding nach `onboarding/NEUES-PROJEKT.md` (neues Projekt: zuerst den Menschen
fragen, dann recherchieren, dann füllen) oder `onboarding/BESTEHENDES-PROJEKT.md`
(bestehendes Projekt: Scan, Architektur, Entscheidungs-Rekonstruktion). Arbeit beginnt
erst nach gefülltem, validiertem, committetem Brain.

