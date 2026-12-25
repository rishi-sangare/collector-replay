"""Caller voices: each scripted line rendered once with macOS `say` at 8 kHz and committed under
harness/clips/, so a Linux CI runner plays exactly the same audio as the Mac did.

    uv run python -m harness.audio          # render any missing clips (macOS only)
"""
import hashlib
import json
import shutil
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np

RATE = 8000
FRAME = RATE // 50          # 20 ms
CLIPS = Path(__file__).resolve().parent / "clips"
MANIFEST = CLIPS / "manifest.json"


def clip_key(voice: str, text: str) -> str:
    return hashlib.sha1(f"{voice}|{text}".encode()).hexdigest()[:16]


def voiced_bounds(pcm: bytes, threshold: float = 350.0) -> tuple[float, float]:
    a = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    n = len(a) // FRAME
    if n == 0:
        return 0.0, 0.0
    rms = np.sqrt((a[: n * FRAME].reshape(n, FRAME) ** 2).mean(axis=1))
    idx = np.nonzero(rms > threshold)[0]
    if len(idx) == 0:
        return 0.0, 0.0
    return idx[0] * 0.02, (idx[-1] + 1) * 0.02


def frame_rms(pcm: bytes) -> float:
    a = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    return float(np.sqrt((a ** 2).mean())) if len(a) else 0.0


def load_manifest() -> dict:
    return json.loads(MANIFEST.read_text()) if MANIFEST.exists() else {}


def load_clip(voice: str, text: str) -> tuple[bytes, float, float]:
    """PCM16 audio plus where speech starts and ends inside it, in seconds."""
    key = clip_key(voice, text)
    path = CLIPS / f"{key}.wav"
    if not path.exists():
        raise FileNotFoundError(f"no clip for {voice!r}: {text!r}; run `python -m harness.audio` on a Mac")
    with wave.open(str(path), "rb") as w:
        pcm = w.readframes(w.getnframes())
    start, end = load_manifest().get(key, {}).get("voiced", None) or voiced_bounds(pcm)
    return pcm, start, end


def render(voice: str, text: str) -> str:
    CLIPS.mkdir(parents=True, exist_ok=True)
    key = clip_key(voice, text)
    path = CLIPS / f"{key}.wav"
    if not path.exists():
        subprocess.run(["say", "-v", voice, "-o", str(path), "--file-format=WAVE",
                        f"--data-format=LEI16@{RATE}", text], check=True)
    return key


def all_lines() -> list[tuple[str, str]]:
    from harness.callers import load_callers
    out = []
    for c in load_callers():
        for line in c.all_lines():
            out.append((c.voice, line))
    return sorted(set(out))


def main():
    if not shutil.which("say"):
        sys.exit("rendering needs macOS `say`; the committed clips are used elsewhere")
    manifest = load_manifest()
    keep = {}
    for voice, text in all_lines():
        key = render(voice, text)
        with wave.open(str(CLIPS / f"{key}.wav"), "rb") as w:
            pcm = w.readframes(w.getnframes())
        s, e = voiced_bounds(pcm)
        keep[key] = {"voice": voice, "text": text, "voiced": [round(s, 2), round(e, 2)],
                     "secs": round(len(pcm) / 2 / RATE, 2)}
    for f in CLIPS.glob("*.wav"):
        if f.stem not in keep:
            f.unlink()
    MANIFEST.write_text(json.dumps(keep, indent=1, sort_keys=True))
    print(f"{len(keep)} clips, {sum(v['secs'] for v in keep.values()):.0f} s of audio "
          f"({len(keep) - len(manifest)} new)")


if __name__ == "__main__":
    main()
