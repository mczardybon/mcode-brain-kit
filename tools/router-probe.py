# -*- coding: utf-8 -*-
"""router-probe.py - harte Modell-Tests fuer alle Nicht-FreeLLMAPI-Provider.

Pro Modell: Chat, Tool-Calling, Streaming, Latenz.
Zusaetzlich: EIN Sanity-Request an FreeLLMAPI 'auto' (ohne Modellaufzaehlung).
Schreibt matrix nach ~/.minimax/tools/model-matrix.json. Keys werden nie gedruckt.
"""
import json, os, sys, time, threading, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor

import yaml

def parse_config_yaml():
    """config.yaml per PyYAML lesen - der Minimalparser in model-health.py
    zerstoert Modell-IDs mit Doppelpunkten (z.B. ':free')."""
    path = os.path.join(os.path.expanduser("~"), ".minimax", "config.yaml")
    with open(path, encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    providers = {}
    for name, p in (data.get("custom_provider") or {}).items():
        opts = p.get("options") or {}
        providers[name] = {
            "api": p.get("api"),
            "enabled": p.get("enabled", True),
            "baseURL": opts.get("baseURL"),
            "apiKey": opts.get("apiKey"),
            "authMode": opts.get("authMode"),
            "headers": opts.get("headers") or {},
            "models": list((p.get("models") or {}).keys()),
        }
    return providers

MATRIX_PATH = os.path.join(os.path.expanduser("~"), ".minimax", "tools", "model-matrix.json")
TIMEOUT = 90
lock = threading.Lock()
provider_locks = {}
# oneapikey Free-Lane: nur 1 gleichzeitiger Request pro Account (sonst 404/429)
SERIAL_PROVIDERS = {"oneapikey"}

def provider_lock(name):
    with lock:
        if name not in provider_locks:
            provider_locks[name] = threading.Lock()
        return provider_locks[name]
log_lines = []

def log(msg):
    with lock:
        log_lines.append(msg)
        print(msg, flush=True)

def post(url, payload, headers, timeout=TIMEOUT, stream=False):
    data = json.dumps(payload).encode()
    req = urllib.request.Request(url, data=data, method="POST", headers=headers)
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            if stream:
                chunks = 0
                first_byte = None
                for raw in r:
                    line = raw.decode("utf-8", "replace").strip()
                    if not line:
                        continue
                    if line.startswith("data:"):
                        if first_byte is None:
                            first_byte = round(time.time() - t0, 2)
                        body = line[5:].strip()
                        if body == "[DONE]":
                            break
                        chunks += 1
                        if chunks >= 60:
                            break
                return {"status": r.status, "secs": round(time.time() - t0, 2),
                        "chunks": chunks, "ttft": first_byte}
            body = r.read().decode("utf-8", "replace")
            return {"status": r.status, "secs": round(time.time() - t0, 2), "body": body}
    except urllib.error.HTTPError as e:
        return {"status": e.code, "secs": round(time.time() - t0, 2),
                "body": e.read().decode("utf-8", "replace")[:300]}
    except Exception as exc:
        return {"status": None, "secs": round(time.time() - t0, 2), "body": str(exc)[:200]}

def auth_headers(p):
    h = {"Content-Type": "application/json"}
    if p.get("apiKey"):
        h["Authorization"] = "Bearer " + p["apiKey"]
    h.update(p.get("headers") or {})
    return h

def parse_ok(res):
    if res["status"] != 200:
        return False, res.get("body", "")[:160]
    try:
        obj = json.loads(res["body"])
    except Exception:
        return False, "kein JSON"
    ch = (obj.get("choices") or [{}])[0]
    msg = ch.get("message") or {}
    finish = ch.get("finish_reason")
    content = (msg.get("content") or "").strip()
    if not content and not msg.get("tool_calls"):
        return False, "leere Antwort (finish=" + str(finish) + ")"
    return True, obj.get("model") or "?"

TOOL = {"type": "function", "function": {
    "name": "get_current_time",
    "description": "Liefert die aktuelle Uhrzeit in einer Zeitzone.",
    "parameters": {"type": "object",
        "properties": {"timezone": {"type": "string", "description": "z.B. Europe/Berlin"}},
        "required": ["timezone"]}}}

def test_model(provider, model, p):
    if provider in SERIAL_PROVIDERS:
        with provider_lock(provider):
            return _test_model(provider, model, p, serial=True)
    return _test_model(provider, model, p, serial=False)

def _test_model(provider, model, p, serial=False):
    url = p["baseURL"].rstrip("/") + "/chat/completions"
    h = auth_headers(p)
    out = {"provider": provider, "model": model}

    # 1) Chat
    r = post(url, {"model": model, "messages": [{"role": "user",
        "content": "Antworte exakt mit dem Wort: OK"}], "max_tokens": 1024}, h)
    ok, info = parse_ok(r)
    flaky = False
    if not ok:
        flaky = True
        time.sleep(1.5)
        r = post(url, {"model": model, "messages": [{"role": "user",
            "content": "Antworte exakt mit dem Wort: OK"}], "max_tokens": 1024}, h)
        ok, info = parse_ok(r)
    out["chat"] = {"ok": ok, "secs": r["secs"], "status": r["status"],
                   "flaky": flaky and ok,
                   "upstream": info if ok else None,
                   "error": None if ok else str(info)[:140]}

    # 2) Tool-Calling (nur wenn Chat ok)
    if serial:
        time.sleep(1.5)
    if ok:
        r2 = post(url, {"model": model, "messages": [{"role": "user",
            "content": "Wie spaet ist es jetzt in Berlin? Benutze dafuer das Werkzeug get_current_time."}],
            "tools": [TOOL], "tool_choice": "auto", "max_tokens": 1024}, h)
        tool_ok = False
        tinfo = ""
        if r2["status"] == 200:
            try:
                obj = json.loads(r2["body"])
                m = (obj.get("choices") or [{}])[0].get("message") or {}
                tc = m.get("tool_calls") or []
                tool_ok = any(c.get("function", {}).get("name") == "get_current_time" for c in tc)
                tinfo = "tool_calls=" + str(len(tc))
            except Exception:
                tinfo = "kein JSON"
        else:
            tinfo = "HTTP " + str(r2["status"]) + " " + str(r2.get("body", ""))[:80]
        out["tools"] = {"ok": tool_ok, "secs": r2["secs"], "info": tinfo}

        # 3) Streaming
        if serial:
            time.sleep(1.5)
        r3 = post(url, {"model": model, "stream": True, "max_tokens": 256,
            "messages": [{"role": "user", "content": "Zaehle von 1 bis 5."}]}, h, stream=True)
        out["stream"] = {"ok": r3.get("status") == 200 and r3.get("chunks", 0) >= 1,
                         "chunks": r3.get("chunks", 0), "ttft": r3.get("ttft"),
                         "secs": r3.get("secs")}
    else:
        out["tools"] = {"ok": False, "secs": 0, "info": "uebersprungen (Chat failed)"}
        out["stream"] = {"ok": False, "chunks": 0, "ttft": None, "secs": 0}

    verdict = "OK" if (out["chat"]["ok"] and out["tools"]["ok"] and out["stream"]["ok"]) else (
        "CHAT-OK" if out["chat"]["ok"] else "DEFEKT")
    out["verdict"] = verdict
    log("%-52s chat=%-5s tools=%-5s stream=%-5s %6.1fs  %s" % (
        provider + "/" + model[:40], out["chat"]["ok"], out["tools"]["ok"],
        out["stream"]["ok"], out["chat"]["secs"], verdict))
    return out

def main():
    providers = parse_config_yaml()
    jobs = []
    for name, p in providers.items():
        if name in ("openai-codex",):   # OAuth, nicht direkt testbar
            continue
        if not p.get("baseURL") or "127.0.0.1" in p["baseURL"]:
            continue
        for m in p.get("models") or []:
            jobs.append((name, m, p))

    results = []
    with ThreadPoolExecutor(max_workers=7) as ex:
        futs = [ex.submit(test_model, n, m, p) for n, m, p in jobs]
        for f in futs:
            try:
                results.append(f.result())
            except Exception as exc:
                log("EXCEPTION: " + repr(exc))

    # FreeLLMAPI Sanity (ein Request, keine Aufzaehlung)
    fl = {"baseURL": "http://127.0.0.1:31415/v1",
          "apiKey": "freellmapi-305f5013d9c57b003c713ef26fa76dbb23c54083e330a3f6",
          "headers": {}}
    r = post(fl["baseURL"] + "/chat/completions",
             {"model": "auto", "messages": [{"role": "user", "content": "Antworte exakt: OK"}],
              "max_tokens": 64}, auth_headers(fl))
    ok, info = parse_ok(r)
    frellmapi = {"ok": ok, "status": r["status"], "secs": r["secs"],
                 "upstream_model": info if ok else None,
                 "error": None if ok else str(info)[:200]}
    log("FreeLLMAPI auto sanity: ok=%s status=%s %.1fs upstream=%s" % (
        ok, r["status"], r["secs"], frellmapi.get("upstream_model")))

    matrix = {"generated": time.strftime("%Y-%m-%d %H:%M:%S"),
              "frellmapi_auto_sanity": frellmapi,
              "models": results,
              "not_directly_testable": {
                  "openai-codex": "OAuth via chatgpt.com backend - nur per task-Dispatch testbar",
                  "minimax": "App-verwaltete Auth (sk-xxx Platzhalter) - nur per task-Dispatch testbar"}}
    with open(MATRIX_PATH, "w", encoding="utf-8") as fh:
        json.dump(matrix, fh, ensure_ascii=False, indent=1)
    okc = sum(1 for r0 in results if r0["verdict"] == "OK")
    chatok = sum(1 for r0 in results if r0["chat"]["ok"])
    print()
    print("VOLL-OK: %d/%d  CHAT-OK: %d/%d  Matrix: %s" % (okc, len(results), chatok, len(results), MATRIX_PATH))

if __name__ == "__main__":
    main()
