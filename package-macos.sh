#!/bin/bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
app="$PWD/dist-macos/GigaAM Transcribe.app"
version="$(plutil -extract CFBundleShortVersionString raw "$app/Contents/Info.plist")"
architecture="$(lipo -archs "$app/Contents/MacOS/GigaAMTranscribe")"
[[ "$architecture" == arm64 ]]
codesign --verify --deep --strict "$app"
if [[ -n "$(find "$app" \( -name '*.safetensors' -o -name model-assets \) -print -quit)" ]]; then
    echo 'Установщик должен содержать приложение без весов модели.' >&2
    exit 1
fi

staging="$(mktemp -d "$PWD/dist-macos/installer.XXXXXX")"
trap 'rm -rf -- "$staging"' EXIT
mkdir -p "$staging/root" "$staging/resources"
ditto "$app" "$staging/root/GigaAM Transcribe.app"
codesign --verify --deep --strict "$staging/root/GigaAM Transcribe.app"
pkgbuild --analyze --root "$staging/root" "$staging/components.plist"
python3 - "$staging/components.plist" <<'PY'
import plistlib, sys
from pathlib import Path
path = Path(sys.argv[1])
components = plistlib.loads(path.read_bytes())
for component in components:
    if component.get('RootRelativeBundlePath') == 'GigaAM Transcribe.app':
        component['BundleIsRelocatable'] = False
        component['BundleOverwriteAction'] = 'upgrade'
        break
else:
    raise SystemExit('Application component missing')
path.write_bytes(plistlib.dumps(components))
PY
identifier=com.gigaamtranscribe.desktop.pkg
pkgbuild --root "$staging/root" --component-plist "$staging/components.plist" \
    --install-location /Applications --identifier "$identifier" --version "$version" \
    "$staging/GigaAMTranscribe-component.pkg"
cat > "$staging/distribution.xml" <<XML
<?xml version="1.0" encoding="UTF-8"?>
<installer-gui-script minSpecVersion="2">
  <title>GigaAM Transcribe $version</title>
  <welcome file="welcome.html"/>
  <conclusion file="conclusion.html"/>
  <options customize="never" require-scripts="false" hostArchitectures="arm64"/>
  <domains enable_localSystem="true" enable_currentUserHome="false" enable_anywhere="false"/>
  <choices-outline><line choice="app"/></choices-outline>
  <choice id="app" title="GigaAM Transcribe" visible="false"><pkg-ref id="$identifier"/></choice>
  <pkg-ref id="$identifier" version="$version">GigaAMTranscribe-component.pkg</pkg-ref>
</installer-gui-script>
XML
cat > "$staging/resources/welcome.html" <<'HTML'
<!doctype html><html lang="ru"><meta charset="utf-8"><style>body{font-family:-apple-system,system-ui;font-size:15px;line-height:1.55}h1{font-size:23px}</style><h1>GigaAM Transcribe</h1><p>Установка приложения для расшифровки аудио и видео на Mac с чипом Apple Silicon.</p><p>Мастер установит приложение в папку «Программы». Если предыдущая версия находится там же, она будет обновлена. Модель и история хранятся в папке данных пользователя.</p><p>Перед установкой закройте запущенную копию GigaAM Transcribe.</p></html>
HTML
cat > "$staging/resources/conclusion.html" <<'HTML'
<!doctype html><html lang="ru"><meta charset="utf-8"><style>body{font-family:-apple-system,system-ui;font-size:15px;line-height:1.55}h1{font-size:23px}</style><h1>Установка завершена</h1><p>Откройте GigaAM Transcribe из папки «Программы» или через Spotlight.</p><p>При первом запуске нажмите «Установить», чтобы скачать модель, или «Импортировать…», чтобы выбрать её папку. Если модель уже установлена, приложение найдёт её автоматически.</p></html>
HTML
out="$PWD/dist-macos/GigaAM-Transcribe-$version-macOS-arm64-Installer.pkg"
productbuild --distribution "$staging/distribution.xml" --resources "$staging/resources" --package-path "$staging" "$staging/installer.pkg"
mv "$staging/installer.pkg" "$out"
printf '%s\n' "$out"
