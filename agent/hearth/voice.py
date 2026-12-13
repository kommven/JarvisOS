# SPDX-License-Identifier: GPL-3.0
"""Optional speech. espeak-ng is the always-available voice. Piper, Whisper, and
openWakeWord are used when they are installed.
"""

from __future__ import annotations

import importlib.util
import shutil
import tempfile
from pathlib import Path

from .util import default_runner


class VoiceError(RuntimeError):
    pass


WHISPER_CANDIDATES = (
    Path("/usr/share/hearth/voice/ggml-tiny.bin"),
    Path("/var/lib/hearth/voice/ggml-tiny.bin"),
)
PIPER_CANDIDATES = (
    Path("/usr/share/hearth/voices/en_US-lessac-medium.onnx"),
    Path("/var/lib/hearth/voices/en_US-lessac-medium.onnx"),
)


class Voice:
    def status(self) -> dict:
        return {
            "tts": "piper" if self.piper_ready() else ("espeak-ng" if shutil.which("espeak-ng") else None),
            "piper": self.piper_ready(),
            "espeak": bool(shutil.which("espeak-ng")),
            "stt": self.stt_ready(),
            "wake": importlib.util.find_spec("openwakeword") is not None,
            "push_to_talk": True,
        }

    def piper_ready(self) -> bool:
        return bool(shutil.which("piper") and self._first(PIPER_CANDIDATES))

    def stt_ready(self) -> bool:
        binary = shutil.which("whisper-cli") or shutil.which("whisper-cpp")
        return bool(binary and self._first(WHISPER_CANDIDATES))

    def speak(self, text: str) -> bytes:
        text = " ".join(text.split())[:2000]
        if not text:
            raise VoiceError("There is nothing to say.")
        if self.piper_ready():
            return self._piper(text)
        if shutil.which("espeak-ng"):
            return self._espeak(text)
        raise VoiceError("No text-to-speech engine is installed.")

    def transcribe(self, wav: bytes) -> str:
        if not wav:
            raise VoiceError("The recording was empty.")
        if len(wav) > 10 * 1024 * 1024:
            raise VoiceError("The recording is larger than 10 MB.")
        binary = shutil.which("whisper-cli") or shutil.which("whisper-cpp")
        model = self._first(WHISPER_CANDIDATES)
        if not binary or model is None:
            raise VoiceError(
                "Speech-to-text is not installed yet. Run hearth-setup-runtimes, then try the microphone again."
            )
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = Path(tmp) / "in.wav"
            wav_path.write_bytes(wav)
            result = default_runner(
                [binary, "-m", str(model), "-f", str(wav_path), "-nt", "-np"],
                timeout=120,
            )
        if result.returncode != 0:
            raise VoiceError(result.stderr.strip() or "Whisper could not transcribe that recording.")
        return " ".join(result.stdout.split())

    def _espeak(self, text: str) -> bytes:
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = Path(tmp) / "out.wav"
            result = default_runner(
                ["espeak-ng", "-w", str(wav_path), "-v", "en", text],
                timeout=30,
            )
            if result.returncode != 0 or not wav_path.is_file():
                raise VoiceError(result.stderr.strip() or "espeak-ng could not speak that text.")
            return wav_path.read_bytes()

    def _piper(self, text: str) -> bytes:
        import subprocess

        model = self._first(PIPER_CANDIDATES)
        if model is None:
            raise VoiceError("The Piper voice is missing.")
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = Path(tmp) / "out.wav"
            proc = subprocess.run(
                ["piper", "--model", str(model), "--output_file", str(wav_path)],
                input=text,
                text=True,
                capture_output=True,
                timeout=60,
                check=False,
            )
            if proc.returncode != 0 or not wav_path.is_file():
                raise VoiceError(proc.stderr.strip() or "Piper could not speak that text.")
            return wav_path.read_bytes()

    def _first(self, paths: tuple[Path, ...]) -> Path | None:
        for path in paths:
            if path.is_file():
                return path
        return None
