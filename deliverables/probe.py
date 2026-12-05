"""ffprobe helpers: read a file, measure its real frame timing, and say what is risky about it as a source."""

from __future__ import annotations

import json
import re
import statistics
import subprocess
from fractions import Fraction
from pathlib import Path

STD_RATES = [Fraction(24000, 1001), Fraction(24), Fraction(25), Fraction(30000, 1001), Fraction(30),
             Fraction(48000, 1001), Fraction(48), Fraction(50), Fraction(60000, 1001), Fraction(60)]


def run_json(args: list[str]) -> dict:
    r = subprocess.run(["ffprobe", "-v", "error", "-of", "json", *args], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip() or f"ffprobe failed on {args[-1]}")
    return json.loads(r.stdout or "{}")


def frac(s) -> Fraction | None:
    try:
        f = Fraction(str(s))
        return f if f > 0 else None
    except (ValueError, ZeroDivisionError):
        return None


def nearest_std(rate: float) -> Fraction:
    return min(STD_RATES, key=lambda r: abs(float(r) - rate))


def rate_str(f: Fraction) -> str:
    return f"{f.numerator}/{f.denominator}" if f.denominator != 1 else str(f.numerator)


def rate_label(f: Fraction | None) -> str:
    if not f:
        return "?"
    x = float(f)
    return f"{x:.3f}".rstrip("0").rstrip(".") if f.denominator != 1 else str(f.numerator)


def frame_times(path: Path, limit: int | None = None) -> list[float]:
    """Video packet timestamps (sorted, so B-frame reordering does not matter). No decoding: fast."""
    args = ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time",
            "-of", "csv=p=0"]
    if limit:
        args += ["-read_intervals", f"%+#{limit}"]
    r = subprocess.run([*args, str(path)], capture_output=True, text=True)
    ts = []
    for line in r.stdout.splitlines():
        try:
            ts.append(float(line.strip().strip(",")))
        except ValueError:
            pass
    return sorted(ts)


def timing(path: Path, nominal: Fraction | None) -> dict:
    """Is the frame rate really constant? Looks at the gap between every frame."""
    ts = frame_times(path)
    if len(ts) < 3:
        return {"frames_measured": len(ts), "vfr": False}
    gaps = [b - a for a, b in zip(ts, ts[1:]) if b > a]
    if not gaps:
        return {"frames_measured": len(ts), "vfr": False}
    med = statistics.median(gaps)
    measured = (len(ts) - 1) / (ts[-1] - ts[0]) if ts[-1] > ts[0] else 0
    step = 1 / float(nominal) if nominal else med
    off = [g for g in gaps if abs(g - step) > 0.25 * step]
    return {"frames_measured": len(ts), "measured_fps": round(measured, 3), "median_gap_ms": round(med * 1000, 2),
            "min_gap_ms": round(min(gaps) * 1000, 2), "max_gap_ms": round(max(gaps) * 1000, 2),
            "irregular_gaps": len(off), "vfr": len(off) > max(1, 0.01 * len(gaps))}


def probe(path: Path, with_timing: bool = True) -> dict:
    data = run_json(["-show_format", "-show_streams", str(path)])
    fmt = data.get("format", {})
    streams = data.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video" and not s.get("disposition", {}).get(
        "attached_pic")), None)
    a = [s for s in streams if s.get("codec_type") == "audio"]
    tmcd = [s for s in streams if s.get("codec_tag_string") == "tmcd" or s.get("codec_type") == "data"]
    tc = (fmt.get("tags", {}) or {}).get("timecode") or next(
        ((s.get("tags") or {}).get("timecode") for s in streams if (s.get("tags") or {}).get("timecode")), None)
    info = {"path": str(path), "container": fmt.get("format_name", ""), "duration": float(fmt.get("duration") or 0),
            "size": int(fmt.get("size") or 0), "bit_rate": int(fmt.get("bit_rate") or 0), "timecode": tc,
            "has_tmcd_track": bool(tmcd), "video": None, "audio": []}
    if v:
        r, avg = frac(v.get("r_frame_rate")), frac(v.get("avg_frame_rate"))
        info["video"] = {
            "codec": v.get("codec_name"), "profile": v.get("profile"), "codec_tag": v.get("codec_tag_string"),
            "width": v.get("width"), "height": v.get("height"), "pix_fmt": v.get("pix_fmt"),
            "sar": v.get("sample_aspect_ratio"), "field_order": v.get("field_order"),
            "r_frame_rate": v.get("r_frame_rate"), "avg_frame_rate": v.get("avg_frame_rate"),
            "fps": float(r) if r else None, "fps_avg": float(avg) if avg else None,
            "nb_frames": int(v["nb_frames"]) if str(v.get("nb_frames", "")).isdigit() else None,
            "duration": float(v.get("duration") or 0) or None,
            "color_primaries": v.get("color_primaries"), "color_transfer": v.get("color_transfer"),
            "color_space": v.get("color_space"), "color_range": v.get("color_range"),
            "bits": int(v["bits_per_raw_sample"]) if str(v.get("bits_per_raw_sample", "")).isdigit() else None,
        }
        if with_timing:
            info["video"]["timing"] = timing(path, r)
    for s in a:
        info["audio"].append({"codec": s.get("codec_name"), "sample_rate": int(s.get("sample_rate") or 0),
                              "channels": s.get("channels"), "layout": s.get("channel_layout"),
                              "sample_fmt": s.get("sample_fmt"),
                              "bits": int(s["bits_per_raw_sample"]) if str(
                                  s.get("bits_per_raw_sample", "")).isdigit() else None})
    return info


def source_rate(info: dict) -> tuple[Fraction, bool]:
    """The rate to deliver at when the spec does not name one, and whether the source is variable-rate."""
    v = info["video"]
    r, avg = frac(v["r_frame_rate"]), frac(v["avg_frame_rate"])
    t = v.get("timing") or {}
    vfr = bool(t.get("vfr")) or bool(r and avg and abs(float(r) - float(avg)) > 0.01 * float(r))
    if vfr:
        # the typical gap between frames is the rate the device meant to record at (drops only make longer gaps)
        typical = 1000 / t["median_gap_ms"] if t.get("median_gap_ms") else (float(avg) if avg else 24.0)
        return nearest_std(typical), True
    if r and float(r) < 121:
        return r, False
    return nearest_std(float(avg) if avg else 24.0), False


def warnings(info: dict) -> list[dict]:
    """What a post supervisor would want to know about this source before encoding it."""
    w = []
    v = info["video"]
    if not v:
        return [{"level": "error", "code": "no_video", "text": "No video stream in this file."}]
    rate, vfr = source_rate(info)
    t = v.get("timing") or {}
    if vfr:
        w.append({"level": "warn", "code": "vfr",
                  "text": f"Variable frame rate (typical of screen and phone recordings): frame gaps from "
                          f"{t.get('min_gap_ms')} to {t.get('max_gap_ms')} ms, {t.get('irregular_gaps', '?')} irregular. "
                          f"Editing apps drift audio sync on VFR files. Deliverables will be conformed to a constant "
                          f"{rate_label(rate)} fps unless the spec names a rate."})
    if not (v.get("color_primaries") or v.get("color_transfer") or v.get("color_space")) or \
            "unknown" in (v.get("color_primaries") or "unknown"):
        w.append({"level": "info", "code": "untagged_color",
                  "text": "No color tags in the source. It is treated as Rec.709 and deliverables are tagged "
                          "Rec.709 (1-1-1), so players and NLEs show the same gamma."})
    if (v.get("width") or 0) % 2 or (v.get("height") or 0) % 2:
        w.append({"level": "warn", "code": "odd_size",
                  "text": f"Odd frame size {v['width']}x{v['height']}: 4:2:0 and 4:2:2 codecs need even sizes, "
                          f"so one pixel row/column is padded."})
    if v.get("field_order") in ("tt", "bb", "tb", "bt"):
        w.append({"level": "warn", "code": "interlaced",
                  "text": f"Interlaced source ({v['field_order']}): it is deinterlaced (bwdif) for progressive "
                          f"deliverables."})
    if v.get("sar") not in (None, "1:1", "0:1", "N/A"):
        w.append({"level": "info", "code": "anamorphic",
                  "text": f"Non-square pixels (SAR {v['sar']}): deliverables use square pixels."})
    if not info["audio"]:
        w.append({"level": "warn", "code": "no_audio",
                  "text": "The source has no audio: deliverables will have no audio track."})
    else:
        a0 = info["audio"][0]
        if a0["sample_rate"] and a0["sample_rate"] != 48000:
            w.append({"level": "info", "code": "audio_rate",
                      "text": f"Audio is {a0['sample_rate']} Hz: resampled to 48 kHz, the video standard."})
        if len(info["audio"]) > 1:
            w.append({"level": "info", "code": "multi_audio",
                      "text": f"{len(info['audio'])} audio streams: only the first is delivered."})
    if v.get("codec") in ("vp8", "vp9", "av1") or "webm" in info["container"]:
        w.append({"level": "info", "code": "web_codec",
                  "text": f"{v.get('codec', '').upper()} in {info['container'].split(',')[0]}: fine for browsers, "
                          f"not accepted by most edit suites. That is what this conversion is for."})
    if not info["timecode"]:
        w.append({"level": "info", "code": "no_timecode",
                  "text": "No source timecode: deliverables start at 00:00:00:00 unless the spec names a start."})
    return w


def loudness(path: Path) -> dict | None:
    """Integrated loudness (LUFS) and true peak (dBTP) of the first audio stream, EBU R128 / ITU BS.1770."""
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-map", "0:a:0",
                        "-af", "ebur128=peak=true", "-f", "null", "-"], capture_output=True, text=True)
    tail = r.stderr[r.stderr.rfind("Summary:"):] if "Summary:" in r.stderr else ""
    i = re.search(r"I:\s*(-?[\d.]+|-inf)\s*LUFS", tail)
    p = re.search(r"True peak:\s*Peak:\s*(-?[\d.]+|-inf)\s*dBFS", tail, re.S)
    if not i:
        return None
    f = lambda s: float("-inf") if s == "-inf" else float(s)  # noqa: E731
    return {"integrated": f(i.group(1)), "true_peak": f(p.group(1)) if p else None}


def moov_first(path: Path) -> bool | None:
    """For .mp4/.mov: is the index (moov) before the media (mdat)? Needed to start playing while downloading."""
    try:
        with path.open("rb") as fh:
            pos = 0
            size = path.stat().st_size
            while pos < size:
                fh.seek(pos)
                head = fh.read(16)
                if len(head) < 8:
                    return None
                n = int.from_bytes(head[:4], "big")
                kind = head[4:8]
                if n == 1:
                    n = int.from_bytes(head[8:16], "big")
                elif n == 0:
                    n = size - pos
                if kind == b"moov":
                    return True
                if kind == b"mdat":
                    return False
                if n < 8:
                    return None
                pos += n
    except OSError:
        return None
    return None
