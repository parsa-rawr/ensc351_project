# Offline announcement voice model

- Engine: Piper `piper-tts` 1.8.0, GPL-3.0-or-later. The engine is used only
  on the Debian VM to render static WAV files; it is not installed on Board 1.
- Voice: `en_US-ljspeech-high`, high-quality, single-speaker US English female
  voice, trained from scratch on the LJ Speech dataset.
- Voice card: [upstream Piper model card](https://huggingface.co/rhasspy/piper-voices/blob/main/en/en_US/ljspeech/high/MODEL_CARD).
- Dataset: LJ Speech, public domain according to the model card.
- Original voice sample rate: 22,050 Hz. The generated WAVs are resampled to
  48 kHz stereo signed 16-bit PCM with SoXR HQ quality for Board 1 playback.
- Model SHA-256 used for this set:
  `5d4f08ba6a2a48c44592eed3ce56bf85e9de3dd4e20df90541ae68a8310c029a`.
- Model config SHA-256:
  `7e1f4634af596d83cca997fb7a931ba80b70f8a316a2655ee69c55365e0ace14`.

The announcement WAVs contain speech and silence. The dataset license does
not itself make a separate statement about rights in generated audio or the
trained weights.
