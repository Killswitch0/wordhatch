"""Isolated CPU speech generation with explicitly provisioned Kokoro files."""

from array import array
import io
import json
import math
import os
import sys
import wave

from .speech_errors import run_worker, AudioTooLong, NoSpeech, BATCH_HEADER, BATCH_AUDIO, BATCH_ERROR, BATCH_ITEM_ERROR


def load_model():
    os.environ["ONNX_PROVIDER"] = "CPUExecutionProvider"
    import onnxruntime
    onnxruntime.disable_telemetry_events()
    from kokoro_onnx import Kokoro

    return Kokoro(sys.argv[1], sys.argv[2])


def count_ticks(audio, sample_rate, start):
    """Short bursts above 2.5 kHz that stand alone in the last sound of a word, as a click or a creak does."""
    import numpy as np

    spectrum = np.fft.rfft(np.asarray(audio, dtype=np.float64))
    spectrum[np.fft.rfftfreq(len(audio), 1 / sample_rate) < 2500] = 0
    size = sample_rate // 500
    high = np.fft.irfft(spectrum, len(audio))
    level = 20 * np.log10(np.sqrt((high[:len(high) // size * size].reshape(-1, size) ** 2).mean(axis=1)) + 1e-7)
    return sum(bool(level[at] >= -62 and level[at] >= max(level[at - 1], level[at + 1])
                    and level[at] - max(level[at - 7:at - 1].min(), level[at + 2:at + 8].min()) >= 9)
               for at in range(max(8, int(start * 500) + 1), len(level) - 8))


def cleanest(model, request):
    """Say a short text at the first pace without ticks at its end, or at the pace with the fewest."""
    best = None
    for rate in request["rates"]:
        audio, sample_rate, spoken = model.create_timed(
            request["text"], voice=request["voice"], speed=rate, lang="en-us",
            sentence_pause=request["sentence_pause"], clause_pause=request["clause_pause"])
        checked = len(request["rates"]) > 1 and spoken
        ticks = count_ticks(audio, sample_rate, spoken[-1].start) if checked else 0
        if best is None or ticks < best[0]:
            best = ticks, audio, sample_rate
        if not ticks:
            break
    return best[1:]


def synthesize(model, request):
    try:
        audio, sample_rate = cleanest(model, request)
    except ValueError as exc:
        # Kokoro 0.6.1 raises this exact diagnostic for an empty phoneme sequence.
        if str(exc) == f"Nothing to synthesize, {request['text']!r} produced no phonemes":
            raise NoSpeech() from None
        raise
    if not 8000 <= sample_rate <= 48000 or len(audio) == 0:
        raise ValueError("Kokoro produced invalid audio.")
    if len(audio) > sample_rate * 30:
        raise AudioTooLong()
    if not all(math.isfinite(sample) for sample in audio):
        raise ValueError("Kokoro produced invalid audio samples.")
    peak = max(abs(float(sample)) for sample in audio)
    if peak == 0:
        raise ValueError("Kokoro produced silent audio.")
    scale = 32767 / max(1.0, peak)
    before, after = (array("h", bytes(2 * round(seconds * sample_rate))) for seconds in request["silence"])
    pcm = before + array("h", (round(float(sample) * scale) for sample in audio)) + after
    if sys.byteorder != "little":
        pcm.byteswap()
    output = io.BytesIO()
    with wave.open(output, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(sample_rate)
        target.writeframes(pcm.tobytes())
    return output.getvalue()


def write_frame(status, payload):
    sys.stdout.buffer.write(BATCH_HEADER.pack(status, len(payload)))
    sys.stdout.buffer.write(payload)
    sys.stdout.buffer.flush()


def run_batch():
    try:
        model = load_model()
        for line in sys.stdin.buffer:
            try:
                data = synthesize(model, json.loads(line))
            except (AudioTooLong, NoSpeech) as exc:
                write_frame(BATCH_ITEM_ERROR, type(exc).__name__.encode("ascii"))
            else:
                write_frame(BATCH_AUDIO, data)
    except Exception as exc:
        write_frame(BATCH_ERROR, type(exc).__name__.encode("ascii", errors="replace"))


def main():
    if sys.argv[3:] == ["--batch"]:
        run_batch()
    else:
        model = load_model()
        sys.stdout.buffer.write(synthesize(model, json.load(sys.stdin)))


if __name__ == "__main__":
    run_worker(main)
