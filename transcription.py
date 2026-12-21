from __future__ import annotations

import json
import logging
import math
import os
import shutil
import subprocess
import sys
import tempfile
from time import monotonic
from pathlib import Path
from threading import Event

from records import sentence_lines
from model_store import Progress, check_cancelled, verify_model


SAMPLE_RATE = 16000
LOG = logging.getLogger(__name__)


def ffmpeg_executable(tool="ffmpeg") -> str:
    name = tool + ".exe" if os.name == "nt" else tool
    bundled = Path(__file__).resolve().parent / "ffmpeg" / name
    if bundled.is_file() and os.access(bundled, os.X_OK):
        return str(bundled)
    system = shutil.which(tool)
    if system:
        return system
    if sys.platform == "darwin":
        for folder in (Path(sys.prefix) / "bin", Path("/opt/homebrew/bin"), Path("/usr/local/bin")):
            candidate = folder / name
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
        raise FileNotFoundError("FFmpeg отсутствует. Запустите приложение через macos.sh или пересоберите приложение.")
    raise FileNotFoundError("FFmpeg отсутствует. Переустановите приложение.")


def probe_audio(source, cancel):
    check_cancelled(cancel)
    command = [
        ffmpeg_executable("ffprobe"), "-v", "error", "-protocol_whitelist", "file",
        "-select_streams", "a", "-show_entries",
        "format=duration,start_time:stream=codec_name,channels,duration,start_time:stream_tags=language,title",
        "-of", "json", str(source),
    ]
    try:
        result = subprocess.run(command, capture_output=True, timeout=20,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired as error:
        raise ValueError("Не удалось прочитать данные о дорожках за 20 секунд.") from error
    check_cancelled(cancel)
    if result.returncode:
        raise ValueError("Не удалось прочитать файл. Проверьте формат и целостность записи.")
    info = json.loads(result.stdout)
    if not info.get("streams"):
        raise ValueError("В файле нет аудиодорожки.")
    return info


def track_names(source, cancel):
    names = []
    for number, stream in enumerate(probe_audio(source, cancel)["streams"], 1):
        tags = stream.get("tags", {})
        details = [tags.get("title"), tags.get("language"), stream.get("codec_name")]
        names.append(" · ".join([str(number)] + [str(v) for v in details if v and v != "und"]))
    return names


def check_space(folder, metadata, stream):
    def seconds(value):
        try:
            number = float(value)
            return number if math.isfinite(number) else 0
        except (ValueError, TypeError):
            return 0

    offset = seconds(stream.get("start_time")) - seconds(metadata.get("start_time"))
    duration = seconds(stream.get("duration"))
    length = max(0, offset) + duration if duration > 0 else seconds(metadata.get("duration"))
    required = int(max(length, 0) * SAMPLE_RATE * 4) + 16 * 1024**2
    if shutil.disk_usage(folder).free < required:
        raise OSError(f"Недостаточно места для временного аудио. Нужно около {required / 1024**2:.0f} МБ.")


def decode_audio(source: Path, wav: Path, cancel: Event, track=0) -> None:
    info = probe_audio(source, cancel)
    if track < 0 or track >= len(info["streams"]):
        raise ValueError(f"В файле нет аудиодорожки № {track + 1}.")
    check_space(wav.parent, info.get("format", {}), info["streams"][track])
    command = [
        ffmpeg_executable(), "-hide_banner", "-nostdin", "-loglevel", "error",
        "-xerror", "-protocol_whitelist", "file", "-i", str(source), "-map", f"0:a:{track}", "-vn",
        "-af", "aresample=async=1:first_pts=0", "-ac", "1",
        "-ar", str(SAMPLE_RATE), "-c:a", "pcm_f32le", "-rf64", "auto", str(wav),
    ]
    with tempfile.TemporaryFile() as errors:
        with subprocess.Popen(
            command, stdout=subprocess.DEVNULL, stderr=errors,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ) as process:
            try:
                while process.poll() is None:
                    if cancel.wait(0.2):
                        check_cancelled(cancel)
                    if shutil.disk_usage(wav.parent).free < 8 * 1024**2:
                        raise OSError("Закончилось место для временного аудио.")
            finally:
                if process.poll() is None:
                    process.terminate()
                    process.wait()
        if process.returncode:
            errors.seek(0)
            LOG.error("FFmpeg exited with %s: %s", process.returncode, errors.read(4096).decode("utf-8", "replace"))
            raise ValueError("Не удалось прочитать аудиодорожку. Проверьте формат и целостность файла.")


class Transcriber:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.model = None
        self.vad = None

    def load_model(self, cancel: Event) -> None:
        if self.model is not None:
            return
        verify_model(self.folder, cancel)
        import torch
        from vendor.gigaam_v4 import GigaAMModel, _load_vad_from_assets

        # A modest number of threads helps these short, sequential RNNT operations.
        torch.set_num_threads(min(8, max(1, (os.cpu_count() or 2) // 2)))
        model = GigaAMModel.from_pretrained(
            str(self.folder), device="cpu", dtype=torch.float32, local_files_only=True,
        ).eval()
        check_cancelled(cancel)
        vad = _load_vad_from_assets(
            self.folder / "vad.safetensors", self.folder / "vad_config.json", torch.device("cpu"),
        )
        check_cancelled(cancel)
        self.model = model.model
        self.vad = vad

    def recognize(self, source: Path, cancel: Event, progress: Progress, subtitles=False, track=0,
                  *, return_words=False, remaining=None):
        """Decode once. Exports can group the same word timings in different ways."""
        progress("Подготовка аудио…", -1)
        with tempfile.TemporaryDirectory(prefix="gigaam-") as temp:
            wav = Path(temp) / "audio.wav"
            decode_audio(source, wav, cancel, track)
            import soundfile as sf

            with sf.SoundFile(wav) as audio:
                if audio.frames < SAMPLE_RATE * 0.1:
                    return ""
                progress("Загрузка модели в память…", -1)
                self.load_model(cancel)
                boundaries = self.find_speech(audio, cancel, progress)
                words = self.decode_segments(audio, boundaries, cancel, progress, remaining)
                return words if return_words else sentence_lines(words, subtitles=subtitles)

    def find_speech(self, audio, cancel, progress):
        import torch
        from vendor.gigaam_v4 import speech_boundaries

        # The VAD processes ten-second windows. Carry the last FFT overlap into
        # each read so a block boundary neither drops a frame nor splits a word.
        batch = 12
        block = round(batch * self.vad.cfg.vad.window_sec * SAMPLE_RATE)
        overlap = self.vad.preprocessor.n_fft - self.vad.preprocessor.hop_length
        probabilities = []
        for pos in range(0, audio.frames, block):
            check_cancelled(cancel)
            progress("Поиск участков речи…", int(30 * pos / audio.frames))
            audio.seek(pos)
            samples = torch.from_numpy(audio.read(block + overlap, dtype="float32"))
            probabilities.append(self.vad.speech_probs(samples, batch_size=batch))
        check_cancelled(cancel)
        duration = audio.frames / SAMPLE_RATE
        boundaries = speech_boundaries(torch.cat(probabilities).numpy(), self.vad.step_sec, duration)
        if boundaries and duration <= 30:
            return [(0.0, duration)]
        return boundaries

    def decode_segments(self, audio, boundaries, cancel, progress, remaining=None):
        import torch

        result = []
        # VAD skips silence. Use the actual amount of speech decoded, not the
        # progress bar (which also includes model loading and silence detection).
        total = sum(end - start for start, end in boundaries)
        processed = 0.0
        started = monotonic()
        with torch.inference_mode():
            for index, (offset, limit) in enumerate(boundaries, 1):
                check_cancelled(cancel)
                if remaining is not None and processed > 0:
                    remaining((monotonic() - started) * (total - processed) / processed)
                percent = int(70 * processed / total) if total else 0
                progress(f"Фрагмент {index} из {len(boundaries)}", 30 + percent)
                start = round(offset * SAMPLE_RATE)
                audio.seek(start)
                segment = torch.from_numpy(audio.read(round(limit * SAMPLE_RATE) - start, dtype="float32"))
                length = torch.tensor([segment.numel()], dtype=torch.long)
                encoded, encoded_length = self.model.forward(segment.unsqueeze(0), length)
                decoded = self.model._decode_head(
                    self.model.heads["e2e"], self.model.decodings["e2e"], encoded, encoded_length, length, True,
                )
                text, words = decoded[0]
                if words:
                    result.extend((min(limit, offset + w.start), min(limit, offset + w.end), w.text) for w in words)
                elif text.strip():
                    result.append((offset, limit, text.strip()))
                processed += limit - offset
        check_cancelled(cancel)
        progress("Готово", 100)
        return result
