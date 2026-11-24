"""Safe discovery and execution of the repository's optional whisper.cpp runtime."""
import os
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from core.clip_video import ClipError, media_duration, probe_media

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BIN = ROOT / "tools" / "whisper.cpp-b5454" / "Release" / "whisper-cli.exe"
DEFAULT_MODEL = ROOT / "models" / "ggml-base.bin"
SUPPORTED_LANGUAGES = {"auto", "en", "es", "fr", "de", "it", "pt", "nl", "ja", "ko", "zh", "ru"}

class TranscriptionUnavailable(ClipError): pass

def _configured(env, value):
    return Path(value).expanduser() if value else None

def resolve_executable(explicit=None, env=None):
    env = os.environ if env is None else env
    configured = _configured(env, explicit or env.get("WHISPER_CPP_BIN"))
    if configured is not None:
        if not configured.is_file(): raise TranscriptionUnavailable(f"Configured Whisper executable does not exist: {configured}")
        return configured.resolve(), "explicit"
    if DEFAULT_BIN.is_file(): return DEFAULT_BIN.resolve(), "repository"
    for name in ("whisper-cli", "whisper-cli.exe", "whisper-cpp", "whisper-cpp.exe"):
        found = shutil.which(name)
        if found: return Path(found).resolve(), "PATH"
    raise TranscriptionUnavailable("Whisper executable unavailable; configure WHISPER_CPP_BIN or provide the repository-local runtime")

def resolve_model(explicit=None, env=None):
    env = os.environ if env is None else env
    configured = _configured(env, explicit or env.get("WHISPER_CPP_MODEL"))
    candidate = configured if configured is not None else DEFAULT_MODEL
    source = "explicit" if configured is not None else "repository"
    if candidate.name.endswith(".part"): raise TranscriptionUnavailable(f"Whisper model artifact is incomplete: {candidate}")
    if not candidate.is_file(): raise TranscriptionUnavailable(f"Whisper model does not exist: {candidate}")
    return candidate.resolve(), source

def _run(command, timeout=15, cwd=None):
    try: return subprocess.run(command, capture_output=True, text=True, check=False, timeout=timeout, cwd=cwd)
    except subprocess.TimeoutExpired as exc: raise TranscriptionUnavailable(f"Whisper process timed out after {timeout}s") from exc
    except OSError as exc: raise TranscriptionUnavailable(f"Could not execute Whisper: {exc}") from exc

def validate_runtime(executable):
    result = _run([str(executable), "--version"], timeout=5, cwd=str(executable.parent))
    if result.returncode != 0: raise TranscriptionUnavailable(result.stderr.strip() or "Whisper executable failed runtime validation")
    help_result = _run([str(executable), "--help"], timeout=5, cwd=str(executable.parent))
    help_text = (help_result.stdout or "") + (help_result.stderr or "")
    if help_result.returncode != 0 or "-oj" not in help_text or "-of" not in help_text:
        raise TranscriptionUnavailable("Whisper executable does not support the required JSON output arguments")
    return {"validated": True, "version": (result.stdout or result.stderr).strip().splitlines()[0] if (result.stdout or result.stderr) else "unknown"}

def readiness(env=None):
    env = os.environ if env is None else env; result = {"ffmpeg": bool(shutil.which("ffmpeg")), "ffprobe": bool(shutil.which("ffprobe")), "whisper_executable": False, "model": False, "configuration": {}, "runtime_validated": False, "language": env.get("WHISPER_CPP_LANGUAGE", "auto"), "reason": None}
    try:
        executable, exec_source = resolve_executable(env=env); model, model_source = resolve_model(env=env); result["configuration"] = {"executable_source": exec_source, "model_source": model_source, "executable": str(executable), "model": str(model)}; result["whisper_executable"] = True; result["model"] = True; result["runtime_validated"] = bool(validate_runtime(executable));
    except TranscriptionUnavailable as exc: result["reason"] = str(exc)
    if not result["ffmpeg"] or not result["ffprobe"]: result["reason"] = result["reason"] or "FFmpeg and FFprobe are required"
    return result

def transcribe(input_path, work_dir, executable=None, model_path=None, language="auto", timeout=120):
    input_path = Path(input_path).resolve(); metadata = probe_media(input_path)
    if not any(stream.get("codec_type") == "audio" for stream in metadata.get("streams", [])): raise TranscriptionUnavailable("Selected media has no audio stream")
    if language not in SUPPORTED_LANGUAGES: raise TranscriptionUnavailable(f"Unsupported transcription language: {language}")
    executable, exec_source = resolve_executable(executable); model, model_source = resolve_model(model_path); validate_runtime(executable)
    work_dir = Path(work_dir).resolve(); work_dir.mkdir(parents=True, exist_ok=True); audio = work_dir / "audio.wav"; base = work_dir / "transcript"
    ffmpeg = _run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(input_path), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(audio)], timeout=30)
    if ffmpeg.returncode: raise TranscriptionUnavailable(f"FFmpeg audio preparation failed: {ffmpeg.stderr.strip()}")
    command = [str(executable), "-m", str(model), "-f", str(audio), "-oj", "-of", str(base), "-np", "-l", language]
    result = _run(command, timeout=timeout, cwd=str(executable.parent))
    if result.returncode: raise TranscriptionUnavailable(result.stderr.strip() or "Whisper transcription failed")
    output = base.with_suffix(".json")
    if not output.is_file(): raise TranscriptionUnavailable("Whisper completed without producing JSON output")
    from core.semantic_highlights import load_transcript
    transcript = load_transcript(output, media_duration(metadata)); transcript.update({"engine": "whisper.cpp", "model": str(model), "executable": str(executable), "language": transcript.get("language", language), "coordinate_system": "source-relative", "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "source_asset": str(input_path)})
    return transcript
