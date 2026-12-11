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

## Sprache (verbindlich, maschinell geprüft)

- **Brain-Inhalt ist Deutsch**: Wissens-, Quellen- und Entscheidungs-Records, Index, Log,
  Verträge, Onboarding, README, Projektionen, menschliche Erklärungen.
- **Code ist strikt Englisch (STRICT ENGLISH FOR CODE)**: Jeglicher Quellcode, den ein Agent
  schreibt, generiert oder anpasst — einschließlich aller Skripte und Programme unter `tools/`
  und im Projekt, aller Variablen-, Funktions-, Klassen- und Modul-Bezeichner, aller Kommentare,
  Docstrings, Log- und Fehlermeldungen, Testnamen, Test-Strings und Konfigurations-Schlüssel —
  muss **vollständig in englischer Sprache** verfasst sein.
- **Absolutes Verbot im Quellcode**: Es dürfen **keinerlei deutsche Wörter, deutsche Begriffe
  oder deutsche Umlaut-Schreibweisen** im Quellcode existieren (weder in Logik, Bezeichnern,
  Kommentaren noch in Textausgaben oder Fehlermeldungen des Codes).
- YAML-Schlüssel bleiben englisch (Maschinenschnittstelle); menschenlesbare Werte in Brain-Records
  sind Deutsch.
- Die Test-Runner prüfen diese Regel (T16). Ein Verstoß ist ein Testfehler, keine Stilfrage.
- Ausnahme `handoff/`: Dieses täglich gelesene Protokoll bleibt in der Sprache seines Besitzers.