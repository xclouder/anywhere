import os


class Whisper:
    def __init__(self):
        self.model = None

    def __call__(self, pcm):
        import numpy as np
        from faster_whisper import WhisperModel

        if self.model is None:
            self.model = WhisperModel(
                os.getenv("WHISPER_MODEL", "small"), device="cpu", compute_type="int8"
            )
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
        segments, _ = self.model.transcribe(
            samples, language=os.getenv("WHISPER_LANGUAGE") or None, vad_filter=True, beam_size=3
        )
        return "".join(s.text for s in segments).strip()
