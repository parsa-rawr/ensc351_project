#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PYTHON_BIN="${PYTHON_BIN:-python3}"
PIPER_BIN="${PIPER_BIN:-piper}"

if [[ $# -eq 1 && $1 == --help ]]; then
    printf 'Usage: PIPER_MODEL=/path/to/model.onnx %s OUTPUT_DIRECTORY\n' "$0"
    exit 0
fi
if [[ $# -ne 1 || -z $1 ]]; then
    printf 'Usage: PIPER_MODEL=/path/to/model.onnx %s OUTPUT_DIRECTORY\n' "$0" >&2
    exit 2
fi
if [[ -z ${PIPER_MODEL:-} || ! -f $PIPER_MODEL ]]; then
    printf 'Set PIPER_MODEL to the Piper .onnx model file.\n' >&2
    exit 2
fi

PIPER_CONFIG="${PIPER_CONFIG:-${PIPER_MODEL}.json}"
if [[ ! -f $PIPER_CONFIG ]]; then
    printf 'Piper configuration not found: %s\n' "$PIPER_CONFIG" >&2
    exit 2
fi

mkdir -p -- "$1"
output_dir="$(cd -- "$1" && pwd)"
exec "$PYTHON_BIN" "$SCRIPT_DIR/prepare_neural_voice_wavs.py" \
    "$output_dir" "$PIPER_BIN" "$PIPER_MODEL" "$PIPER_CONFIG"
