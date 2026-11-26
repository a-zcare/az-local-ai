#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$ROOT/installer/environment.sh"

BASE="${LOCAL_AI_HOME:-$HOME/.local/share/local-ai-center}"

case "${1:-help}" in
    check)
        command -v ffmpeg
        command -v whisper

        "$BASE/tts-env/bin/python" -c \
          "from kokoro import KPipeline; print('Kokoro: READY')"
        ;;
    speak)
        LANG_CODE="${2:-ru}"
        TEXT="${3:?Text required}"
        mkdir -p "$BASE/workspace"
        "$BASE/tts-env/bin/python" \
            "$ROOT/integrations/voice/tts.py" "$TEXT" \
            --lang "$LANG_CODE" \
            --output "$BASE/workspace/speech.wav"
        ;;
    transcribe)
        FILE="${2:?Audio file required}"
        test -f "$FILE"

        whisper "$FILE" \
            --model "${3:-base}" \
            --language "${4:-ru}" \
            --device cpu \
            --fp16 False \
            --output_dir "$BASE/workspace" \
            --output_format txt
        ;;
    *)
        echo "Local AI Center - Voice Manager"
        echo "  check"
        echo "  speak [ru|en] TEXT"
        echo "  transcribe FILE [MODEL] [LANGUAGE]"
        ;;
esac
