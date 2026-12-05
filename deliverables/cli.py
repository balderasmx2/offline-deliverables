"""offline-deliverables CLI. Every command prints one JSON object on stdout (for the Perplexity skill to read).

    deliverables deliver SRC [SRC...] --ask "ProRes HQ 23.976 for editorial and H.264 for the client"
    deliverables deliver SRC --preset editorial_prores_hq --preset web_h264
    deliverables deliver SRC --spec delivery_spec.json      a saved spec (any run writes one: spec_used.json)
    deliverables plan    SRC --ask "..."                    what would be made, the warnings and the ffmpeg commands
    deliverables check   FILE [FILE...] --ask "..." [--source SRC]   verify files that already exist
    deliverables probe   SRC                                what is risky about a source (VFR, tags, audio...)
    deliverables presets                                    the ready-made delivery specs
    deliverables doctor                                     ffmpeg, encoders (incl. NVENC), fonts
    deliverables ui [--source SRC]                          local web UI
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import __version__, encode, probe as pr, report, spec as sp, verify

VIDEO_EXT = {".mov", ".mp4", ".mxf", ".mkv", ".avi", ".m4v", ".webm", ".mts", ".m2ts", ".mpg", ".wmv", ".flv"}
EXT = {"mov": ".mov", "mp4": ".mp4", "mxf": ".mxf"}


def _sources(paths: list[str]) -> list[Path]:
    out = []
    for p in paths:
        q = Path(p).expanduser()
        if q.is_dir():
            out += sorted(x for x in q.iterdir() if x.suffix.lower() in VIDEO_EXT and not x.name.startswith("."))
        else:
            out.append(q)
    return [x.resolve() for x in out]


def _specs(args) -> tuple[list[dict], dict]:
    items: list[dict] = []
    meta: dict = {"ignored_words": []}
    if args.spec:
        items += sp.from_file(args.spec)
    if args.preset:
        items += sp.from_presets(args.preset)
    if args.ask:
        got, meta = sp.from_words(args.ask)
        items += got
    if getattr(args, "hw", False):
        for d in items:
            if d["vcodec"] in ("h264", "h265"):
                d["hw"] = True
    seen = {}
    for d in items:  # same tag twice -> suffix so files never collide
        n = d["name"]
        seen[n] = seen.get(n, 0) + 1
        if seen[n] > 1:
            d["name"] = f"{n}_{seen[n]}"
    return items, meta


def _out_dir(arg, sources: list[Path]) -> Path:
    if arg:
        d = Path(arg).expanduser()
    elif len(sources) == 1:
        d = sources[0].parent / f"{sources[0].stem}_deliverables"
    else:
        d = sources[0].parent / f"deliverables_{time.strftime('%Y%m%d-%H%M%S')}"
    d.mkdir(parents=True, exist_ok=True)
    return d.resolve()


def _unique(path: Path) -> Path:
    if not path.exists():
        return path
    n = 2
    while True:
        p = path.with_name(f"{path.stem}_v{n}{path.suffix}")
        if not p.exists():
            return p
        n += 1


def _filename(template: str, src: Path, d: dict) -> str:
    name = template.format(stem=src.stem, name=d["name"], date=time.strftime("%Y%m%d"),
                           preset=d.get("preset") or "custom")
    return re.sub(r"[^\w.\-]+", "_", name).strip("_")


def _summary(info: dict) -> str:
    v = info["video"]
    if not v:
        return f"{info['container']}, no video"
    rate, vfr = pr.source_rate(info)
    a = info["audio"][0] if info["audio"] else None
    au = f"{a['codec']} {a['sample_rate'] // 1000 if a['sample_rate'] else '?'} kHz {a['channels']}ch" if a else \
        "no audio"
    t = v.get("timing") or {}
    fps = f"VFR ({t.get('irregular_gaps')} irregular frame gaps, typical {t.get('median_gap_ms')} ms = " \
          f"{pr.rate_label(rate)} fps)" if vfr else \
        f"{pr.rate_label(pr.frac(v['r_frame_rate']))} fps"
    tags = "/".join(x or "?" for x in (v.get("color_primaries"), v.get("color_transfer"), v.get("color_space")))
    return (f"{(v['codec'] or '?').upper()} {v.get('profile') or ''} {v['width']}x{v['height']} {v['pix_fmt']}, "
            f"{fps}, {info['duration']:.2f} s, color {tags}, {au}, TC {info['timecode'] or 'none'}").replace("  ", " ")


def _src_block(info: dict) -> dict:
    return {"path": info["path"], "summary": _summary(info), "warnings": pr.warnings(info),
            "deliverables": []}


def _thumb(path: Path, dur: float, dest: Path) -> str | None:
    dest.parent.mkdir(exist_ok=True)
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-y", "-ss", f"{max(0, dur * 0.4):.3f}",
                        "-i", str(path), "-frames:v", "1", "-vf", "scale=480:-2,format=yuvj420p", str(dest)],
                       capture_output=True)
    return f"thumbs/{dest.name}" if r.returncode == 0 and dest.is_file() else None


def _verdict(sources: list[dict]) -> tuple[str, bool]:
    ds = [d for s in sources for d in s["deliverables"]]
    bad = [d for d in ds if d["result"] != "PASS"]
    if not ds:
        return "Nothing delivered.", False
    if not bad:
        return f"PASS: all {len(ds)} deliverable(s) meet the spec.", True
    what = "; ".join(f"{d['name']} ({', '.join(c['what'] for c in d.get('checks', []) if c['id'] in d.get('failed', [])) or d.get('error', 'error')[:80]})"
                     for d in bad)
    return f"FAIL: {len(bad)} of {len(ds)} deliverable(s) do not meet the spec: {what}.", False


def _short(d: dict) -> dict:
    """What the skill needs per deliverable (the full detail is in the report)."""
    out = {"name": d["name"], "label": d["label"], "result": d["result"], "file": d.get("file")}
    for k in ("size_mb", "md5", "encode_seconds", "speed"):
        if d.get(k) is not None:
            out[k] = d[k]
    fails = [c for c in d.get("checks", []) if not c["ok"]]
    if fails:
        out["problems"] = [{"check": c["what"], "spec": c["expected"], "file": c["got"],
                            "severity": "fail" if c["level"] == "must" else "advisory"} for c in fails]
    else:
        out["checks_passed"] = len(d.get("checks", []))
    if d.get("notes"):
        out["notes"] = d["notes"]
    if d.get("error"):
        out["error"] = d["error"]
    return out


# ---------------------------------------------------------------- commands


def cmd_deliver(args, progress=None) -> dict:
    srcs = _sources(args.sources)
    missing = [str(s) for s in srcs if not s.is_file()]
    if not srcs or missing:
        return {"ok": False, "command": "deliver", "error": f"source not found: {', '.join(missing) or args.sources}"}
    try:
        items, meta = _specs(args)
    except (KeyError, ValueError, OSError) as e:
        return {"ok": False, "command": "deliver", "error": str(e)}
    if not items:
        return {"ok": False, "command": "deliver",
                "error": "No deliverable understood. Name a codec or purpose (ProRes HQ, DNxHR, H.264, H.265, "
                         "editorial, client, YouTube, Instagram, master...) or use --preset.",
                "ignored_words": meta.get("ignored_words", [])}
    dry = getattr(args, "dry_run", False)
    out = _out_dir(args.out, srcs) if not dry else None
    work = Path(tempfile.mkdtemp(prefix="deliverables_"))
    t_all = time.time()
    sources = []
    total = len(srcs) * len(items)
    k = 0
    loud_cache: dict = {}
    try:
        for src in srcs:
            if progress:
                progress({"stage": "probe", "source": src.name, "done": k, "total": total})
            info = pr.probe(src)
            block = _src_block(info)
            sources.append(block)
            if not info["video"]:
                continue
            for d in items:
                k += 1
                rec = {**sp.public(d), "result": "FAIL", "notes": list(d.get("notes", []))}
                block["deliverables"].append(rec)
                target = _unique((out or src.parent) / (_filename(args.name, src, d) + EXT[d["container"]]))
                measured = None
                if d.get("loudness") is not None and info["audio"] and not dry:
                    key = (str(src), d["loudness"], d.get("true_peak"), d.get("channels"))
                    if key not in loud_cache:
                        if progress:
                            progress({"stage": "loudness", "source": src.name, "deliverable": d["name"],
                                      "done": k - 1, "total": total})
                        loud_cache[key] = encode.measure_loudness(info, d)
                    measured = loud_cache[key]
                try:
                    partial = target.with_name(target.stem + ".partial" + target.suffix)
                    plan = encode.build(d, info, partial, work, measured)
                except (FileNotFoundError, KeyError) as e:
                    rec["error"] = str(e)
                    continue
                rec["notes"] += plan["notes"]
                rec["command"] = encode.shell([a if a != str(partial) else str(target) for a in plan["argv"]])
                rec["planned_file"] = str(target)
                if dry:
                    rec["result"] = "PLANNED"
                    continue

                def cb(f, _k=k, _n=d["name"], _s=src.name):
                    if progress:
                        progress({"stage": "encode", "source": _s, "deliverable": _n, "done": _k - 1 + f,
                                  "total": total})

                ok, err, secs = encode.run(plan["argv"], info["duration"], cb)
                if not ok and d.get("hw"):  # NVENC missing or busy: same spec on the CPU encoder
                    partial.unlink(missing_ok=True)
                    d = {**d, "hw": False}
                    plan = encode.build(d, info, partial, work, measured)
                    rec["notes"].append(f"GPU encoder failed ({err.splitlines()[-1][:120] if err else 'error'}): "
                                        f"encoded on the CPU instead.")
                    rec["command"] = encode.shell([a if a != str(partial) else str(target) for a in plan["argv"]])
                    ok, err, secs = encode.run(plan["argv"], info["duration"], cb)
                if not ok:
                    partial.unlink(missing_ok=True)
                    rec["error"] = err or "ffmpeg failed"
                    continue
                partial.rename(target)
                rec["file"] = str(target)
                rec["encode_seconds"] = round(secs, 1)
                rec["speed"] = round(info["duration"] / secs, 2) if secs > 0 else None
                if progress:
                    progress({"stage": "verify", "source": src.name, "deliverable": d["name"], "done": k,
                              "total": total})
                res = verify.check(target, d, info, plan)
                rec.update({"result": res["result"], "checks": res["checks"], "failed": res["failed"],
                            "advisories": res["advisories"]})
                rec["size_mb"] = round(target.stat().st_size / 1e6, 2)
                rec["md5"] = verify.md5(target)
                rec["thumb"] = _thumb(target, info["duration"], out / "thumbs" / f"{target.stem}.jpg")
    finally:
        shutil.rmtree(work, ignore_errors=True)

    if dry:
        return {"ok": True, "command": "plan", "asked": args.ask, "ignored_words": meta.get("ignored_words", []),
                "deliverables": [sp.public(d) for d in items],
                "sources": [{"path": s["path"], "summary": s["summary"],
                             "warnings": [w["text"] for w in s["warnings"]],
                             "planned": [{"name": d["name"], "label": d["label"], "file": d.get("planned_file"),
                                          "notes": d.get("notes", []), "command": d.get("command"),
                                          **({"error": d["error"]} if d.get("error") else {})}
                                         for d in s["deliverables"]]} for s in sources],
                "network": "none: nothing was encoded, this is the plan"}

    verdict, all_pass = _verdict(sources)
    result = {"ok": True, "command": "deliver", "version": __version__, "verdict": verdict, "all_pass": all_pass,
              "asked": args.ask, "ignored_words": meta.get("ignored_words", []), "sources": sources,
              "seconds": round(time.time() - t_all, 1)}
    spec_file = out / "spec_used.json"
    spec_file.write_text(json.dumps({"deliverables": [
        {k: v for k, v in sp.public(d).items() if k not in ("label", "notes", "from_words")} for d in items]},
        indent=2))
    paths = report.write(out, result)
    return {
        "ok": True, "command": "deliver", "verdict": verdict, "all_pass": all_pass,
        "understood": [d["label"] for d in items], "ignored_words": meta.get("ignored_words", []),
        "sources": [{"path": s["path"], "summary": s["summary"], "warnings": [w["text"] for w in s["warnings"]],
                     "deliverables": [_short(d) for d in s["deliverables"]]} for s in sources],
        "outputs": {"folder": str(out), **paths, "spec_used": str(spec_file)},
        "seconds": result["seconds"],
        "network": "none: encoded and verified on this machine with ffmpeg/ffprobe",
        "reminder": "Originals were not modified. Open delivery_report.html for every check; print it to PDF for "
                    "the post supervisor. checksums.md5 travels with the files.",
    }


def cmd_check(args) -> dict:
    files = _sources(args.sources)
    missing = [str(s) for s in files if not s.is_file()]
    if not files or missing:
        return {"ok": False, "command": "check", "error": f"file not found: {', '.join(missing) or args.sources}"}
    try:
        items, meta = _specs(args)
    except (KeyError, ValueError, OSError) as e:
        return {"ok": False, "command": "check", "error": str(e)}
    if not items:
        return {"ok": False, "command": "check", "error": "No spec understood: use --ask, --preset or --spec."}
    src = pr.probe(Path(args.source).expanduser().resolve()) if args.source else None
    out = []
    for f in files:
        d = items[0] if len(items) == 1 else _match(items, f)
        res = verify.check(f, d, src, None)
        rec = {**sp.public(d), "file": str(f), "result": res["result"], "checks": res["checks"],
               "failed": res.get("failed", []), "md5": verify.md5(f), "size_mb": round(f.stat().st_size / 1e6, 2)}
        out.append(rec)
    block = [{"path": args.source or "(no source given)", "summary": _summary(src) if src else "", "warnings": [],
              "deliverables": out}]
    verdict, all_pass = _verdict(block)
    folder = Path(args.out).expanduser() if args.out else files[0].parent / "delivery_check"
    folder.mkdir(parents=True, exist_ok=True)
    paths = report.write(folder, {"verdict": verdict, "all_pass": all_pass, "asked": args.ask, "sources": block})
    return {"ok": True, "command": "check", "verdict": verdict, "all_pass": all_pass,
            "files": [_short(d) for d in out], "outputs": {"folder": str(folder), **paths},
            "network": "none: checked on this machine with ffprobe"}


def _match(items: list[dict], f: Path) -> dict:
    """With several specs, pick the one whose tag is in the file name, else the first with the same container."""
    for d in items:
        if d["name"].lower() in f.stem.lower():
            return d
    for d in items:
        if f.suffix.lower() == EXT[d["container"]]:
            return d
    return items[0]


def cmd_probe(args) -> dict:
    srcs = _sources(args.sources)
    out = []
    for s in srcs:
        if not s.is_file():
            out.append({"path": str(s), "error": "not found"})
            continue
        info = pr.probe(s)
        rate, vfr = pr.source_rate(info) if info["video"] else (None, False)
        out.append({"path": str(s), "summary": _summary(info), "vfr": vfr,
                    "deliver_rate": pr.rate_label(rate) if rate else None,
                    "warnings": [w["text"] for w in pr.warnings(info)]})
    return {"ok": all("error" not in x for x in out), "command": "probe", "sources": out}


def cmd_presets(_args) -> dict:
    return {"ok": True, "command": "presets",
            "presets": {k: sp.finish({**v, "preset": k})["label"] for k, v in sp.PRESETS.items()},
            "note": "Combine presets, or describe deliverables in plain words with --ask."}


def _try_encoder(name: str, extra: list[str]) -> tuple[bool, str]:
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                        "testsrc2=s=1280x720:r=24:d=0.5", "-c:v", name, *extra, "-f", "null", "-"],
                       capture_output=True, text=True)
    return r.returncode == 0, (r.stderr.strip().splitlines() or [""])[-1][:160]


def cmd_doctor(_args) -> dict:
    ff = shutil.which("ffmpeg")
    if not ff or not shutil.which("ffprobe"):
        return {"ok": False, "command": "doctor", "error": "ffmpeg/ffprobe not installed: sudo apt-get install ffmpeg"}
    ver = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True).stdout.splitlines()[0]
    enc = {}
    for name, extra in (("prores_ks", ["-profile:v", "3", "-pix_fmt", "yuv422p10le"]),
                        ("dnxhd", ["-profile:v", "dnxhr_hq", "-pix_fmt", "yuv422p"]),
                        ("libx264", ["-pix_fmt", "yuv420p"]), ("libx265", ["-pix_fmt", "yuv420p10le",
                                                                           "-x265-params", "log-level=error"]),
                        ("h264_nvenc", ["-pix_fmt", "yuv420p"]), ("hevc_nvenc", ["-pix_fmt", "p010le"])):
        ok, err = _try_encoder(name, extra)
        enc[name] = "works" if ok else f"not available ({err})"
    filters = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True).stdout
    need = {f: (f" {f} " in filters) for f in ("drawtext", "loudnorm", "ebur128", "lut3d", "bwdif")}
    must = all(enc[n] == "works" for n in ("prores_ks", "dnxhd", "libx264", "libx265")) and all(need.values())
    return {"ok": must, "command": "doctor", "version": __version__, "ffmpeg": ver, "machine": platform.machine(),
            "encoders": enc, "filters": need, "font": encode.font() or "none (burn-ins use the default font)",
            "gpu_encode": "available, add --hw for H.264/H.265" if enc["h264_nvenc"] == "works" else
            "NVENC not usable here; CPU encoders are used (that is the default anyway)",
            "network": "none"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="deliverables", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def spec_args(p):
        p.add_argument("--ask", help="the deliverables in plain words (English or Spanish)")
        p.add_argument("--preset", action="append", help="ready-made spec (repeatable); see `presets`")
        p.add_argument("--spec", help="delivery spec file (.json/.yaml)")
        p.add_argument("--hw", action="store_true", help="GPU (NVENC) for H.264/H.265")
        p.add_argument("-o", "--out", help="output folder (default: <clip>_deliverables next to the clip)")

    for name in ("deliver", "plan"):
        p = sub.add_parser(name)
        p.add_argument("sources", nargs="+", help="clip(s) or folder(s)")
        spec_args(p)
        p.add_argument("--name", default="{stem}_{name}", help="file name template: {stem} {name} {date} {preset}")
    p = sub.add_parser("check")
    p.add_argument("sources", nargs="+", help="delivered file(s)")
    spec_args(p)
    p.add_argument("--source", help="the original, to also check length")
    p = sub.add_parser("probe")
    p.add_argument("sources", nargs="+")
    sub.add_parser("presets")
    sub.add_parser("doctor")
    p = sub.add_parser("ui")
    p.add_argument("--source")
    p.add_argument("--port", type=int, default=8767)
    p.add_argument("--no-open", action="store_true")

    a = ap.parse_args(argv)
    try:
        if a.cmd == "deliver":
            res = cmd_deliver(a)
        elif a.cmd == "plan":
            a.dry_run = True
            res = cmd_deliver(a)
        elif a.cmd == "check":
            res = cmd_check(a)
        elif a.cmd == "probe":
            res = cmd_probe(a)
        elif a.cmd == "presets":
            res = cmd_presets(a)
        elif a.cmd == "doctor":
            res = cmd_doctor(a)
        else:
            from . import ui  # noqa: PLC0415

            res = ui.launch(a)
    except Exception as e:  # noqa: BLE001
        res = {"ok": False, "command": a.cmd, "error": f"{type(e).__name__}: {e}"}
    print(json.dumps(res, indent=2, default=str, ensure_ascii=False))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    sys.exit(main())
