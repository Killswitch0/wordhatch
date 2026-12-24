"""Isolated, opt-in Piper invocation. The model and its config must exist locally."""

import io
import json
import sys
import wave

from .speech_errors import run_worker


def main():
    import onnxruntime
    onnxruntime.disable_telemetry_events()
    from piper_tts import PiperVoice, SynthesisConfig

    request = json.load(sys.stdin)
    voice = PiperVoice.load(sys.argv[1], use_cuda=False)
    audio = io.BytesIO()
    config = SynthesisConfig(length_scale=1.0 / request["rate"])
    with wave.open(audio, "wb") as output:
        voice.synthesize_wav(request["text"], output, syn_config=config)
    sys.stdout.buffer.write(audio.getvalue())


if __name__ == "__main__":
    run_worker(main)
