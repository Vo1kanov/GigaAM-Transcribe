from __future__ import annotations

import argparse
import logging
from logging.handlers import RotatingFileHandler
import sys
from pathlib import Path
from threading import Event

from model_store import default_model_dir
from transcription import Transcriber
from records import FORMATS, TEXT_FORMATS, export_file
from model_store import install_model


def main() -> int:
    parser = argparse.ArgumentParser(description="GigaAM Transcribe")
    parser.add_argument("--transcribe", type=Path, help="Audio file to recognize")
    parser.add_argument("--output", type=Path, action="append",
                        help="Output file (" + ", ".join(FORMATS) + "). Can be repeated.")
    parser.add_argument("--no-timecodes", action="store_true", help="Omit timecodes in TXT, DOCX and MD")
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
        formats = [target.suffix[1:].upper() for target in args.output]
        if not all(fmt in FORMATS for fmt in formats):
            parser.error("supported output formats: " + ", ".join(FORMATS))
        if args.no_timecodes and not any(fmt in TEXT_FORMATS for fmt in formats):
            parser.error("SRT, VTT and CSV require timecodes")
        paths = {path.resolve() for path in args.output}
        if len(paths) != len(args.output) or args.transcribe.resolve() in paths:
            parser.error("input and output paths must be different")
        try:
            words = Transcriber(args.model_dir).recognize(
                args.transcribe.resolve(), Event(), lambda *_: None,
                track=args.audio_track - 1, return_words=True,
            )
            if not words:
                logging.info("No speech detected. Output skipped.")
                return 2
            for path in args.output:
                export_file(path, args.transcribe.name, words, include_timecodes=not args.no_timecodes)
        except Exception:
            logging.exception("Transcription failed")
            return 1
        return 0

    from window import run_window

    return run_window(args.model_dir)


if __name__ == "__main__":
    sys.exit(main())
