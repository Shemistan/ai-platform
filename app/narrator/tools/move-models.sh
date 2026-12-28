#!/bin/sh
# Переносит модели озвучки из ~/.cache в общую папку моделей на внешнем диске.
# Запускать в обычном терминале: sandbox агента не пишет ни туда, ни туда.
#   sh tools/move-models.sh
# rsync убирает со старого места только те файлы, что уже целиком легли на
# новое; повторный запуск доносит оставшееся. Чего в ~/.cache нет
# (faster-whisper, вокодер) — докачает sh tools/fetch-models.sh.
set -e

MODELS="${NARRATOR_MODELS_DIR:-/Volumes/External SSD/local_models}"
CACHE="$HOME/.cache"
if [ ! -d "$MODELS" ]; then
  echo "нет папки моделей: $MODELS — подключи диск или задай NARRATOR_MODELS_DIR" >&2
  exit 1
fi

# Раздел tts/ (PRD-036), как fetch-models.sh и models.locate: туда, если он есть или старого
# места в корне нет; иначе — старое место, чтобы не завести вторую копию.
place() {
  if [ -e "$MODELS/tts/$1" ] || [ ! -e "$MODELS/$1" ]; then
    echo "$MODELS/tts/$1"
  else
    echo "$MODELS/$1"
  fi
}
ESPEECH="$(place ESpeech-TTS-1_RL-V2)"
RUACCENT="$(place ruaccent)"
SUPERTONIC="$(place supertonic3)"
SILERO="$(place silero)"
WHISPER="$(place faster-whisper-small)"
VOCOS="$(place vocos-mel-24khz)"

# move <откуда> <куда>: каталог или файл.
move() {
  src=$1
  dst=$2
  if [ ! -e "$src" ]; then
    echo "-- нет $src — пропускаю"
    return 0
  fi
  echo "== $src → $dst"
  mkdir -p "$(dirname "$dst")"
  if [ -d "$src" ]; then
    mkdir -p "$dst"
    rsync -a --remove-source-files "$src/" "$dst/"
    find "$src" -depth -type d -empty -delete
  else
    rsync -a --remove-source-files "$src" "$dst"
  fi
}

move "$CACHE/espeech/ESpeech-TTS-1_RL-V2" "$ESPEECH"
rmdir "$CACHE/espeech" 2>/dev/null || true
move "$CACHE/ruaccent" "$RUACCENT"
move "$CACHE/supertonic3" "$SUPERTONIC"
move "$CACHE/torch/hub/snakers4_silero-models_master/src/silero/model/v5_5_ru.pt" \
  "$SILERO/v5_5_ru.pt"

echo
echo "В $MODELS:"
du -sh "$ESPEECH" "$RUACCENT" "$SUPERTONIC" "$SILERO" 2>/dev/null || true
for need in "$WHISPER/model.bin" "$VOCOS/config.yaml"; do
  [ -e "$need" ] || echo "нет $need — докачай: sh tools/fetch-models.sh"
done
