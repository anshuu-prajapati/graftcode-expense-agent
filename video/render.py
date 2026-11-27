"""Render docs/animation.html (the 3D scene) to docs/demo-video.mp4 (deterministic, frame by frame) with narration.

    python video/render.py --stills 5 20 40 60 80 110 140 150   # preview PNGs
    python video/render.py                                       # full render

Needs: pip install playwright && python -m playwright install chromium; ffmpeg on PATH;
Windows (narration uses the built-in System.Speech voice).
"""

import argparse
import json
import shutil
import subprocess
import sys
import wave
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
PAGE = (ROOT / "docs" / "animation.html").as_uri() + "?render=1"
WORK = ROOT / ".ai" / "artifacts" / "video"
OUT = ROOT / "docs" / "demo-video.mp4"
FPS = 30

# (start second, text) - each line must finish before the next scene starts
NARRATION = [
    (0.8, "Meet Expense Agent: an AI finance assistant that talks directly to a Python backend, through Graftcode."),
    (12.8, "Normally, connecting an agent to a backend means writing REST routes, an Open A P I spec, tool schemas, "
           "wrapper functions, and a lot of glue code. And every backend change means updating all of it."),
    (30.8, "Here, the backend is just a plain Python class. Seven public static methods hold the logic: "
           "add, list, mark paid, delete, a monthly summary, anomaly detection, and categories. "
           "Type hints and docstrings. Nothing else."),
    (50.8, "We run the module on Graftcode Gateway with a single command. The gateway reads every public method "
           "and publishes it as an M C P tool. Type hints become input schemas, and docstrings become tool descriptions."),
    (72.8, "The agent connects to the gateway's M C P endpoint over streamable H T T P. It discovers the tools at "
           "runtime, hands them to the language model, and forwards every tool call straight back to the Python methods."),
    (93.0, "Let's ask it something. For a monthly summary, the model calls monthly summary on its own."),
    (104.0, "Asked whether anything looks suspicious, it calls flag anomalies, and finds a duplicate A W S invoice "
            "and an unusually large hotel bill."),
    (116.0, "Then it looks up the Marriott invoice, marks it paid, and lists what is still unpaid. "
            "Three backend calls, chained by the agent, with zero glue code."),
    (132.8, "Setup takes three steps: copy the env example, start the gateway with Docker, and run the agent. "
            "Project keys and A P I keys live only in dot env, which is git-ignored."),
    (146.8, "No hand-written A P I. No tool wrappers. Just your backend, as M C P tools."),
]


def browser_page(p):
    b = p.chromium.launch(args=["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
    page = b.new_page(viewport={"width": 1920, "height": 1080})
    page.goto(PAGE, wait_until="networkidle")
    page.evaluate("document.fonts.ready")
    page.wait_for_function("window.renderAt !== undefined")
    return b, page


def stills(times):
    WORK.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        b, page = browser_page(p)
        for t in times:
            page.evaluate(f"renderAt({t})")
            out = WORK / f"still_{t:06.1f}.png"
            page.screenshot(path=str(out))
            print(out)
        b.close()


def frames():
    fdir = WORK / "frames"
    shutil.rmtree(fdir, ignore_errors=True)
    fdir.mkdir(parents=True)
    with sync_playwright() as p:
        b, page = browser_page(p)
        total = int(page.evaluate("DURATION") * FPS)
        for i in range(total):
            page.evaluate(f"renderAt({i / FPS})")
            page.screenshot(path=str(fdir / f"f{i:05d}.jpg"), type="jpeg", quality=90)
            if i % 300 == 0:
                print(f"frame {i}/{total}", flush=True)
        b.close()
    return fdir, total / FPS


def narration(duration):
    adir = WORK / "audio"
    adir.mkdir(parents=True, exist_ok=True)
    clips = []
    for idx, (start, text) in enumerate(NARRATION):
        wav = adir / f"n{idx:02d}.wav"
        ps = (
            "Add-Type -AssemblyName System.Speech;"
            "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
            "$s.SelectVoice('Microsoft Zira Desktop'); $s.Rate=0;"
            f"$s.SetOutputToWaveFile('{wav}'); $s.Speak([Console]::In.ReadToEnd()); $s.Dispose()"
        )
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], input=text, text=True, check=True)
        with wave.open(str(wav)) as w:
            length = w.getnframes() / w.getframerate()
        nxt = NARRATION[idx + 1][0] if idx + 1 < len(NARRATION) else duration
        status = "OK" if start + length <= nxt else "OVERLAP"
        print(f"  narration {idx}: {start:6.1f}s + {length:4.1f}s  (next {nxt:6.1f}s) {status}")
        clips.append((start, wav))
    inputs, filters = [], []
    for i, (start, wav) in enumerate(clips):
        inputs += ["-i", str(wav)]
        filters.append(f"[{i}:a]adelay={int(start * 1000)}|{int(start * 1000)},aresample=48000[a{i}]")
    mix = "".join(f"[a{i}]" for i in range(len(clips)))
    filters.append(f"{mix}amix=inputs={len(clips)}:normalize=0,apad,atrim=0:{duration}[out]")
    track = WORK / "narration.wav"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *inputs, "-filter_complex", ";".join(filters),
                    "-map", "[out]", str(track)], check=True)
    return track


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stills", nargs="*", type=float)
    ap.add_argument("--remux", action="store_true", help="skip frame rendering")
    a = ap.parse_args()
    if a.stills:
        return stills(a.stills)
    if a.remux:  # reuse rendered frames, rebuild narration only
        fdir, duration = WORK / "frames", len(list((WORK / "frames").glob("f*.jpg"))) / FPS
    else:
        fdir, duration = frames()
    track = narration(duration)
    OUT.parent.mkdir(exist_ok=True)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(FPS), "-i", str(fdir / "f%05d.jpg"),
                    "-i", str(track), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "22", "-preset", "slow",
                    "-c:a", "aac", "-b:a", "160k", "-shortest", "-movflags", "+faststart", str(OUT)], check=True)
    print("wrote", OUT, f"{OUT.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    sys.exit(main())
