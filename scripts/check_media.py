"""Local media verification on synthetic data, without connecting to an API server."""
from __future__ import annotations

import io
import os
import tempfile
from pathlib import Path

from dynamism.config import Settings
from dynamism.services.speech.service import synthesize
from dynamism.services.understanding import asr, diarization


def main() -> None:
    import wave

    settings = Settings(_env_file=None)
    for lang, text in (
        ("hi", "यह एक परीक्षण है।"),
        ("ta", "இது ஒரு சோதனை."),
        ("en", "The north region delivered one hundred and twenty units in March."),
    ):
        audio = synthesize(text, language=lang)
        with wave.open(io.BytesIO(audio)) as w:
            seconds = w.getnframes() / w.getframerate()
            if seconds < 0.2 or not any(w.readframes(w.getnframes())):
                raise RuntimeError(f"Invalid {lang} speech")
        print(f"{lang} WAV {seconds:.2f} seconds", flush=True)
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "spoken.wav"
        path.write_bytes(audio)
        samples = diarization._decode(path, 60)
        turns = diarization._load(settings).process(samples).sort_by_start_time()
        if not turns:
            raise RuntimeError("No speaker turns from synthetic recording")
        segments, _ = asr._load(settings).transcribe(str(path), language="en")
        transcript = " ".join(segment.text for segment in segments)
        if "north" not in transcript.lower() or "units" not in transcript.lower():
            raise RuntimeError("Whisper transcript did not preserve the synthetic source")
        print(f"{len(turns)} speaker turns. Transcription: {transcript}")


if __name__ == "__main__":
    os.environ["HF_HUB_OFFLINE"] = "1"
    main()
