"""Delivery specs: ready-made presets, a plain-words reader, and spec files.

A deliverable is a plain dict. Every key is optional except name/vcodec/profile/container; None means "same as source".

    name        short tag used in the file name, e.g. "ProResHQ"
    label       human description, e.g. "Editorial: ProRes 422 HQ"
    container   mov | mp4 | mxf
    vcodec      prores | dnxhr | h264 | h265
    profile     prores: proxy lt standard hq 4444 4444xq / dnxhr: lb sq hq hqx 444 / h264: high / h265: main main10
    fps         "24000/1001", "25", ... or None (source rate; a variable-rate source is conformed to the nearest standard)
    width,height  target frame size or None
    fit         pad (letterbox, default) | crop (fill) | stretch
    color       rec709 | rec2020 | rec2020pq | rec2020hlg | None (keep the source tags, Rec.709 if untagged)
    lut         path to a .cube LUT applied before encoding (e.g. Log to Rec.709)
    bitrate     "20M" for H.264/H.265 (otherwise constant quality)
    audio       pcm24 | pcm16 | aac | none
    audio_rate  48000 default
    channels    None (source) | 1 | 2 | 6
    loudness    integrated loudness target in LUFS/LKFS, e.g. -23, or None (untouched)
    true_peak   dBTP ceiling used with loudness, default -1
    burn_tc     burn timecode into the picture
    burn_name   burn the source file name into the picture
    watermark   text burned across the picture
    tc_start    "01:00:00:00" (default: keep the source timecode, else 00:00:00:00)
    hw          use the GPU encoder (NVENC) for H.264/H.265
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path

PRORES = {"proxy": 0, "lt": 1, "standard": 2, "hq": 3, "4444": 4, "4444xq": 5}
PRORES_LABEL = {"proxy": "ProRes 422 Proxy", "lt": "ProRes 422 LT", "standard": "ProRes 422", "hq": "ProRes 422 HQ",
                "4444": "ProRes 4444", "4444xq": "ProRes 4444 XQ"}
PRORES_TAG = {"proxy": "ProResProxy", "lt": "ProResLT", "standard": "ProRes422", "hq": "ProResHQ",
              "4444": "ProRes4444", "4444xq": "ProRes4444XQ"}
DNXHR = ("lb", "sq", "hq", "hqx", "444")
COLORS = ("rec709", "rec2020", "rec2020pq", "rec2020hlg")
FPS_STD = {"23.976": "24000/1001", "23.98": "24000/1001", "24": "24", "25": "25", "29.97": "30000/1001",
           "30": "30", "47.952": "48000/1001", "48": "48", "50": "50", "59.94": "60000/1001", "60": "60"}

BASE = {"label": "", "container": "mov", "vcodec": "prores", "profile": "hq", "fps": None, "width": None,
        "height": None, "fit": "pad", "color": None, "lut": None, "bitrate": None, "audio": "pcm24",
        "audio_rate": 48000, "channels": None, "loudness": None, "true_peak": -1.0, "burn_tc": False,
        "burn_name": False, "watermark": None, "tc_start": None, "hw": False}


def _p(**kw) -> dict:
    d = copy.deepcopy(BASE)
    d.update(kw)
    return d


PRESETS: dict[str, dict] = {
    "editorial_prores_hq": _p(label="Editorial: ProRes 422 HQ, PCM 24-bit, Rec.709 tags", color="rec709"),
    "editorial_prores_lt": _p(label="Editorial (lighter): ProRes 422 LT, PCM 24-bit", profile="lt", color="rec709"),
    "proxy_prores": _p(label="Offline proxy: ProRes 422 Proxy 1920x1080, burned-in timecode", profile="proxy",
                       width=1920, height=1080, color="rec709", burn_tc=True),
    "avid_dnxhr_hq": _p(label="Avid editorial: DNxHR HQ (8-bit) MOV, PCM 24-bit", vcodec="dnxhr", profile="hq",
                        color="rec709"),
    "avid_dnxhr_hqx": _p(label="Avid finishing: DNxHR HQX (10-bit) MOV, PCM 24-bit", vcodec="dnxhr",
                         profile="hqx", color="rec709"),
    "client_review_h264": _p(label="Client review: H.264 1080p MP4, AAC, timecode + name burn-in",
                             container="mp4", vcodec="h264", profile="high", width=1920, height=1080,
                             color="rec709", audio="aac", burn_tc=True, burn_name=True),
    "web_h264": _p(label="Web / YouTube: H.264 1080p MP4, AAC, -14 LUFS", container="mp4", vcodec="h264",
                   profile="high", width=1920, height=1080, color="rec709", audio="aac", channels=2,
                   loudness=-14.0),
    "social_vertical": _p(label="Social 9:16: H.264 1080x1920 MP4 (center crop), AAC, -14 LUFS", container="mp4",
                          vcodec="h264", profile="high", width=1080, height=1920, fit="crop", color="rec709",
                          audio="aac", channels=2, loudness=-14.0),
    "h265_10bit": _p(label="Small high quality: H.265 Main 10 MP4, AAC", container="mp4", vcodec="h265",
                     profile="main10", audio="aac"),
    "master_prores_4444xq": _p(label="Master / archive: ProRes 4444 XQ, PCM 24-bit", profile="4444xq"),
    "broadcast_ebu_r128": _p(label="Broadcast (EBU R128): ProRes 422 HQ, PCM 24-bit, -23 LUFS, -1 dBTP",
                             color="rec709", loudness=-23.0, true_peak=-1.0),
    "broadcast_atsc_a85": _p(label="Broadcast (ATSC A/85): ProRes 422 HQ, PCM 24-bit, -24 LKFS, -2 dBTP",
                             color="rec709", loudness=-24.0, true_peak=-2.0),
}

# Base per codec, when the words name a codec but no purpose.
CODEC_BASE = {
    "prores": _p(),
    "dnxhr": _p(vcodec="dnxhr", profile="hq"),
    "h264": _p(container="mp4", vcodec="h264", profile="high", audio="aac"),
    "h265": _p(container="mp4", vcodec="h265", profile="main10", audio="aac"),
}

# ---------------------------------------------------------------- reading plain words

CODEC_WORDS = [
    (r"pro\s*res\s*4444\s*xq|\b4444\s*xq\b", ("prores", "4444xq")),
    (r"pro\s*res\s*4444|\b4444\b", ("prores", "4444")),
    (r"pro\s*res\s*(?:422\s*)?hq|\b422\s*hq\b", ("prores", "hq")),
    (r"pro\s*res\s*(?:422\s*)?lt|\b422\s*lt\b", ("prores", "lt")),
    (r"pro\s*res\s*(?:422\s*)?proxy", ("prores", "proxy")),
    (r"pro\s*res(?:\s*422)?", ("prores", "standard")),
    (r"dnx\s*hr\s*(444|hqx|hq|sq|lb)\b", ("dnxhr", None)),
    (r"\bdnx\s*(?:hr|hd)?\b", ("dnxhr", "hq")),
    (r"\bh\.?\s*265\b|\bhevc\b|\bx265\b", ("h265", "main10")),
    (r"\bh\.?\s*264\b|\bavc\b|\bx264\b", ("h264", "high")),
]

TARGET_WORDS = [
    (r"\b(?:instagram|tiktok|reels?|shorts|social|redes(?:\s+sociales)?|vertical|9\s*:\s*16)\b", "social_vertical"),
    (r"\b(?:youtube|vimeo|web)\b", "web_h264"),
    (r"\b(?:client(?:e|es|s)?|review|revisi[oó]n|approvals?|aprobaci[oó]n|screener)\b", "client_review_h264"),
    (r"\bavid\b|\bmedia\s*composer\b", "avid_dnxhr_hq"),
    (r"\bproxies\b|\bproxys?\b|\boffline\b", "proxy_prores"),
    (r"\b(?:edit(?:or|orial|ing)?|premiere|resolve|final\s*cut|montaje|edici[oó]n)\b", "editorial_prores_hq"),
    (r"\b(?:master(?:ing)?|archiv(?:e|o)|m[aá]ster)\b", "master_prores_4444xq"),
    (r"\b(?:atsc|a/?85|calm\s*act)\b", "broadcast_atsc_a85"),
    (r"\b(?:broadcast|televisi[oó]n|tv|ebu|r\s*-?\s*128)\b", "broadcast_ebu_r128"),
]

STOP = set("""a an the for to of in at with and or as by on into from this that these those it its my our your
please need needs want wants make give get deliver delivery deliverable deliverables file files version versions copy
copies one another other also both all each same plus then video clip clips export exports encode encoded encoding
render convert converted conversion format formats en el la los las un una unos unas para de del con y o que por al
este esta estos estas necesito quiero dame hacer hazme otro otra también tambien ambos todo todos cada mismo archivo
archivos versión versiones formato formatos convertir convierte exportar un uno quality calidad high alta at
standard spec specs sheet s version esto eso this webm mkv source fuente original""".split())

QUOTE = re.compile(r"[\"“”]([^\"“”]{1,80})[\"“”]|(?:(?<=\s)|^)'([^']{1,80})'(?=[\s,.;]|$)")


def _fps_from(text: str):
    """Return (fps_string, span) or None. Integers need a unit (24fps, 24p, @24, a 24) so '24-bit' is not a rate."""
    m = re.search(r"\b\d{3,4}p\s*(23[.,]976|23[.,]98|24|25|29[.,]97|30|50|59[.,]94|60)\b", text)
    if m:
        return FPS_STD[m.group(1).replace(",", ".")], m.span(1)
    m = re.search(r"(?<![\d.\-])(23[.,]976|23[.,]98|29[.,]97|59[.,]94|47[.,]952)(?!\d)\s*(?:fps|p\b|cuadros)?", text)
    if m:
        return FPS_STD[m.group(1).replace(",", ".")], m.span(1)
    m = re.search(r"(?<![\d.\-])(2398|2997|5994)\s*(?:fps|p\b)?(?!\d)", text)
    if m:
        return FPS_STD[{"2398": "23.98", "2997": "29.97", "5994": "59.94"}[m.group(1)]], m.span()
    m = re.search(r"(?:@|\bat\s+|\ba\s+)?(?<![\d.\-])(24|25|30|48|50|60)\s*(fps|p\b|cuadros|frames)", text)
    if m:
        return FPS_STD[m.group(1)], m.span()
    m = re.search(r"(?:@\s*|\bat\s+|\ba\s+)(24|25|30|48|50|60)\b(?!\s*(?:-?\s*bits?|k|khz|lufs|lkfs|mbps))", text)
    if m:
        return FPS_STD[m.group(1)], m.span()
    return None


SIZE_WORDS = [
    (r"\b(\d{3,4})\s*[x×]\s*(\d{3,4})\b", None),
    (r"\bdci\s*4k\b|\b4096\b", (4096, 2160)),
    (r"\buhd\b|\b4k\b|\b2160p?\b", (3840, 2160)),
    (r"\b(?:full\s*hd|fhd|1080p?|hd)\b", (1920, 1080)),
    (r"\b720p?\b", (1280, 720)),
    (r"\b(?:square|cuadrado)\b|\b1\s*:\s*1\b", (1080, 1080)),
    (r"\b4\s*:\s*5\b", (1080, 1350)),
]


class Reader:
    """Turns one deliverable's words into spec fields, removing what it understood."""

    def __init__(self, text: str):
        self.text = " " + text.lower() + " "
        self.fields: dict = {}
        self.codec = None
        self.target = None

    def _take(self, span):
        a, b = span
        self.text = self.text[:a] + " " * (b - a) + self.text[b:]

    def _find(self, pattern):
        m = re.search(pattern, self.text)
        if m:
            self._take(m.span())
        return m

    def read(self, quotes: dict) -> "Reader":
        t = self
        for pat, (codec, prof) in CODEC_WORDS:
            m = t._find(pat)
            if m:
                t.codec = (codec, prof or m.group(1))
                break
        for pat, target in TARGET_WORDS:
            if re.search(pat, t.text):
                t.target = target
                for _ in range(3):
                    if not t._find(pat):
                        break
                break
        f = t.fields
        r = _fps_from(t.text)
        if r:
            f["fps"] = r[0]
            t._take(r[1])
        for pat, size in SIZE_WORDS:
            m = t._find(pat)
            if m:
                f["width"], f["height"] = size or (int(m.group(1)), int(m.group(2)))
                break
        if t._find(r"\bhalf\s*res(?:olution)?\b|\bmedia\s*resoluci[oó]n\b"):
            f["half"] = True
        if t._find(r"\b(?:letter\s*box(?:ed)?|pillar\s*box|pad(?:ded)?|fit)\b"):
            f["fit"] = "pad"
        if t._find(r"\b(?:crop(?:ped)?|fill|recort\w*)\b"):
            f["fit"] = "crop"
        if t._find(r"\b(?:hdr\s*10|hdr|pq|st\.?\s*2084)\b"):
            f["color"] = "rec2020pq"
            t._find(r"\brec\.?\s*2020\b|\bbt\.?\s*2020\b")
        elif t._find(r"\bhlg\b"):
            f["color"] = "rec2020hlg"
            t._find(r"\brec\.?\s*2020\b|\bbt\.?\s*2020\b")
        elif t._find(r"\brec\.?\s*2020\b|\bbt\.?\s*2020\b"):
            f["color"] = "rec2020"
        elif t._find(r"\b(?:rec\.?\s*|bt\.?\s*|itu\s*)?709\b|\bsdr\b"):
            f["color"] = "rec709"
        m = t._find(r"([\w./~\-]+\.cube)\b")
        if m:
            f["lut"] = m.group(1)
            t._find(r"\blut\b")
        # audio
        if t._find(r"\b(?:no|sin|without)\s+(?:audio|sound|sonido)\b|\b(?:mute|silent|mudo)\b"):
            f["audio"] = "none"
        if t._find(r"\b16\s*-?\s*bits?\b"):
            f["audio"] = "pcm16"
        if t._find(r"\b24\s*-?\s*bits?\b"):
            f["audio"] = "pcm24"
        if t._find(r"\b(?:l?pcm|wav|uncompressed|sin\s+compresi[oó]n|sin\s+comprimir)\b"):
            f.setdefault("audio", "pcm24")
        if t._find(r"\baac\b"):
            f["audio"] = "aac"
        if t._find(r"\b5\.1\b|\bsurround\b"):
            f["channels"] = 6
        elif t._find(r"\bst(?:e|é)reo\b"):
            f["channels"] = 2
        elif t._find(r"\bmono\b"):
            f["channels"] = 1
        if t._find(r"\b48\s*k(?:hz)?\b"):
            f["audio_rate"] = 48000
        if t._find(r"\b96\s*k(?:hz)?\b"):
            f["audio_rate"] = 96000
        m = t._find(r"(?:true\s*peak|tp)\s*(?:of\s*|de\s*)?(-?\d+(?:\.\d)?)\s*(?:dbtp|db)?")
        if m:
            f["true_peak"] = -abs(float(m.group(1)))
        m = t._find(r"(-?\d{1,2}(?:[.,]\d)?)\s*(?:lufs|lkfs)\b")
        if m:
            f["loudness"] = -abs(float(m.group(1).replace(",", ".")))
            t._find(r"\b(?:loudness|sonoridad)\b")
        t._find(r"\b(?:audio|sound|sonido|channels?|canales?)\b")
        # burn-ins
        burn = bool(t._find(r"\bburn(?:ed|t)?[\s-]*ins?\b|\bburnins?\b|\bburn(?:ed)?\b|\bquemad\w*\b"))
        tc_word = bool(t._find(r"\b(?:time\s*code|tc|c[oó]digo\s+de\s+tiempo)\b"))
        name_word = bool(t._find(r"\b(?:file\s*name|clip\s*name|filename|nombre(?:\s+del?\s+archivo)?)\b"))
        if burn or (tc_word and not re.search(r"\d{2}:\d{2}:\d{2}", self.text)):
            if tc_word or name_word:
                f["burn_tc"] = tc_word
                f["burn_name"] = name_word
            elif burn:
                f["burn_tc"] = f["burn_name"] = True
        m = t._find(r"(?:start(?:ing)?\s*(?:at)?|empez\w*\s*en|inicio|tc\s*start|=)?\s*(\d{2}:\d{2}:\d{2}[:;]\d{2})")
        if m:
            f["tc_start"] = m.group(1)
        if t._find(r"\b(?:water\s*mark(?:ed)?|marca\s+de\s+agua)\b"):
            q = re.search(r"\bq(\d+)\b", self.text)
            f["watermark"] = quotes.get(q.group(0)) if q else "FOR REVIEW ONLY"
            if q:
                t._take(q.span())
        m = t._find(r"(\d+(?:[.,]\d+)?)\s*(?:mbps|mb/s|mbit(?:/s)?|megas?)\b")
        if m:
            f["bitrate"] = m.group(1).replace(",", ".") + "M"
        if t._find(r"\b(?:nvenc|gpu|hardware|hw)\b"):
            f["hw"] = True
        for word, cont in (("mov", "mov"), ("quicktime", "mov"), ("mxf", "mxf"), ("mp4", "mp4")):
            if t._find(rf"\.?\b{word}\b"):
                f["container"] = cont
        if not t.codec and not t.target and f.get("container"):
            t.codec = {"mp4": ("h264", "high"), "mov": ("prores", "hq"), "mxf": ("dnxhr", "hq")}[f["container"]]
        t._find(r"\b(?:constant\s*frame\s*rate|cfr|fps|frame\s*rate|progressive|progresivo)\b")
        return t

    def leftover(self) -> list[str]:
        words = re.findall(r"[a-záéíóúñ][a-záéíóúñ0-9.\-]*|\d[\d.:x]*", self.text)
        return [w for w in words if w.strip(".-") and w.strip(".-") not in STOP and not re.fullmatch(r"q\d+", w)]


SPLIT = re.compile(r"\s*(?:,|\+|\band\b|\by\b|\be\b|\bplus\b|\balso\b|\bthen\b|\bas\s+well\s+as\b)\s*", re.I)
ALL = re.compile(r"\b(?:all|both|every(?:thing)?|everything|todos?|todas?|ambos|ambas|cada\s+uno)\b", re.I)


def from_words(words: str) -> tuple[list[dict], dict]:
    """Plain words -> list of deliverables + a note of what was understood and what was ignored."""
    quotes: dict[str, str] = {}

    def _q(m):
        key = f"Q{len(quotes)}"
        quotes[key.lower()] = m.group(1) or m.group(2)
        return f" {key} "

    text = QUOTE.sub(_q, words.strip())
    parts = []  # (text, starts a hard chunk): ';' and new lines always separate deliverables
    for chunk in re.split(r"\s*[;\n]\s*", text):
        soft = [p for p in SPLIT.split(chunk) if p and p.strip()]
        parts += [(p, i == 0) for i, p in enumerate(soft)]
    items: list[dict] = []
    glob: dict = {}
    ignored: list[str] = []
    fresh = False
    for part, hard in parts:
        r = Reader(part).read(quotes)
        ignored += r.leftover()
        fresh = fresh or hard
        cur = items[-1] if items and not fresh else None
        if r.codec or r.target:
            fresh = False
        new = r.codec or r.target
        if new and cur and ((r.codec and cur["codec"]) or (r.target and cur["target"])):
            cur = None
        if new and cur is None:
            cur = {"codec": None, "target": None, "fields": {}, "words": []}
            items.append(cur)
        if cur is None or ALL.search(part):
            glob.update(r.fields)
            if cur is None:
                continue
        else:
            cur["fields"].update(r.fields)
        cur["codec"] = cur["codec"] or r.codec
        cur["target"] = cur["target"] or r.target
        cur["words"].append(part.strip())
    out = []
    for it in items:
        if it["target"]:
            d = copy.deepcopy(PRESETS[it["target"]])
            if it["codec"]:
                codec, prof = it["codec"]
                if codec != d["vcodec"]:
                    base = CODEC_BASE[codec]
                    for k in ("container", "vcodec", "profile", "audio"):
                        d[k] = base[k]
                d["profile"] = prof
        else:
            codec, prof = it["codec"]
            d = copy.deepcopy(CODEC_BASE[codec])
            d["profile"] = prof
        fields = {**glob, **it["fields"]}
        d.update(fields)
        d["from_words"] = re.sub(r"\bQ(\d+)\b", lambda m: f'"{quotes.get("q" + m.group(1), "")}"',
                                 " ".join(it["words"]))
        d["preset"] = it["target"]
        out.append(finish(d))
    if not out and glob:  # e.g. "make it 23.976": keep the source codec family -> ProRes HQ
        d = copy.deepcopy(PRESETS["editorial_prores_hq"])
        d.update(glob)
        d["from_words"] = words
        out.append(finish(d))
    quoted = {v for v in quotes.values()}
    return out, {"ignored_words": [w for w in dict.fromkeys(ignored) if w not in quoted]}


# ---------------------------------------------------------------- finishing and validating


def finish(d: dict) -> dict:
    """Fill names/labels, fix impossible combinations, record why."""
    notes = d.setdefault("notes", [])
    v, p = d["vcodec"], d["profile"]
    if v == "prores":
        p = p if p in PRORES else "hq"
        if d["container"] not in ("mov", "mxf"):
            notes.append(f"ProRes goes in a .mov, not .{d['container']}: using .mov.")
            d["container"] = "mov"
        if d["container"] == "mxf":
            notes.append("ProRes in MXF is unusual: using .mov.")
            d["container"] = "mov"
    elif v == "dnxhr":
        p = p if p in DNXHR else "hq"
        if d["container"] == "mp4":
            notes.append("DNxHR does not go in .mp4: using .mov.")
            d["container"] = "mov"
    elif v == "h264":
        p = "high"
        if d["container"] == "mxf":
            d["container"] = "mp4"
    elif v == "h265":
        p = p if p in ("main", "main10") else "main10"
        if d["container"] == "mxf":
            d["container"] = "mp4"
    d["profile"] = p
    if d["container"] == "mp4" and d["audio"] in ("pcm24", "pcm16"):
        notes.append("PCM audio is not reliably playable in .mp4: using AAC.")
        d["audio"] = "aac"
    if d["color"] in ("rec2020pq", "rec2020hlg"):
        if v == "h264" or (v == "h265" and p == "main") or (v == "dnxhr" and p in ("lb", "sq", "hq")):
            notes.append("HDR needs 10-bit: switching to H.265 Main 10." if v in ("h264", "h265")
                         else "HDR needs 10-bit: switching to DNxHR HQX.")
            if v == "dnxhr":
                d["profile"] = "hqx"
            else:
                d["vcodec"], d["profile"] = "h265", "main10"
    if d["fps"] and d["fps"] not in FPS_STD.values():
        f = str(d["fps"]).replace(",", ".")
        d["fps"] = FPS_STD.get(f, d["fps"])
    if d["width"] and d["height"]:
        d["width"] += d["width"] % 2
        d["height"] += d["height"] % 2
    d["name"] = d.get("name") or tag(d)
    purpose = d.get("purpose") or PURPOSE.get(d.get("preset") or "", "")
    d["label"] = (purpose + ": " if purpose else "") + describe(d)
    return d


PURPOSE = {"editorial_prores_hq": "Editorial", "editorial_prores_lt": "Editorial", "proxy_prores": "Offline proxy",
           "avid_dnxhr_hq": "Avid editorial", "avid_dnxhr_hqx": "Avid finishing",
           "client_review_h264": "Client review", "web_h264": "Web / YouTube", "social_vertical": "Social 9:16",
           "h265_10bit": "Small high quality", "master_prores_4444xq": "Master / archive",
           "broadcast_ebu_r128": "Broadcast (EBU R128)", "broadcast_atsc_a85": "Broadcast (ATSC A/85)"}


def codec_label(d: dict) -> str:
    v, p = d["vcodec"], d["profile"]
    return {"prores": PRORES_LABEL.get(p, "ProRes"), "dnxhr": f"DNxHR {p.upper()}",
            "h264": "H.264 High", "h265": "H.265 " + ("Main 10" if p == "main10" else "Main")}[v]


def fps_label(fps) -> str:
    if not fps:
        return ""
    for k, v in FPS_STD.items():
        if v == str(fps) and k not in ("23.98",):
            return k
    return str(fps)


def describe(d: dict) -> str:
    bits = [codec_label(d), f".{d['container']}"]
    if d["width"]:
        bits.append(f"{d['width']}x{d['height']}" + (" crop" if d["fit"] == "crop" else ""))
    if d["fps"]:
        bits.append(f"{fps_label(d['fps'])} fps")
    if d["color"]:
        bits.append({"rec709": "Rec.709", "rec2020": "Rec.2020", "rec2020pq": "Rec.2020 PQ (HDR10)",
                     "rec2020hlg": "Rec.2020 HLG"}[d["color"]])
    bits.append({"pcm24": "PCM 24-bit", "pcm16": "PCM 16-bit", "aac": "AAC", "none": "no audio"}[d["audio"]]
                + {None: "", 1: " mono", 2: " stereo", 6: " 5.1"}.get(d["channels"], f" {d['channels']}ch"))
    if d["loudness"] is not None:
        bits.append(f"{d['loudness']:g} LUFS")
    burns = [x for x, on in (("TC", d["burn_tc"]), ("name", d["burn_name"]),
                             (f"watermark '{d['watermark']}'", d["watermark"])) if on]
    if burns:
        bits.append("burn-in " + " + ".join(burns))
    return ", ".join(bits)


def tag(d: dict) -> str:
    v, p = d["vcodec"], d["profile"]
    t = {"prores": PRORES_TAG.get(p, "ProRes"), "dnxhr": f"DNxHR{p.upper()}", "h264": "H264",
         "h265": "H265"}[v]
    if d["width"] and v in ("h264", "h265"):
        t += f"_{d['height']}p" if d["width"] > d["height"] else f"_{d['width']}x{d['height']}"
    if d["fps"]:
        t += "_" + fps_label(d["fps"]).replace(".", "")
    if d["loudness"] is not None:
        t += f"_{abs(d['loudness']):g}LU"
    if d["burn_tc"] or d["burn_name"] or d["watermark"]:
        t += "_BURN"
    return t


def from_presets(names: list[str]) -> list[dict]:
    out = []
    for n in names:
        if n not in PRESETS:
            raise KeyError(f"unknown preset {n!r}; choose from: {', '.join(PRESETS)}")
        d = copy.deepcopy(PRESETS[n])
        d["preset"] = n
        out.append(finish(d))
    return out


def from_file(path: str) -> list[dict]:
    """A delivery spec file (JSON or YAML): {"deliverables": [{"preset": "...", ...overrides}, ...]} or a list."""
    p = Path(path).expanduser()
    raw = p.read_text()
    if p.suffix.lower() in (".yaml", ".yml"):
        import yaml  # noqa: PLC0415

        data = yaml.safe_load(raw)
    else:
        data = json.loads(raw)
    items = data.get("deliverables", data) if isinstance(data, dict) else data
    out = []
    for it in items:
        it = dict(it)
        if "ask" in it:
            got, _ = from_words(it.pop("ask"))
            base = got[0] if got else copy.deepcopy(PRESETS["editorial_prores_hq"])
        else:
            base = copy.deepcopy(PRESETS[it.get("preset", "editorial_prores_hq")])
            base["preset"] = it.get("preset")
        base.update({k: v for k, v in it.items() if k != "preset"})
        out.append(finish(base))
    return out


def public(d: dict) -> dict:
    """The spec as shown in JSON/report."""
    keys = ["name", "label", "preset", "container", "vcodec", "profile", "fps", "width", "height", "fit", "color",
            "lut", "bitrate", "audio", "audio_rate", "channels", "loudness", "true_peak", "burn_tc", "burn_name",
            "watermark", "tc_start", "hw", "from_words", "notes"]
    return {k: d.get(k) for k in keys if d.get(k) not in (None, False, [], "")}
