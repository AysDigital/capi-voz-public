from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from fractions import Fraction

import numpy as np
import soundfile as sf
import torch
import whisper
from scipy.signal import resample_poly
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse

ROOT = Path(__file__).resolve().parent
CACHE_ROOT = Path(os.environ.get("CAPI_VOZ_CACHE_DIR") or os.environ.get("VOXSHIELD_CACHE_DIR") or ROOT / ".cache").expanduser()
MODEL_CACHE = CACHE_ROOT / "whisper-cache"
MAX_UPLOAD = 100 * 1024 * 1024
MAX_SECONDS = 180
ALLOWED = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".webm", ".mp4", ".mov", ".mkv", ".avi"}
JOBS: dict[str, dict] = {}
MODEL = None
MODEL_LOCK = asyncio.Lock()

@asynccontextmanager
async def lifespan(_app):
    now = time.time()
    for old in Path(tempfile.gettempdir()).glob("audioshield-*"):
        try:
            if now - old.stat().st_mtime > 24 * 60 * 60:
                shutil.rmtree(old, ignore_errors=True)
        except OSError:
            pass
    janitor = asyncio.create_task(clean_expired_jobs())
    yield
    janitor.cancel()
    for job in JOBS.values():
        shutil.rmtree(job["dir"], ignore_errors=True)
    JOBS.clear()


app = FastAPI(title="Capi Voz", docs_url=None, redoc_url=None, lifespan=lifespan)


def ffmpeg_path() -> str:
    found = shutil.which("ffmpeg")
    if not found:
        raise RuntimeError("FFmpeg não foi encontrado. Instale o FFmpeg e reinicie o servidor.")
    return found


async def load_model():
    global MODEL
    async with MODEL_LOCK:
        if MODEL is None:
            device = "cuda" if torch.cuda.is_available() else "cpu"
            MODEL_CACHE.mkdir(parents=True, exist_ok=True)
            MODEL = await asyncio.to_thread(whisper.load_model, "base", device=device, download_root=str(MODEL_CACHE))
    return MODEL


async def clean_expired_jobs():
    while True:
        await asyncio.sleep(900)
        cutoff = time.time() - 24 * 60 * 60
        for job_id, job in list(JOBS.items()):
            if job.get("created", 0) < cutoff:
                shutil.rmtree(job["dir"], ignore_errors=True)
                JOBS.pop(job_id, None)


def convert_audio(source: Path, model_dest: Path, source_dest: Path, make_model_input: bool = True) -> None:
    ffmpeg = ffmpeg_path()
    model_cmd = [ffmpeg, "-nostdin", "-v", "error", "-i", str(source), "-map", "0:a:0", "-ac", "1", "-ar", "16000", "-f", "wav", "-y", str(model_dest)]
    source_cmd = [ffmpeg, "-nostdin", "-v", "error", "-i", str(source), "-map", "0:a:0", "-c:a", "pcm_f32le", "-f", "wav", "-y", str(source_dest)]
    result = subprocess.run(model_cmd, capture_output=True, timeout=120, check=False) if make_model_input else None
    source_result = subprocess.run(source_cmd, capture_output=True, timeout=120, check=False)
    if (result is not None and result.returncode) or source_result.returncode:
        raise ValueError("Não consegui ler o áudio. Confira se o arquivo não está corrompido.")


def adversarial_chunk(model, audio: np.ndarray, epsilon: float, steps: int, language: str | None):
    """Untargeted, transcript-conditioned PGD against Whisper's differentiable decoder."""
    device = next(model.parameters()).device
    original = torch.from_numpy(audio.astype(np.float32)).to(device)
    with torch.no_grad():
        detected = model.transcribe(audio, language=language, fp16=False, verbose=False)
    lang = language or detected.get("language") or "en"
    tokenizer = whisper.tokenizer.get_tokenizer(model.is_multilingual, language=lang, task="transcribe")
    transcript = re.sub(r"<\|[^|]+\|>", "", detected.get("text", "")).strip()
    text_ids = tokenizer.encode(transcript, allowed_special="all")
    if len(text_ids) < 2:
        return original, transcript

    # Whisper operates on 30-second windows. Keep optimization local to each window.
    prefix = list(tokenizer.sot_sequence)
    text_ids = text_ids[: max(1, model.dims.n_text_ctx - len(prefix))]
    decoder_in = torch.tensor([prefix + text_ids[:-1]], device=device, dtype=torch.long)
    targets = torch.tensor([text_ids], device=device, dtype=torch.long)
    delta = torch.zeros_like(original, requires_grad=True)
    step_size = epsilon * 0.22
    for _ in range(steps):
        perturbed = (original + delta).clamp(-1, 1)
        mel_p = whisper.log_mel_spectrogram(whisper.pad_or_trim(perturbed), n_mels=model.dims.n_mels).to(device)
        encoded = model.encoder(mel_p.unsqueeze(0))
        logits = model.decoder(decoder_in, encoded)[:, -len(text_ids):]
        loss = torch.nn.functional.cross_entropy(logits.reshape(-1, logits.shape[-1]), targets.reshape(-1))
        grad = torch.autograd.grad(loss, delta, only_inputs=True)[0]
        with torch.no_grad():
            delta.add_(step_size * grad.sign()).clamp_(-epsilon, epsilon)
        delta.requires_grad_(True)
    with torch.no_grad():
        protected = (original + delta).clamp(-1, 1)
    return protected, transcript


def protect_file(input_path: Path, source_path: Path, output_path: Path, intensity: float, steps: int, language: str | None):
    model = MODEL
    samples, sr = sf.read(str(input_path), dtype="float32", always_2d=False)
    source_samples, source_sr = sf.read(str(source_path), dtype="float32", always_2d=True)
    # Use 30-second chunks, matching Whisper's native input window.
    chunk_size = sr * 30
    outputs, original_texts = [], []
    started = time.perf_counter()
    for offset in range(0, len(samples), chunk_size):
        chunk = samples[offset:offset + chunk_size]
        if not len(chunk):
            continue
        protected, transcript = adversarial_chunk(model, chunk, intensity, steps, language)
        outputs.append(protected.detach().cpu().numpy()[:len(chunk)])
        original_texts.append(transcript)
    if not any(text.strip() for text in original_texts):
        raise ValueError("Não encontrei fala reconhecível neste áudio. Envie um trecho que contenha voz.")
    protected_mono = np.concatenate(outputs) if outputs else samples
    delta = protected_mono - samples
    ratio = Fraction(source_sr, sr)
    expanded = resample_poly(delta, ratio.numerator, ratio.denominator).astype(np.float32)
    expanded = expanded[:len(source_samples)]
    if len(expanded) < len(source_samples):
        expanded = np.pad(expanded, (0, len(source_samples) - len(expanded)))
    protected_audio = np.clip(source_samples + expanded[:, None], -1, 1)
    sf.write(str(output_path), protected_audio, source_sr, subtype="PCM_24")
    original_rms = float(np.sqrt(np.mean(source_samples ** 2)))
    delta_rms = float(np.sqrt(np.mean((protected_audio - source_samples) ** 2)))
    snr = 99.0 if delta_rms == 0 else 20 * np.log10(max(original_rms, 1e-9) / delta_rms)
    return {"duration": len(source_samples) / source_sr, "sr": source_sr, "seconds": time.perf_counter() - started,
            "snr_db": round(float(snr), 1), "original_transcript": " ".join(original_texts)}


def protect_phase_cancel(source_path: Path, output_path: Path):
    """Reproduce the measured anti-phase stereo effect; not robust ASR protection."""
    samples, sr = sf.read(str(source_path), dtype="float32", always_2d=True)
    mono = samples.mean(axis=1)
    started = time.perf_counter()
    stereo = np.column_stack((mono, -mono))
    sf.write(str(output_path), stereo, sr, subtype="PCM_24")
    mono_mix = stereo.mean(axis=1)
    ratio = float(np.sqrt(np.mean(mono_mix ** 2)) / max(np.sqrt(np.mean(mono ** 2)), 1e-12))
    attenuation = max(-180.0, 20 * np.log10(max(ratio, 1e-9)))
    return {"duration": len(mono) / sr, "sr": sr, "seconds": time.perf_counter() - started,
            "snr_db": None, "mono_cancellation_db": round(float(attenuation), 1),
            "original_transcript": ""}


@app.get("/api/health")
async def health():
    return {"status": "ready", "engine": "Whisper PGD (experimental)", "device": "cuda" if torch.cuda.is_available() else "cpu"}


@app.post("/api/process")
async def process(file: UploadFile = File(...), intensity: float = Form(0.003), steps: int = Form(12), language: str = Form(""), method: str = Form("whisper-pgd")):
    suffix = Path(file.filename or "audio").suffix.lower()
    if suffix not in ALLOWED:
        raise HTTPException(415, "Formato não suportado. Envie WAV, MP3, M4A, AAC, FLAC, OGG, OPUS, WEBM, MP4, MOV, MKV ou AVI.")
    if not 0.0005 <= intensity <= 0.01 or not 2 <= steps <= 40:
        raise HTTPException(400, "Intensidade ou iterações fora dos limites permitidos.")
    if method not in {"whisper-pgd", "phase-cancel"}:
        raise HTTPException(400, "Método de processamento inválido.")
    job_id = uuid.uuid4().hex
    work = Path(tempfile.mkdtemp(prefix="audioshield-"))
    original = work / f"original{suffix}"
    normalized = work / "model-input.wav"
    source_audio = work / "source.wav"
    protected = work / "protegido.wav"
    try:
        size = 0
        with original.open("wb") as out:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_UPLOAD:
                    raise HTTPException(413, "O limite por arquivo é 100 MB.")
                out.write(chunk)
        await file.close()
        await asyncio.to_thread(convert_audio, original, normalized, source_audio, method != "phase-cancel")
        info = sf.info(str(normalized if method != "phase-cancel" else source_audio))
        if info.duration <= 0 or info.duration > MAX_SECONDS:
            raise HTTPException(413, "O áudio precisa ter até 3 minutos nesta versão.")
        if method == "phase-cancel":
            report = await asyncio.to_thread(protect_phase_cancel, source_audio, protected)
        else:
            model = await load_model()
            # Serialize access to the shared model and keep the HTTP loop responsive.
            async with MODEL_LOCK:
                report = await asyncio.to_thread(protect_file, normalized, source_audio, protected, intensity, steps, language or None)
        metric_label = "Atenuação estimada após downmix mono" if method == "phase-cancel" else "SNR estimada da perturbação"
        metric_value = report["mono_cancellation_db"] if method == "phase-cancel" else report["snr_db"]
        JOBS[job_id] = {"path": str(protected), "dir": str(work), "filename": f"{Path(file.filename or 'audio').stem}_protegido.wav", "report": report, "created": time.time()}
        return {"job_id": job_id, "filename": JOBS[job_id]["filename"], "duration": report["duration"],
                "processing_seconds": round(report["seconds"], 1), "snr_db": report["snr_db"],
                "signal_metric_label": metric_label, "signal_metric_value": metric_value,
                "method": method,
                "original_transcript": report["original_transcript"], "status": "processado; eficácia ainda não avaliada"}
    except HTTPException:
        shutil.rmtree(work, ignore_errors=True)
        raise
    except Exception as exc:
        shutil.rmtree(work, ignore_errors=True)
        raise HTTPException(500, str(exc) or "Falha ao processar o áudio.") from exc


@app.get("/api/download/{job_id}")
async def download(job_id: str):
    job = JOBS.get(job_id)
    if not job or not Path(job["path"]).is_file():
        raise HTTPException(404, "Arquivo de resultado não encontrado; processe novamente.")
    return FileResponse(job["path"], filename=job["filename"], media_type="audio/wav")


@app.delete("/api/jobs/{job_id}")
async def delete_job(job_id: str):
    job = JOBS.pop(job_id, None)
    if job:
        shutil.rmtree(job["dir"], ignore_errors=True)
    return {"deleted": bool(job)}


@app.get("/")
async def home():
    return FileResponse(ROOT / "static" / "index.html")

