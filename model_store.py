from __future__ import annotations

import hashlib
import os
import shutil
import ssl
import sys
import tempfile
from pathlib import Path
from threading import Event
from typing import Callable
from urllib.request import Request, urlopen

import certifi


REVISION = "9fe3ebf50c9e0cce5eed60d546938632238b6a96"
MODEL_URL = f"https://huggingface.co/ai-sage/GigaAM-v4/resolve/{REVISION}"
MODEL_FILES = {
    "config.json": (2826, "05bc09964ee47e29c1e926ef01d70978e3d686d102f1ca0324067bead88682ca"),
    "e2e_tokenizer.model": (14686, "f547bcb38e071694ef1ddb25d9d40c86b4ab88cd0b16ab9fd52f27dd52c48e39"),
    "raw_tokenizer.model": (15374, "dcbe2598d1b374065091832970593a06065d498a43fbb1787de73e180d0556bc"),
    "vad_config.json": (767, "a2668614c2e0f8385115b6676c10c4cc02eb105bec4b4982582c56838c4b1141"),
    "vad.safetensors": (5378188, "fd8dfeba717992416d7f76689977c4ae9e9cc99737c1853ed625355b9f2bf692"),
    "model.safetensors": (486276070, "2c38690c38edbd9dfc2190f1a2dacdcfbea2a692078457fc145a6034c031840a"),
}
BUFFER_SIZE = 1024 * 1024
Progress = Callable[[str, int], None]


class ModelError(ValueError):
    pass


class Cancelled(Exception):
    pass


def check_cancelled(cancel: Event) -> None:
    if cancel.is_set():
        raise Cancelled


def profile_directory() -> Path | None:
    value = os.environ.get("GIGAAM_PROFILE_DIR")
    return Path(value).expanduser().resolve() if value else None


def default_model_dir() -> Path:
    if profile := profile_directory():
        return profile / "models" / REVISION[:12]
    if sys.platform == "darwin":
        local = Path.home() / "Library" / "Application Support"
    else:
        local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    return local / "GigaAM Transcribe" / "models" / REVISION[:12]


def model_files_present(folder: Path) -> bool:
    try:
        return all((folder / name).stat().st_size == size for name, (size, _) in MODEL_FILES.items())
    except OSError:
        return False


def matches(path: Path, size: int, checksum: str, cancel: Event) -> bool:
    if not path.is_file() or path.stat().st_size != size:
        return False
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(BUFFER_SIZE):
            check_cancelled(cancel)
            digest.update(chunk)
    return digest.hexdigest() == checksum


def verify_model(folder: Path, cancel: Event) -> None:
    for name, (size, checksum) in MODEL_FILES.items():
        check_cancelled(cancel)
        if not matches(folder / name, size, checksum, cancel):
            raise ModelError(f"Файл модели отсутствует или повреждён: {name}. Установите модель заново или импортируйте её из папки.")


def install_model(
    folder: Path, source: Path | None, cancel: Event, progress: Progress
) -> None:
    bundled = Path(__file__).resolve().parent / 'model-assets'
    if source is None and model_files_present(bundled):
        source = bundled
    total = sum(size for size, _ in MODEL_FILES.values())
    label = "Импорт модели…" if source else "Загрузка модели…"
    done = 0
    folder.mkdir(parents=True, exist_ok=True)
    if source and not model_files_present(source):
        raise ValueError("В папке нет полного комплекта файлов GigaAM-v4 RNN-T нужной версии.")
    tls = ssl.create_default_context(cafile=certifi.where()) if source is None else None

    with tempfile.TemporaryDirectory(prefix="model-", dir=folder.parent) as temp:
        staging = Path(temp)
        for name, (size, checksum) in MODEL_FILES.items():
            check_cancelled(cancel)
            if matches(folder / name, size, checksum, cancel):
                done += size
                progress(label, round(done * 100 / total))
                continue
            if shutil.disk_usage(folder).free < size:
                raise OSError("На диске недостаточно места для загрузки модели.")
            digest = hashlib.sha256()
            copied = 0
            request = Request(f"{MODEL_URL}/{name}", headers={"User-Agent": "GigaAM-Transcribe/2.2.2"})
            incoming = (source / name).open("rb") if source else urlopen(request, timeout=20, context=tls)
            with incoming, (staging / name).open("wb") as output:
                while chunk := incoming.read(BUFFER_SIZE):
                    check_cancelled(cancel)
                    copied += len(chunk)
                    if copied > size:
                        raise ValueError(f"Неожиданный размер файла модели: {name}.")
                    output.write(chunk)
                    digest.update(chunk)
                    progress(label, round((done + copied) * 100 / total))
            if copied != size or digest.hexdigest() != checksum:
                raise ValueError(f"Проверка целостности файла модели не пройдена: {name}.")
            check_cancelled(cancel)
            os.replace(staging / name, folder / name)
            done += size
    progress("Модель установлена", 100)
