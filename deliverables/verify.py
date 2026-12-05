"""Check a delivered file against its spec. Every check reads the file back with ffprobe/ffmpeg; nothing is assumed
from the command that made it."""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

from . import probe as pr
from .encode import COLOR_TAGS, PIX
from .spec import codec_label

CODEC_NAME = {"prores": "prores", "dnxhr": "dnxhd", "h264": "h264", "h265": "hevc"}
PROFILE_NAME = {("prores", "proxy"): "proxy", ("prores", "lt"): "lt", ("prores", "standard"): "standard",
                ("prores", "hq"): "hq", ("prores", "4444"): "4444", ("prores", "4444xq"): "xq",
                ("dnxhr", "lb"): "dnxhr lb", ("dnxhr", "sq"): "dnxhr sq", ("dnxhr", "hq"): "dnxhr hq",
                ("dnxhr", "hqx"): "dnxhr hqx", ("dnxhr", "444"): "dnxhr 444", ("h264", "high"): "high",
                ("h265", "main"): "main", ("h265", "main10"): "main 10"}
BRAND = {"mov": ("qt",), "mp4": ("isom", "mp41", "mp42", "iso5", "iso6", "avc1")}


def _chk(cid: str, what: str, expected, got, ok: bool, level: str = "must") -> dict:
    return {"id": cid, "what": what, "expected": str(expected), "got": str(got), "ok": bool(ok), "level": level}


def md5(path: Path) -> str:
    h = hashlib.md5()  # noqa: S324 (delivery checksum, not security)
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def decodes(path: Path, duration: float) -> tuple[bool, str]:
    """Decode the file (all of it up to 10 min; else first and last minute) and collect decoder errors."""
    spans = [([], [])] if duration <= 600 else [([], ["-t", "60"]), (["-sseof", "-60"], [])]
    errs = []
    for pre, post in spans:
        r = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", *pre, "-i", str(path), *post,
                            "-f", "null", "-"], capture_output=True, text=True)
        if r.returncode != 0 or r.stderr.strip():
            errs.append(r.stderr.strip().splitlines()[0] if r.stderr.strip() else f"exit {r.returncode}")
    return not errs, "; ".join(errs)[:300]


def check(path: Path, d: dict, src: dict | None, plan: dict | None) -> dict:
    """Return {"result": PASS|FAIL, "checks": [...], "probe": {...}}."""
    checks: list[dict] = []
    if not path.is_file() or path.stat().st_size == 0:
        return {"result": "FAIL", "checks": [_chk("exists", "File written", "a file", "missing or empty", False)],
                "probe": None}
    info = pr.probe(path)
    v = info["video"]
    if not v:
        return {"result": "FAIL", "checks": [_chk("video", "Video stream", "present", "none", False)], "probe": info}

    # container
    ext = path.suffix.lower().lstrip(".")
    if d["container"] == "mxf":
        checks.append(_chk("container", "Container", "MXF", info["container"], "mxf" in info["container"]))
    else:
        brand = ""
        try:
            data = pr.run_json(["-show_entries", "format_tags=major_brand", str(path)])
            brand = (data.get("format", {}).get("tags", {}) or {}).get("major_brand", "").strip()
        except RuntimeError:
            pass
        ok = ext == d["container"] and (not brand or brand in BRAND[d["container"]])
        checks.append(_chk("container", "Container", f".{d['container']}", f".{ext} (brand {brand or '?'})", ok))

    # video codec / profile / pixel format
    vc = d["vcodec"]
    checks.append(_chk("codec", "Video codec", codec_label(d), f"{v['codec']} {v.get('profile') or ''}".strip(),
                       v["codec"] == CODEC_NAME[vc] and
                       (v.get("profile") or "").lower() == PROFILE_NAME[(vc, d["profile"])]))
    want_pix = PIX[(vc, d["profile"])]
    got_pix = v.get("pix_fmt") or ""
    pix_ok = got_pix == want_pix or (want_pix == "yuv444p10le" and got_pix in ("yuva444p10le", "yuv444p12le"))
    checks.append(_chk("pix_fmt", "Chroma / bit depth", want_pix, got_pix, pix_ok))

    # frame size
    if plan:
        w, h = plan["size"]
        checks.append(_chk("size", "Frame size", f"{w}x{h}", f"{v['width']}x{v['height']}",
                           (v["width"], v["height"]) == (w, h)))
    elif d.get("width"):
        checks.append(_chk("size", "Frame size", f"{d['width']}x{d['height']}", f"{v['width']}x{v['height']}",
                           (v["width"], v["height"]) == (d["width"], d["height"])))
    checks.append(_chk("sar", "Square pixels", "1:1", v.get("sar") or "1:1", (v.get("sar") or "1:1") in ("1:1",
                                                                                                       "N/A")))
    if v.get("field_order") not in (None, "progressive", "unknown"):
        checks.append(_chk("progressive", "Progressive", "progressive", v["field_order"], False))

    # frame rate: nominal, average and frame-by-frame
    want = plan["rate"] if plan else (pr.frac(d["fps"]) if d.get("fps") else None)
    r, avg = pr.frac(v["r_frame_rate"]), pr.frac(v["avg_frame_rate"])
    t = v.get("timing") or {}
    if want:
        checks.append(_chk("fps", "Frame rate", f"{pr.rate_label(want)} fps",
                           f"{pr.rate_label(r)} fps (avg {pr.rate_label(avg)})",
                           r == want and avg is not None and abs(float(avg) - float(want)) < 0.01 * float(want)))
    checks.append(_chk("cfr", "Constant frame rate (every frame gap)", "all gaps equal",
                       f"{t.get('irregular_gaps', '?')} irregular of {max(0, t.get('frames_measured', 1) - 1)}"
                       f" (gaps {t.get('min_gap_ms')}-{t.get('max_gap_ms')} ms)", not t.get("vfr")))

    # color tags
    color = plan["color"] if plan else d.get("color")
    if color:
        prim, trc, space = COLOR_TAGS[color]
        got = f"{v.get('color_primaries')}/{v.get('color_transfer')}/{v.get('color_space')}"
        checks.append(_chk("color_tags", "Color tags (primaries/transfer/matrix)", f"{prim}/{trc}/{space}", got,
                           got == f"{prim}/{trc}/{space}"))
    if v.get("color_range") not in (None, "tv", "unknown"):
        checks.append(_chk("range", "Video (legal) range", "tv", v["color_range"], False, "should"))

    # duration vs source
    vdur = v.get("duration") or info["duration"]
    fps = float(r or want or 24)
    if src:
        sdur = src["duration"]
        tol = max(2 / fps, 0.1)
        checks.append(_chk("duration", "Same length as source", f"{sdur:.3f} s (±{tol:.2f})", f"{vdur:.3f} s",
                           abs(vdur - sdur) <= tol))

    # timecode
    if plan and plan.get("tc_start"):
        got_tc = info.get("timecode")
        checks.append(_chk("timecode", "Start timecode", plan["tc_start"], got_tc or "none",
                           (got_tc or "").replace(";", ":") == plan["tc_start"].replace(";", ":")))

    # audio
    a = info["audio"]
    want_audio = d.get("audio") != "none" and (src is None or bool(src["audio"]))
    if not want_audio:
        checks.append(_chk("audio", "Audio track", "none", f"{len(a)} stream(s)", not a,
                           "must" if d.get("audio") == "none" else "should"))
    else:
        a0 = a[0] if a else {}
        name = {"pcm24": "pcm_s24le", "pcm16": "pcm_s16le", "aac": "aac"}[d.get("audio") or "pcm24"]
        checks.append(_chk("audio_codec", "Audio codec", name, a0.get("codec") or "none", a0.get("codec") == name))
        rate = d.get("audio_rate") or 48000
        checks.append(_chk("audio_rate", "Audio sample rate", f"{rate} Hz", f"{a0.get('sample_rate')} Hz",
                           a0.get("sample_rate") == rate))
        if d.get("channels"):
            checks.append(_chk("channels", "Audio channels", d["channels"], a0.get("channels"),
                               a0.get("channels") == d["channels"]))
        if a:
            try:
                adata = pr.run_json(["-select_streams", "a:0", "-show_entries", "stream=duration", str(path)])
                adur = float(adata["streams"][0].get("duration") or 0)
            except (RuntimeError, KeyError, IndexError, ValueError):
                adur = 0
            if adur:
                checks.append(_chk("av_length", "Audio and video same length", f"{vdur:.3f} s (±0.10)",
                                   f"{adur:.3f} s", abs(adur - vdur) <= 0.1, "should"))
        if d.get("loudness") is not None and a:
            m = pr.loudness(path)
            tp = d.get("true_peak", -1.0)
            if m:
                checks.append(_chk("loudness", "Integrated loudness (BS.1770)", f"{d['loudness']:g} LUFS ±1",
                                   f"{m['integrated']:.1f} LUFS", abs(m["integrated"] - d["loudness"]) <= 1.0))
                if m.get("true_peak") is not None:
                    checks.append(_chk("true_peak", "True peak", f"<= {tp:g} dBTP", f"{m['true_peak']:.1f} dBTP",
                                       m["true_peak"] <= tp + 0.2))
            else:
                checks.append(_chk("loudness", "Integrated loudness", f"{d['loudness']:g} LUFS", "not measurable",
                                   False))

    if d["container"] == "mp4":
        mf = pr.moov_first(path)
        checks.append(_chk("faststart", "Web fast start (index before media)", "yes", "yes" if mf else "no",
                           bool(mf), "should"))

    ok, err = decodes(path, info["duration"])
    checks.append(_chk("decode", "Decodes without errors", "no errors", err or "no errors", ok))

    failed = [c for c in checks if not c["ok"] and c["level"] == "must"]
    return {"result": "FAIL" if failed else "PASS", "checks": checks, "probe": info,
            "failed": [c["id"] for c in failed],
            "advisories": [c["id"] for c in checks if not c["ok"] and c["level"] != "must"]}

