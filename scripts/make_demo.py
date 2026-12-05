"""Make a demo source like the one that started this project: a screen-recording style .webm (VP9 + Opus),
variable frame rate, odd frame size, no color tags, no timecode, uneven audio level.

    python3 scripts/make_demo.py ~/deliverables-demo/screen_recording.webm [--seconds 12]
"""

import argparse
import subprocess
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("out")
ap.add_argument("--seconds", type=float, default=12)
a = ap.parse_args()
out = Path(a.out).expanduser()
out.parent.mkdir(parents=True, exist_ok=True)
# 30 fps source, then drop ~1 in 4 frames at random and keep the original timestamps -> real VFR.
vf = ("testsrc2=s=1366x769:r=30,drawtext=text='SCREEN RECORDING %{pts\\:hms}':fontsize=48:fontcolor=white:"
      "box=1:boxcolor=black@0.6:x=40:y=40,select='not(eq(mod(n\\,4)\\,1)*gt(random(0)\\,0.35))'")
af = "sine=f=440:r=44100,volume='if(lt(t,6),0.05,0.5)':eval=frame"
subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", vf + f",trim=0:{a.seconds}",
                "-f", "lavfi", "-i", af + f",atrim=0:{a.seconds}", "-fps_mode", "vfr", "-c:v", "libvpx-vp9",
                "-b:v", "2M", "-deadline", "realtime", "-cpu-used", "8", "-c:a", "libopus", "-b:a", "128k",
                "-shortest", str(out)], check=True)
print(out)
