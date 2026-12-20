from __future__ import annotations

import argparse
import logging
from logging.handlers import RotatingFileHandler
import sys
from pathlib import Path
from threading import Event

from model_store import default_model_dir
from transcription import Transcriber
from records import export_file
from model_store import install_model


def main() -> int:
    parser = argparse.ArgumentParser(description="GigaAM Transcribe")
    parser.add_argument("--transcribe", type=Path, help="Audio file to recognize")
    parser.add_argument("--output", type=Path, help="TXT, DOCX or SRT output file")
    parser.add_argument("--no-timecodes", action="store_true", help="Save plain text in TXT or DOCX")
    parser.add_argument("--audio-track", type=int, default=1, help="Audio track number, starting at 1")
    parser.add_argument("--model-dir", type=Path, default=default_model_dir())
    parser.add_argument("--install-model", action="store_true")
    args = parser.parse_args()
    log_dir = default_model_dir().parent.parent
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(log_dir / "app.log", maxBytes=1024 * 1024, backupCount=1, encoding="utf-8")
        logging.basicConfig(handlers=[handler], level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    except OSError:
        logging.basicConfig(level=logging.WARNING)

    if args.install_model:
        try:
            install_model(args.model_dir, None, Event(), lambda *_: None)
            return 0
        except Exception:
            logging.exception("Model installation failed")
            return 1
    if args.transcribe is not None:
        if args.audio_track < 1:
            parser.error("--audio-track must be positive")
        if args.output is None:
            parser.error("--transcribe requires --output")
        if args.no_timecodes and args.output.suffix.lower() == ".srt":
            parser.error("SRT requires timecodes")
        if args.transcribe.resolve() == args.output.resolve():
            parser.error("input and output must be different files")
        try:
            text = Transcriber(args.model_dir).recognize(
                args.transcribe.resolve(), Event(), lambda *_: None, subtitles=args.output.suffix.lower() == ".srt",
                track=args.audio_track - 1,
            )
            if not text.strip():
                logging.info("No speech detected. Output skipped.")
                return 2
            export_file(args.output, args.transcribe.name, text, include_timecodes=not args.no_timecodes)
        except Exception:
            logging.exception("Transcription failed")
            return 1
        return 0

    from window import run_window

    return run_window(args.model_dir)


if __name__ == "__main__":
    sys.exit(main())
