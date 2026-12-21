#!/bin/bash
set -euo pipefail

[[ "$(uname -sm)" == "Darwin arm64" ]]
revision="$(git rev-parse HEAD)"
[[ "$revision" == "${GITHUB_SHA:-$revision}" ]]
version=2.3.0
out="$PWD/release"
mkdir -p "$out"
installer="$out/GigaAM-Transcribe-$version-macOS-arm64-Installer.pkg"
work="$(mktemp -d /tmp/gigaam.XXXXXXXX)"
export MICROMAMBA_EXE="$(command -v micromamba)"
export GIGAAM_PROFILE_DIR="$work/profile"
unset GIGAAM_MODEL_ASSETS
git archive "$revision" | tar -xf - -C "$work"
cd "$work"
bash macos.sh build
QT_QPA_PLATFORM=offscreen "$MICROMAMBA_EXE" run -p "$work/.macos-env" python -m unittest discover -s tests -v

bash package-macos.sh
mv "dist-macos/$(basename "$installer")" "$installer"
pkgutil --expand-full "$installer" "$work/check"
component="$work/check/GigaAMTranscribe-component.pkg"
grep -q 'install-location="/Applications"' "$component/PackageInfo"
app="$component/Payload/GigaAM Transcribe.app"
codesign --verify --deep --strict --verbose=2 "$app"
bin="$app/Contents/MacOS/GigaAMTranscribe"
[[ "$(lipo -archs "$bin")" == arm64 ]]
[[ "$(plutil -extract CFBundleShortVersionString raw "$app/Contents/Info.plist")" == "$version" ]]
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
shasum -a 256 "$installer"
