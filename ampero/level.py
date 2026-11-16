"""Loudness measurement from the pedal's USB audio input. Needs ffmpeg; does not touch MIDI."""
from __future__ import annotations

import os
import re
import shutil
import subprocess

_FLOAT = r"(-?inf|-?\d+(?:\.\d+)?)"


def find_ffmpeg() -> str:
    path = os.environ.get("AMPERO_FFMPEG") or shutil.which("ffmpeg")
    if not path:
        raise ValueError(
            "ffmpeg not found. Install it (for example `winget install Gyan.FFmpeg`) "
            "or set AMPERO_FFMPEG to the path of ffmpeg.exe."
        )
    return path


def _run(cmd: list[str], timeout: float) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)


def list_audio_inputs(ffmpeg: str) -> list[str]:
    proc = _run([ffmpeg, "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"], 20)
    text = (proc.stderr or b"").decode("utf-8", errors="replace")
    names: list[str] = []
    for line in text.splitlines():
        m = re.search(r'"(.+)"\s+\(audio\)\s*$', line)
        if m and m.group(1) not in names:
            names.append(m.group(1))
    return names


def find_device(ffmpeg: str) -> str:
    env = os.environ.get("AMPERO_AUDIO_DEVICE")
    if env:
        return env
    inputs = list_audio_inputs(ffmpeg)
    for name in inputs:
        if "ampero" in name.lower():
            return name
    raise ValueError(
        "No audio input with 'Ampero' in its name. Found: "
        + (", ".join(inputs) if inputs else "none")
        + ". Check the USB cable or set AMPERO_AUDIO_DEVICE to the exact input name."
    )


def _num(text: str, pattern: str) -> float | None:
    m = re.search(pattern, text)
    if not m:
        return None
    raw = m.group(1)
    if "inf" in raw:
        return None
    return float(raw)


def parse_levels(stderr_text: str) -> dict:
    """Pick ebur128 summary (I, true peak) and volumedetect (mean, max) out of an ffmpeg log."""
    summary = stderr_text
    idx = stderr_text.rfind("Summary:")
    if idx >= 0:
        summary = stderr_text[idx:]
    return {
        "integrated_lufs": _num(summary, r"\bI:\s*" + _FLOAT + r"\s*LUFS"),
        "true_peak_dbfs": _num(summary, r"True peak:\s*Peak:\s*" + _FLOAT + r"\s*dBFS"),
        "mean_volume_db": _num(stderr_text, r"mean_volume:\s*" + _FLOAT + r"\s*dB"),
        "max_volume_db": _num(stderr_text, r"max_volume:\s*" + _FLOAT + r"\s*dB"),
    }


def _note(levels: dict) -> str:
    notes = []
    mx, tp = levels["max_volume_db"], levels["true_peak_dbfs"]
    if mx is None or mx < -50:
        notes.append("Almost silent: was the user playing?")
    if tp is not None and tp >= 0:
        notes.append("Clipping risk: true peak is at or above 0 dBFS.")
    return " ".join(notes)


def measure(seconds: float) -> dict:
    ffmpeg = find_ffmpeg()
    device = find_device(ffmpeg)
    cmd = [
        ffmpeg, "-hide_banner", "-nostats", "-f", "dshow", "-i", f"audio={device}",
        "-t", str(seconds), "-af", "ebur128=peak=true:framelog=quiet,volumedetect", "-f", "null", "-",
    ]
    try:
        proc = _run(cmd, seconds + 15)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"ffmpeg did not finish within {seconds + 15:g} s while recording from '{device}'.") from exc
    text = (proc.stderr or b"").decode("utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed (exit {proc.returncode}) on '{device}': {text[-600:].strip()}")
    levels = parse_levels(text)
    return {"device": device, "seconds": seconds, **levels, "note": _note(levels)}
