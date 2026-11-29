#!/usr/bin/env python3
"""Create normalized, 48 kHz stereo Piper announcements for Board 1."""

from __future__ import annotations

import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import wave

import numpy as np
import soxr


SAMPLE_RATE = 48_000
TARGET_RMS_DBFS = -21.0
PEAK_CEILING_DBFS = -1.0
LEADING_SILENCE_SECONDS = 0.22
TRAILING_SILENCE_SECONDS = 0.55
PIPER_LENGTH_SCALE = "1.08"
PIPER_SENTENCE_SILENCE = "0.28"

ANNOUNCEMENTS = {
    "ready": "Welcome to Circuit Check Pro. All systems are ready.",
    "test_started": "Diagnostic in progress. Please stand by.",
    "diagnostic_passed": "Diagnostic passed. Your circuit is operating within acceptable limits.",
    "diagnostic_failed": "Diagnostic failed. Please review the troubleshooting recommendations.",
    "board_disconnected": "Warning. A diagnostic station has disconnected.",
    "test_aborted": "Diagnostic cancelled.",
    "system_error": "System error detected. Please check the diagnostic dashboard.",
}


def render_piper(piper_bin: str, model: str, config: str, text: str, output: Path) -> np.ndarray:
    subprocess.run(
        [
            piper_bin,
            "--model", model,
            "--config", config,
            "--output_file", str(output),
            "--length-scale", PIPER_LENGTH_SCALE,
            "--sentence-silence", PIPER_SENTENCE_SILENCE,
        ],
        input=(text + "\n").encode("utf-8"),
        check=True,
    )

    with wave.open(str(output), "rb") as source:
        if source.getnchannels() != 1 or source.getsampwidth() != 2:
            raise ValueError(f"unexpected Piper WAV format: {output}")
        rate = source.getframerate()
        pcm = source.readframes(source.getnframes())
        if len(pcm) != source.getnframes() * 2:
            raise ValueError(f"incomplete Piper WAV data: {output}")

    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
    return soxr.resample(samples, rate, SAMPLE_RATE, quality="HQ")


def assemble(speech: np.ndarray) -> np.ndarray:
    pieces = [np.zeros(round(LEADING_SILENCE_SECONDS * SAMPLE_RATE), dtype=np.float32)]
    pieces.extend((speech, np.zeros(round(TRAILING_SILENCE_SECONDS * SAMPLE_RATE), dtype=np.float32)))
    audio = np.concatenate(pieces)

    rms = float(np.sqrt(np.mean(np.square(audio, dtype=np.float64))))
    peak = float(np.max(np.abs(audio)))
    if rms <= 0 or peak <= 0:
        raise ValueError(f"empty audio generated for {name}")

    target_rms = 10.0 ** (TARGET_RMS_DBFS / 20.0)
    peak_ceiling = 10.0 ** (PEAK_CEILING_DBFS / 20.0)
    gain = min(target_rms / rms, peak_ceiling / peak)
    audio *= gain
    return np.clip(audio, -peak_ceiling, peak_ceiling)


def write_stereo_wav(path: Path, mono: np.ndarray) -> tuple[float, float, float]:
    pcm = np.rint(mono * 32767.0).astype("<i2")
    stereo = np.column_stack((pcm, pcm)).reshape(-1)
    with wave.open(str(path), "wb") as output:
        output.setnchannels(2)
        output.setsampwidth(2)
        output.setframerate(SAMPLE_RATE)
        output.writeframes(stereo.tobytes())

    peak = float(np.max(np.abs(mono)))
    rms = float(np.sqrt(np.mean(np.square(mono, dtype=np.float64))))
    duration = len(mono) / SAMPLE_RATE
    return duration, 20.0 * math.log10(peak), 20.0 * math.log10(rms)


def main() -> int:
    if len(sys.argv) != 5:
        print("usage: prepare_neural_voice_wavs.py OUTPUT_DIR PIPER MODEL CONFIG", file=sys.stderr)
        return 2

    output_dir, piper_bin, model, config = sys.argv[1:]
    output_path = Path(output_dir)
    if not Path(model).is_file() or not Path(config).is_file():
        print("Piper model or config file is missing", file=sys.stderr)
        return 2

    temp_path: Path | None = None
    try:
        with tempfile.TemporaryDirectory(prefix=".neural-voice-", dir=output_path) as temp_name:
            temp_path = Path(temp_name)
            stats = {}
            for name, text in ANNOUNCEMENTS.items():
                source = temp_path / f"{name}.source.wav"
                final = temp_path / f"{name}.wav"
                speech = render_piper(piper_bin, model, config, text, source)
                stats[name] = write_stereo_wav(final, assemble(speech))

            expected = {f"{name}.wav" for name in ANNOUNCEMENTS}
            generated = {path.name for path in temp_path.glob("*.wav") if not path.name.endswith(".source.wav")}
            if generated != expected:
                raise RuntimeError(f"generated WAV set mismatch: {sorted(generated)}")

            existing = sorted(output_path.glob("*.wav"))
            if existing:
                backup_dir = Path(tempfile.mkdtemp(
                    prefix=f"{output_path.name}.backup-pre-piper-", dir=output_path.parent
                ))
                for wav in existing:
                    shutil.copy2(wav, backup_dir / wav.name)
                print(f"Backed up {len(existing)} existing WAVs to {backup_dir}")

            for name in ANNOUNCEMENTS:
                os.replace(temp_path / f"{name}.wav", output_path / f"{name}.wav")
    except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as error:
        print(f"Audio generation failed: {error}", file=sys.stderr)
        return 1

    for name, (duration, peak_dbfs, rms_dbfs) in stats.items():
        print(f"{name}.wav: {duration:.2f}s, 48 kHz stereo PCM16, "
              f"peak {peak_dbfs:.1f} dBFS, RMS {rms_dbfs:.1f} dBFS")
    print(f"Generated {len(ANNOUNCEMENTS)} Piper voice announcements in {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
