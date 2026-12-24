#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Puts the wake word's models in place: "Hey Hermes", Lantern's own, from wake/ beside this script,
# and the rest downloaded from openWakeWord's release and checked:
#
#   bash wake-models.sh [FOLDER]        (default /opt/lantern-screen/wake)
#
# The downloaded models are CC BY-NC-SA 4.0 (non-commercial use only), so they are not part of Lantern.
# https://github.com/dscripka/openWakeWord
set -euo pipefail

dest=${1:-/opt/lantern-screen/wake}
from=https://github.com/dscripka/openWakeWord/releases/download/v0.5.1
mkdir -p "$dest"

while read -r sum file as; do
	if [ -f "$dest/$as" ] && echo "$sum  $dest/$as" | sha256sum --check --status; then
		continue
	fi
	curl -fsSL --retry 3 -o "$dest/$as.new" "$from/$file"
	if ! echo "$sum  $dest/$as.new" | sha256sum --check --status; then
		rm -f "${dest:?}/${as:?}.new"
		echo "wake-models.sh: $file is not the file expected; nothing kept" >&2
		exit 1
	fi
	mv -f "$dest/$as.new" "$dest/$as"
done <<'MODELS'
ba2b0e0f8b7b875369a2c89cb13360ff53bac436f2895cced9f479fa65eb176f melspectrogram.onnx melspectrogram.onnx
70d164290c1d095d1d4ee149bc5e00543250a7316b59f31d056cff7bd3075c1f embedding_model.onnx embedding_model.onnx
94a13cfe60075b132f6a472e7e462e8123ee70861bc3fb58434a73712ee0d2cb hey_jarvis_v0.1.onnx hey_jarvis.onnx
6ff566a01d12670e8d9e3c59da32651db1575d17272a601b7f8a39283dfbae3e alexa_v0.1.onnx alexa.onnx
c2a311e8fa1338de89c31b3b46dc4dffd4af2f9a8d6ddead48893c2d301b1f18 hey_mycroft_v0.1.onnx hey_mycroft.onnx
MODELS
own=$(cd "$(dirname "$0")" && pwd)/wake
if [ -d "$own" ] && [ "$own" != "$(cd "$dest" && pwd)" ]; then
	cp "$own"/*.onnx "$dest/"
fi
echo "The wake word's models are in $dest"
