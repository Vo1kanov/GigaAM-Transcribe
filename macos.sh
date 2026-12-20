#!/bin/bash
set -euo pipefail

if [[ "$(uname -s)" != Darwin ]]; then
    echo "Этот скрипт нужно запускать на Mac." >&2
    exit 1
fi

mode="${1:-run}"
case "$mode" in
    run|build) ;;
    *) echo "Использование: bash macos.sh [run|build]" >&2; exit 2 ;;
esac

cd -- "$(dirname -- "$0")"
project_dir="$PWD"
prefix="$project_dir/.macos-env"
if [[ -n "${MICROMAMBA_EXE:-}" ]]; then
    conda_bin="$MICROMAMBA_EXE"
    creator=("$conda_bin" create)
    runner=("$conda_bin" run --prefix "$prefix")
else
    conda_bin="${CONDA_EXE:-}"
    if [[ -z "$conda_bin" ]]; then
        conda_bin="$(command -v conda || true)"
    fi
    if [[ -z "$conda_bin" ]]; then
        for candidate in "$HOME/miniforge3/bin/conda" /opt/miniforge3/bin/conda /usr/local/miniforge3/bin/conda; do
            if [[ -x "$candidate" ]]; then
                conda_bin="$candidate"
                break
            fi
        done
    fi
    if [[ -z "$conda_bin" ]]; then
        echo "Установите Miniforge для процессора вашего Mac и заново откройте Терминал." >&2
        exit 1
    fi
    creator=("$conda_bin" env create)
    runner=("$conda_bin" run --no-capture-output --prefix "$prefix")
fi

if [[ ! -f "$prefix/conda-meta/history" ]]; then
    "${creator[@]}" --yes --prefix "$prefix" --file environment-macos.yml
elif ! "${runner[@]}" python -c "import docx, PySide6; assert PySide6.__version__ == '6.12.1'" >/dev/null 2>&1; then
    "$conda_bin" install --yes --prefix "$prefix" --override-channels -c conda-forge \
        'python-docx=1.2.*' 'pyside6=6.12.1' 'qt6-main=6.12.1'
fi

expected_arch="$(uname -m)"
if [[ "$(sysctl -n sysctl.proc_translated 2>/dev/null || true)" == 1 ]]; then
    expected_arch=arm64
fi
python_arch="$("${runner[@]}" python -c 'import platform; print(platform.machine())')"
if [[ "$python_arch" != "$expected_arch" ]]; then
    echo "Архитектура Python ($python_arch) не совпадает с архитектурой Mac ($expected_arch)." >&2
    exit 1
fi

if [[ "$mode" == run ]]; then
    exec "${runner[@]}" python app.py
fi

"${runner[@]}" python -m PyInstaller --noconfirm --distpath "$project_dir/dist-macos" \
    --workpath "$project_dir/build-macos" GigaAMTranscribe-macos.spec
bundle="$project_dir/dist-macos/GigaAM Transcribe.app"
for tool in ffmpeg ffprobe; do
    env -u DYLD_LIBRARY_PATH -u DYLD_FALLBACK_LIBRARY_PATH PATH=/usr/bin:/bin \
        "$bundle/Contents/Frameworks/ffmpeg/$tool" -version > /dev/null
done
codesign --verify --deep --strict "$bundle"
printf 'Приложение собрано. FFmpeg и FFprobe запускаются. Подпись пакета проверена.\n%s\n' "$bundle"
