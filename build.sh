#!/bin/sh
# Runs once at Docker build time, with internet. Saves the search model in a fixed folder.
# At runtime the app loads it from that folder with no network access.
set -eu
# Keep this default equal to DEFAULT_MODEL_DIR in assistant/memory/search.py.
export MEMENTO_MODEL_DIR="${MEMENTO_MODEL_DIR:-/opt/memento/models}"
mkdir -p "$MEMENTO_MODEL_DIR"
python - <<'PY'
import os
from fastembed import TextEmbedding

name, folder = "BAAI/bge-small-en-v1.5", os.environ["MEMENTO_MODEL_DIR"]
next(iter(TextEmbedding(model_name=name, cache_dir=folder).embed(["download check"])))
# Prove that the saved files load without the network. A failure stops the image build.
offline = TextEmbedding(model_name=name, cache_dir=folder, local_files_only=True)
size = len(next(iter(offline.query_embed("offline check"))))
assert size == 384, size
print(f"saved {name} in {folder}; offline load ok, {size} dimensions")
PY
