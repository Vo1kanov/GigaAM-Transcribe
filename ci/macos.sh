#!/bin/bash
set -euo pipefail

[[ "$(uname -sm)" == "Darwin arm64" ]]
revision=fe3e64f0828e596a8c4804ba5f0ccf2edc1a9b1a
[[ "$(git rev-parse 'v2.2.2-rc.2^{commit}')" == "$revision" ]]
out="$PWD/release"
mkdir -p "$out"
archive="$out/GigaAM-Transcribe-2.2.2-RC-Classic-macOS-arm64.zip"
work="$(mktemp -d /tmp/gigaam.XXXXXXXX)"
export MICROMAMBA_EXE="$(command -v micromamba)"
export GIGAAM_PROFILE_DIR="$work/profile"
unset GIGAAM_MODEL_ASSETS
git archive "$revision" | tar -xf - -C "$work"
cd "$work"
bash macos.sh build
QT_QPA_PLATFORM=offscreen "$MICROMAMBA_EXE" run -p "$work/.macos-env" python -m unittest discover -s tests -v

app="GigaAM Transcribe.app"
ditto -c -k --norsrc --keepParent "dist-macos/$app" "$archive"
mkdir "$work/check"
ditto -x -k "$archive" "$work/check"
cd "$work/check"
codesign --verify --deep --strict --verbose=2 "$app"
bin="$app/Contents/MacOS/GigaAMTranscribe"
[[ "$(lipo -archs "$bin")" == arm64 ]]
[[ "$(plutil -extract CFBundleShortVersionString raw "$app/Contents/Info.plist")" == 2.2.2 ]]
python3 - "$app" <<'PY'
from pathlib import Path
import re, sys
root = Path(sys.argv[1]).resolve()
for path in root.rglob('*'):
    if path.is_symlink():
        path.resolve(strict=True).relative_to(root)
    elif path.is_file():
        if path.suffix in {'.safetensors', '.sqlite3', '.log'} or path.name in {'direct_url.json', 'settings.ini', 'queue.json'}:
            raise SystemExit(f'Unexpected file: {path}')
        if re.search(rb'/Users/(?!runner/|Shared/)[^/\x00\s]+/(?:Documents|Downloads|Desktop|Library)/', path.read_bytes()):
            raise SystemExit(f'Personal build path in {path}')
PY
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
export GIGAAM_PROFILE_DIR="$work/clean"
"$bin" --help
for tool in ffmpeg ffprobe; do
    "$app/Contents/Frameworks/ffmpeg/$tool" -version > /dev/null
done
QT_QPA_PLATFORM=offscreen "$bin" &
pid=$!
sleep 10
kill -0 "$pid"
test -f "$GIGAAM_PROFILE_DIR/history.sqlite3"
kill "$pid"
wait "$pid" || [[ "$?" == 143 ]]
trap 'tail -60 "$GIGAAM_PROFILE_DIR/app.log" || true' ERR
say -v Samantha -o test.aiff "Welcome to the audio transcription test. Today is a beautiful day."
"$bin" --install-model
"$bin" --transcribe test.aiff --output test.srt
grep -q -- '-->' test.srt
cat test.srt
shasum -a 256 "$archive"
