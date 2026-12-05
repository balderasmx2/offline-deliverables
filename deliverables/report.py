"""Delivery report: one HTML page (print to PDF), a CSV of every check, and an MD5 list."""

from __future__ import annotations

import csv
import html
import json
import platform
import time
from pathlib import Path

CSS = """
body{font:14px/1.45 -apple-system,Segoe UI,Helvetica,Arial,sans-serif;margin:0;background:#f4f5f7;color:#16181d}
main{max-width:1060px;margin:0 auto;padding:28px}
h1{font-size:22px;margin:0 0 4px} h2{font-size:16px;margin:26px 0 8px} h3{font-size:15px;margin:0}
.sub{color:#5b616e;font-size:13px}
.verdict{margin:18px 0;padding:14px 18px;border-radius:10px;font-weight:600;font-size:16px}
.pass{background:#e3f6e8;color:#0d6b2c}.fail{background:#fde7e7;color:#a11818}
.card{background:#fff;border:1px solid #e1e3e8;border-radius:10px;padding:16px;margin:12px 0}
.row{display:flex;gap:16px;align-items:flex-start}
.row img{width:260px;border-radius:6px;border:1px solid #e1e3e8;background:#000}
table{border-collapse:collapse;width:100%;font-size:13px;margin-top:8px}
th,td{text-align:left;padding:5px 8px;border-bottom:1px solid #eceef2;vertical-align:top}
th{color:#5b616e;font-weight:600}
.ok{color:#0d6b2c;font-weight:700}.no{color:#a11818;font-weight:700}.adv{color:#9a6200;font-weight:700}
.badge{display:inline-block;padding:2px 8px;border-radius:20px;font-size:12px;font-weight:700}
.badge.pass{background:#e3f6e8}.badge.fail{background:#fde7e7}
code,pre{font:12px/1.4 ui-monospace,Menlo,Consolas,monospace}
pre{white-space:pre-wrap;word-break:break-all;background:#f4f5f7;padding:8px;border-radius:6px}
ul.w{margin:6px 0;padding-left:18px} ul.w li{margin:3px 0}
.lvl-warn{color:#9a6200}.lvl-error{color:#a11818}
footer{color:#7a808c;font-size:12px;margin-top:30px}
@media print{body{background:#fff}.card{break-inside:avoid}}
"""


def _e(x) -> str:
    return html.escape(str(x if x is not None else ""))


def write(folder: Path, result: dict) -> dict:
    stamp = time.strftime("%Y-%m-%d %H:%M")
    rows = []
    for s in result["sources"]:
        for d in s["deliverables"]:
            for c in d.get("checks", []):
                rows.append([s["path"], d.get("file") or "", d["name"], d["result"], c["what"], c["expected"],
                             c["got"], "ok" if c["ok"] else ("FAIL" if c["level"] == "must" else "advisory")])
    csv_path = folder / "delivery_checks.csv"
    with csv_path.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["source", "file", "deliverable", "result", "check", "expected", "got", "status"])
        w.writerows(rows)

    md5_path = folder / "checksums.md5"
    with md5_path.open("w") as fh:
        for s in result["sources"]:
            for d in s["deliverables"]:
                if d.get("md5") and d.get("file"):
                    fh.write(f"{d['md5']}  {Path(d['file']).name}\n")

    json_path = folder / "delivery_report.json"
    json_path.write_text(json.dumps(result, indent=2, default=str))

    parts = [f"<!doctype html><html><head><meta charset='utf-8'><title>Delivery report</title>"
             f"<style>{CSS}</style></head><body><main>",
             f"<h1>Delivery report</h1><div class='sub'>{_e(stamp)} · {_e(platform.node())} · "
             f"made and verified offline with ffmpeg/ffprobe, no network</div>",
             f"<div class='verdict {'pass' if result['all_pass'] else 'fail'}'>{_e(result['verdict'])}</div>"]
    if result.get("asked"):
        parts.append(f"<div class='card'><b>Request</b><br>{_e(result['asked'])}")
        if result.get("ignored_words"):
            parts.append(f"<div class='sub'>Words not used: {_e(', '.join(result['ignored_words']))}</div>")
        parts.append("</div>")
    for s in result["sources"]:
        parts.append(f"<h2>Source: {_e(Path(s['path']).name)}</h2><div class='card'><div class='sub'>"
                     f"{_e(s['path'])}</div><div>{_e(s['summary'])}</div>")
        if s["warnings"]:
            parts.append("<ul class='w'>" + "".join(
                f"<li class='lvl-{_e(w['level'])}'>{_e(w['text'])}</li>" for w in s["warnings"]) + "</ul>")
        parts.append("</div>")
        for d in s["deliverables"]:
            cls = "pass" if d["result"] == "PASS" else "fail"
            img = f"<img src='{_e(d['thumb'])}' alt=''>" if d.get("thumb") else ""
            parts.append(f"<div class='card'><div class='row'>{img}<div style='flex:1'>"
                         f"<h3>{_e(d['label'])} <span class='badge {cls}'>{_e(d['result'])}</span></h3>"
                         f"<div class='sub'>{_e(Path(d['file']).name if d.get('file') else 'not written')}"
                         f"{' · ' + _e(d['size_mb']) + ' MB' if d.get('size_mb') else ''}"
                         f"{' · encoded in ' + _e(d['encode_seconds']) + ' s' if d.get('encode_seconds') else ''}"
                         f"{' (' + _e(d['speed']) + 'x realtime)' if d.get('speed') else ''}</div>")
            if d.get("md5"):
                parts.append(f"<div class='sub'>MD5 <code>{_e(d['md5'])}</code></div>")
            if d.get("from_words"):
                parts.append(f"<div class='sub'>From: “{_e(d['from_words'])}”</div>")
            for n in d.get("notes", []):
                parts.append(f"<div class='lvl-warn'>{_e(n)}</div>")
            if d.get("error"):
                parts.append(f"<pre>{_e(d['error'])}</pre>")
            parts.append("</div></div><table><tr><th></th><th>Check</th><th>Spec</th><th>File</th></tr>")
            for c in d.get("checks", []):
                mark = "<span class='ok'>✓</span>" if c["ok"] else (
                    "<span class='no'>✗</span>" if c["level"] == "must" else "<span class='adv'>!</span>")
                parts.append(f"<tr><td>{mark}</td><td>{_e(c['what'])}</td><td>{_e(c['expected'])}</td>"
                             f"<td>{_e(c['got'])}</td></tr>")
            parts.append("</table>")
            if d.get("command"):
                parts.append(f"<details><summary class='sub'>ffmpeg command</summary><pre>{_e(d['command'])}"
                             f"</pre></details>")
            parts.append("</div>")
    parts.append("<footer>offline-deliverables · Checks read each file back with ffprobe (codec, profile, chroma, "
                 "size, frame rate and every frame gap, color tags, timecode, audio, loudness per ITU-R BS.1770, "
                 "full decode). ✗ = does not meet the spec, ! = advisory.</footer></main></body></html>")
    html_path = folder / "delivery_report.html"
    html_path.write_text("".join(parts))
    return {"report_html": str(html_path), "report_json": str(json_path), "checks_csv": str(csv_path),
            "checksums_md5": str(md5_path)}
