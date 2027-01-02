"""Multimodal attachment helpers: audio transcription & document text extraction."""

import io
import os
import threading
import time

import httpx

from utils.logger import logger

_ORIGINAL_HTTPX_POST = httpx.post
_client_lock = threading.Lock()
_client: httpx.Client | None = None


def _get_client() -> httpx.Client:
    global _client
    if _client is None or _client.is_closed:
        with _client_lock:
            if _client is None or _client.is_closed:
                _client = httpx.Client(
                    limits=httpx.Limits(max_keepalive_connections=5, max_connections=10),
                )
    return _client


def close_client() -> None:
    global _client
    with _client_lock:
        if _client is not None and not _client.is_closed:
            _client.close()
        _client = None

MAX_DOC_CHARS = 12000

TEXT_EXTENSIONS = frozenset({
    ".txt", ".md", ".markdown", ".py", ".js", ".ts", ".tsx", ".jsx",
    ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".csv", ".tsv",
    ".log", ".html", ".htm", ".xml", ".css", ".sql", ".sh", ".bash",
    ".go", ".rs", ".java", ".kt", ".c", ".cpp", ".h", ".hpp", ".rb", ".php",
})

AUDIO_EXTENSIONS = frozenset({
    ".ogg", ".oga", ".opus", ".mp3", ".wav", ".m4a", ".flac",
})

VIDEO_EXTENSIONS = frozenset({
    ".mp4", ".mov", ".m4v", ".mkv", ".avi", ".3gp", ".webm",
})


def classify_attachment(filename: str, content_type: str | None = None) -> str:
    """Classify an attachment as 'image', 'video', 'audio', 'document', or 'other'."""
    ct = (content_type or "").lower().split(";")[0].strip()
    ext = os.path.splitext((filename or "").lower())[1]

    if ct.startswith("image/") or ext in {".png", ".jpg", ".jpeg", ".webp", ".gif"}:
        return "image"
    if ct.startswith("video/"):
        return "video"
    if ct.startswith("audio/"):
        return "audio"
    if ext in VIDEO_EXTENSIONS:
        return "video"
    if ext in AUDIO_EXTENSIONS:
        return "audio"
    if ct.startswith("text/") or ct in {"application/json", "application/pdf", "application/xml"}:
        return "document"
    if ext in TEXT_EXTENSIONS or ext == ".pdf":
        return "document"
    return "other"


_TRANSCRIBE_RETRY_DELAY_S = 1.5
_RETRYABLE_STATUSES = frozenset({502, 503, 504})


def transcribe_audio(audio_bytes: bytes, filename: str = "voice.ogg") -> str | None:
    """Transcribe an audio clip via an OpenAI-compatible ``/audio/transcriptions`` endpoint."""
    base_url = (
        os.environ.get("AUDIO_BASE_URL")
        or os.environ.get("LLM_BASE_URL")
        or "http://localhost:11434/v1"
    ).rstrip("/")
    api_key = (
        os.environ.get("AUDIO_API_KEY")
        or os.environ.get("LLM_API_KEY")
        or "ollama"
    )
    model = os.environ.get("AUDIO_MODEL") or "whisper-1"
    poster = _get_client().post if httpx.post is _ORIGINAL_HTTPX_POST else httpx.post
    for attempt in range(2):
        try:
            resp = poster(
                f"{base_url}/audio/transcriptions",
                data={"model": model},
                files={"file": (filename or "voice.ogg", audio_bytes)},
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=60,
            )
            if resp.status_code in _RETRYABLE_STATUSES and attempt == 0:
                logger.info("Audio transcription HTTP %s; retrying once", resp.status_code)
                time.sleep(_TRANSCRIBE_RETRY_DELAY_S)
                continue
            resp.raise_for_status()
            payload = resp.json()
            text = (payload.get("text") or "").strip()
            return text or None
        except (httpx.ConnectError, httpx.RemoteProtocolError) as exc:
            if attempt == 0:
                logger.info("Audio transcription transport error (%s); retrying once", exc)
                time.sleep(_TRANSCRIBE_RETRY_DELAY_S)
                continue
            logger.warning("Audio transcription failed: %s", exc)
            return None
        except Exception as exc:  # noqa: BLE001
            logger.warning("Audio transcription failed: %s", exc)
            return None
    return None


def extract_document_text(file_bytes: bytes, filename: str = "file.txt") -> str | None:
    """Extract UTF-8 text from plain text/code files or PDFs (when ``pypdf`` is available)."""
    if not file_bytes:
        return None
    ext = os.path.splitext((filename or "").lower())[1]

    if ext == ".pdf":
        try:
            from pypdf import PdfReader  # type: ignore
            reader = PdfReader(io.BytesIO(file_bytes))
            pages = [p.extract_text() or "" for p in reader.pages[:20]]
            text = "\n".join(pages).strip()
            return text[:MAX_DOC_CHARS] if text else None
        except ImportError:
            logger.info("pypdf not installed; cannot extract PDF %s", filename)
            return None
        except Exception as exc:  # noqa: BLE001
            logger.warning("PDF extraction failed for %s: %s", filename, exc)
            return None

    try:
        text = file_bytes.decode("utf-8", errors="replace").strip()
    except Exception:  # noqa: BLE001
        return None
    if not text:
        return None
    if len(text) > MAX_DOC_CHARS:
        return text[:MAX_DOC_CHARS] + "\n…(dipotong)"
    return text
