#!/usr/bin/env python3
"""Play one offline voice cue at a time from the systemd event FIFO."""

import argparse
from array import array
import os
from pathlib import Path
import re
import subprocess
import sys
import wave


CUES = {
    b"ready", b"test_started", b"diagnostic_passed", b"diagnostic_failed",
    b"board_disconnected", b"test_aborted", b"system_error",
}
PLAYBACK_TIMEOUT = 15
MAX_CLIP_SECONDS = 12


def resolve_device(configured_device, usb_id):
    """Resolve the current ALSA index from its USB identity after each cue."""
    if configured_device != "auto":
        return configured_device

    expected_usb_id = usb_id.casefold()
    matches = []
    for usbid_path in sorted(Path("/proc/asound").glob("card[0-9]*/usbid")):
        try:
            found_usb_id = usbid_path.read_text(encoding="ascii").strip()
        except (OSError, UnicodeError):
            continue
        if expected_usb_id and found_usb_id.casefold() != expected_usb_id:
            continue

        card_dir = usbid_path.parent
        card_match = re.fullmatch(r"card([0-9]+)", card_dir.name)
        if not card_match or not (card_dir / "pcm0p").exists():
            continue
        matches.append((card_match.group(1), found_usb_id))

    if len(matches) == 1:
        # The kernel card index follows the attached USB devices; resolving it
        # at playback time avoids depending on a card number or ALSA card ID.
        return f"plughw:{matches[0][0]},0"
    if not matches:
        suffix = f" matching USB ID {usb_id}" if usb_id else ""
        raise RuntimeError(f"no USB ALSA playback device{suffix} is available")
    found = ", ".join(f"card {card} ({device_id})" for card, device_id in matches)
    raise RuntimeError(
        f"multiple USB ALSA playback devices are available: {found}; "
        "set AUDIO_USB_ID to the adapter's ID"
    )


def play_clip(path, device, volume):
    with wave.open(str(path), "rb") as clip:
        rate = clip.getframerate()
        channels = clip.getnchannels()
        frames = clip.getnframes()
        if (clip.getsampwidth() != 2 or channels not in (1, 2)
                or not 8000 <= rate <= 96000 or not 0 < frames <= MAX_CLIP_SECONDS * rate):
            raise ValueError(
                f"expected a 16-bit PCM mono or stereo WAV no longer than {MAX_CLIP_SECONDS} seconds"
            )
        pcm = clip.readframes(frames)
        if len(pcm) != frames * channels * 2:
            raise ValueError("incomplete WAV data")

    if volume < 100:
        samples = array("h")
        samples.frombytes(pcm)
        if sys.byteorder != "little":
            samples.byteswap()
        samples = array("h", (round(sample * volume / 100) for sample in samples))
        if sys.byteorder != "little":
            samples.byteswap()
        pcm = samples.tobytes()

    subprocess.run(
        ["aplay", "-q", f"--device={device}", "-t", "raw", "-f", "S16_LE",
         "-r", str(rate), "-c", str(channels)],
        input=pcm, timeout=PLAYBACK_TIMEOUT, check=True,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--voice-dir", type=Path, default=Path("/usr/local/share/circuitcheck/voice"))
    args = parser.parse_args()
    device = os.getenv("AUDIO_DEVICE", "auto")
    usb_id = os.getenv("AUDIO_USB_ID", "").strip()
    muted = os.getenv("AUDIO_MUTED", "0")
    try:
        volume = int(os.getenv("AUDIO_VOLUME", "60"))
    except ValueError:
        parser.error("AUDIO_VOLUME must be an integer from 0 to 100")
    if not 0 <= volume <= 100:
        parser.error("AUDIO_VOLUME must be an integer from 0 to 100")
    if muted not in ("0", "1"):
        parser.error("AUDIO_MUTED must be 0 or 1")
    if not device:
        parser.error("AUDIO_DEVICE must be 'auto' or an ALSA PCM name")

    for line in sys.stdin.buffer:
        cue = line.removesuffix(b"\n")
        if muted == "1" or volume == 0 or cue not in CUES:
            continue
        name = cue.decode("ascii")
        try:
            current_device = resolve_device(device, usb_id)
            play_clip(args.voice_dir / (name + ".wav"), current_device, volume)
        except (OSError, EOFError, ValueError, RuntimeError, wave.Error,
                subprocess.SubprocessError) as error:
            print(f"Cannot play {name}: {error}", file=sys.stderr)


if __name__ == "__main__":
    main()
