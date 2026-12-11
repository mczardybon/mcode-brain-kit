# mcode-brain-kit | Installation (Schritt-für-Schritt)

## 1. Voraussetzungen prüfen

```bash
# Python (Pflicht, 3.9+)
python --version

# Git (empfohlen)
git --version

# PyYAML (empfohlen, für volle Validierung)
python -c "import yaml; print(yaml.__version__)"
```

Fehlt PyYAML:
```bash
pip install pyyaml
```

## 2. Installation

### Windows
```powershell
powershell -ExecutionPolicy Bypass -File install\install.ps1
```

### macOS / Linux
```bash
bash install/install.sh
```

### Manuell
```bash
# Tools
cp tools/*.py tools/*.json ~/.minimax/tools/

# Template
cp -r brain-template/ ~/.minimax/brain-template/

# Hooks
python ~/.minimax/tools/install-hooks.py --target ~/.minimax
```

## 3. Verifikation

```bash
python install/verify-install.py
# Erwartet: VERIFY: PASS
```

## 4. In ein Projekt übernehmen

### Auto (empfohlen)
Einfach ein Projekt in MiniMax Code öffnen. Der Brain-Gate legt das
`.projekt-brain/` automatisch aus dem Template an.

### Manuell
```bash
python ~/.minimax/brain-template/install-brain.py --project /pfad/zum/projekt
```

### Per Clone
```bash
git clone <repo-url> my-project
cd my-project
python .projekt-brain/tools/brain-preflight.py --project-root .
# Erwartet: PREFLIGHT: PASS
```

## 5. Tests ausführen

```bash
python tests/run-all.py
# Erwartet: 8/8 PASS
```

## 6. Brain in Git committen

```bash
cd /pfad/zum/projekt
git add .projekt-brain/
git commit -m "feat: add project brain"
git push
```

Das Brain ist Teil des Projekts, kein externer Vault.

## Fehlerbehebung

| Problem | Lösung |
|---|---|
| `PREFLIGHT: FAIL` | Brain-Root nicht eindeutig; `PROJECT_BRAIN_PATH` entfernen |
| `DEGRADED` im Validator | PyYAML fehlt; `pip install pyyaml` |
| Hooks nicht aktiv | `python ~/.minimax/tools/install-hooks.py --target ~/.minimax` erneut |
| Test T07 FAIL | Router-Catalogs fehlen; `python tools/router-probe.py` |
