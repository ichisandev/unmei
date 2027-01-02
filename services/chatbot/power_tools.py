"""Power tools: full YouTube Q&A, multi-query deep research, sandboxed Python, and file export."""

from concurrent.futures import ThreadPoolExecutor
import os
import random
import re
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlparse

import httpx

from utils.logger import logger
from . import llm, urlreader, websearch

# --------------------------------------------------------------------------- #
# 1. Full YouTube analysis with timestamps
# --------------------------------------------------------------------------- #

_YT_CACHE_TTL_S = 900.0
_YT_CACHE_MAX = 32
_yt_cache_lock = threading.Lock()
_yt_cache: dict[tuple, tuple[float, list[dict]]] = {}


def clear_caches() -> None:
    with _yt_cache_lock:
        _yt_cache.clear()


def _fmt_ts(seconds: float) -> str:
    sec = max(0, int(seconds))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def _fetch_youtube_segments(vid: str) -> list[dict] | None:
    """Fetch transcript snippets with start timestamps (seconds)."""
    try:
        from youtube_transcript_api import YouTubeTranscriptApi
        fetched = YouTubeTranscriptApi().fetch(vid, languages=["id", "en"])
        segments = []
        for s in fetched:
            text = (getattr(s, "text", None) or "").strip()
            start = float(getattr(s, "start", 0.0) or 0.0)
            if text:
                segments.append({"start": start, "text": text})
        return segments or None
    except Exception as exc:  # noqa: BLE001
        logger.info("YouTube segments unavailable for %s: %s", vid, exc)
        return None


def _format_segments(segments: list[dict], *, bucket_s: float = 30.0) -> str:
    """Group dense transcript snippets into readable [MM:SS] timestamped blocks."""
    lines: list[str] = []
    bucket_start: float | None = None
    buf: list[str] = []
    for seg in segments:
        st = float(seg.get("start", 0.0))
        txt = " ".join(str(seg.get("text", "")).split())
        if not txt:
            continue
        if bucket_start is None:
            bucket_start = st
            buf = [txt]
        elif (st - bucket_start) >= bucket_s or len(" ".join(buf)) >= 350:
            lines.append(f"[{_fmt_ts(bucket_start)}] {' '.join(buf)}")
            bucket_start = st
            buf = [txt]
        else:
            buf.append(txt)
    if bucket_start is not None and buf:
        lines.append(f"[{_fmt_ts(bucket_start)}] {' '.join(buf)}")
    return "\n".join(lines)


def analyze_youtube(
    url: str,
    question: str | None = None,
    *,
    llm_chat_fn=None,
    fast_model: str | None = None,
) -> str:
    """Fetch full timestamped YouTube transcript and summarize/extract answers for long videos."""
    url = (url or "").strip()
    vid = urlreader._youtube_id(url)
    if not vid:
        return f"URL '{url}' bukan tautan YouTube yang valid."

    cache_key = (vid, id(_fetch_youtube_segments))
    now = time.monotonic()
    segments = None
    with _yt_cache_lock:
        hit = _yt_cache.get(cache_key)
        if hit is not None and (now - hit[0]) < _YT_CACHE_TTL_S:
            segments = hit[1]

    if segments is None:
        segments = _fetch_youtube_segments(vid)
        if not segments:
            return f"Transkrip tidak tersedia untuk video YouTube {url} (mungkin tidak ada subtitle/CC)."
        with _yt_cache_lock:
            if len(_yt_cache) >= _YT_CACHE_MAX:
                oldest = min(_yt_cache, key=lambda k: _yt_cache[k][0])
                _yt_cache.pop(oldest, None)
            _yt_cache[cache_key] = (now, segments)

    duration = _fmt_ts(segments[-1]["start"]) if segments else "00:00"
    formatted = _format_segments(segments)

    # Short/medium videos fit directly — hand back the full timestamped transcript.
    if len(formatted) <= 6500:
        header = f"Transkrip YouTube ({vid}, durasi ~{duration}):\n"
        return header + formatted

    # Long videos: chunk into ~8000-char blocks (up to 6 chunks) and map-reduce with FAST_MODEL.
    chunk_size = 8000
    chunks: list[str] = []
    cur: list[str] = []
    cur_len = 0
    for line in formatted.splitlines():
        if cur and cur_len + len(line) + 1 > chunk_size:
            chunks.append("\n".join(cur))
            cur = [line]
            cur_len = len(line)
            if len(chunks) >= 6:
                break
        else:
            cur.append(line)
            cur_len += len(line) + 1
    if cur and len(chunks) < 6:
        chunks.append("\n".join(cur))

    chat_fn = llm_chat_fn or llm.chat
    model = fast_model or llm.FAST_MODEL
    q_clean = (question or "").strip()

    def _summarize_chunk(idx_chunk: tuple[int, str]) -> str:
        idx, text = idx_chunk
        if q_clean:
            sys_msg = (
                "Ekstrak semua informasi dari potongan transkrip video ini yang relevan dengan "
                "pertanyaan pengguna. Sertakan timestamp [MM:SS] yang akurat. Jika tidak ada yang "
                "relevan di bagian ini, jawab singkat: 'Tidak relevan'."
            )
            user_msg = f"Pertanyaan: {q_clean}\n\nPotongan #{idx + 1}:\n{text}"
        else:
            sys_msg = (
                "Ringkas poin-poin utama potongan transkrip video ini dalam 3-5 bullet singkat "
                "berbahasa Indonesia, sertakan timestamp [MM:SS] untuk tiap topik."
            )
            user_msg = f"Potongan #{idx + 1}:\n{text}"
        try:
            out = chat_fn(
                [{"role": "system", "content": sys_msg}, {"role": "user", "content": user_msg}],
                model=model,
                timeout=35,
                temperature=0.2,
            )
            if out and out.strip():
                return f"### Bagian {idx + 1}\n{out.strip()}"
        except Exception as exc:  # noqa: BLE001
            logger.info("YouTube chunk %d summarize failed: %s", idx + 1, exc)
        # Fallback: return head of chunk if LLM call fails.
        return f"### Bagian {idx + 1}\n{text[:1000]}"

    with ThreadPoolExecutor(max_workers=min(3, len(chunks))) as pool:
        notes = list(pool.map(_summarize_chunk, enumerate(chunks)))

    header = f"Analisis YouTube ({vid}, durasi ~{duration}, {len(chunks)} bagian):\n"
    return (header + "\n\n".join(notes))[:7500]


# --------------------------------------------------------------------------- #
# 2. Multi-query deep research
# --------------------------------------------------------------------------- #

def _raw_search_hits(query: str, max_results: int = 5) -> list[dict]:
    """Run websearch backends returning raw hit dicts ({title, url, body})."""
    _, hits = websearch._search_backends(query, max_results)
    if not hits:
        return []
    out = []
    for h in hits:
        url = websearch._result_url(h)
        out.append({**h, "url": url} if url and not h.get("url") else h)
    return out


def deep_research(
    topic: str,
    queries: list[str] | None = None,
    *,
    max_sources: int = 5,
) -> str:
    """Fan out multiple search queries concurrently, deduplicate URLs, fetch top sources."""
    topic = (topic or "").strip()
    raw_queries = [str(q).strip() for q in (queries or []) if str(q).strip()]
    if not raw_queries:
        if not topic:
            return "Topik riset tidak boleh kosong."
        raw_queries = [topic]
    # Deduplicate queries preserving order, cap at 4.
    seen_q: set[str] = set()
    uniq_queries: list[str] = []
    for q in raw_queries:
        k = q.lower()
        if k not in seen_q:
            seen_q.add(k)
            uniq_queries.append(q)
        if len(uniq_queries) >= 4:
            break

    max_sources = max(1, min(int(max_sources or 5), 6))

    with ThreadPoolExecutor(max_workers=min(4, len(uniq_queries))) as pool:
        per_query_hits = list(pool.map(lambda q: _raw_search_hits(q, 5), uniq_queries))

    # Deduplicate candidate results by URL.
    seen_urls: set[str] = set()
    candidates: list[dict] = []
    for hits in per_query_hits:
        for h in hits:
            u = (h.get("url") or "").strip()
            if not u or u in seen_urls:
                continue
            seen_urls.add(u)
            candidates.append(h)

    if not candidates:
        return f"Tidak menemukan hasil pencarian untuk riset '{topic or uniq_queries[0]}'."

    top = candidates[:max_sources]
    urls = [c["url"] for c in top]

    def _safe_fetch(u: str) -> str:
        try:
            text = urlreader.fetch_one(u)
            if text and not text.startswith("Tidak bisa membaca"):
                return text
        except Exception as exc:  # noqa: BLE001
            logger.info("deep_research fetch failed for %s: %s", u, exc)
        return ""

    with ThreadPoolExecutor(max_workers=min(4, len(urls))) as pool:
        pages = list(pool.map(_safe_fetch, urls))

    per_source_cap = max(800, 6500 // max(1, len(top)))
    blocks = [
        f"Riset mendalam: {topic or uniq_queries[0]} "
        f"({len(top)} sumber dari {len(uniq_queries)} kueri: {', '.join(uniq_queries)})"
    ]
    for idx, (cand, page_text) in enumerate(zip(top, pages), start=1):
        title = cand.get("title") or "(tanpa judul)"
        url = cand["url"]
        body = (page_text or cand.get("body") or "(tidak ada konten)").strip()
        if len(body) > per_source_cap:
            body = body[:per_source_cap] + "…"
        blocks.append(f"[{idx}] {title}\nURL: {url}\n{body}")

    return "\n\n".join(blocks)[:7500]


# --------------------------------------------------------------------------- #
# 3. Sandboxed Python execution (data analysis & charts)
# --------------------------------------------------------------------------- #

SANDBOX_ENABLED = os.environ.get("ENABLE_PYTHON_SANDBOX", "1").strip().lower() not in (
    "0", "false", "no",
)
_MAX_CODE_CHARS = 8000
_MAX_OUTPUT_CHARS = 4000
_MAX_IMAGE_BYTES = 4_000_000

_SANDBOX_RUNNER = r'''
import os, sys

# Enforce resource limits where available (Linux).
try:
    import resource
    resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
    resource.setrlimit(resource.RLIMIT_FSIZE, (5 * 1024 * 1024, 5 * 1024 * 1024))
except Exception:
    pass

# Block network, process-spawning, and FFI modules.
_BLOCKED = {
    "socket", "http", "urllib", "httpx", "requests", "subprocess",
    "multiprocessing", "ctypes", "shutil", "ftplib", "smtplib",
    "telnetlib", "webbrowser", "pty", "fcntl", "ssl",
}

class _BlockImports:
    def find_spec(self, fullname, path, target=None):
        root = fullname.split(".", 1)[0]
        if root in _BLOCKED:
            raise ImportError(f"Modul '{fullname}' diblokir di sandbox.")
        return None

sys.meta_path.insert(0, _BlockImports())

for _fn in ("system", "popen", "fork", "forkpty", "kill", "killpg",
            "execl", "execle", "execlp", "execlpe", "execv", "execve",
            "execvp", "execvpe", "spawnl", "spawnle", "spawnv", "spawnve"):
    if hasattr(os, _fn):
        delattr(os, _fn)

_code = open("_user_code.py", "r", encoding="utf-8").read()
exec(compile(_code, "<sandbox>", "exec"), {"__name__": "__main__"})
'''


def run_python_sandbox(code: str, *, timeout_s: float = 10.0) -> tuple[str, bytes | None]:
    """Execute Python code in an isolated temp directory with blocked network/process ops.

    Returns ``(output_text, optional_image_bytes)``. If the script saves ``output.png``
    (or another PNG/JPG file) in the working directory, its bytes are returned so the
    caller can attach it to Discord/Telegram.
    """
    if not SANDBOX_ENABLED:
        return "Sandbox Python dinonaktifkan oleh admin (ENABLE_PYTHON_SANDBOX=0).", None
    code = (code or "").strip()
    if not code:
        return "Kode Python tidak boleh kosong.", None
    if len(code) > _MAX_CODE_CHARS:
        return f"Kode terlalu panjang (maks {_MAX_CODE_CHARS} karakter).", None

    with tempfile.TemporaryDirectory(prefix="bot_py_") as tmpdir:
        runner_path = os.path.join(tmpdir, "_runner.py")
        user_path = os.path.join(tmpdir, "_user_code.py")
        with open(runner_path, "w", encoding="utf-8") as f:
            f.write(_SANDBOX_RUNNER)
        with open(user_path, "w", encoding="utf-8") as f:
            f.write(code)

        clean_env = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "HOME": tmpdir,
            "TMPDIR": tmpdir,
            "MPLCONFIGDIR": tmpdir,
            "MPLBACKEND": "Agg",
            "PYTHONIOENCODING": "utf-8",
        }

        try:
            proc = subprocess.run(
                [sys.executable, "-I", runner_path],
                cwd=tmpdir,
                env=clean_env,
                capture_output=True,
                text=True,
                timeout=timeout_s,
            )
        except subprocess.TimeoutExpired:
            return f"Eksekusi Python melebihi batas waktu ({int(timeout_s)}s).", None
        except Exception as exc:  # noqa: BLE001
            return f"Gagal menjalankan sandbox Python: {exc}", None

        # Pick up output.png (or any generated png/jpg) if present.
        image_bytes: bytes | None = None
        candidates = []
        for fname in sorted(os.listdir(tmpdir)):
            low = fname.lower()
            if low == "output.png":
                candidates.insert(0, fname)
            elif low.endswith((".png", ".jpg", ".jpeg")):
                candidates.append(fname)
        for fname in candidates:
            fpath = os.path.join(tmpdir, fname)
            try:
                size = os.path.getsize(fpath)
                if 0 < size <= _MAX_IMAGE_BYTES:
                    with open(fpath, "rb") as img_f:
                        image_bytes = img_f.read()
                    break
            except OSError:
                continue

        stdout = (proc.stdout or "").strip()
        stderr = (proc.stderr or "").strip()
        parts = []
        if stdout:
            parts.append(stdout)
        if stderr:
            parts.append(f"[stderr]\n{stderr}")
        if image_bytes:
            parts.append(f"[Gambar dihasilkan: {len(image_bytes)} bytes — akan dikirim ke chat]")
        if not parts:
            parts.append("(Selesai tanpa output)" if proc.returncode == 0 else f"(Exit code {proc.returncode})")
        elif proc.returncode != 0:
            parts.append(f"(Exit code {proc.returncode})")

        text = "\n\n".join(parts)
        if len(text) > _MAX_OUTPUT_CHARS:
            text = text[:_MAX_OUTPUT_CHARS] + "\n…(output dipotong)"
        return text, image_bytes


# --------------------------------------------------------------------------- #
# 4. File export (deliverable attachments)
# --------------------------------------------------------------------------- #

_ALLOWED_EXPORT_EXTS = frozenset({
    ".md", ".txt", ".csv", ".json", ".yaml", ".yml", ".py", ".html", ".sql", ".xml",
})
_MAX_EXPORT_BYTES = 500_000


def export_file(filename: str, content: str) -> tuple[str, dict | None]:
    """Validate and package text content as a downloadable file attachment action."""
    raw_name = os.path.basename((filename or "").strip())
    safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", raw_name).lstrip(".")
    if not safe_name:
        safe_name = "output.txt"
    stem, ext = os.path.splitext(safe_name)
    if ext.lower() not in _ALLOWED_EXPORT_EXTS:
        safe_name = f"{stem or 'output'}.txt"
    safe_name = safe_name[:80]

    text = content if isinstance(content, str) else str(content or "")
    if not text.strip():
        return "Isi file tidak boleh kosong.", None
    data = text.encode("utf-8")
    if len(data) > _MAX_EXPORT_BYTES:
        return f"File terlalu besar (maks {_MAX_EXPORT_BYTES // 1000} KB).", None

    action = {"type": "file", "filename": safe_name, "bytes": data}
    return f"File `{safe_name}` ({len(data)} bytes) siap dikirim ke chat.", action


# --------------------------------------------------------------------------- #
# 5. Server sticker matching & GIF search
# --------------------------------------------------------------------------- #

_GIF_CACHE_TTL_S = 600.0
_GIF_CACHE_MAX = 64
_gif_cache_lock = threading.Lock()
_gif_cache: dict[tuple, tuple[float, list[str]]] = {}


def match_server_sticker(query: str, stickers: list[dict]) -> dict | None:
    """Fuzzy-match ``query`` against a server's sticker metadata dicts."""
    q = (query or "").strip().lower()
    if not q or not stickers:
        return None
    q_tokens = [t for t in re.split(r"[\s_\-]+", q) if t]
    best = None
    best_score = 0
    for st in stickers:
        name = (st.get("name") or "").strip().lower()
        desc = (st.get("description") or "").strip().lower()
        emoji = (st.get("emoji") or "").strip().lower()
        hay = f"{name} {desc} {emoji}"
        score = 0
        if q == name:
            score = 100
        elif q in name:
            score = 60
        elif q in desc or (emoji and q == emoji):
            score = 40
        if q_tokens:
            score += sum(15 for tok in q_tokens if tok in hay)
        if score > best_score:
            best_score = score
            best = st
    return best if best_score > 0 else None


def _is_gif_embed_url(url: str) -> bool:
    u = (url or "").strip()
    if not u.startswith(("http://", "https://")):
        return False
    p = urlparse(u)
    host = (p.hostname or "").lower()
    path = (p.path or "").lower()
    if host.endswith("tenor.com") and ("/view/" in path or path.endswith(".gif")):
        return True
    if host.endswith("giphy.com") and ("/gifs/" in path or path.endswith(".gif")):
        return True
    if path.endswith(".gif"):
        return True
    return False


def _search_gif_tenor_api(query: str, api_key: str) -> list[str]:
    try:
        resp = httpx.get(
            "https://tenor.googleapis.com/v2/search",
            params={"q": query, "key": api_key, "limit": 6, "media_filter": "gif"},
            timeout=10,
        )
        resp.raise_for_status()
        out = []
        for item in resp.json().get("results") or []:
            u = item.get("itemurl") or ((item.get("media_formats") or {}).get("gif") or {}).get("url")
            if u and _is_gif_embed_url(u):
                out.append(u)
        return out
    except Exception as exc:  # noqa: BLE001
        logger.info("Tenor API gif search failed: %s", exc)
        return []


def _search_gif_giphy_api(query: str, api_key: str) -> list[str]:
    try:
        resp = httpx.get(
            "https://api.giphy.com/v1/gifs/search",
            params={"api_key": api_key, "q": query, "limit": 6, "rating": "pg-13"},
            timeout=10,
        )
        resp.raise_for_status()
        out = []
        for item in resp.json().get("data") or []:
            u = item.get("url") or (((item.get("images") or {}).get("original") or {}).get("url"))
            if u and _is_gif_embed_url(u):
                out.append(u)
        return out
    except Exception as exc:  # noqa: BLE001
        logger.info("Giphy API gif search failed: %s", exc)
        return []


def search_gif(query: str) -> str | None:
    """Find a Discord-embeddable GIF URL (Tenor/Giphy/.gif) for ``query``."""
    q = " ".join((query or "").strip().split())
    if not q:
        return None

    cache_key = (q.lower(), id(_raw_search_hits))
    now = time.monotonic()
    with _gif_cache_lock:
        hit = _gif_cache.get(cache_key)
        if hit is not None and (now - hit[0]) < _GIF_CACHE_TTL_S and hit[1]:
            return random.choice(hit[1][:3])

    urls: list[str] = []
    tenor_key = os.environ.get("TENOR_API_KEY", "").strip()
    if tenor_key:
        urls = _search_gif_tenor_api(q, tenor_key)
    if not urls:
        giphy_key = os.environ.get("GIPHY_API_KEY", "").strip()
        if giphy_key:
            urls = _search_gif_giphy_api(q, giphy_key)
    if not urls:
        hits = _raw_search_hits(f"{q} site:tenor.com/view OR site:giphy.com/gifs", max_results=8)
        seen: set[str] = set()
        for h in hits:
            u = (h.get("url") or "").strip()
            if u and u not in seen and _is_gif_embed_url(u):
                seen.add(u)
                urls.append(u)

    if not urls:
        return None

    with _gif_cache_lock:
        if len(_gif_cache) >= _GIF_CACHE_MAX:
            oldest = min(_gif_cache, key=lambda k: _gif_cache[k][0])
            _gif_cache.pop(oldest, None)
        _gif_cache[cache_key] = (now, urls)
    return random.choice(urls[:3])
