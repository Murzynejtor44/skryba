#!/bin/bash
# Instaluje w folderze narzedzia/ wszystko, czego potrzebuje skryba.py (ok. 10 GB, bez sudo).
# Bezpieczne do ponownego uruchomienia: pomija to, co już jest; przerwane pobieranie wznawia.
#
# Wcześniej (jednorazowo, z sudo):
#   sudo apt install tesseract-ocr tesseract-ocr-pol poppler-utils aspell aspell-pl \
#                    python3-pil python3-numpy python3-venv curl \
#                    python3-pikepdf python3-pyqt6.qtwebengine
set -euo pipefail

# katalog danych: jak w skryba.py — SKRYBA_DANE, folder nadrzędny (jeśli ma narzedzia/), inaczej ~/.local/share/skryba
TU="$(cd "$(dirname "$0")" && pwd)"
if [ -n "${SKRYBA_DANE:-}" ]; then KORZEN="$SKRYBA_DANE"
elif [ -d "$TU/../narzedzia" ]; then KORZEN="$(cd "$TU/.." && pwd)"
else KORZEN="$HOME/.local/share/skryba"; fi
mkdir -p "$KORZEN/praca"
N="$KORZEN/narzedzia"
LLAMA_TAG=b12110          # kompilacja llama.cpp odpowiadająca wydaniu v0.9.0
mkdir -p "$N/llama.cpp" "$N/modele/qwen3.5-9b" "$N/tessdata_best" "$N/mineru-home/models"

pobierz() {   # adres, plik docelowy
  if [ -s "$2" ] && [ ! -e "$2.czesc" ]; then echo "jest: $(basename "$2")"; return; fi
  echo "pobieram: $(basename "$2")"
  touch "$2.czesc"
  curl -L --fail --retry 5 --retry-delay 5 -C - -o "$2" "$1"
  rm -f "$2.czesc"
}

echo "== 1/4 llama.cpp z obsługą Vulkan (36 MB) =="
if [ ! -x "$N/llama.cpp/llama-$LLAMA_TAG/llama-server" ]; then
  pobierz "https://github.com/ggml-org/llama.cpp/releases/download/$LLAMA_TAG/llama-$LLAMA_TAG-bin-ubuntu-vulkan-x64.tar.gz" \
          "$N/llama.cpp/llama.tar.gz"
  tar -xzf "$N/llama.cpp/llama.tar.gz" -C "$N/llama.cpp" && rm "$N/llama.cpp/llama.tar.gz"
fi

echo "== 2/4 model Qwen3.5-9B (5,7 GB + 0,9 GB) =="
pobierz "https://huggingface.co/unsloth/Qwen3.5-9B-GGUF/resolve/main/Qwen3.5-9B-Q4_K_M.gguf" "$N/modele/qwen3.5-9b/Qwen3.5-9B-Q4_K_M.gguf"
pobierz "https://huggingface.co/unsloth/Qwen3.5-9B-GGUF/resolve/main/mmproj-BF16.gguf" "$N/modele/qwen3.5-9b/mmproj-BF16.gguf"

echo "== 3/4 modele Tesseracta w wersji „best”: polski i angielski (27 MB) =="
pobierz "https://github.com/tesseract-ocr/tessdata_best/raw/main/pol.traineddata" "$N/tessdata_best/pol.traineddata"
pobierz "https://github.com/tesseract-ocr/tessdata_best/raw/main/eng.traineddata" "$N/tessdata_best/eng.traineddata"

echo "== 4/4 MinerU (pakiet ok. 0,9 GB + modele ok. 2 GB) =="
if [ ! -x "$N/venv-mineru/bin/mineru-kit" ]; then
  python3 -m venv "$N/venv-mineru"
  "$N/venv-mineru/bin/python" -m pip install -q -U pip
  "$N/venv-mineru/bin/python" -m pip install -q -U "mineru>=4.0,<5"
fi
[ -f "$N/mineru-home/config.yaml" ] || cat > "$N/mineru-home/config.yaml" <<EOF
model:
  base_dir: $N/mineru-home/models
  source: huggingface
  small_backend: onnx
  onnx_device: auto
  vlm:
    engine: llama-cpp
EOF
MINERU_HOME="$N/mineru-home" "$N/venv-mineru/bin/python" "$N/venv-mineru/bin/mineru-kit" models download \
  --tier standard --small-backend onnx --vlm-engine llama-cpp --source huggingface

echo "== Typst — program do składu (18 MB) =="
mkdir -p "$N/typst"
if [ ! -x "$N/typst/typst-x86_64-unknown-linux-musl/typst" ]; then
  pobierz "https://github.com/typst/typst/releases/download/v0.15.1/typst-x86_64-unknown-linux-musl.tar.xz" "$N/typst/typst.tar.xz"
  tar -xJf "$N/typst/typst.tar.xz" -C "$N/typst" && rm "$N/typst/typst.tar.xz"
fi

echo
echo "Gotowe. Sprawdzenie karty graficznej:"
LD_LIBRARY_PATH="$N/llama.cpp/llama-$LLAMA_TAG" "$N/llama.cpp/llama-$LLAMA_TAG/llama-server" --list-devices 2>&1 | tail -3

echo
echo "== Skrót w menu programów =="
python3 "$TU/aplikacja.py" --zainstaluj
