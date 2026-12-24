"""Safe diagnostics between the speech subprocesses and their parent."""

import re
import subprocess
import struct
import sys


BATCH_HEADER = struct.Struct("!BI")
BATCH_AUDIO, BATCH_ERROR, BATCH_ITEM_ERROR = 0, 1, 2


class SpeechEngineError(ValueError):
    """The configured voice engine failed. Stop the remaining batch."""


class AudioTooLong(ValueError):
    """This particular pronunciation exceeds the supported duration."""


class NoSpeech(ValueError):
    """The requested text produced no speakable phonemes."""


def run_worker(main):
    try:
        main()
    except Exception as exc:
        # Deliberately omit library error messages, tracebacks and spoken text.
        sys.stdout.buffer.write(b"VOCAB_SPEECH_ERROR:" + type(exc).__name__.encode("ascii", errors="replace"))
        raise SystemExit(1) from None


def worker_type_error(provider, kind):
    match = re.fullmatch(rb"[A-Za-z_][A-Za-z0-9_]{0,63}", kind)
    name = match[0].decode("ascii") if match else "CalledProcessError"
    if name == "AudioTooLong":
        return AudioTooLong("Generated audio exceeds 30 seconds. Use a shorter spoken phrase.")
    if name == "NoSpeech":
        return NoSpeech("This text produced no speech. Enter a spoken word or phrase.")
    return SpeechEngineError(f"{provider} worker failed ({name}).")


def worker_error(provider, error):
    if isinstance(error, subprocess.TimeoutExpired):
        return SpeechEngineError(f"{provider} worker timed out (TimeoutExpired).")
    kind = type(error).__name__
    if isinstance(error, subprocess.CalledProcessError) and isinstance(error.output, bytes):
        match = re.fullmatch(rb"VOCAB_SPEECH_ERROR:([A-Za-z_][A-Za-z0-9_]{0,63})", error.output)
        if match:
            return worker_type_error(provider, match[1])
    return SpeechEngineError(f"{provider} worker failed ({kind}).")
