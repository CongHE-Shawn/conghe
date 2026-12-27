#!/bin/bash
BIN_DIR=/vol1/@appcenter/ai_installer/ollama/lib/ollama
MODEL=/vol1/@apphome/ai_installer/models/blobs/sha256-20ef83c3cae84e1dc03d3faee31c3c4ddda6ca806a8c99dc89d42e3e43e9c2ff
exec env LD_LIBRARY_PATH="$BIN_DIR" "$BIN_DIR/llama-server" \
  --model "$MODEL" --mmproj "$MODEL" \
  --host 127.0.0.1 --port 11500 -dev none \
  -c 4096 -np 1 \
  --image-min-tokens 64 --image-max-tokens 128 \
  --reasoning off --reasoning-budget 0 \
  --no-webui --offline -b 512 -ub 512 --keep 4
