# -*- coding: utf-8 -*-
"""diff-models.py - vergleicht die Modelleintraege in config.yaml mit dem Backup."""
import os, yaml, json

cur_path = os.path.join(os.path.expanduser("~"), ".minimax", "config.yaml")
bak_path = os.path.join(os.path.expanduser("~"), ".minimax", "backup", "config.yaml.bak-20261202-0120")

cur = yaml.safe_load(open(cur_path, encoding="utf-8")) or {}
bak = yaml.safe_load(open(bak_path, encoding="utf-8")) or {}

def models(doc):
    out = {}
    for prov, p in ((doc.get("custom_provider") or {}).items()):
        out[prov] = sorted((p.get("models") or {}).keys())
    return out

cm, bm = models(cur), models(bak)
print("=== AKTUELL (config.yaml)")
for prov, ms in cm.items():
    print(" ", prov, "->", ms)
print()
print("=== BACKUP (01:20, vor meinen Aenderungen)")
for prov, ms in bm.items():
    print(" ", prov, "->", ms)
print()
print("=== PROVENDER-GELEICHENIS")
print(" nur aktuell :", sorted(set(cm) - set(bm)))
print(" nur backup  :", sorted(set(bm) - set(cm)))
print()
print("=== MODELLE JE PROVIDER: was fehlt / was ist neu")
for prov in sorted(set(cm) & set(bm)):
    fehlt = [m for m in bm[prov] if m not in cm[prov]]
    neu = [m for m in cm[prov] if m not in bm[prov]]
    if fehlt or neu:
        print(" ", prov)
        for m in fehlt:
            print("    FEHLT (im Backup, jetzt weg):", m)
        for m in neu:
            print("    NEU (nicht im Backup):        ", m)
print()
print("=== WEITERE TOP-LEVEL-UNTERSCHIEDE")
keys = sorted(set(cur) | set(bak))
for k in keys:
    if k == "custom_provider":
        continue
    a, b = bak.get(k), cur.get(k)
    if a != b:
        print(" ", k, ": backup=", a, "| aktuell=", b)
