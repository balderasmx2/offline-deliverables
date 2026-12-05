"""Turn one deliverable spec + one source into an ffmpeg command, and run it."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from fractions import Fraction
from pathlib import Path

from . import probe as pr
from .spec import PRORES

COLOR_TAGS = {
    "rec709": ("bt709", "bt709", "bt709"),
    "rec2020": ("bt2020", "bt2020-10", "bt2020nc"),
    "rec2020pq": ("bt2020", "smpte2084", "bt2020nc"),
    "rec2020hlg": ("bt2020", "arib-std-b67", "bt2020nc"),
}

PIX = {
    ("prores", "proxy"): "yuv422p10le", ("prores", "lt"): "yuv422p10le", ("prores", "standard"): "yuv422p10le",
    ("prores", "hq"): "yuv422p10le", ("prores", "4444"): "yuv444p10le", ("prores", "4444xq"): "yuv444p10le",
    ("dnxhr", "lb"): "yuv422p", ("dnxhr", "sq"): "yuv422p", ("dnxhr", "hq"): "yuv422p",
    ("dnxhr", "hqx"): "yuv422p10le", ("dnxhr", "444"): "yuv444p10le",
    ("h264", "high"): "yuv420p", ("h265", "main"): "yuv420p", ("h265", "main10"): "yuv420p10le",
}

_FONT: str | None = None


def font() -> str | None:
    global _FONT
    if _FONT is None:
        _FONT = ""
        for cand in ("/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
                     "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"):
            if Path(cand).is_file():
                _FONT = cand
                break
        if not _FONT and shutil.which("fc-match"):
            r = subprocess.run(["fc-match", "-f", "%{file}", "monospace:bold"], capture_output=True, text=True)
            _FONT = r.stdout.strip() if r.returncode == 0 else ""
    return _FONT or None


def color_target(d: dict, src: dict) -> str:
    """The color the deliverable is tagged with: what the spec says, else the source tags, else Rec.709."""
    if d.get("color"):
        return d["color"]
    v = src["video"]
    trc, prim = v.get("color_transfer") or "", v.get("color_primaries") or ""
    if trc == "smpte2084":
        return "rec2020pq"
    if trc == "arib-std-b67":
        return "rec2020hlg"
    if prim == "bt2020":
        return "rec2020"
    return "rec709"


def plan_size(d: dict, src: dict) -> tuple[int, int]:
    v = src["video"]
    w, h = d.get("width"), d.get("height")
    if not (w and h):
        w, h = v["width"], v["height"]
        sar = pr.frac((v.get("sar") or "1:1").replace(":", "/"))
        if sar and sar != 1:
            w = int(round(w * float(sar)))
    if d.get("half"):
        w, h = w // 2, h // 2
    return w + w % 2, h + h % 2


def _tc_escape(tc: str) -> str:
    return tc.replace(":", r"\:").replace(";", r"\;")


def _write(work: Path, name: str, text: str) -> str:
    f = work / name
    f.write_text(text)
    return str(f)


def build(d: dict, src: dict, out: Path, work: Path, measured: dict | None = None) -> dict:
    """Everything needed to make one deliverable: the ffmpeg argv, the rate/size/color chosen, and notes."""
    v = src["video"]
    notes: list[str] = []
    rate_src, vfr = pr.source_rate(src)
    rate = pr.frac(d["fps"]) if d.get("fps") else rate_src
    if d.get("fps") and not vfr and abs(float(rate) - float(rate_src)) > 0.001:
        notes.append(f"Frame rate conversion {pr.rate_label(rate_src)} -> {pr.rate_label(rate)} fps: frames are "
                     f"dropped or repeated (no motion interpolation). Delivering at the source rate is cleaner.")
    if d.get("fps") and vfr and abs(float(rate) - float(rate_src)) > 0.001:
        notes.append(f"The variable-rate source was recorded at about {pr.rate_label(rate_src)} fps; conforming to "
                     f"{pr.rate_label(rate)} fps drops or repeats frames (no motion interpolation).")
    w, h = plan_size(d, src)
    if w > v["width"] * 1.01 and h > v["height"] * 1.01:
        notes.append(f"Upscale {v['width']}x{v['height']} -> {w}x{h}: no new detail is created.")
    color = color_target(d, src)
    src_trc = v.get("color_transfer") or ""
    if color == "rec709" and src_trc in ("smpte2084", "arib-std-b67") and not d.get("lut"):
        notes.append("Source is HDR but the spec asks Rec.709: without a conversion LUT (--lut) colors will look "
                     "wrong. Tags are set, pixels are not tone-mapped.")
    if color in ("rec2020pq", "rec2020hlg") and src_trc not in ("smpte2084", "arib-std-b67") and not d.get("lut"):
        notes.append("Spec asks HDR but the source is SDR: the file is tagged HDR, the picture is not converted. "
                     "Use a LUT for a real conversion.")

    vf = []
    if v.get("field_order") in ("tt", "bb", "tb", "bt"):
        vf.append("bwdif=mode=send_frame")
    vf.append(f"fps={pr.rate_str(rate)}")
    if d.get("lut"):
        lut = Path(d["lut"]).expanduser()
        if not lut.is_file():
            raise FileNotFoundError(f"LUT not found: {lut}")
        safe = work / "lut.cube"
        shutil.copyfile(lut, safe)
        vf.append(f"lut3d=file={safe}")
    in_m = "bt601" if (v.get("color_space") or "") in ("smpte170m", "bt470bg") else (
        "bt2020" if (v.get("color_space") or "").startswith("bt2020") else "bt709")
    out_m = "bt2020" if color.startswith("rec2020") else "bt709"
    if out_m == "bt2020" and in_m != "bt2020":
        out_m = in_m  # tag-only HDR: never re-matrix SDR pixels into 2020
    sc = f"in_color_matrix={in_m}:out_color_matrix={out_m}:out_range=tv:flags=lanczos"
    fit = d.get("fit") or "pad"
    if (d.get("width") and d.get("height")) or d.get("half") or (v["width"], v["height"]) != (w, h):
        if fit == "crop":
            vf += [f"scale={w}:{h}:force_original_aspect_ratio=increase:{sc}", f"crop={w}:{h}"]
        elif fit == "stretch":
            vf.append(f"scale={w}:{h}:{sc}")
        else:
            vf += [f"scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2:{sc}",
                   f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black"]
    else:
        vf.append(f"scale={w}:{h}:{sc}")
    vf.append("setsar=1")

    tc = d.get("tc_start") or src.get("timecode") or "00:00:00:00"
    drop = ";" in tc
    fnt = font()
    fo = f"fontfile={fnt}:" if fnt else ""
    box = "fontcolor=white:box=1:boxcolor=black@0.6:boxborderw=10"
    if d.get("burn_tc"):
        vf.append(f"drawtext={fo}timecode='{_tc_escape(tc)}':rate={pr.rate_str(rate)}:fontsize=h/22:{box}:"
                  f"x=w-tw-w*0.03:y=h-th-h*0.04")
    if d.get("burn_name"):
        tf = _write(work, "name.txt", Path(src["path"]).name)
        vf.append(f"drawtext={fo}textfile={tf}:fontsize=h/30:{box}:x=w*0.03:y=h-th-h*0.04")
    if d.get("watermark"):
        tf = _write(work, "watermark.txt", d["watermark"])
        vf.append(f"drawtext={fo}textfile={tf}:fontsize=h/9:fontcolor=white@0.28:x=(w-tw)/2:y=(h-th)/2")
    pix = PIX[(d["vcodec"], d["profile"])]
    vf.append(f"format={pix}")

    args = ["ffmpeg", "-hide_banner", "-nostdin", "-y", "-i", src["path"], "-map", "0:v:0"]
    a_args: list[str] = []
    has_audio = bool(src["audio"]) and d.get("audio") != "none"
    if has_audio:
        args += ["-map", "0:a:0"]
        af = pre_audio(d)
        if d.get("loudness") is not None:
            m = measured or {}
            if m:
                # LRA at least the source's own range, so loudnorm can use one linear gain (exact integrated
                # loudness, dynamics untouched) instead of falling back to dynamic compression.
                lra = max(11, min(50, int(float(m["input_lra"])) + 1))
                af.append(f"loudnorm=I={d['loudness']}:TP={d.get('true_peak', -1.0)}:LRA={lra}:"
                          f"measured_I={m['input_i']}:measured_TP={m['input_tp']}:measured_LRA={m['input_lra']}:"
                          f"measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true")
            else:
                af.append(f"loudnorm=I={d['loudness']}:TP={d.get('true_peak', -1.0)}:LRA=11")
        if d.get("channels") == 6 and (src["audio"][0].get("channels") or 0) < 6:
            notes.append("5.1 from a stereo source is an upmix: only front left/right carry sound.")
        if af:
            a_args += ["-af", ",".join(af)]
        codec = d.get("audio") or "pcm24"
        if codec == "pcm24":
            a_args += ["-c:a", "pcm_s24le"]
        elif codec == "pcm16":
            a_args += ["-c:a", "pcm_s16le"]
        else:
            ch = d.get("channels") or src["audio"][0].get("channels") or 2
            a_args += ["-c:a", "aac", "-b:a", "640k" if ch > 2 else "320k"]
        a_args += ["-ar", str(d.get("audio_rate") or 48000)]
        if d.get("channels"):
            a_args += ["-ac", str(d["channels"])]
    else:
        a_args += ["-an"]

    enc = encoder_args(d, rate)
    prim, trc, space = COLOR_TAGS[color]
    meta = ["-color_primaries", prim, "-color_trc", trc, "-colorspace", space, "-color_range", "tv"]
    cont = d["container"]
    tail = ["-map_metadata", "-1", "-map_chapters", "-1",
            "-metadata", "comment=offline-deliverables: " + d["label"]]
    if cont in ("mov", "mxf"):
        tail += ["-timecode", tc]
    if cont == "mp4":
        tail += ["-movflags", "+faststart"]
    if cont == "mxf":
        tail += ["-f", "mxf"]
    args += ["-vf", ",".join(vf), *enc, *meta, *a_args, *tail, str(out)]
    return {"argv": args, "rate": rate, "vfr_source": vfr, "size": (w, h), "color": color, "pix_fmt": pix,
            "tc_start": tc if cont in ("mov", "mxf") else None, "notes": notes}


def encoder_args(d: dict, rate: Fraction) -> list[str]:
    v, p = d["vcodec"], d["profile"]
    pix = PIX[(v, p)]
    gop = str(max(1, round(float(rate) * 2)))
    if v == "prores":
        return ["-c:v", "prores_ks", "-profile:v", str(PRORES[p]), "-vendor", "apl0", "-pix_fmt", pix]
    if v == "dnxhr":
        return ["-c:v", "dnxhd", "-profile:v", f"dnxhr_{p}", "-pix_fmt", pix]
    br = d.get("bitrate")
    if d.get("hw"):
        name = "h264_nvenc" if v == "h264" else "hevc_nvenc"
        a = ["-c:v", name, "-preset", "p6", "-profile:v", "high" if v == "h264" else p,
             "-pix_fmt", "yuv420p" if pix == "yuv420p" else "p010le", "-g", gop]
        a += ["-b:v", br, "-maxrate", br] if br else ["-rc", "vbr", "-cq", "19", "-b:v", "0"]
    elif v == "h264":
        a = ["-c:v", "libx264", "-profile:v", "high", "-preset", "slow", "-pix_fmt", pix, "-g", gop]
        a += ["-b:v", br, "-maxrate", br, "-bufsize", _double(br)] if br else ["-crf", "18"]
    else:
        a = ["-c:v", "libx265", "-profile:v", p, "-preset", "medium", "-pix_fmt", pix, "-g", gop,
             "-x265-params", "log-level=error:repeat-headers=1"]
        a += ["-b:v", br, "-maxrate", br, "-bufsize", _double(br)] if br else ["-crf", "20"]
    if v == "h265":
        a += ["-tag:v", "hvc1"]
    return a


def _double(br: str) -> str:
    m = re.match(r"([\d.]+)([kKmM]?)", br)
    return f"{float(m.group(1)) * 2:g}{m.group(2)}" if m else br


LAYOUT = {1: "mono", 2: "stereo", 6: "5.1"}


def pre_audio(d: dict) -> list[str]:
    """Channel layout first: loudness is measured on what is delivered (mono to stereo alone adds 3 LU)."""
    ch = d.get("channels")
    return [f"aformat=channel_layouts={LAYOUT[ch]}"] if ch in LAYOUT else []


def measure_loudness(src: dict, d: dict) -> dict | None:
    """First loudnorm pass: measure the source so the second pass can apply a single, linear gain."""
    chain = ",".join(pre_audio(d) + [f"loudnorm=I={d['loudness']}:TP={d.get('true_peak', -1.0)}:LRA=11:"
                                     f"print_format=json"])
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", src["path"], "-map", "0:a:0", "-af",
                        chain, "-f", "null", "-"],
                       capture_output=True, text=True)
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", r.stderr, re.S)
    if not m:
        return None
    data = json.loads(m.group(0))
    if any(str(data.get(k, "")).endswith("inf") for k in ("input_i", "input_tp")):
        return None
    return data


def run(argv: list[str], duration: float, progress=None) -> tuple[bool, str, float]:
    """Run ffmpeg, report progress 0..1, return (ok, error text, seconds)."""
    t0 = time.time()
    cmd = argv[:1] + ["-progress", "pipe:1", "-nostats", "-loglevel", "error"] + argv[1:]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    assert p.stdout is not None
    for line in p.stdout:
        if progress and line.startswith("out_time_us=") and duration > 0:
            try:
                progress(min(1.0, int(line.split("=")[1]) / 1e6 / duration))
            except ValueError:
                pass
    err = p.stderr.read() if p.stderr else ""
    p.wait()
    return p.returncode == 0, err.strip()[-2000:], time.time() - t0


def shell(argv: list[str]) -> str:
    """The command as one copy-pasteable line, for the report."""
    import shlex  # noqa: PLC0415

    return " ".join(shlex.quote(a) for a in argv)
