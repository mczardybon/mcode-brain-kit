# -*- coding: utf-8 -*-
"""skill-router.py - waehlt automatisch die besten Skills fuer eine Aufgabe.

Zwei Betriebsarten:
  python skill-router.py                    # Hook-Modus: liest Payload von stdin,
                                            # gibt GENAU EINE Kontextzeile aus
  python skill-router.py --task "..."       # manuelle Empfehlung (Top 3)
  python skill-router.py --task "..." --json
  python skill-router.py --list             # Katalog anzeigen
  python skill-router.py --refresh          # Katalog neu aufbauen

Datenquellen (nur lesend):
  local_runtime_skill_usage (SQLite)  -> autoritative Skill-Keys (194)
  SKILL.md-Frontmatter auf der Platte -> Beschreibungen fuer das Matching

WICHTIG: Der Hook beendet sich IMMER mit Exit-Code 0. Ein Fehler hier darf
niemals einen Chat blockieren (Exit 2 waere blockierend).

MCP: the embedded MCP clause is NOT shown on the [SKILL-ROUTING] display line
anymore; MCP display lives in mcp-router.py ([MCP-ROUTING]). The MCP
recommendation is decision support only (skill routing + gap detection) and
stays in this module.
"""
import hashlib
import io
import json
import os
import re
import sqlite3
import sys
import time

HOME = os.path.expanduser("~")
MINIMAX = os.path.join(HOME, ".minimax")
DB = os.path.join(MINIMAX, "v2", "sqlite", "runtime-state.sqlite")
PLUGIN_CACHE = os.path.join(MINIMAX, "v2", "plugin-cache")
TOOLS = os.path.join(MINIMAX, "tools")
CACHE = os.path.join(TOOLS, "skill-catalog.json")
DEBUG_LOG = os.path.join(TOOLS, "skill-router.log")
CACHE_MAX_AGE = 6 * 3600

SKILL_ROOTS = [
    os.path.join(MINIMAX, ".builtin-skills"),
    os.path.join(MINIMAX, "skills"),
    os.path.join(MINIMAX, "plugins"),
]

PROJECT_ROOT = None
BRAIN_CONTEXT = re.compile(
    r"brain|gedaechtnis|ged\u00e4chtnis|memory|wissen|quelle|entscheidung|zitier|zweites gehirn|projekt.?brain",
    re.I,
)


def set_project_root(root):
    """Set the project root used for project-local brain skills."""
    global PROJECT_ROOT
    try:
        PROJECT_ROOT = str(root) if root else None
    except Exception:
        PROJECT_ROOT = None


def brain_skill_roots():
    """<project>/.projekt-brain/skills for the current project, if it exists."""
    out = []
    for base in (PROJECT_ROOT, os.getcwd()):
        if not base:
            continue
        path = os.path.join(str(base), ".projekt-brain", "skills")
        if os.path.isdir(path) and path not in out:
            out.append(path)
    return out


def has_brain_context(prompt):
    return bool(BRAIN_CONTEXT.search(prompt or ""))


def filter_brain(catalog, prompt):
    """Brain skills only participate when the prompt is about the brain."""
    if has_brain_context(prompt):
        return catalog
    return [entry for entry in catalog if entry.get("source") != "brain"]


def fmt_brain_first(event):
    head = "[SKILL-ROUTING " + event + "]" if event and event != "?" else "[SKILL-ROUTING]"
    return (head + " Projekt-Brain: erst python .projekt-brain/tools/brain-search.py \"<begriff>\" --dir all, "
            "Evidence oeffnen und mit Knowledge-ID, Source-ID, Locator belegen - neue Faehigkeiten erst "
            "vorschlagen, wenn das Brain die Frage nicht beantwortet.")


def brain_clause(picks):
    names = [str(key).split(":", 1)[1] for key, _c, _r in picks if str(key).startswith("brain:")]
    if not names:
        return ""
    return ("Projekt-Brain-Skills: " + ", ".join(names[:3]) +
            " (nicht ueber das skill-Tool ladbar - lies .projekt-brain/skills/<name>/SKILL.md).")


# Aufgabenmuster -> Kandidaten (hohe Praezision, deutsch + englisch).
# Nur Keys, die in der Registry existieren; unbekannte werden verworfen.
ALIASES = [
    # Projekt-Brain: eigene Skills, nur im Brain-Kontext empfohlen (05.12.2026)
    (r"brain.?search|im brain (nachsehen|suchen)|wissen aus dem brain|zweites gehirn",
     ["brain:second-brain-retrieve", "brain:second-brain"]),
    (r"(ins|in das) brain (aufnehmen|schreiben)|brain (fuellen|befuellen|ingest)|"
     r"quelle.{0,20}brain|knowledge.?(record|eintrag)", ["brain:second-brain-ingest"]),
    (r"brain.{0,15}(pflegen|warten|pruefen|validieren|reparieren)|brain kaputt",
     ["brain:second-brain-maintain"]),
    # WP15-009 (09.12.2026): Ideenfindung, Konzept- und Architektur-Entwurf sind
    # Brainstorming - nicht Produkt-Hilfe. Ohne diese Regel fiel der Task
    # "Brainstorm architecture for a real-time collaboration feature" auf
    # minimax-code-product (Teilwort "abo" in "collabor-abo-ration", Regel 86)
    # und der passende Skill blieb unter der 0.85-Schwelle.
    (r"brainstorm\w*|ideen.{0,12}(sammel|find|entwickel)|"
     r"konzept.{0,15}(erstell|entwickel|schreib)|"
     r"architektur.{0,15}(entwerf|entwurf|brainstorm|design)|"
     r"architecture.{0,20}(brainstorm|design)|design.{0,10}architecture",
     ["superpowers:brainstorming", "superpowers:writing-plans"]),
    # Nachtrag 05.12.: Luecken aus dem breiten Genauigkeitstest
    (r"video.?story|story.{0,18}video|aus.{0,12}bildern.{0,15}(video|story)", ["video-story-generator"]),
    (r"bewegung.{0,20}(analys|video)|bewegungsanalyse|pose.{0,12}analys", ["video-motion-analysis"]),
    (r"g.?code|slicer|drucker.{0,12}(datei|code)", ["text-to-cad:gcode", "cq-viewer:3d-print-check"]),
    (r"(leg|lege|erstelle|fuege).{0,25}agent.{0,12}\ban\b|neuen agent", ["agent-manage", "create-agent"]),
    (r"visualisier", ["visual-page", "diagram-design:diagram-design", "interactive-visualization-architect"]),
    (r"preis.{0,22}(bestimm|setz|kalkulier|find)|(bestimm|setz|kalkulier|find).{0,25}preis|\bpricing\b|preisgestaltung", ["marketing-skills:pricing", "marketing-skills:marketing-plan"]),
    (r"lead.{0,18}(find|generier)|b2b.?lead|akquise", ["b2b-lead-generation", "sales-power-map"]),
    (r"\bpaper\b|publikation|peer.?review|studie.{0,15}(fass|analys|review)", ["academic-reviewer", "academic-research-assistant"]),
    (r"menschlicher|menschlich.{0,15}schreib|humanisier|\bhumanize\b", ["humanizer:humanizer"]),
    (r"(steuer|bedien|automatisier).{0,20}(desktop|computer|maus)|desktop.{0,15}(steuer|klick)", ["computer-use:computer-use"]),
    # Wortstellung-unabhaengige Regeln zuerst (hoechste Prioritaet bei Gleichstand)
    (r"review.{0,12}(code|diff|branch)|code.?review|pruef.{0,12}(code|diff)", ["code-review", "mattpocock-skills:code-review", "superpowers:requesting-code-review"]),
    # WP15-002: implementation work must outrank a git modifier. "Create a new
    # feature branch and implement a REST API endpoint" fired the git alias on
    # the bare word "branch" and routed to github-workflow (92 %). The rule sits
    # above the git alias with more headroom than the maximum frecency bonus
    # (0.02), so a heavily used git skill cannot push it out again. Work on
    # tooling domains (skill, plugin, agent, extension, tests, docs, review)
    # keeps its own precise rules and is excluded here.
    (r"(?!.*\b(tests?|unit.?test|tdd|jest|pytest|review|audit|debug|documentation|"
     r"dokumentation|readme|skill|plugin|agents?|mcp|extension|statusleiste)\b)"
     r"(implement|implementier|entwickel|build|bau|erstell|create|schreib|ergaenz|ergänz|erweiter).{0,40}"
     r"(feature|funktion|funktionalit|endpoint|endpunkt|schnittstelle|"
     r"komponente|component|frontend|mikroservice|microservice|benutzeroberfl)",
     ["senior-fullstack-developer:frontend-dev", "senior-fullstack-developer:engineering-workflow"]),
    (r"(generier|erstell|mach|zeichne|mal|bau).{0,22}bild", ["image-generation:image-generation", "image-craft", "minimax-photo:minimax-photo"]),
    (r"(erstell|bau|schreib|mach|generier).{0,22}pdf", ["pdf:pdf", "minimax-pdf"]),
    (r"(erstell|bau|schreib|mach|generier).{0,22}(excel|tabelle)", ["excel:xlsx", "minimax-xlsx"]),
    (r"(erstell|bau|schreib|mach).{0,22}(word|dokument)", ["word:docx", "minimax-docx"]),
    # WP15-007 (09.12.2026): Eine englische Stakeholder-/Business-Praesentation ist
    # ein Consulting-Deck. Der McKinsey-Generator ist dann der Top-Treffer, nicht der
    # generische PPTX-Bauer. Muss VOR den generischen Presentation-Regeln stehen.
    (r"(stakeholder|business|consulting|executive|investor|board|strategy|strategic|"
     r"quarterly|roadmap|market).{0,30}(presentation|slide.?deck|slide.?show|slides)|"
     r"(presentation|slide.?deck|slide.?show|slides).{0,30}(stakeholder|business|consulting|"
     r"executive|investor|board|strategy|strategic|quarterly|roadmap|market)",
     ["mckinsey-presentation-generator", "ppt:pptx", "pptx-generator"]),
    (r"(erstell|bau|schreib|mach).{0,22}(praesentation|präsentation|slides|vortrag)", ["ppt:pptx", "pptx-generator", "html-presentation-generator"]),
    (r"(erstell|bau|entwickel|reparier|schreib).{0,22}plugin", ["plugin-creator", "plugin-management"]),
    (r"(erstell|bau|schreib|verbesser).{0,22}skill", ["skill-creator", "skill-refiner", "superpowers:writing-skills"]),
    (r"(erstell|anleg|konfigurier|loesch).{0,22}agent", ["agent-manage", "create-agent"]),
    (r"verwalt.{0,25}(session|chat)|(session|chat).{0,25}verwalt", ["session-manage", "session-dispatch"]),
    (r"sortier.{0,25}(ordner|verzeichnis|download)|\baufraeum|\baufräum", ["tidy-folder"]),
    (r"recherchier|\brecherche\b|research", ["deep-research", "mattpocock-skills:research", "academic-reviewer"]),
    (r"(erstell|mach|zeichne|bau).{0,22}diagramm", ["diagram-design:diagram-design", "visual-page", "interactive-visualization-architect"]),
    (r"(bau|erstell|mach).{0,22}landing.?page", ["landing-page-builder", "frontend-design:frontend-design", "superdesign:superdesign"]),
    (r"\bpdf\b|latex.{0,12}pdf|pdf.{0,12}(erstell|generier|bau|schreib)", ["pdf:pdf", "minimax-pdf"]),
    (r"\bexcel\b|xlsx|\bcsv\b|tabelle.{0,15}(erstell|bau|analys|formatier)|spreadsheet", ["excel:xlsx", "minimax-xlsx"]),
    (r"\bword\b|docx|serienbrief|lebenslauf|bewerbung.{0,10}(schreib|erstell)", ["word:docx", "minimax-docx"]),
    (r"powerpoint|pptx|praesentation|präsentation|\bslides?\b|vortrag.{0,10}(bau|erstell)", ["ppt:pptx", "pptx-generator", "html-presentation-generator"]),
    (r"video.{0,12}(schnitt|schneid|cut)|untertitel|subtitle|timeline.{0,10}video|reel", ["cutline:cutline"]),
    (r"video.{0,12}(erstell|generier|produzier)|werbevideo|\bugc\b", ["minimax-video:lucid", "arcads-video-creator", "video-creater:write-h3-prompts"]),
    (r"video.{0,15}(analys|bewegung|pose)|bewegungsanalyse", ["video-motion-analysis"]),
    (r"bild.{0,12}(erstell|generier|bau)|\bimagegen\b|illustration|poster|\blogo\b|motiv.{0,8}erstell", ["image-generation:image-generation", "image-craft", "minimax-photo:minimax-photo"]),
    (r"\bicon\b.{0,12}(erstell|generier)|app.?icon", ["icon-maker"]),
    (r"\bsticker\b|\bgif\b.{0,12}(erstell|generier)", ["gif-sticker-maker"]),
    (r"3d.?druck|\bstl\b|\bfdm\b|bambu|prusa|overhang|support.{0,10}druck", ["cq-viewer:3d-print-check"]),
    (r"cadquery|openscad|parametric.{0,10}(cad|modell)|\bcad\b.{0,10}(erstell|bau|modell)", ["cq-viewer:parametric-3d-printing", "text-to-cad:cad"]),
    (r"mini.?app", ["miniapp-creator"]),
    (r"plugin.{0,15}(erstell|bau|entwickel|reparier)|plugin.?paket", ["plugin-creator", "plugin-management"]),
    (r"extension.{0,15}(erstell|bau)|statusleiste|sidebar.?band", ["extension-creator"]),
    (r"skill.{0,15}(erstell|bau|schreib|verbesser)|neuen skill", ["skill-creator", "skill-refiner", "superpowers:writing-skills"]),
    (r"skill.{0,15}(install|verwalt|find|loesch)|warum.{0,20}skill.{0,10}fehlt", ["skill-management"]),
    # Neues Projekt anlegen (06.12.2026): Ordner + project_create + project_list-Verifikation
    (r"(erstell\w*|anleg\w*|leg an|lege an|mach|mache|initialisier\w*|init|bootstrap|starte|"
     r"setz auf|richt ein|create|creating|set up).{0,25}(projekt|project|workspace|ordner|folder)|"
     r"(projekt|project|workspace|ordner|folder).{0,20}(erstell\w*|anleg\w*|neues?|\bnew\b|create)|"
     r"\bnew (project|workspace)\b|neues (projekt|workspace)|(projekt|project) (create|setup)",
     ["project-create"]),
    # Projekt HART loeschen (12.2026): Registry + Chats + Dateien + Papierkorb
    (r"(projekt|project|workspace|ordner|folder).{0,25}(loesch|l[öo]sch|delete|wipe|kill|restlos|purge)|"
     r"(loesch|l[öo]sche|delete|wipe|kill|restlos|purge).{0,25}"
     r"(projekt|project|workspace|ordner|folder)", ["project-removal"]),
    # Projekt entfernen/archivieren, REVERSEL (12.2026): Dateien ins zentrale Archiv
    (r"(projekt|project|workspace|ordner|folder).{0,25}(entfern|archivier|archive|remove|ausblend)|"
     r"(entfern|archivier|archive|remove|ausblend).{0,25}"
     r"(projekt|project|workspace|ordner|folder)", ["project-archive"]),
    (r"agent.{0,15}(erstell|anlegen|konfigurier|loesch)|welche agents", ["agent-manage", "create-agent"]),
    (r"\bcron\b|zeitplan|taeglich|täglich|jeden tag|jede stunde|schedule", ["cron-manage"]),
    # WP15-002: the bare word "branch" moved to the lower ranked git-ops rule
    # below; here only unambiguous git/GitHub operations remain.
    (r"\bgit\b|commit|pull.?request|\bpr\b|merge|push", ["github:github-workflow", "github-explore:github-explore"]),
    (r"code.?review|review.{0,10}code|pruef.{0,10}(code|diff)|review.{0,10}(diff|branch)", ["code-review", "mattpocock-skills:code-review", "superpowers:requesting-code-review"]),
    # WP15-005: "verify/check ... before release/deployment" is a completion gate,
    # not a website deployment. Needs a precise rule above the deploy alias.
    (r"(verify|verifizier|pruef|prüf|check|validate|bestaetig|bestätig|abnehm).{0,35}"
     r"(deployment|release|freigabe|abnahme|lieferung|auslieferung)|"
     r"(deployment|release|freigabe|abnahme).{0,35}(verify|verifizier|pruef|prüf|check|validate)|"
     r"verification.{0,20}(before|prior)|"
     r"(before|vor).{0,20}(release|freigabe).{0,20}(check|pruef|prüf|verify)",
     ["superpowers:verification-before-completion"]),
    (r"\bdebug|fehler.{0,15}(such|find)|bug.{0,10}(find|fix)|reproduzier", ["superpowers:systematic-debugging", "mattpocock-skills:diagnosing-bugs", "mavis-doctor"]),
    (r"\btdd\b|test.?driven|unit.?test|test.{0,10}(schreib|erstelle)|regressionstest", ["superpowers:test-driven-development", "mattpocock-skills:tdd"]),
    # WP15-010 (09.12.2026): A security audit of an auth flow is review-only work. The
    # WP15-006 rule below matched "authentication" first and recommended fullstack-dev
    # (91 %), although that Skill's own description excludes "formal review-only
    # requests". This rule must therefore sit above the auth rule. WP15 expected
    # senior-fullstack-developer:security-audit, but the plugin ships only
    # engineering-workflow, frontend-dev and fullstack-dev (verified in the registry and
    # the official plugin cache), so the available review Skill is code-review.
    (r"(audit|auditier\w*|pruef\w*|prüf\w*|review|check|bewert\w*|haert\w*|härt\w*).{0,30}"
     r"(sicherheit|security|owasp|schwachstelle\w*|vulnerab\w*|auth\w*|\bjwt\b|\blogin\b|\bsso\b)|"
     r"(sicherheit|security|owasp|schwachstelle\w*|vulnerab\w*).{0,30}"
     r"(audit|pruef\w*|prüf\w*|review|check)",
     ["code-review", "senior-fullstack-developer:engineering-workflow"]),
    # WP15-006: cross-layer application work (login, JWT/OAuth, API, database) belongs to
    # the full-stack plugin. Without this rule the token path alone scores 0.749 and the
    # 0.85 threshold discards the correct pick, so the task routed nowhere.
    (r"full.?stack|\bjwt\b|\boauth\b|authentifizier|authentication|\blogin\b|\bsso\b|"
     r"rest.?api|restful|\bgraphql\b|passwort.{0,12}(hash|speicher|pruef)|session.?cookie",
     ["senior-fullstack-developer:fullstack-dev", "senior-fullstack-developer:engineering-workflow"]),
    (r"refactor|architektur.{0,15}(verbesser|review)|technische schuld|codebase.{0,10}struktur", ["mattpocock-skills:improve-codebase-architecture", "superpowers:writing-plans"]),
    # WP15-002: pure git-ops asks (branch, rebase, cherry-pick) stay with the
    # git skills, but they rank below the implementation rule on purpose.
    (r"branch(es)?|branch.?strateg|verzweig|\brebase\b|cherry.?pick|merge.?konflikt",
     ["github:github-workflow", "github-explore:github-explore"]),
    (r"recherche|research|literatur|quellen.{0,10}(pruef|sammel)|studie.{0,10}(analys|such)", ["deep-research", "mattpocock-skills:research", "academic-reviewer"]),
    (r"browser.{0,15}(bedien|steuer|automatis)|webseite.{0,15}(klick|formular)|screenshot.{0,10}web", ["mcode-browser:mcode-browser", "browser-use:control-in-app-browser"]),
    # WP15-008 (09.12.2026): Datenbank- und Query-Optimierung ist ein eigenes Thema.
    # Die generische Performance-Regel darunter kennt nur Web-Ladezeit und die
    # deutsche Form "optimier"; eine englische Aufgabe wie "Optimize database
    # queries for 10x performance improvement" erreichte allein ueber den
    # Token-Pfad nur 0.815 und fiel unter die 0.85-Schwelle. Der Router meldete
    # deshalb "kein Treffer", obwohl performance-experts:performance-optimization
    # Query-, Datenbank- und N+1-Arbeit ausdruecklich beschreibt.
    (r"(optimiz|optimis|verbesser|beschleunig|tuning|\btune\b|inefficient|\bslow\b|"
     r"latenz|latency|performance).{0,40}(database|datenbank|\bsql\b|quer(y|ies)|abfrage)|"
     r"(database|datenbank|\bsql\b|quer(y|ies)|abfrage).{0,40}"
     r"(optimiz|optimis|verbesser|beschleunig|tuning|\btune\b|inefficient|\bslow\b|"
     r"latenz|latency|performance)|"
     r"\bn\s*\+\s*1\b",
     ["performance-experts:performance-optimization", "performance-experts:performance"]),
    (r"chrome.?devtools|lcp|core.?web.?vitals|performance.{0,15}(mess|optimier)|ladezeit", ["chrome-devtools-mcp:chrome-devtools", "performance-experts:core-web-vitals", "performance-experts:performance"]),
    (r"feishu|\blark\b|bitable|多维表格", ["lark-tools", "feishu-webhook"]),
    (r"telegram.{0,15}(routing|weiterleit)|im.?routing|eingehende.{0,10}chat", ["im-routing"]),
    (r"x\.com|twitter|\btweet\b", ["x-link-reader"]),
    (r"obsidian|\bcanvas\b.{0,10}obsidian", ["obsidian-skills:obsidian-markdown", "obsidian-skills:obsidian-cli"]),
    # WP15-005: bare "deploy" grabbed every deployment checklist task. The alias
    # now requires a website/page object so deployment *verification* stays
    # with the completion gate above.
    (r"deploy.{0,25}(website|webseite|site|seite|frontend|html|page|projekt|seite)|"
     r"(website|webseite|site|seite|frontend|html|page|projekt).{0,25}(deploy|publish|veroeffentlich|veröffentlich)|"
     r"(veroeffentlich|veröffentlich).{0,25}(website|webseite|seite|site)|"
     r"online.{0,10}stell|website.{0,15}(publish|live)", ["deploy-website"]),
    (r"deployed.{0,10}website|website.{0,15}(aendern|ändern|anpassen)", ["edit-deployed-website"]),
    (r"landing.?page|startseite.{0,10}bau", ["landing-page-builder", "frontend-design:frontend-design", "superdesign:superdesign"]),
    (r"diagramm|fliessdiagram|flussdiagram|architekturdiagram|visualisier.{0,10}(seite|html)|schaubild", ["diagram-design:diagram-design", "visual-page", "interactive-visualization-architect"]),
    (r"html.{0,10}(bau|schreib|review)|markup|semantisch.{0,10}html", ["html5-markup"]),
    (r"session.{0,15}(verwalt|umbenenn|archiv|fork)|chat.{0,10}(liste|verlauf)|neue session", ["session-manage", "session-dispatch"]),
    (r"sidebar|seitenleiste|projekt.{0,10}(anleg|umbenenn)", ["sidebar-view", "sidebar-project", "sidebar-section"]),
    (r"panel|rechte.{0,10}leiste|datei.{0,10}(anzeig|oeffn)", ["panel-manage"]),
    (r"memory|gedaechtnis|gedächtnis|erinner|merken.{0,10}dauerhaft", ["memory-manage", "nowledge-mem:nowledge-mem", "powercontext:powercontext-project-context"]),
    (r"\bmcp\b.{0,15}(server|konfigurier|hinzufueg|entfern)", ["mcp-manage"]),
    (r"clickhouse|order by|merge.?tree", ["clickhouse-best-practices"]),
    (r"marketing|kampagne|pricing|preisgestaltung|positionierung|launch", ["marketing-skills:marketing-plan", "marketing-skills:copywriting", "marketing-skills:pricing"]),
    (r"\bseo\b|\bgeo\b|suchmaschinen|ranking", ["seo-geo-optimization-expert", "marketing-skills:seo-audit"]),
    (r"lead.{0,10}generier|b2b.{0,10}(kunden|sales)|vertrieb|akquise", ["b2b-lead-generation", "sales-power-map"]),
    (r"ordner.{0,15}(aufraeum|aufräum|sortier)|verzeichnis.{0,10}aufraeum", ["tidy-folder"]),
    (r"computer.{0,10}(bedien|steuer)|desktop.{0,10}automatis|maus.{0,10}klick", ["computer-use:computer-use"]),
    (r"archify|architekturdiagramm|workflow.?diagramm|sequenzdiagramm|datenfluss.?diagramm|lebenszyklus.?diagramm|erd.?diagramm|klassen.?diagramm|baum.?diagramm|zeitstrahl.?diagramm|wasserfall.?diagramm|pr.?diagramm|pull.?request.?diagramm", ["archify", "archify-pr"]),
    (r"lehrbuch|textbook|lernmaterial|karteikarten|knowledge", ["knowledge-digest"]),
    (r"wissenschaft|hypothese|peer.?review|statistik|stichprobe|experiment.{0,10}design", ["scientific-research-workflows:hypothesis-generation", "scientific-research-workflows:statistical-analysis"]),
    (r"humanisier|menschlich.{0,10}(schreib|text)|ki.{0,10}text.{0,10}natuerlich", ["humanizer:humanizer"]),
    (r"reverse.?engineer|nachbau|dekompilier|binar.{0,10}analys", ["rea:reverse-engineer-anything"]),
    (r"\bgame\b|spiel.{0,10}(bau|entwickel)|phaser|three\.?js", ["game-studio:game-studio", "game-studio:phaser-2d-game"]),
    (r"minimax code|mcode.{0,10}(hilfe|problem)|byok|abo\b|token.?plan", ["minimax-code-product"]),
    (r"llm.{0,10}(aufruf|call)|modell.{0,10}(test|vergleich)|provider.{0,10}test", ["llm-call"]),
    (r"\bspace\b|资料空间|dateien.{0,10}teilen", ["space"]),
    (r"projekt.{0,10}kontext|entscheidung.{0,10}(frueher|archiv)|wiedervorlage", ["powercontext:powercontext-project-context"]),
    (r"trajectory|session.{0,10}(dauer|kosten|tokens)|was ist passiert", ["mcode-trajectory-studio:mcode-trajectory-studio"]),
]

STOPWORDS = set("""
der die das den dem des ein eine einen einem einer und oder aber auch noch nur schon
ist sind war waren sein hat haben hatte wird werden wurde wurden kann koennen können
ich du er sie es wir ihr mir mich dir dich uns euch mein meine dein deine
bitte mal doch nicht kein keine mit von fuer für auf aus bei nach vor ueber über unter
das dass ob wie was wer wo wann warum welches welche welcher
the and for with from that this these those you your our its their are was were will
can could should would have has had make makes made create creates created build builds
use using used please just also more most very into out over under about
python script datei files file code problem loesung lösung frage antwort
chat chats skill skills plugin plugins agent agents systemcheck antworte antworten ok
""".split())

TOKEN_RE = re.compile(r"[a-z0-9\u00e4\u00f6\u00fc\u00df][a-z0-9\u00e4\u00f6\u00fc\u00df._+#-]{2,}")


def log(msg):
    try:
        if os.path.exists(DEBUG_LOG) and os.path.getsize(DEBUG_LOG) > 65536:
            try:
                os.replace(DEBUG_LOG, DEBUG_LOG + ".1")
            except Exception:
                pass
        with io.open(DEBUG_LOG, "a", encoding="utf-8") as fh:
            fh.write(time.strftime("%Y-%m-%d %H:%M:%S") + " " + msg + "\n")
    except Exception:
        pass


def read_payload():
    """Liest den Hook-Payload begrenzt und ohne Blockade an einem Terminal."""
    try:
        if sys.stdin is None or sys.stdin.isatty():
            # Interaktiver Aufruf ohne Pipe: nie auf stdin warten.
            return {}
    except Exception:
        pass
    raw = b""
    try:
        limit = 4 * 1024 * 1024
        reader = getattr(sys.stdin.buffer, "read1", None) or sys.stdin.buffer.read
        while len(raw) < limit:
            chunk = reader(65536)
            if not chunk:
                break
            raw += chunk
    except Exception:
        return {}
    if not raw:
        return {}
    text = None
    for enc in ("utf-8-sig", "utf-8", "cp1252"):
        try:
            text = raw.decode(enc)
            break
        except Exception:
            continue
    if text is None:
        return {}
    text = text.strip().lstrip("\ufeff")
    i = text.find("{")
    if i < 0:
        return {}
    try:
        obj = json.loads(text[i:])
    except Exception:
        return {}
    return obj if isinstance(obj, dict) else {}


def registry_keys():
    """Autoritative Skill-Keys aus der Runtime-Registry (read-only)."""
    keys = []
    try:
        uri = "file:" + DB.replace("\\", "/") + "?immutable=1"
        con = sqlite3.connect(uri, uri=True, timeout=2)
        try:
            for row in con.execute("SELECT skill_key FROM local_runtime_skill_usage"):
                if row and row[0]:
                    keys.append(str(row[0]))
        finally:
            con.close()
    except Exception:
        return []
    return keys


def parse_frontmatter(text):
    data = {}
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return data
    key = None
    buf = []
    for line in lines[1:]:
        if line.strip() == "---":
            if key:
                data[key] = " ".join(buf).strip()
            return data
        if not line.strip():
            continue
        if not line.startswith((" ", "\t")) and ":" in line:
            if key:
                data[key] = " ".join(buf).strip()
            key, _, val = line.partition(":")
            key = key.strip()
            buf = [val.strip().lstrip(">|").strip()]
        elif key:
            buf.append(line.strip())
    if key:
        data[key] = " ".join(buf).strip()
    return data


def skill_roots():
    """Alle Verzeichnisse, in denen Skill-Ordner liegen."""
    roots = list(SKILL_ROOTS) + brain_skill_roots()
    for channel in ("official", "local"):
        base = os.path.join(PLUGIN_CACHE, channel)
        try:
            for pkg in os.listdir(base):
                p = os.path.join(base, pkg, "skills")
                if os.path.isdir(p):
                    roots.append(p)
        except Exception:
            pass
    return roots


def roots_signature(roots=None):
    """Billige Signatur der Skill-Ordner: neu installierte Skills aendern sie.

    Ohne diese Pruefung bliebe ein nachinstallierter Skill bis zu 6 Stunden
    unsichtbar (Cache-TTL) - genau der Fall vom 05.12.2026.
    """
    roots = roots if roots is not None else skill_roots()
    parts = []
    for root in sorted(roots):
        try:
            parts.append(root + "|" + ",".join(sorted(os.listdir(root))))
        except Exception:
            continue
    return hashlib.md5(";".join(parts).encode("utf-8")).hexdigest()


def disk_descriptions():
    """folder -> (pfad, beschreibung) aus allen SKILL.md-Quellen."""
    index = {}
    for root in skill_roots():
        if not os.path.isdir(root):
            continue
        for base, dirnames, filenames in os.walk(root):
            if "SKILL.md" not in filenames:
                continue
            dirnames[:] = []
            folder = os.path.basename(base)
            if folder in index:
                continue
            try:
                with io.open(os.path.join(base, "SKILL.md"), "r", encoding="utf-8", errors="replace") as fh:
                    head = fh.read(1600)
            except Exception:
                continue
            fm = parse_frontmatter(head)
            desc = (fm.get("description") or "").strip()
            if not desc:
                desc = os.path.basename(os.path.dirname(base))
            index[folder] = (base, desc)
    return index


def build_catalog():
    try:
        keys = registry_keys()
    except Exception:
        keys = []
    disk = disk_descriptions()
    if not keys:
        keys = list(disk.keys())
    cat = []
    seen = set()
    covered_ids = set()
    for key in keys:
        if key in seen:
            continue
        seen.add(key)
        skill_id = key.split(":")[-1]
        covered_ids.add(skill_id)
        folder = skill_id
        entry_disk = disk.get(folder)
        if entry_disk is None:
            # Fallback: Ordnername mit Bindestrichen/Unterstrichen tolerant suchen
            for cand in disk:
                if cand.replace("_", "-") == folder.replace("_", "-"):
                    entry_disk = disk[cand]
                    break
        desc = entry_disk[1] if entry_disk else ""
        path = entry_disk[0] if entry_disk else ""
        cat.append({"key": key, "id": skill_id, "desc": desc, "path": path, "source": "registry"})
    # Nachinstallierte Skills: liegen auf der Platte, stehen aber noch nicht in
    # der Runtime-Registry (die aktualisiert erst beim App-Start). Sie muessen
    # trotzdem sofort auffindbar sein.
    for folder in sorted(disk):
        if folder in covered_ids or folder in seen:
            continue
        entry_disk = disk[folder]
        cat.append({
            "key": folder,
            "id": folder,
            "desc": entry_disk[1],
            "path": entry_disk[0],
            "source": "disk",
        })
        seen.add(folder)
        covered_ids.add(folder)
    # Brain-Skills liegen im Projekt und werden als eigene Quelle markiert.
    roots = brain_skill_roots()
    for entry in cat:
        path = str(entry.get("path") or "")
        if path and any(path.startswith(root) for root in roots):
            entry["source"] = "brain"
            if not entry["key"].startswith("brain:"):
                entry["key"] = "brain:" + entry["key"]
    return cat


def load_catalog(force=False, max_age=CACHE_MAX_AGE):
    try:
        signature = roots_signature()
    except Exception:
        signature = None
    if not force and os.path.exists(CACHE):
        try:
            if signature and time.time() - os.path.getmtime(CACHE) <= max_age:
                with io.open(CACHE, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
                if isinstance(data, dict) and data.get("signature") == signature:
                    cat = data.get("catalog")
                    if isinstance(cat, list) and cat:
                        return cat
        except Exception:
            pass
    cat = build_catalog()
    if not cat:
        # Leerer Katalog (z. B. Registry kurz nicht lesbar) nicht als Cache
        # festschreiben - sonst bliebe der Router bis zu 6 h blind.
        return cat
    try:
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        with io.open(CACHE, "w", encoding="utf-8") as fh:
            json.dump({"signature": signature, "built": int(time.time()), "catalog": cat,
                       "plugins": plugin_catalog(cat)}, fh, ensure_ascii=False)
    except Exception:
        pass
    return cat


def load_mcp():
    """MCP-Katalog frisch aus mcp.json / mcp-runtime-names.json (dynamisch)."""
    try:
        return mcp_catalog()
    except Exception:
        return []


def load_plugins(skill_cat):
    """Plugin-Katalog aus dem Cache, sonst frisch aufbauen."""
    try:
        with io.open(CACHE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and isinstance(data.get("plugins"), list) and data["plugins"]:
            return data["plugins"]
    except Exception:
        pass
    try:
        return plugin_catalog(skill_cat)
    except Exception:
        return []


def tokens_of(text):
    out = set()
    for tok in TOKEN_RE.findall(text.lower()):
        tok = tok.strip("._-")
        if len(tok) < 3 or tok in STOPWORDS or tok.isdigit():
            continue
        out.add(tok)
    return out


def build_index(catalog):
    docs = {}
    df = {}
    for entry in catalog:
        text = entry["key"].replace(":", " ").replace("-", " ") + " " + (entry.get("desc") or "")
        toks = tokens_of(text)
        docs[entry["key"]] = toks
        for tok in toks:
            df[tok] = df.get(tok, 0) + 1
    n = max(1, len(catalog))
    idf = {}
    for tok, count in df.items():
        idf[tok] = 1.0 + (n / float(count)) ** 0.5
    return docs, idf


def name_tokens(key):
    """Signifikante Begriffe aus der Skill-ID (ohne Plugin-Praefix).

    Wichtig: der Praefix ('marketing-skills') darf NICHT als Namensbegriff
    zaehlen - sonst matcht das Wort "Skills" jeden Skill dieses Plugins.
    """
    skill_id = key.split(":")[-1]
    return tokens_of(skill_id.replace("-", " ").replace("_", " "))


HARNESS_MARKERS = (
    "<background-task-finished>",
    "Local background tasks have finished",
    "<cross-session-message",
    "This message needs an answer",
    "[runaway guard]",
    "<system-reminder",
    "<plugin-hook-context",
    "<archon_internal_context",
    "<mavis-context-appendix",
    "PTC is enabled",
)


def is_harness_text(text):
    """System-/Weiterleitungsmeldungen sind keine Aufgaben."""
    for marker in HARNESS_MARKERS:
        if marker in text:
            return True
    return False


PLUGIN_KEYWORDS = [
    (r"chrome.?devtools|\blcp\b|core.?web.?vitals|ladezeit|performance.{0,15}(seite|web)", ["chrome-devtools-mcp"]),
    (r"(automatisier|steuer|bedien).{0,20}browser|browser.{0,15}(bedien|steuer|automatis)|webseite.{0,15}(klick|formular)|screenshot.{0,10}web", ["mcode-browser", "browser-use"]),
    (r"3d.?druck|\bstl\b|\bfdm\b|cadquery|overhang|gehaeuse.{0,10}druck", ["cq-viewer", "text-to-cad"]),
    (r"g-?code|slicer|\bdxf\b|step.?datei|\burdf\b|drucker.{0,12}(datei|code)", ["text-to-cad"]),
    (r"\bgit\b|commit|pull.?request|merge.?konflikt|branch", ["github", "github-explore"]),
    (r"video.{0,12}(schnitt|schneid|cut)|untertitel|subtitle|reel", ["cutline"]),
    (r"video.{0,12}(erstell|generier)|werbevideo|\bugc\b|h3.?prompt", ["minimax-video", "video-creater"]),
    (r"foto|photo|bild.{0,12}(bearbeit|verbesser)", ["minimax-photo"]),
    (r"bild.{0,12}(erstell|generier|bau)|illustration|poster", ["image-generation"]),
    (r"\bword\b|docx|serienbrief", ["word"]),
    (r"\bexcel\b|xlsx|\bcsv\b|spreadsheet", ["excel"]),
    (r"powerpoint|pptx|praesentation|präsentation|\bslides?\b", ["ppt"]),
    (r"\bpdf\b|latex.{0,12}pdf", ["pdf"]),
    (r"memory|gedaechtnis|gedächtnis|dauerhaft.{0,10}merken|projektkontext", ["nowledge-mem", "powercontext"]),
    (r"\bgame\b|spiel.{0,10}(bau|entwickel)|phaser|three\.?js", ["game-studio"]),
    (r"brainstorm|\btdd\b|test.?driven|systematic.?debug|parallel.{0,10}agent", ["superpowers"]),
    (r"marketing|kampagne|\bseo\b|pricing|copywriting", ["marketing-skills"]),
    (r"wissenschaft|hypothese|statistik|peer.?review|stichprobe", ["scientific-research-workflows"]),
    (r"landing.?page|frontend|design.?system|ui.{0,10}(bau|design)", ["frontend-design", "superdesign"]),
    (r"blender|\bh3\b|render.{0,10}(video|szene)", ["blender-h3-dcc"]),
    (r"reverse.?engineer|dekompilier|binar.{0,10}analys", ["rea"]),
    (r"obsidian|vault|zettelkasten", ["obsidian-skills"]),
    (r"menschlicher|humanisier|natuerlicher.{0,10}text", ["humanizer"]),
    (r"diagramm|schaubild|visualisier", ["diagram-design"]),
    (r"bibliothek.{0,10}doku|library.?docs|api.{0,10}referenz.{0,10}(such|schlag)", ["context7"]),
    (r"notizen.{0,10}(such|find)|wissensbasis", ["nowledge-mem"]),
]

PLUGIN_STATUS_TEXT = {
    (True, True): "aktiv",
    (True, False): "installiert, aber DEAKTIVIERT - vor Nutzung aktivieren",
    (False, True): "nicht installiert",
    (False, False): "nicht installiert",
}


def plugin_state():
    """name -> {installed, enabled, digest} aus der Runtime-Registry."""
    try:
        uri = "file:" + DB.replace("\\", "/") + "?immutable=1"
        con = sqlite3.connect(uri, uri=True, timeout=2)
        try:
            row = con.execute("SELECT state_json FROM local_runtime_plugin_official_state").fetchone()
        finally:
            con.close()
        if not row or not row[0]:
            return {}
        state = json.loads(row[0])
    except Exception:
        return {}
    out = {}
    for inst in state.get("installations") or []:
        name = inst.get("name")
        if not name:
            continue
        pkg = inst.get("package") or {}
        out[str(name)] = {
            "installed": bool(inst.get("installed")),
            "enabled": bool(inst.get("enabled")),
            "digest": str(pkg.get("contentDigest") or ""),
        }
    return out


def plugin_capabilities():
    """Cache-Ordner -> {mcp: [...], apps: [...], package, path}."""
    caps = {}
    for channel in ("official", "local"):
        base = os.path.join(PLUGIN_CACHE, channel)
        try:
            names = os.listdir(base)
        except Exception:
            continue
        for d in names:
            p = os.path.join(base, d)
            if not os.path.isdir(p):
                continue
            mcp, apps, package = [], [], None
            try:
                for f in os.listdir(p):
                    if f.endswith(".mcp.json"):
                        mcp.append(f)
                    elif f.endswith(".app.json"):
                        apps.append(f)
                    elif f == "package.json":
                        try:
                            with io.open(os.path.join(p, f), encoding="utf-8") as fh:
                                package = json.load(fh).get("name")
                        except Exception:
                            pass
            except Exception:
                pass
            caps[d] = {"mcp": mcp, "apps": apps, "package": package, "path": p}
    return caps


def plugin_catalog(skill_cat=None):
    state = plugin_state()
    caps = plugin_capabilities()
    by_key = {}
    for d, info in caps.items():
        by_key[d.lower()] = info
        if info.get("package"):
            by_key[str(info["package"]).lower()] = info
    out = []
    for name, st in sorted(state.items()):
        key = st["digest"].replace(":", "-").lower() if st["digest"] else ""
        info = by_key.get(key) or by_key.get(name.lower()) or {}
        skills = [e["key"] for e in (skill_cat or []) if e["key"].startswith(name + ":")]
        out.append({
            "name": name,
            "installed": st["installed"],
            "enabled": st["enabled"],
            "mcp": info.get("mcp") or [],
            "apps": info.get("apps") or [],
            "skills": skills,
        })
    return out


def recommend_plugins(prompt, plugins, limit=2):
    """Findet die passenden Plugins zu einer Aufgabe (nur echte Plugins)."""
    if not prompt or is_harness_text(prompt):
        return []
    low = prompt.lower()
    norm = norm_words(prompt)
    known = {p["name"]: p for p in plugins}
    hits = []
    # 1) Exakter Plugin-Name im Prompt (z. B. "superpowers", "cutline")
    for p in plugins:
        name = p["name"]
        if len(name) >= 3 and norm_words(name) in norm:
            hits.append((p, 0.99))
    # 2) Stichwort-Regeln
    for rule_index, (pattern, names) in enumerate(PLUGIN_KEYWORDS):
        if not re.search(pattern, low):
            continue
        for rank, name in enumerate(names):
            p = known.get(name)
            if not p:
                continue
            conf = 0.95 - 0.01 * rule_index - 0.05 * rank
            hits.append((p, conf))
    hits.sort(key=lambda item: -item[1])
    seen = set()
    out = []
    for p, conf in hits:
        if p["name"] in seen:
            continue
        seen.add(p["name"])
        out.append((p, conf))
        if len(out) >= limit:
            break
    return out


def fmt_plugin_clause(plugin_hits):
    if not plugin_hits:
        return ""
    parts = []
    for p, _conf in plugin_hits:
        status = PLUGIN_STATUS_TEXT[(p["installed"], p["enabled"])]
        detail = []
        if p["mcp"]:
            detail.append("MCP: " + ", ".join(p["mcp"]))
        if p["apps"]:
            detail.append("App: " + ", ".join(p["apps"]))
        if p["skills"]:
            detail.append("Skill: " + p["skills"][0])
        info = (" (" + status + ("; " + "; ".join(detail) if detail else "") + ")")
        parts.append(p["name"] + info)
    return ("Plugins: " + "; ".join(parts) +
            ". Dessen Faehigkeiten (MCP-Tools/App/Skill) direkt nutzen, nicht nachbauen. "
            "MCP-Tools sind auch fuer Sub-Agenten erreichbar: tool_search(\"mcp__<server>\") "
            "laedt die Schemata, mcp_invoke ruft das Tool.")


def score_by_tokens(prompt, catalog, docs, idf, limit=5):
    ptoks = tokens_of(prompt)
    if not ptoks:
        return []
    scored = []
    for entry in catalog:
        key = entry["key"]
        dtoks = docs.get(key) or set()
        n_toks = name_tokens(key)
        total = 0.0
        hits = []
        name_hits = []
        for tok in ptoks:
            if tok in dtoks:
                w = idf.get(tok, 1.0)
                if tok in n_toks:
                    w *= 2.5
                    name_hits.append(tok)
                total += w
                hits.append(tok)
        if total <= 0:
            continue
        conf = total / (total + 9.0)
        top_idf = max(idf.get(t, 1.0) for t in hits)
        # Spezifitaet: ohne Treffer im Skill-Namen braucht es entweder mehrere
        # Begriffe oder einen sehr seltenen Einzelbegriff (z. B. einen
        # Produktnamen aus einem nachinstallierten Skill). Allerweltswoerter
        # wie "skills", "user", "task" fallen hier heraus.
        if not name_hits:
            if len(hits) < 2 and top_idf < 8.0:
                continue
        if len(hits) == 1:
            if top_idf < 3.0 or conf < 0.40:
                continue
        else:
            if total < 6.0 or top_idf < 3.5:
                continue
        if hits:
            scored.append((key, conf, hits))
    scored.sort(key=lambda item: -item[1])
    return scored[:limit]


def score_by_alias(prompt):
    low = prompt.lower()
    out = []
    for rule_index, (pattern, keys) in enumerate(ALIASES):
        if re.search(pattern, low):
            # Frueher gelistete Regeln gewinnen Gleichstand (0.001 pro Position).
            for rank, key in enumerate(keys):
                out.append((key, 0.97 - 0.001 * rule_index - 0.06 * rank, "muster"))
    return out


def norm_words(text):
    """Kleinschreibung, Sonderzeichen zu Leerzeichen, in Leerzeichen gefasst."""
    return " " + re.sub(r"[^a-z0-9\u00e4\u00f6\u00fc\u00df]+", " ", text.lower()).strip() + " "


_FRECENCY = None


def frecency_map():
    """Kleiner Prior aus tatsaechlicher Nutzung (Tie-Breaker, max. +0,02)."""
    global _FRECENCY
    if _FRECENCY is not None:
        return _FRECENCY
    out = {}
    try:
        uri = "file:" + DB.replace("\\", "/") + "?immutable=1"
        con = sqlite3.connect(uri, uri=True, timeout=2)
        try:
            rows = list(con.execute(
                "SELECT skill_key, use_count, last_used_at_ms FROM local_runtime_skill_usage"))
        finally:
            con.close()
        now = time.time() * 1000.0
        for key, count, last in rows:
            if not key or not count:
                continue
            age_days = max(0.0, (now - float(last or 0)) / 86400000.0)
            recency = 1.0 / (1.0 + age_days / 7.0)
            out[str(key)] = min(0.02, 0.02 * min(1.0, float(count) / 10.0) * recency)
    except Exception:
        out = {}
    _FRECENCY = out
    return out


# Lokale Match-Schwelle fuer reine Token-Treffer (Nutzer-Entscheid 06.12.2026):
# Alias- (0.97) und exakte Name-Treffer (0.99) bleiben unabhaengig davon lokal;
# Token-Matches unter MIN_LOCAL_CONF roetet der Gap-Pfad ins Internet
# (search_plugins + web_search + install-skill.py). Konservativer Fallback 0.55
# ist im Brain dokumentiert (knowledge/decision/router-schwelle-085.yaml).
MIN_LOCAL_CONF = 0.85


def recommend(prompt, catalog, docs, idf, limit=3, min_conf=MIN_LOCAL_CONF):
    if not prompt or is_harness_text(prompt):
        return []
    catalog = filter_brain(catalog, prompt)
    valid = set(e["key"] for e in catalog)
    # 1) Exakter Name: wer einen Skill-Namen nennt (auch eine Untervariante wie
    #    "chrome-devtools-mcp:a11y-debugging"), bekommt genau diesen Skill -
    #    sonst gewaenne immer der Generalskill der Gruppe.
    norm = norm_words(prompt)
    explicit = []
    for entry in catalog:
        key = entry["key"]
        if len(key) < 5:
            continue
        words = norm_words(key.replace(":", " "))
        if words.strip() and words in norm:
            explicit.append(key)
    if explicit:
        return [(k, 0.99, "exakter Name") for k in explicit[:limit]]
    merged = {}
    for key, conf, reason in score_by_alias(prompt):
        if key not in valid:
            continue
        if conf > merged.get(key, (0, ""))[0]:
            merged[key] = (conf, reason)
    if not merged:
        for key, conf, hits in score_by_tokens(prompt, catalog, docs, idf):
            if conf >= min_conf and key in valid:
                merged[key] = (conf, "begriffe: " + ", ".join(sorted(set(hits))[:4]))
    boost = frecency_map()
    if boost:
        merged = {k: (min(0.99, v[0] + boost.get(k, 0.0)), v[1]) for k, v in merged.items()}
    ordered = sorted(merged.items(), key=lambda kv: -kv[1][0])[:limit]
    return [(key, conf, reason) for key, (conf, reason) in ordered]


# MCP: keyword/alias based server recommendation (decision support only). The
# recommended servers are NOT shown on the [SKILL-ROUTING] line anymore; MCP
# display lives in [MCP-ROUTING] (mcp-router.py). Kept here because skill
# routing and gap detection still need MCP coverage.
MCP_KEYWORDS = [
    (r"kicad|platine|\bpcb\b|schaltplan|footprint|gerber|leiterplatte", ["kicad"]),
    (r"freecad|\bcad\b|modellier|3d.?modell|parametrisch|solid", ["freecad", "text-to-cad"]),
    (r"minimax.?design|design.?projekt|werbeclip|markenbild", ["minimax-design"]),
    (r"chrome.?devtools|\blcp\b|core.?web.?vitals|ladezeit|netzwerk.?trace", ["chrome-devtools"]),
    (r"(automatisier|steuer|bedien).{0,20}browser|browser.{0,15}(bedien|steuer|automatis)|webseite.{0,15}(klick|formular)|screenshot.{0,10}web", ["mcode-browser"]),
    (r"reverse.?engineer|dekompilier|binar.{0,10}analys", ["rea"]),
    (r"trajectory|session.{0,12}(dauer|kosten|tokens|verlauf)|(dauer|lange|teuer|kosten|tokens).{0,28}session|was ist passiert", ["mcode-trajectory-studio"]),
    (r"workflow|dynamische.{0,10}schritte|pipeline.{0,10}(definier|bau)", ["dynamic-workflows"]),
    (r"3d.?druck|\bstl\b|overhang|fdm", ["cq-viewer"]),
    (r"video.{0,12}(schnitt|schneid|cut)|untertitel|timeline", ["cutline"]),
    (r"team.{0,10}(dispatch|aufgab)|nachricht.{0,25}team|bot.{0,10}(nachricht|gruppe)|helper", ["minimax-bot"]),
    (r"memory|gedaechtnis|gedächtnis|projektkontext|wiedervorlage", ["nowledge-mem", "powercontext"]),
    (r"\bdocker\b|container.{0,15}(start|stop|list)|image.{0,10}(pull|push)|\bcontainerd\b", ["docker-hub"]),
    (r"kubectl|kubernetes|\bk8s\b", ["kubectl-mcp"]),
    (r"rancher|rdctl|rd-?engine", ["rdctl"]),
    (r"filecommander|\bfc_\w+|datei.{0,20}(kopie|verschieb|zusammenfass|inventar)", ["filecommander"]),
    # Generic media-GENERATION rules (WP15 fix) placed LAST so they are the
    # lowest-priority curated rules: specialized rules above (cutline,
    # openchatcut, retouch-images) win for edit/retouch/track prompts, while a
    # pure "create a video/audio/music/image" with no specialized match falls
    # here and stays local on minimax-design. Kept in sync with
    # mcp-router.MCP_RULES; verified with regex-check.py + design test.
    (r"(video|film|movie|werbefilm|werbeclip|clip|trailer).{0,20}(erstell|generier|rendern?|produzier|machen|anfertig|herstell|konzipier)|(erstell|generier|rendern?|produzier|anfertig|herstell|konzipier).{0,20}(video|film|movie|werbefilm|werbeclip|clip|trailer)|ki-?(video|film|clip)", ["minimax-design", "openchatcut"]),
    (r"(audio|ton|sound|speech|sprecher|stimme|tts|voiceover|sprache).{0,20}(erstell|generier|synth|sprech|produzier|konvertier|erzeug|lesen|vorles)|(erstell|generier|synth|konvertier|erzeug).{0,20}(audio|ton|sound|speech|sprecher|stimme|tts|voiceover|sprache)|text.{0,14}zu.{0,14}(audio|sprech|stimme|sprache|vorlesen)|text[- ]?to[- ]?(speech|audio|text)|to[- ]?speech|\btts\b|sprech.{0,12}text|text.{0,12}(vorlesen|lesen|sprech)", ["minimax-design"]),
    (r"(musik|music|song|melodie|soundtrack|beat|komposition|lied).{0,20}(erstell|generier|komponier|produzier|schreib|erzeug)|(erstell|generier|komponier|produzier|schreib|erzeug).{0,20}(musik|music|song|melodie|soundtrack|beat|komposition|lied)|ki-?(musik|song|melodie)", ["minimax-design"]),
    (r"(bild|image|foto|grafik|poster|illustration).{0,20}(erstell|generier|zeichn|malen|render|produzier|anfertig)|(erstell|generier|zeichn|malen|render|anfertig).{0,20}(bild|image|foto|grafik|poster|illustration)|ki-?(bild|poster|illustration|logo)", ["minimax-design", "retouch-images"]),
]


def mcp_state():
    """Profil-Server aus ~/.minimax/mcp.json (dynamisch, auch kuenftige)."""
    out = {}
    path = os.path.join(MINIMAX, "mcp.json")
    try:
        with io.open(path, "r", encoding="utf-8", errors="replace") as fh:
            data = json.load(fh)
    except Exception:
        return out
    servers = data.get("mcpServers") or data.get("servers") or {}
    if not isinstance(servers, dict):
        return out
    for name, cfg in servers.items():
        if not isinstance(cfg, dict):
            continue
        out[str(name)] = {
            "enabled": bool(cfg.get("enabled", True)),
            "type": str(cfg.get("type") or ("http" if cfg.get("url") else "stdio")),
            "description": str(cfg.get("description") or ""),
            "builtin": bool(cfg.get("builtin")),
        }
    return out


def mcp_tool_names():
    """Server -> Tool-Namen aus mcp-runtime-names.json (vom Runtime gepflegt)."""
    out = {}
    path = os.path.join(MINIMAX, "mcp-runtime-names.json")
    try:
        with io.open(path, "r", encoding="utf-8", errors="replace") as fh:
            data = json.load(fh)
    except Exception:
        return out
    for entry in data.get("servers") or []:
        name = entry.get("raw") or entry.get("segment")
        if not name:
            continue
        tools = [str(t.get("raw")) for t in (entry.get("tools") or []) if isinstance(t, dict) and t.get("raw")]
        out[str(name)] = tools
    return out


def mcp_catalog():
    """MCP-Server mit Status und Tool-Liste (Profil-Server zuerst)."""
    state = mcp_state()
    names = mcp_tool_names()
    out = []
    seen = set()
    for name, st in sorted(state.items()):
        tools = names.get(name, [])
        out.append({"name": name, "enabled": st["enabled"], "type": st["type"],
                    "description": st["description"], "tools": tools, "known": True})
        seen.add(name)
    # Server, die nur im Runtime-Namensindex stehen (z. B. Plugin-Server)
    for name, tools in sorted(names.items()):
        if name in seen:
            continue
        out.append({"name": name, "enabled": True, "type": "plugin",
                    "description": "", "tools": tools, "known": False})
    return out


# MCP: recommend servers by keyword/alias match (decision support only). Output
# feeds skill routing + gap detection; display via [MCP-ROUTING] (mcp-router.py).
def recommend_mcp(prompt, servers, limit=2):
    if not prompt or is_harness_text(prompt):
        return []
    low = prompt.lower()
    norm = norm_words(prompt)
    by_name = {s["name"]: s for s in servers}
    hits = []
    # 1) Exakter Server-Name im Prompt (z. B. "kicad", "freecad", "rea")
    for s in servers:
        name = s["name"]
        if len(name) >= 3 and norm_words(name) in norm:
            hits.append((s, 0.99))
    # 2) Stichwort-Regeln
    for rule_index, (pattern, names) in enumerate(MCP_KEYWORDS):
        if not re.search(pattern, low):
            continue
        for rank, name in enumerate(names):
            s = by_name.get(name)
            if not s:
                continue
            hits.append((s, 0.94 - 0.01 * rule_index - 0.05 * rank))
    hits.sort(key=lambda item: -item[1])
    seen = set()
    out = []
    for s, conf in hits:
        if s["name"] in seen:
            continue
        seen.add(s["name"])
        out.append((s, conf))
        if len(out) >= limit:
            break
    return out


POLITE = set("bitte bitte! mal doch kurz einfach gerne danke hallo hi hey".split())
GAP_TTL = 30 * 60
ROUTE_TTL = 2 * 3600


def hooks_data_dir():
    """Ablage fuer Hook-Zustand: ${MINIMAX_HOOKS_DATA}, sonst eigenes Unterverzeichnis."""
    env = os.environ.get("MINIMAX_HOOKS_DATA")
    if env and os.path.isdir(env):
        return env
    return os.path.join(MINIMAX, "hooks-data")


def state_path():
    return os.path.join(hooks_data_dir(), "gap-state.json")


def load_state():
    try:
        with io.open(state_path(), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and isinstance(data.get("sessions"), dict):
            return data
    except Exception:
        pass
    return {"sessions": {}}


def save_state(state):
    """Atomar schreiben; parallele Hooks je Session schreiben nur eigene Schluessel."""
    sessions = state.get("sessions") or {}
    if len(sessions) > 200:
        now = time.time()
        keep = {k: v for k, v in sessions.items()
                if isinstance(v, dict) and now - float(v.get("ts") or (v.get("gap") or {}).get("ts") or 0) < 86400}
        state["sessions"] = keep if keep else sessions
    try:
        directory = hooks_data_dir()
        os.makedirs(directory, exist_ok=True)
        path = state_path()
        tmp = path + ".tmp"
        with io.open(tmp, "w", encoding="utf-8") as fh:
            json.dump(state, fh, ensure_ascii=False)
        os.replace(tmp, path)
        return True
    except Exception:
        return False


def task_summary(prompt, limit=120):
    text = re.sub(r"\s+", " ", str(prompt or "")).strip()
    words = [w for w in text.split(" ") if w.lower().strip(".,!?") not in POLITE]
    text = " ".join(words).strip()
    return text[:limit]


def task_hash(prompt):
    return hashlib.md5(task_summary(prompt).lower().encode("utf-8")).hexdigest()[:16]


def _keyword(prompt, idf):
    """Top-2-IDF-Tokens des Tasks als Such-Kurzwort fuer search_plugins.

    Fallback: kurze Aufgaben-Zusammenfassung, wenn kein aussagekraeftiges Token
    uebrig bleibt (Stopworte, Kurz-Prasent).
    """
    toks = [t for t in sorted(tokens_of(prompt), key=lambda t: -idf.get(t, 0.0))][:2]
    if toks:
        return " ".join(toks)
    return task_summary(prompt, 24)


def record_gap(sid, prompt, reason="no-match"):
    """Offene Luecke vermerken (Dedupe ueber Task-Hash + TTL)."""
    state = load_state()
    sessions = state.setdefault("sessions", {})
    entry = sessions.setdefault(str(sid), {})
    now = time.time()
    gap = entry.get("gap") or {}
    digest = task_hash(prompt)
    fresh = (gap.get("hash") == digest and now - float(gap.get("ts") or 0) < GAP_TTL)
    announced = bool(gap.get("announced")) if fresh else False
    blocked = bool(gap.get("blocked")) if fresh else False
    entry["gap"] = {
        "hash": digest,
        "ts": now if not fresh else gap.get("ts", now),
        "summary": task_summary(prompt),
        "reason": reason,
        "announced": True,
        "blocked": blocked,
    }
    entry["ts"] = now
    save_state(state)
    return {"fresh_gap": not fresh, "already_blocked": blocked, "summary": entry["gap"]["summary"]}


def clear_gap(sid):
    state = load_state()
    entry = (state.get("sessions") or {}).get(str(sid))
    if isinstance(entry, dict) and "gap" in entry:
        entry.pop("gap", None)
        entry["ts"] = time.time()
        save_state(state)


def _capability_name(item):
    """Nimmt (dict, conf), dict oder str und liefert den Namen."""
    if isinstance(item, tuple):
        item = item[0] if item else None
    if isinstance(item, dict):
        return item.get("name")
    return str(item) if item else None


def record_route(sid, picks, plugins, mcps):
    """Letzte Routing-Entscheidung je Session (fuer SubagentStart-Kontext)."""
    state = load_state()
    sessions = state.setdefault("sessions", {})
    entry = sessions.setdefault(str(sid), {})
    entry["route"] = {
        "skills": [k for k, _c, _r in (picks or [])],
        "plugins": [n for n in (_capability_name(p) for p in (plugins or [])) if n],
        "mcp": [n for n in (_capability_name(s) for s in (mcps or [])) if n],
        "ts": time.time(),
    }
    entry["ts"] = time.time()
    save_state(state)


def open_gap(sid):
    """Offene, noch nicht quittierte Luecke dieser Session (TTL-begrenzt)."""
    state = load_state()
    entry = (state.get("sessions") or {}).get(str(sid)) or {}
    gap = entry.get("gap")
    if not isinstance(gap, dict):
        return None
    if time.time() - float(gap.get("ts") or 0) > GAP_TTL:
        return None
    return gap


def mark_gap_blocked(sid):
    state = load_state()
    entry = ((state.get("sessions") or {}).get(str(sid)) or {})
    gap = entry.get("gap")
    if isinstance(gap, dict):
        gap["blocked"] = True
        gap["ts"] = time.time()
        entry["ts"] = time.time()
        save_state(state)


def last_route(sid):
    state = load_state()
    entry = (state.get("sessions") or {}).get(str(sid)) or {}
    route = entry.get("route")
    if not isinstance(route, dict):
        return None
    if time.time() - float(route.get("ts") or 0) > ROUTE_TTL:
        return None
    return route


ACTION_HINTS = (
    "erstell", "erstelle", "erstelle", "bau", "baue", "mach", "generier", "analysier", "analysiere",
    "pruef", "prüf", "teste", "verbind", "integrier", "importier", "exportier", "lies", "lese",
    "schreib", "schicke", "sende", "empfang", "steuer", "automatisier", "deploy", "veroeffentlich",
    "veröffentlich", "migrier", "synchronisier", "ueberwach", "überwach", "konvertier", "berechne",
    "kalkulier", "optimier", "plane", "verwalt", "aktualisier", "loesch", "lösch",
    "create", "build", "generate", "analyze", "analyse", "check", "test", "connect", "integrate",
    "import", "export", "read", "write", "send", "control", "automate", "deploy", "migrate", "sync",
    "monitor", "convert", "optimize", "manage", "update", "install", "configure",
)

SYSTEM_HINTS = (
    "sap", "salesforce", "postgres", "mysql", "mongodb", "oracle", "jira", "confluence", "slack",
    "teams", "hubspot", "shopify", "stripe", "hue", "alexa", "home assistant", "homeassistant",
    "kafka", "rabbitmq", "redis", "elasticsearch", "grafana", "prometheus", "kubernetes", "k8s",
    "docker", "aws", "azure", "gcp", "s3", "api", "schnittstelle", "datenbank", "crm", "erp",
    "webshop", "buchhaltung", "datev", "lexware", "telegram", "whatsapp", "discord", "notion",
    "airtable", "monday", "trello", "asana", "figma", "zeplin", "sharepoint", "dynamics",
)


def is_task_like(prompt):
    """Kleine Rede/Smalltalk ist keine Aufgabe - dafuer keine Lueckenmeldung."""
    text = task_summary(prompt, limit=400).lower()
    if len(text) < 12:
        return False
    if any(h in text for h in ACTION_HINTS):
        return True
    if any(h in text for h in SYSTEM_HINTS):
        return True
    return False


COVER_HINTS = (
    "sap", "salesforce", "postgres", "mysql", "mongodb", "oracle", "jira", "confluence",
    "hubspot", "shopify", "stripe", "philips-hue", "kafka", "rabbitmq", "redis",
    "elasticsearch", "grafana", "prometheus", "kubernetes", "k8s", "datev", "lexware",
    "sharepoint", "dynamics", "airtable", "monday", "trello", "asana", "figma", "zeplin",
    "notion", "telegram", "whatsapp", "discord", "homeassistant", "home assistant",
)


def uncovered_system(prompt, picks, plugins, mcps, catalog):
    """Nennt die Aufgabe ein Fremdsystem, das KEIN Treffer abdeckt?

    Faengt schwache Token-Treffer ab: 'Konvertiere Oracle-Dumps ins neue Schema'
    darf nicht als diagram-design durchgehen, nur weil 'Schema' vorkommt.
    """
    low = str(prompt or "").lower()
    hits = [h for h in COVER_HINTS if h in low]
    if not hits:
        return None
    by_key = {e["key"]: e for e in (catalog or [])}
    texts = []
    for key, _conf, _reason in picks:
        entry = by_key.get(key) or {}
        texts.append((key + " " + (entry.get("desc") or "")).lower())
    for plugin, _conf in plugins:
        texts.append((plugin["name"] + " " + " ".join(plugin.get("skills") or [])).lower())
    for server, _conf in mcps:
        texts.append((server["name"] + " " + " ".join(server.get("tools") or []) + " "
                      + (server.get("description") or "")).lower())
    blob = " | ".join(texts)
    for hint in hits:
        if hint not in blob:
            return hint
    return None


def fmt_gap_line(count, plugins_n, event, summary, prompt, idf):
    head = "[SKILL-ROUTING " + event + "]" if event and event != "?" else "[SKILL-ROUTING]"
    kw = _keyword(prompt, idf)
    web_term = task_summary(prompt, 60)
    return (head + " KEIN Treffer in " + str(count) + " Skills / " + str(plugins_n)
            + " Plugins fuer: \"" + summary + "\". "
            "Internet: search_plugins \"" + kw + "\" + web_search \"" + web_term + "\"; "
            "gefundene Skills systemweit installieren mit python install-skill.py \"<src>\" "
            "(User-Level, %USERPROFILE%\\.minimax\\skills\\). "
            "Sage dem Nutzer zuerst in einem Satz, dass keine installierte Faehigkeit passt, und "
            "schlage 1-3 Kandidaten vor (Marktplatz zuerst, Web nur wenn noetig). "
            "Format: \"## Faehigkeits-Luecke\".")


def fmt_line(picks, count, event, plugin_hits=None, gap_summary=None):
    picks = [p for p in picks if not str(p[0]).startswith("brain:")]
    head = "[SKILL-ROUTING " + event + "]" if event and event != "?" else "[SKILL-ROUTING]"
    plug = fmt_plugin_clause(plugin_hits or [])
    if not picks:
        base = (head + " Kein spezialisierter Skill passt (generische Aufgabe) - "
                "Standardwerkzeuge verwenden. Katalog: " + str(count) + " Skills.")
        return base + ((" " + plug) if plug else "")
    parts = []
    for key, conf, reason in picks:
        parts.append(key + " (" + str(int(round(conf * 100))) + "%, " + reason + ")")
    line = (head + " Beste Skills: " + "; ".join(parts) + ". "
            "Lade sie mit dem skill-Tool mit EXAKT diesem Namen, BEVOR du arbeitest. "
            "Subagenten feuern keine Hooks: nenne den Skill im task-Prompt "
            "(\"Nutze den Skill <name> und folge ihm\"); worker/verifier/explore haben "
            "zusaetzlich eine Skill-Pflicht in ihrer Rollendefinition.")
    if plug:
        line += " " + plug
    return line


def main(argv):
    # Nie mitten in der Ausgabe an einer Nicht-UTF-8-Konsole scheitern
    # (Windows-cp1252 + chinesische Skill-Beschreibungen, 05.12.2026).
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass

    if "--list" in argv or "--refresh" in argv:
        cat = load_catalog(force="--refresh" in argv)
        print("SKILLS %d (Katalog: %s)" % (len(cat), CACHE))
        for entry in cat:
            print("%-52s | %s" % (entry["key"][:52], (entry["desc"] or "")[:90]))
        return 0

    if "--capability-overview" in argv:
        # WP16: capability overview across all five dimensions
        # (catalog-driven; seeds are fallback only). Delegates to
        # capability-router; never blocks (Exit-0 discipline).
        try:
            from importlib.machinery import SourceFileLoader
            cr = SourceFileLoader(
                "capability_router_sr",
                os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             "capability-router.py")).load_module()
            cr.main(["--list-capabilities"])
        except Exception as exc:
            print("Capability-Overview nicht verfuegbar (" + type(exc).__name__ + ")")
        return 0

    if "--task" in argv:
        idx = argv.index("--task")
        # Collect all arguments until next flag (--) or end
        prompt_parts = []
        for i in range(idx + 1, len(argv)):
            if argv[i].startswith("--"):
                break
            prompt_parts.append(argv[i])
        prompt = " ".join(prompt_parts)
        if not prompt:
            print("Aufruf: python " + os.path.abspath(__file__) + " --task \"<Aufgabe>\" [--json]")
            return 0
        cat = load_catalog()
        docs, idf = build_index(cat)
        picks = recommend(prompt, cat, docs, idf)
        plug = recommend_plugins(prompt, load_plugins(cat))
        mcps = recommend_mcp(prompt, load_mcp())
        if "--json" in argv:
            print(json.dumps({"task": prompt, "count": len(cat),
                              "picks": [{"skill": k, "confidence": round(c, 3), "reason": r}
                                        for k, c, r in picks],
                              "plugins": [{"plugin": p["name"], "installed": p["installed"],
                                           "enabled": p["enabled"], "mcp": p["mcp"],
                                           "apps": p["apps"], "skills": p["skills"],
                                           "confidence": round(c, 3)}
                                          for p, c in plug]}, ensure_ascii=False, indent=1))
        else:
            if not picks:
                print("Kein spezialisierter Skill passt (Katalog: %d Skills)." % len(cat))
            for key, conf, reason in picks:
                print("%-52s %3d%%  %s" % (key, int(round(conf * 100)), reason))
            for p, conf in plug:
                status = PLUGIN_STATUS_TEXT[(p["installed"], p["enabled"])]
                caps = []
                if p["mcp"]:
                    caps.append("MCP=" + ",".join(p["mcp"]))
                if p["apps"]:
                    caps.append("APP=" + ",".join(p["apps"]))
                if p["skills"]:
                    caps.append("SKILL=" + p["skills"][0])
                print("%-52s %3d%%  plugin %s%s" % (p["name"], int(round(conf * 100)), status,
                                                    (" " + " ".join(caps)) if caps else ""))
            for x, conf in mcps:
                print("%-52s %3d%%  mcp %s (%s, %d Tools)"
                      % (x["name"], int(round(conf * 100)),
                         "aktiv" if x["enabled"] else "DEAKTIVIERT", x["type"], len(x["tools"])))
        return 0

    # ---- Hook-Modus ----
    payload = read_payload()
    set_project_root(payload.get("cwd") or os.getcwd())
    event = str(payload.get("hook_event_name") or "?")
    sid = payload.get("session_id") or payload.get("sessionId") or "-"
    started = time.time()
    try:
        cat = load_catalog()
        docs, idf = build_index(cat)

        if event == "SessionStart":
            print("[SKILL-ROUTING SessionStart] Skill-Router aktiv: " + str(len(cat)) +
                  " Skills indiziert, pro Nachricht wird der beste Skill empfohlen "
                  "(Kontextzeile [SKILL-ROUTING]). Manuell: python " + os.path.abspath(__file__) +
                  " --task \"...\"")
            log("SessionStart ok sid=" + str(sid) + " skills=" + str(len(cat)))
            return 0

        prompt = payload.get("prompt") or ""
        if not isinstance(prompt, str):
            prompt = str(prompt)
        prompt = prompt.strip()
        if not prompt:
            print("[SKILL-ROUTING] Kein Prompt im Hook-Payload lesbar - keine Skill-Auswahl moeglich.")
            log("no prompt sid=" + str(sid) + " keys=" + ",".join(sorted(payload.keys())))
            return 0

        if is_harness_text(prompt):
            print("[SKILL-ROUTING] System- oder Weiterleitungsmeldung - keine Aufgabe, "
                  "keine Skill-Auswahl.")
            log("harness text skipped sid=" + str(sid) + " len=" + str(len(prompt)))
            return 0

        picks = recommend(prompt[:6000], cat, docs, idf)
        plugin_cat = load_plugins(cat)
        mcp_cat = load_mcp()
        plugins = recommend_plugins(prompt[:6000], plugin_cat)
        mcps = recommend_mcp(prompt[:6000], mcp_cat)
        uncovered = uncovered_system(prompt, picks, plugins, mcps, cat)
        is_gap = ((not picks and not plugins and not mcps and is_task_like(prompt))
                  or uncovered)
        brain_present = bool(brain_skill_roots())
        brain_prefix = fmt_brain_first(event) if brain_present else ""
        if is_gap and brain_present:
            line = brain_prefix + " Keine Installationsvorschlaege, solange das Brain die Frage beantworten kann."
            clear_gap(sid)
            log("gap suppressed by brain sid=" + str(sid))
        elif is_gap:
            info = record_gap(sid, prompt, reason="uncovered-system" if uncovered else "no-match")
            if info["fresh_gap"]:
                line = fmt_gap_line(len(cat), len(plugin_cat), event,
                                    info["summary"], prompt, idf)
            else:
                line = ("[SKILL-ROUTING " + event + "] Bekannte Luecke (bereits gemeldet): \""
                        + info["summary"] + "\". Keine neue Meldung - nur wiederholen, wenn der "
                        "Nutzer danach fragt.")
        else:
            line = fmt_line(picks, len(cat), event, plugins)
            if brain_prefix:
                line = brain_prefix + " " + line
            extra = brain_clause(picks)
            if extra:
                line += " " + extra
            clear_gap(sid)
            record_route(sid, picks, plugins, mcps)
        print(line)
        log("event=" + event + " sid=" + str(sid) + " len=" + str(len(prompt)) + " picks=" +
            (",".join(k for k, _c, _r in picks) or "-") +
            " plugins=" + (",".join(p["name"] for p, _c in plugins) or "-") +
            " mcp=" + (",".join(x["name"] for x, _c in mcps) or "-") +
            " gap=" + ("1" if is_gap else "0") +
            " ms=" + str(int((time.time() - started) * 1000)))
    except Exception as exc:
        log("ERR " + repr(exc))
        print("[SKILL-ROUTING] Auswertung fehlgeschlagen (" + type(exc).__name__ +
              "). Manuell: python " + os.path.abspath(__file__) + " --task \"...\"")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception as exc:  # niemals Exit 2
        try:
            log("FATAL " + repr(exc))
        except Exception:
            pass
        sys.exit(0)
