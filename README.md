# Offline Deliverables

Say what you need to deliver, in plain words, and get the files, each one checked against the spec. Everything runs
on one Dell Pro Precision GB10, with no cloud: the footage never leaves the machine.

```
deliverables deliver screen_recording.webm \
  --ask "ProRes 422 HQ 23.976 Rec.709 for editorial and H.264 for the client with watermark 'CONFIDENTIAL'"
```

Converting a file is easy. Delivering one is not. The editor needs ProRes 422 HQ at 23.976 with 24-bit PCM and the
right color tags; the client needs a small H.264 with timecode burned in; the broadcaster needs -24 LKFS; Instagram
needs 9:16. And the source is often a variable-frame-rate screen or phone recording with no color tags that drifts
out of sync in the edit. Today that means remembering a page of ffmpeg flags or clicking through an encoder app, and
then nobody checks the result until the editor or the broadcaster rejects it.

This tool does the whole job and proves it:

- **Reads the request** in English or Spanish ("para el editor y un H.264 para el cliente") or a saved spec file,
  and turns it into a spec per deliverable. Words it did not use are listed, never silently dropped.
- **Checks the source first**: variable frame rate (it measures every frame gap), missing color tags, odd frame
  size, interlacing, 44.1 kHz audio, no timecode, web codecs that edit suites refuse.
- **Encodes** with ffmpeg: ProRes (Proxy to 4444 XQ), DNxHR (LB to 444), H.264, H.265 Main 10, in MOV, MP4 or
  MXF; constant frame rate, size with letterbox or crop, Rec.709 / Rec.2020 / PQ / HLG tags, optional LUT, PCM or
  AAC, mono/stereo/5.1, two-pass loudness to a LUFS/LKFS target, burned-in timecode, file name and watermark,
  start timecode. Partial files never look finished, and nothing is ever overwritten.
- **Verifies every file by reading it back**, not by trusting the command: container, codec and profile, chroma
  and bit depth, frame size, square pixels, frame rate *and every frame gap*, color tags, length against the
  source, start timecode, audio codec/rate/channels, A/V length, integrated loudness and true peak (ITU-R BS.1770),
  web fast start, and a full decode.
- **Reports**: a pass/fail delivery report (HTML, print to PDF) with a thumbnail and the exact ffmpeg command per
  file, a CSV of every check, `checksums.md5`, and `spec_used.json` to repeat the same delivery tomorrow.

Perplexity Portable Computer drives it in local mode with PPLX 27B: you ask in words (or hand it the distributor's
spec sheet), the agent runs one command and explains the result.

## Install on the GB10

```bash
git clone https://github.com/balderasmx2/offline-deliverables ~/offline-deliverables
bash ~/offline-deliverables/scripts/install_gb10.sh
```

It needs only `ffmpeg` (Ubuntu's build has ProRes, DNxHR, x264, x265, loudnorm and drawtext on ARM64) and Python.
The script makes a virtual env with `--copies` (the Perplexity sandbox needs a real Python binary) and runs
`deliverables doctor`, which test-encodes one frame with every encoder, the GPU ones included.

After pulling an update: `cd ~/offline-deliverables && git pull && .venv/bin/pip install -e .`

## Use

```bash
D=~/offline-deliverables/.venv/bin/deliverables
$D deliver CLIP --ask "this webm to mp4"
$D deliver CLIP --ask "DNxHR HQX for Avid, 5.1 PCM 24-bit, -24 LKFS; proxies with burn-in timecode"
$D deliver FOLDER --preset editorial_prores_hq --preset client_review_h264   # every clip in a folder
$D deliver FOLDER --spec examples/delivery_spec.yaml                          # the show's saved spec
$D plan CLIP --ask "..."          # what would be made, source warnings, the ffmpeg commands; encodes nothing
$D check FILE --ask "ProRes HQ 23.976 Rec.709" [--source ORIGINAL]   # verify files someone else made
$D probe CLIP                     # what is risky about a source
$D presets                        # the ready-made specs
$D ui --source CLIP               # local page: describe or tick presets, Plan, Deliver, PASS/FAIL per file
$D doctor                         # ffmpeg, encoders, NVENC, fonts
```

Every command prints one JSON object. Output goes to `<clip>_deliverables/` next to the clip (or `-o FOLDER`).
Options: `--hw` uses NVENC for H.264/H.265 (falls back to the CPU if it is not available), `--name` sets the file
name template (`{stem}_{name}` by default; also `{date}`, `{preset}`).

### What the words understand

| You say | It sets |
|---|---|
| ProRes 422 HQ / LT / Proxy / 4444 / 4444 XQ, DNxHR LB/SQ/HQ/HQX/444, H.264, H.265/HEVC, mp4, mov, mxf | codec, profile, container |
| editorial, editor, Premiere, Resolve · Avid · client, review · YouTube, web · Instagram, TikTok, vertical, 9:16 · proxies · master, archive · broadcast, EBU R128 · ATSC, A/85 | a preset for that purpose |
| 23.976, 24p, 25 fps, 29.97, 1080p25, 59.94 | constant frame rate |
| UHD, 4K, DCI 4K, 1080, 720, 1920x1080, square, 4:5, half res, letterbox, crop | frame size and fit |
| Rec.709, Rec.2020, HDR10/PQ, HLG, `name.cube` | color tags, LUT |
| PCM, 24-bit, 16-bit, AAC, stereo, 5.1, mono, 48 kHz, no audio | audio |
| -23 LUFS, -24 LKFS, true peak -2 | two-pass loudness |
| burn-in timecode, file name, watermark 'TEXT', start 01:00:00:00, 20 Mbps, GPU | burn-ins, timecode, bitrate, NVENC |

Spanish works too: *ProRes HQ a 23.976 para el editor y un H.264 para el cliente con marca de agua "CONFIDENCIAL"*.
`and`, commas and `+` separate deliverables when a new codec or purpose starts; `;` or a new line always does.
Words like `all` / `todos` apply a setting to every deliverable.

### Presets

| Preset | Spec |
|---|---|
| `editorial_prores_hq` | ProRes 422 HQ .mov, PCM 24-bit, Rec.709 |
| `editorial_prores_lt` | ProRes 422 LT .mov, PCM 24-bit, Rec.709 |
| `proxy_prores` | ProRes 422 Proxy 1920x1080, burned-in timecode |
| `avid_dnxhr_hq` / `avid_dnxhr_hqx` | DNxHR HQ (8-bit) / HQX (10-bit) .mov, PCM 24-bit |
| `client_review_h264` | H.264 1080p .mp4, AAC, timecode + file name burn-in |
| `web_h264` | H.264 1080p .mp4, AAC stereo, -14 LUFS |
| `social_vertical` | H.264 1080x1920 center crop, AAC stereo, -14 LUFS |
| `h265_10bit` | H.265 Main 10 .mp4, AAC |
| `master_prores_4444xq` | ProRes 4444 XQ .mov, PCM 24-bit |
| `broadcast_ebu_r128` | ProRes 422 HQ, PCM 24-bit, -23 LUFS, -1 dBTP |
| `broadcast_atsc_a85` | ProRes 422 HQ, PCM 24-bit, -24 LKFS, -2 dBTP |

These are common starting points, not any company's official delivery spec. Use a spec file for a real one.

### Honest limits

- Frame rate conversion drops or repeats frames; it does not interpolate motion. The plan says so.
- Color is **tagged**, not converted, unless you give a LUT. Tagging SDR as HDR (or the reverse) is flagged.
- Upscaling adds no detail; 5.1 from stereo is an upmix. Both are flagged in the plan and the report.
- ProRes is encoded with ffmpeg's `prores_ks`, which is not Apple's encoder; files play and edit in Apple, Adobe,
  Avid and Blackmagic apps, but a spec that demands Apple-certified ProRes needs an Apple encoder.

## Perplexity Portable Computer (local mode)

1. Plugins > Add custom > Import from GitHub:
   `https://github.com/balderasmx2/offline-deliverables/tree/main/perplexity-plugin`
2. New chat, pick **PPLX 27B** in the model selector (it must say "You're working locally"), add the footage
   folder with the folder chip so the tool can write next to the clips.
3. Ask, for example:
   *Use the deliverables skill on ~/demo/screen_recording.webm: ProRes 422 HQ 23.976 for editorial and H.264 for
   the client with watermark 'CONFIDENTIAL'.*

The skill tells the model to run one command and explain its JSON. The model does the language part (reading the
request or a spec sheet); ffmpeg does the pixels; the tool checks the result. Nothing goes to the cloud.

## Demo source

`python3 scripts/make_demo.py ~/demo/screen_recording.webm` makes a clip like the one that started this project:
a VP9/Opus `.webm` screen recording with variable frame rate, no color tags, no timecode and an uneven audio level.

## Tests

```bash
.venv/bin/python -m pytest -q
```

## License

Apache-2.0.
