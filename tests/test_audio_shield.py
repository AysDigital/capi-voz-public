from __future__ import annotations

import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import soundfile as sf
from fastapi import HTTPException

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
import app as audio_app


def make_wave_bytes(sample_rate: int = 16_000, duration: float = 0.5) -> bytes:
    t = np.arange(round(sample_rate * duration), dtype=np.float32) / sample_rate
    signal = 0.25 * np.sin(2 * np.pi * 440 * t) + 0.08 * np.sin(2 * np.pi * 880 * t)
    buffer = io.BytesIO()
    sf.write(buffer, signal, sample_rate, format="WAV", subtype="PCM_16")
    return buffer.getvalue()


class MemoryUpload:
    def __init__(self, filename: str, payload: bytes):
        self.filename = filename
        self._buffer = io.BytesIO(payload)

    async def read(self, size: int = -1) -> bytes:
        return self._buffer.read(size)

    async def close(self) -> None:
        self._buffer.close()


def make_test_mp4(path: Path) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise unittest.SkipTest("FFmpeg não está instalado.")
    command = [
        ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", "color=c=black:s=64x64:r=10:d=0.5",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=0.5",
        "-shortest", "-c:v", "mpeg4", "-c:a", "aac", str(path),
    ]
    result = subprocess.run(command, capture_output=True, check=False, timeout=30)
    if result.returncode:
        raise RuntimeError(result.stderr.decode(errors="replace"))


async def inline_to_thread(function, *args, **kwargs):
    return function(*args, **kwargs)


def run_immediate(coroutine):
    """Drive route coroutines without opening sockets in restricted test environments."""
    iterator = coroutine.__await__()
    while True:
        try:
            yielded = iterator.send(None)
        except StopIteration as completed:
            return completed.value
        if yielded is not None:
            raise RuntimeError(f"Route yielded an unexpected async operation: {yielded!r}")


class AudioShieldTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="capi-voz-test-")
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_phase_effect_preserves_each_channel_and_cancels_mono(self):
        source = self.root / "source.wav"
        output = self.root / "protected.wav"
        source.write_bytes(make_wave_bytes())
        report = audio_app.protect_phase_cancel(source, output)
        protected, sample_rate = sf.read(output, dtype="float32", always_2d=True)

        self.assertEqual(sample_rate, 16_000)
        self.assertEqual(protected.shape[1], 2)
        self.assertAlmostEqual(float(np.corrcoef(protected.T)[0, 1]), -1.0, places=6)
        self.assertGreater(float(np.std(protected[:, 0])), 0.1)
        self.assertLess(float(np.std(protected.mean(axis=1))), 1e-6)
        self.assertEqual(report["mono_cancellation_db"], -180.0)

    def test_audio_upload_process_download_and_delete(self):
        upload = MemoryUpload("sample.wav", make_wave_bytes())
        with patch.object(audio_app.asyncio, "to_thread", inline_to_thread):
            job = run_immediate(audio_app.process(file=upload, intensity=0.003, steps=12, language="", method="phase-cancel"))
            download = run_immediate(audio_app.download(job["job_id"]))
            self.assertEqual(download.media_type, "audio/wav")
            protected, rate = sf.read(download.path, dtype="float32", always_2d=True)
            self.assertEqual(rate, 16_000)
            self.assertEqual(protected.shape[1], 2)
            self.assertAlmostEqual(float(np.corrcoef(protected.T)[0, 1]), -1.0, places=6)

            deleted = run_immediate(audio_app.delete_job(job["job_id"]))
            self.assertTrue(deleted["deleted"])
            with self.assertRaises(HTTPException) as missing:
                run_immediate(audio_app.download(job["job_id"]))
            self.assertEqual(missing.exception.status_code, 404)

    def test_mp4_upload_extracts_audio_and_returns_wav(self):
        video = self.root / "fixture.mp4"
        make_test_mp4(video)
        with patch.object(audio_app.asyncio, "to_thread", inline_to_thread):
            upload = MemoryUpload("fixture.mp4", video.read_bytes())
            job = run_immediate(audio_app.process(file=upload, intensity=0.003, steps=12, language="", method="phase-cancel"))
            self.assertTrue(job["filename"].endswith("_protegido.wav"))
            download = run_immediate(audio_app.download(job["job_id"]))
            protected, rate = sf.read(download.path, dtype="float32", always_2d=True)
            self.assertEqual(rate, 44_100)
            self.assertEqual(protected.shape[1], 2)
            run_immediate(audio_app.delete_job(job["job_id"]))

    def test_rejects_unsupported_file_type(self):
        upload = MemoryUpload("sample.txt", b"not audio")
        with self.assertRaises(HTTPException) as unsupported:
            run_immediate(audio_app.process(file=upload, intensity=0.003, steps=12, language="", method="phase-cancel"))
        self.assertEqual(unsupported.exception.status_code, 415)

    def test_rejects_upload_over_size_limit(self):
        upload = MemoryUpload("sample.wav", make_wave_bytes())
        with patch.object(audio_app, "MAX_UPLOAD", 10):
            with self.assertRaises(HTTPException) as oversized:
                run_immediate(audio_app.process(file=upload, intensity=0.003, steps=12, language="", method="phase-cancel"))
        self.assertEqual(oversized.exception.status_code, 413)

    def test_rejects_audio_over_duration_limit(self):
        upload = MemoryUpload("sample.wav", make_wave_bytes(duration=0.5))
        with patch.object(audio_app, "MAX_SECONDS", 0.1), patch.object(audio_app.asyncio, "to_thread", inline_to_thread):
            with self.assertRaises(HTTPException) as too_long:
                run_immediate(audio_app.process(file=upload, intensity=0.003, steps=12, language="", method="phase-cancel"))
        self.assertEqual(too_long.exception.status_code, 413)

    def test_rejects_unknown_method(self):
        upload = MemoryUpload("sample.wav", make_wave_bytes())
        with self.assertRaises(HTTPException) as invalid:
            run_immediate(audio_app.process(file=upload, intensity=0.003, steps=12, language="", method="unknown"))
        self.assertEqual(invalid.exception.status_code, 400)


if __name__ == "__main__":
    unittest.main()
