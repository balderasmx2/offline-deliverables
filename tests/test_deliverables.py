import json
import subprocess
from pathlib import Path

import pytest

from deliverables import cli, spec


def labels(words):
    return [d["label"] for d in spec.from_words(words)[0]]


def test_two_deliverables_from_words():
    ds, meta = spec.from_words("ProRes 422 HQ 23.976 Rec.709 for editorial and H.264 for the client")
    assert [(d["vcodec"], d["profile"]) for d in ds] == [("prores", "hq"), ("h264", "high")]
    assert ds[0]["fps"] == "24000/1001" and ds[0]["color"] == "rec709" and ds[0]["audio"] == "pcm24"
    assert ds[1]["container"] == "mp4" and ds[1]["burn_tc"]
    assert meta["ignored_words"] == []


def test_spanish_and_watermark():
    ds, _ = spec.from_words('ProRes HQ a 23.976 para el editor y un H.264 para el cliente con marca de agua "CONFIDENCIAL"')
    assert len(ds) == 2 and ds[1]["watermark"] == "CONFIDENCIAL"
    assert '"CONFIDENCIAL"' in ds[1]["from_words"]


def test_webm_to_mp4_is_h264():
    (d,), _ = spec.from_words("this webm to mp4")
    assert (d["vcodec"], d["container"], d["audio"]) == ("h264", "mp4", "aac")


def test_bits_are_not_frame_rates():
    (d,), _ = spec.from_words("ProRes HQ, PCM 24-bit, 48 kHz")
    assert d["fps"] is None and d["audio"] == "pcm24"


def test_1080p25_and_all_loudness():
    ds, _ = spec.from_words("DNxHR HQX 1080p25 for Avid, plus a vertical for Instagram, all at -23 LUFS")
    assert ds[0]["profile"] == "hqx" and ds[0]["fps"] == "25" and (ds[0]["width"], ds[0]["height"]) == (1920, 1080)
    assert ds[1]["width"] == 1080 and ds[1]["height"] == 1920 and ds[1]["fit"] == "crop"
    assert ds[0]["loudness"] == ds[1]["loudness"] == -23


def test_semicolon_always_separates():
    ds, _ = spec.from_words("proxies with burn-in timecode; DNxHR SQ mxf")
    assert [d["vcodec"] for d in ds] == ["prores", "dnxhr"] and ds[1]["container"] == "mxf"


def test_hdr_forces_10bit_and_prores_forces_mov():
    (d,), _ = spec.from_words("H.264 HDR10 UHD")
    assert d["vcodec"] == "h265" and d["profile"] == "main10" and d["color"] == "rec2020pq"
    (d,), _ = spec.from_words("ProRes HQ mp4")
    assert d["container"] == "mov" and d["notes"]


def test_every_preset_finishes():
    for name in spec.PRESETS:
        (d,) = spec.from_presets([name])
        assert d["name"] and d["label"]


@pytest.fixture(scope="module")
def vfr_clip(tmp_path_factory):
    out = tmp_path_factory.mktemp("src") / "screen.webm"
    vf = "testsrc2=s=321x241:r=30,select='not(eq(mod(n\\,4)\\,1))',trim=0:2"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", vf, "-f", "lavfi", "-i",
                    "sine=f=440:r=44100:d=2", "-fps_mode", "vfr", "-c:v", "libvpx-vp9", "-deadline", "realtime",
                    "-cpu-used", "8", "-c:a", "libopus", "-shortest", str(out)], check=True)
    return out


def test_deliver_end_to_end(vfr_clip, tmp_path, capsys):
    rc = cli.main(["deliver", str(vfr_clip), "-o", str(tmp_path), "--ask",
                   "ProRes HQ 23.976 for editorial and YouTube"])
    res = json.loads(capsys.readouterr().out)
    assert rc == 0 and res["ok"], res
    assert res["all_pass"], res["verdict"]
    src = res["sources"][0]
    assert any("Variable frame rate" in w for w in src["warnings"])
    files = [Path(d["file"]) for d in src["deliverables"]]
    assert all(f.is_file() for f in files)
    assert Path(res["outputs"]["report_html"]).is_file()
    md5 = Path(res["outputs"]["checksums_md5"]).read_text().splitlines()
    assert len(md5) == 2
    # the saved spec reproduces the same deliverables
    again, _ = cli._specs(type("A", (), {"spec": res["outputs"]["spec_used"], "preset": None, "ask": None,
                                          "hw": False})())
    assert [d["name"] for d in again] == [d["name"] for d in src["deliverables"]]
    # check catches a file that does not meet another spec
    rc = cli.main(["check", str(files[1]), "--preset", "editorial_prores_hq", "-o", str(tmp_path / "chk")])
    res = json.loads(capsys.readouterr().out)
    assert rc == 0 and not res["all_pass"]
