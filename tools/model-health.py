# -*- coding: utf-8 -*-
r"""model-health.py - prueft, welche konfigurierten Modelle WIRKLICH antworten.

Liest %USERPROFILE%\.minimax\config.yaml (eigener Minimal-Parser, kein PyYAML),
schickt jedem erreichbaren Provider eine Mini-Anfrage und meldet Status,
Latenz und Urteil. Keys werden nie ausgegeben.

Aufruf:
  python model-health.py                 # alle api-key Provider, max 3 Modelle je Provider
  python model-health.py --provider X    # nur ein Provider
  python model-health.py --all           # alle Modelle jedes Providers (langsam)
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

CONFIG = os.path.join(os.path.expanduser("~"), ".minimax", "config.yaml")


def parse_config(path=CONFIG):
    """Minimaler YAML-Leser fuer den custom_provider-Block dieser config.yaml."""
    providers = {}
    cur = None
    section = None
    in_scope = False
    with open(path, encoding="utf-8") as fh:
        for raw in fh:
            if not raw.strip() or raw.lstrip().startswith("#"):
                continue
            indent = len(raw) - len(raw.lstrip(" "))
            line = raw.strip()

            if indent == 0:
                cur, section = None, None
                in_scope = line.strip() == "custom_provider:"
                continue
            if not in_scope:
                continue
            if indent == 2 and line.endswith(":"):
                cur = line[:-1].strip()
                providers[cur] = {"models": [], "headers": {}}
                section = None
                continue
            if cur is None:
                continue
            key, _, val = line.partition(":")
            key, val = key.strip(), val.strip().strip("'").strip('"')
            if indent == 4:
                if key == "models":
                    section = "models"
                    continue
                if key == "options":
                    section = "options"
                    continue
                section = None
                if key == "api":
                    providers[cur]["api"] = val
                elif key == "enabled":
                    providers[cur]["enabled"] = val.lower() == "true"
                elif key == "kind":
                    providers[cur]["kind"] = val
            elif indent == 6 and section == "options":
                if key == "baseURL":
                    providers[cur]["baseURL"] = val
                elif key == "authMode":
                    providers[cur]["authMode"] = val
                elif key == "apiKey":
                    providers[cur]["apiKey"] = val
                elif key == "headers":
                    section = "headers"
            elif indent == 8 and section == "headers":
                providers[cur]["headers"][key] = val
            elif indent == 6 and section == "models" and line.endswith(":"):
                # Modell-IDs koennen Doppelpunkte enthalten (z.B. ":free") -
                # darum die Zeile bis zum LETZTEN Doppelpunkt als Key nehmen.
                providers[cur]["models"].append(line[:-1].strip())
    return providers


def post_json(url, payload, headers, timeout=45):
    data = json.dumps(payload).encode()
    req = urllib.request.Request(url, data=data, method="POST", headers=headers)
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read().decode("utf-8", "replace")
            return r.status, round(time.time() - t0, 2), body
    except urllib.error.HTTPError as e:
        return e.code, round(time.time() - t0, 2), e.read().decode("utf-8", "replace")
    except Exception as exc:
        return None, round(time.time() - t0, 2), str(exc)


def probe_openai(base, key, extra_headers, model):
    url = base.rstrip("/") + "/chat/completions"
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    headers.update(extra_headers or {})
    return post_json(url, {"model": model, "messages": [{"role": "user", "content": "Antworte nur mit: ok"}],
                           "max_tokens": 32}, headers)


def probe_anthropic(base, key, model):
    url = base.rstrip("/") + "/messages"
    headers = {"Content-Type": "application/json", "x-api-key": key or "",
               "anthropic-version": "2023-06-01"}
    return post_json(url, {"model": model, "max_tokens": 32,
                           "messages": [{"role": "user", "content": "Antworte nur mit: ok"}]}, headers)


def verdict(status, body):
    if status == 200 and '"error"' not in body[:60]:
        return "OK"
    if status == 401:
        return "Key ungueltig"
    if status == 404:
        return "Modell/Endpoint fehlt"
    if status == 429:
        return "Rate-Limit"
    if status == 500 and "empty response" in body:
        return "keine Ausgabe"
    if status is None:
        return "nicht erreichbar"
    return "Fehler " + str(status)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--provider", default=None)
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--limit", type=int, default=3)
    args = ap.parse_args()

    providers = parse_config()
    rows = []
    for name, p in providers.items():
        if args.provider and name != args.provider:
            continue
        if p.get("enabled") is False:
            rows.append((name, "-", "-", "deaktiviert", 0))
            continue
        api = (p.get("api") or "").lower()
        base = p.get("baseURL")
        key = p.get("apiKey")
        if not base or "oauth" in (p.get("authMode") or "").lower() or "codex" in api:
            rows.append((name, "-", "-", "uebersprungen (" + (api or "oauth") + ")", 0))
            continue
        models = p.get("models") or []
        if not args.all:
            models = models[: args.limit]
        for m in models:
            if api == "anthropic":
                status, dt, body = probe_anthropic(base, key, m)
            else:
                status, dt, body = probe_openai(base, key, p.get("headers"), m)
            rows.append((name, m, status, verdict(status, body), dt))

    print("Provider".ljust(16) + "Modell".ljust(42) + "Status".ljust(8) + "Sek   Urteil")
    print("-" * 100)
    for name, m, status, v, dt in rows:
        print(name.ljust(16) + str(m).ljust(42) + str(status).ljust(8) + str(dt).ljust(6) + v)
    ok = [r for r in rows if r[3] == "OK"]
    print()
    print("Funktionierend:", len(ok), "von", len(rows))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
