---
name: deliverables
description: The Offline Deliverables tool (offline-deliverables) and its local app/UI, installed at ~/offline-deliverables. Use when the user asks to convert, transcode, export or deliver a video file or a folder of clips to another format (webm to mp4, ProRes, DNxHR, H.264, H.265/HEVC, MOV, MXF), asks for deliverables for an editor, Avid, a client, YouTube, Instagram/TikTok, broadcast, proxies or a master, mentions a frame rate, loudness (LUFS/LKFS), burn-in timecode or watermark for an export, or asks to check whether delivered files meet a spec. Do not use for color grading, dropped frames, blurring or judging image quality.
---

# Offline deliverables

ONE command does the whole job: it plans, encodes, verifies every file and writes the report. You never run ffmpeg yourself.

## Pick the command

Make deliverables. Put what the user asked for in `--ask`, in their own words (English or Spanish both work):

```
~/offline-deliverables/.venv/bin/deliverables deliver <CLIP_OR_FOLDER> --ask "<what the user asked for>"
```

Example: `--ask "ProRes 422 HQ 23.976 Rec.709 for editorial and H.264 for the client with watermark 'CONFIDENTIAL'"`.
Several deliverables go in the same `--ask`, separated by `and` or `;`.

If the user gave a delivery spec document (PDF, email, spec sheet), read it and put its requirements in `--ask` in
short English: codec and profile, frame rate, frame size, color, audio codec and channels, loudness, burn-ins, start
timecode. One deliverable per `;`.

If the user only wants to know what would be made, use `plan` instead of `deliver` (same arguments, encodes nothing).

Check files that were already delivered against a spec (nothing is encoded):

```
~/offline-deliverables/.venv/bin/deliverables check <FILE> --ask "<the spec>"
```

If the user asks for the app, the UI, the page or to choose visually, open the local UI instead. It returns at once:

```
~/offline-deliverables/.venv/bin/deliverables ui --source <CLIP>
```

Then give the `url` it printed and say: describe the deliverables or tick presets, press Plan, then Deliver.

- Use the paths exactly as the user gave them. Run the command once, nothing before it.
- If the user asks where to save, add `-o <FOLDER>`. If they ask for GPU or fast encoding, add `--hw`.

## Forbidden

- Run ONE command and answer from its JSON. Do not check, verify or re-encode the result yourself.
- Do not run ffmpeg, ffprobe, python or any other tool on the clips. Do not write extra files or your own report.
- Never overwrite or delete the user's files. The tool writes a new folder next to the clip and never overwrites.
- If the command fails or is not found, STOP. Show the exact command and error. Do not work around it.

## Then explain the JSON it printed

1. Quote `verdict` word for word.
2. `understood`: list what was made, one line each. If `ignored_words` is not empty, say those words were not used.
3. Each source `summary`, then each of its `warnings` in one short line (for example variable frame rate, no color tags).
4. Each item in `deliverables`: `label`, `result` (PASS or FAIL), `file`, `size_mb`. For a FAIL list each item in
   `problems` as check, spec, file. Say each of its `notes`.
5. `network`: it ran on this machine.

Last, list every path in `outputs` exactly as printed: `report_html` is the delivery report (open it in a browser,
print to PDF), `checksums_md5` travels with the files, `spec_used` can be reused next time with `--spec`. Repeat
`reminder`. If `ok` is false, give the `error`. Say only what the JSON says.

## Other commands (only if the user asks)

- What is wrong with a source before delivering it: `~/offline-deliverables/.venv/bin/deliverables probe <CLIP>`
- Ready-made specs: `~/offline-deliverables/.venv/bin/deliverables presets`
- Whether ffmpeg, the encoders or the GPU encoder work: `~/offline-deliverables/.venv/bin/deliverables doctor`
