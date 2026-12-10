"""Transcription and Caption Ingestion Service.

Captions-first ingestion with rolling-caption deduplication (json3 and vtt),
chunking to 300-600 tokens with millisecond timestamps, and lazy per-lesson
Whisper fallback (mlx-whisper on Apple Silicon, faster-whisper on Linux/CPU).
"""

import asyncio
import os
import re
import sys
import json
import uuid
import shutil
import sqlite3
import logging
from math import ceil
import tempfile
import platform
import subprocess
from datetime import timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from threading import Lock
from time import monotonic, time
from typing import List, Dict, Any, Optional, Tuple

import httpx
import yt_dlp

from backend.config import get_settings


_WHISPER_MODEL_SINGLETON = None


def _get_faster_whisper_model():
    global _WHISPER_MODEL_SINGLETON
    if _WHISPER_MODEL_SINGLETON is None:
        from faster_whisper import WhisperModel
        _WHISPER_MODEL_SINGLETON = WhisperModel("tiny", device="cpu", compute_type="int8")
    return _WHISPER_MODEL_SINGLETON


def get_caption_cache_path(video_id: str) -> Path:
    safe_vid = re.sub(r"[^a-zA-Z0-9_-]", "", str(video_id or ""))[:32] or "unknown"
    cache_dir = get_settings().DATA_DIR / "cache" / "captions"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir / f"{safe_vid}.json"

logger = logging.getLogger("learn_lms.transcription")
settings = get_settings()


# ---------------------------------------------------------------------------
# Caption Parsers & Deduplicators
# ---------------------------------------------------------------------------

TimedWords = List[Tuple[float, float, str]]


def parse_and_deduplicate_json3(
    json3_data: dict,
    start_sec: int = 0,
    end_sec: int = sys.maxsize,
    target_chunk_tokens: int = 400,
) -> List[Dict[str, Any]]:
    """Deduplicate JSON3 captions and group the timed words within the requested range."""
    return chunk_caption_range(_json3_words(json3_data), start_sec, end_sec, target_chunk_tokens)


def _json3_words(json3_data: dict) -> TimedWords:
    events = json3_data.get("events", [])
    if not events:
        return []

    words_timed: List[Tuple[float, float, str]] = []  # (start_s, end_s, word)

    last_appended_text = ""

    for ev in events:
        if ev.get("aAppend") == 1:
            continue
        
        t_start_ms = ev.get("tStartMs", 0)
        d_dur_ms = ev.get("dDurationMs", 0)
        segs = ev.get("segs", [])
        if not segs:
            continue

        for seg in segs:
            utf8_text = seg.get("utf8", "")
            if not utf8_text or utf8_text == "\n":
                continue

            t_offset_ms = seg.get("tOffsetMs", 0)
            word_start_s = (t_start_ms + t_offset_ms) / 1000.0
            word_end_s = (t_start_ms + d_dur_ms) / 1000.0

            # Split into individual words
            clean_text = utf8_text.strip()
            if not clean_text:
                continue

            # Check if this exact text was just appended at the exact same start time
            if clean_text == last_appended_text and words_timed and abs(words_timed[-1][0] - word_start_s) < 0.2:
                continue

            for word in clean_text.split():
                clean_word = word.strip()
                if clean_word:
                    words_timed.append((word_start_s, word_end_s, clean_word))
                    last_appended_text = clean_word

    return words_timed


def parse_and_deduplicate_vtt(
    vtt_content: str,
    start_sec: int = 0,
    end_sec: int = sys.maxsize,
    target_chunk_tokens: int = 400,
) -> List[Dict[str, Any]]:
    """Deduplicate rolling VTT cues and group the timed words within the requested range."""
    return chunk_caption_range(_vtt_words(vtt_content), start_sec, end_sec, target_chunk_tokens)


def _vtt_words(vtt_content: str) -> TimedWords:
    lines = vtt_content.splitlines()
    raw_cues: List[Tuple[float, float, List[str]]] = []
    
    timestamp_re = re.compile(
        r"(\d{2}:)?(\d{2}):(\d{2})[\.,](\d{3})\s*-->\s*(\d{2}:)?(\d{2}):(\d{2})[\.,](\d{3})"
    )

    def parse_time(h, m, s, ms):
        hours = int(h[:-1]) if h else 0
        return hours * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0

    current_start: Optional[float] = None
    current_end = 0.0
    current_text_lines: List[str] = []

    for line in lines:
        line_str = line.strip()
        if not line_str or line_str.startswith("WEBVTT") or line_str.startswith("NOTE"):
            continue

        match = timestamp_re.search(line_str)
        if match:
            if current_start is not None and current_text_lines:
                raw_cues.append((current_start, current_end, current_text_lines))
                current_text_lines = []
            
            h1, m1, s1, ms1, h2, m2, s2, ms2 = match.groups()
            current_start = parse_time(h1, m1, s1, ms1)
            current_end = parse_time(h2, m2, s2, ms2)
        else:
            # Only collect lines after the first cue timestamp has been seen
            if current_start is not None:
                # Strip VTT inline tags like <c> </c> <00:00:00.000>
                clean = re.sub(r"<[^>]+>", "", line_str).strip()
                if clean:
                    current_text_lines.append(clean)

    if current_start is not None and current_text_lines:
        raw_cues.append((current_start, current_end, current_text_lines))

    # Rolling caption deduplication across cue blocks
    deduped_words: List[Tuple[float, float, str]] = []
    previous_lines: List[str] = []

    for (c_start, c_end, cue_lines) in raw_cues:
        # Determine newly introduced lines
        new_lines: List[str] = []
        for l in cue_lines:
            l_norm = l.strip().lower()
            if not any(l_norm == prev.strip().lower() for prev in previous_lines):
                new_lines.append(l)

        # If all lines appeared in previous cue (e.g. slight timing adjustment), take the last line only
        if not new_lines and cue_lines:
            new_lines = [cue_lines[-1]]

        previous_lines = list(cue_lines)

        cue_text = " ".join(new_lines)
        words = cue_text.split()
        dur = max(0.2, c_end - c_start)
        for i, word in enumerate(words):
            frac = (i / max(1, len(words)))
            word_time = c_start + frac * dur
            deduped_words.append((word_time, min(c_end, word_time + 0.5), word))

    return deduped_words


def chunk_caption_range(
    words: TimedWords, start_sec: int, end_sec: int, target_chunk_tokens: int = 400
) -> List[Dict[str, Any]]:
    """Assign each source word to exactly one adjacent lesson by its start time."""
    return _group_words_into_chunks(
        [(start, min(end_sec, max(start, end)), word)
         for start, end, word in words if start_sec <= start < end_sec],
        target_chunk_tokens,
    )


def get_cached_caption_words(video_id: str) -> Optional[TimedWords]:
    try:
        cached = json.loads(get_caption_cache_path(video_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return cached.get("timed_words") if isinstance(cached, dict) else None


def _group_words_into_chunks(
    words_timed: List[Tuple[float, float, str]],
    target_tokens: int = 400
) -> List[Dict[str, Any]]:
    """Groups timed words into coherent 300-600 token chunks with start and end sec."""
    if not words_timed:
        return []

    chunks: List[Dict[str, Any]] = []
    current_words: List[str] = []
    chunk_start_s = words_timed[0][0]
    chunk_end_s = words_timed[0][1]

    # Target ~300 words (approx 400 tokens)
    target_words = int(target_tokens * 0.75)

    for (w_start, w_end, word) in words_timed:
        if not current_words:
            chunk_start_s = w_start
            chunk_end_s = w_end
        current_words.append(word)
        chunk_end_s = max(chunk_end_s, w_end)

        # Split when word budget is reached, preferring sentence boundaries
        is_sentence_end = word.endswith((".", "?", "!"))
        if len(current_words) >= target_words and (is_sentence_end or len(current_words) >= target_words + 50):
            content = " ".join(current_words)
            token_count = int(len(current_words) * 1.3)
            chunks.append({
                "chunk_index": len(chunks),
                "start_sec": int(chunk_start_s),
                "end_sec": int(chunk_end_s),
                "content": content,
                "token_count": token_count,
            })
            current_words = []

    if current_words:
        content = " ".join(current_words)
        token_count = int(len(current_words) * 1.3)
        chunks.append({
            "chunk_index": len(chunks),
            "start_sec": int(chunk_start_s),
            "end_sec": int(chunk_end_s),
            "content": content,
            "token_count": token_count,
        })

    return chunks


# ---------------------------------------------------------------------------
# Caption Fetching via yt-dlp (Captions First, Zero Video Download)
# ---------------------------------------------------------------------------

def _parse_description_timestamps(description: str, total_duration: int) -> List[Dict[str, Any]]:
    """Parse YouTube description timestamp lines like '00:15:30 SDLC Waterfall Model' into chapter dicts."""
    if not description:
        return []
    ts_line_re = re.compile(
        r"(?:^|\n)\s*(?:[-•*]\s*)?(?:\[)?(\d{1,2}:\d{2}(?::\d{2})?)(?:\])?\s*[-–—:|]?\s*([^\n]{3,120})"
    )
    raw_points: List[Tuple[int, str]] = []
    for m in ts_line_re.finditer(description):
        parts = [int(x) for x in m.group(1).split(":")]
        sec = parts[0] * 3600 + parts[1] * 60 + parts[2] if len(parts) == 3 else parts[0] * 60 + parts[1]
        label = re.sub(r"\s+", " ", m.group(2)).strip(" -–—:|•*")
        if label and not label.startswith("http"):
            raw_points.append((sec, label))
    if len(raw_points) < 2:
        return []
    # Sort & deduplicate by start_sec
    raw_points.sort(key=lambda x: x[0])
    dedup: List[Tuple[int, str]] = []
    for sec, label in raw_points:
        if not dedup or sec - dedup[-1][0] >= 30:
            dedup.append((sec, label))
    if len(dedup) < 2:
        return []
    chapters: List[Dict[str, Any]] = []
    dur = max(total_duration or 0, dedup[-1][0] + 300)
    for i, (st, label) in enumerate(dedup):
        en = dedup[i + 1][0] if i + 1 < len(dedup) else dur
        if en > st:
            chapters.append({"title": label, "start_time": st, "end_time": en})
    return chapters


def extract_youtube_chapters(video_url_or_id: str) -> Tuple[List[Dict[str, Any]], int]:
    """Extract official YouTube chapters or description timestamps via yt-dlp (immune to timedtext 429)."""
    video_url = video_url_or_id
    if not video_url.startswith("http"):
        video_url = f"https://www.youtube.com/watch?v={video_url_or_id}"
    try:
        with yt_dlp.YoutubeDL({"skip_download": True, "quiet": True, "no_warnings": True}) as ydl:
            info = ydl.extract_info(video_url, download=False) or {}
        dur = int(info.get("duration") or 0)
        chapters = info.get("chapters") or []
        if chapters and len(chapters) >= 2:
            return chapters, dur
        desc_chapters = _parse_description_timestamps(info.get("description") or "", dur)
        return desc_chapters, dur
    except Exception as e:
        logger.warning(f"yt-dlp chapter metadata extraction failed for {video_url_or_id}: {e}")
        return [], 0


class CaptionRateLimited(Exception):
    """YouTube asked us to pause automatic caption downloads."""

    def __init__(self, retry_at: float):
        super().__init__("YouTube captions are rate-limited")
        self.retry_at = retry_at


_caption_fetch_lock = asyncio.Lock()
_cooldown_lock = Lock()
_CAPTION_REQUEST_SPACING = 5.0
_last_caption_request: Optional[float] = None


def require_youtube_cooldown_expired() -> None:
    try:
        retry_at = float(get_caption_cache_path("retry-after").with_name("retry-after").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if retry_at > time():
        raise CaptionRateLimited(retry_at)


def remember_youtube_cooldown(retry_at: float) -> None:
    cooldown = get_caption_cache_path("retry-after").with_name("retry-after")
    with _cooldown_lock:
        try:
            retry_at = max(retry_at, float(cooldown.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
        temporary = cooldown.with_suffix(".tmp")
        temporary.write_text(str(retry_at), encoding="utf-8")
        temporary.replace(cooldown)


def _rate_limit(retry_after: Optional[str] = None) -> CaptionRateLimited:
    now = time()
    delay = 60.0
    if retry_after:
        try:
            delay = float(int(retry_after))
        except ValueError:
            try:
                date = parsedate_to_datetime(retry_after)
                if date.tzinfo is None:
                    date = date.replace(tzinfo=timezone.utc)
                delay = date.timestamp() - now
            except (ValueError, TypeError, OverflowError):
                pass
    return CaptionRateLimited(ceil(now + max(1.0, delay)))


def _check_ytdlp_rate_limit(exc: Exception) -> None:
    # yt-dlp often wraps its HTTPError inside DownloadError/ExtractorError.
    pending: list[BaseException] = [exc]
    seen = set()
    while pending:
        error = pending.pop()
        if id(error) in seen:
            continue
        seen.add(id(error))
        if getattr(error, "status", None) == 429:
            headers = getattr(error, "headers", None) or getattr(getattr(error, "response", None), "headers", None)
            raise _rate_limit(headers.get("Retry-After") if headers else None) from None
        for nested in (error.__cause__, error.__context__, getattr(error, "cause", None),
                       (getattr(error, "exc_info", None) or (None, None))[1]):
            if isinstance(nested, BaseException):
                pending.append(nested)
    if "HTTP Error 429" in str(exc):
        raise _rate_limit() from None


def _check_caption_response(response: httpx.Response) -> None:
    if response.status_code == 429:
        raise _rate_limit(response.headers.get("Retry-After"))


def _download_subtitles_via_ytdlp(video_url: str) -> Optional[TimedWords]:
    """Try the native downloader for an unsupported format, after a non-throttled response."""
    try:
        with tempfile.TemporaryDirectory(prefix="lms_subs_") as tmpdir:
            ydl_opts = {
                "skip_download": True,
                "writesubtitles": True,
                "writeautomaticsub": True,
                "subtitleslangs": ["en", "en-orig", "en-IN", "hi", "hi-orig"],
                "subtitlesformat": "json3/vtt/best",
                "outtmpl": str(Path(tmpdir) / "sub.%(ext)s"),
                "retries": 0, "extractor_retries": 0, "socket_timeout": 12,
                "quiet": True,
                "no_warnings": True,
            }
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([video_url])
            files = sorted(Path(tmpdir).glob("sub*"))
            # Prefer json3, then vtt
            for ext in (".json3", ".vtt"):
                for fp in files:
                    if fp.name.endswith(ext):
                        raw = fp.read_text(encoding="utf-8", errors="replace")
                        if ext == ".json3":
                            words = _json3_words(json.loads(raw))
                        else:
                            words = _vtt_words(raw)
                        if words:
                            return words
    except Exception as exc:
        _check_ytdlp_rate_limit(exc)
        logger.warning("YouTube native subtitle download failed: %s", type(exc).__name__)
    return None


async def fetch_youtube_captions(
    video_url_or_id: str,
    start_sec: int = 0,
    end_sec: Optional[int] = sys.maxsize,
    *,
    require_timing: bool = False,
) -> Optional[List[Dict[str, Any]]]:
    """Fetches manual or auto-generated captions for a YouTube video with disk cache, native-track preference, and yt-dlp fallback."""
    start_sec = max(0, int(start_sec or 0))
    end_sec = int(end_sec) if (end_sec is not None and int(end_sec) > start_sec) else sys.maxsize
    video_url = video_url_or_id
    vid_id = video_url_or_id
    if not video_url.startswith("http"):
        video_url = f"https://www.youtube.com/watch?v={video_url_or_id}"
    else:
        m = re.search(r"(?:v=|youtu\.be/)([a-zA-Z0-9_-]{11})", video_url)
        if m:
            vid_id = m.group(1)

    # Serialize cold requests so concurrent lessons reuse one full-video fetch
    # and no other request slips through after YouTube asks us to wait.
    cache_file = get_caption_cache_path(vid_id)
    global _last_caption_request
    async with _caption_fetch_lock:
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            if cached == [] and time() - cache_file.stat().st_mtime > 600:
                cached = None
        except (OSError, ValueError):
            cached = None
        if isinstance(cached, dict) and isinstance(cached.get("timed_words"), list):
            words = cached["timed_words"]
            if words or time() - cache_file.stat().st_mtime <= 600:
                return chunk_caption_range(words, start_sec, end_sec)
        if isinstance(cached, list) and not require_timing and start_sec == 0:
            # Older caches contain merged text with no word timing. Use those
            # only for an entire video, never to cut through an existing chunk.
            if all(int(chunk["end_sec"]) <= end_sec + 1 for chunk in cached):
                return [dict(chunk, end_sec=min(end_sec, int(chunk["end_sec"]))) for chunk in cached]

        require_youtube_cooldown_expired()
        if _last_caption_request is not None:
            pause = _CAPTION_REQUEST_SPACING - (monotonic() - _last_caption_request)
            if pause > 0:
                await asyncio.sleep(pause)
                require_youtube_cooldown_expired()
        _last_caption_request = monotonic()
        try:
            words = await _fetch_full_video_captions(video_url)
        except CaptionRateLimited as exc:
            remember_youtube_cooldown(exc.retry_at)
            raise
        if words is None:
            return None
        temp_file = cache_file.with_suffix(".tmp")
        temp_file.write_text(json.dumps({"timed_words": words}, ensure_ascii=False), encoding="utf-8")
        temp_file.replace(cache_file)
        return chunk_caption_range(words, start_sec, end_sec)


async def _fetch_full_video_captions(video_url: str) -> Optional[TimedWords]:
    ydl_opts = {
        "skip_download": True, "quiet": True, "no_warnings": True,
        "socket_timeout": 12, "retries": 0, "extractor_retries": 0,
    }

    def load_metadata():
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            return ydl.extract_info(video_url, download=False)

    try:
        info = await asyncio.to_thread(load_metadata)
    except Exception as e:
        _check_ytdlp_rate_limit(e)
        logger.warning("YouTube caption metadata extraction failed: %s", type(e).__name__)
        return None

    if not info:
        return None
    subtitles = info.get("subtitles") or {}
    auto_captions = info.get("automatic_captions") or {}

    def _is_translated(fmts: list) -> bool:
        return any("tlang=" in (f.get("url") or "") for f in fmts if isinstance(f, dict))

    def _pick_track(track_map: dict):
        if not track_map:
            return None
        # First pass: prefer NATIVE (non-tlang) tracks so YouTube doesn't 429 server-side translation!
        for code in ("en-orig", "en", "en-IN", "en-US", "hi-orig", "hi"):
            fmts = track_map.get(code)
            if fmts and not _is_translated(fmts):
                return fmts
        # Second pass: any en/hi track (including translated)
        for code in ("en", "en-orig", "en-IN", "en-US", "en-GB", "hi", "hi-orig"):
            if track_map.get(code):
                return track_map[code]
        for k, v in track_map.items():
            if v and (k.startswith("en") or k.startswith("hi")):
                return v
        return next(iter(track_map.values()), None)

    en_formats = _pick_track(subtitles) or _pick_track(auto_captions)
    words: Optional[TimedWords] = None

    if not en_formats:
        return [] if not subtitles and not auto_captions else None
    req_headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        "Accept-Language": "en-US,en;q=0.9,hi;q=0.8",
    }
    json3_fmt = next((f for f in en_formats if f.get("ext") == "json3"), None)
    if json3_fmt and json3_fmt.get("url"):
        try:
            async with httpx.AsyncClient(timeout=15.0, headers=req_headers) as client:
                resp = await client.get(json3_fmt["url"])
                _check_caption_response(resp)
                if resp.status_code == 200:
                    words = _json3_words(resp.json())
        except CaptionRateLimited:
            raise
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("YouTube JSON3 captions unavailable: %s", type(exc).__name__)

    if not words:
        vtt_fmt = next((f for f in en_formats if f.get("ext") == "vtt"), None)
        if vtt_fmt and vtt_fmt.get("url"):
            try:
                async with httpx.AsyncClient(timeout=15.0, headers=req_headers) as client:
                    resp = await client.get(vtt_fmt["url"])
                    _check_caption_response(resp)
                    if resp.status_code == 200:
                        words = _vtt_words(resp.text)
            except CaptionRateLimited:
                raise
            except (httpx.HTTPError, ValueError) as exc:
                logger.warning("YouTube VTT captions unavailable: %s", type(exc).__name__)

    if not words:
        return await asyncio.to_thread(_download_subtitles_via_ytdlp, video_url)
    return words


# ---------------------------------------------------------------------------
# Lazy Whisper Fallback (Per-Lesson, Audio Slice Only, Apple Silicon Opt)
# ---------------------------------------------------------------------------

_MLX_VERIFIED: Optional[bool] = None


def is_mlx_whisper_available() -> bool:
    """Checks if mlx-whisper is installed and Apple Metal GPU device is usable.
    
    Uses an isolated subprocess check so any C++ Metal initialization abort in
    sandboxed/headless environments falls back cleanly to CPU/faster-whisper
    without crashing the main process.
    """
    global _MLX_VERIFIED
    if _MLX_VERIFIED is not None:
        return _MLX_VERIFIED

    if platform.system() != "Darwin" or platform.machine() != "arm64":
        _MLX_VERIFIED = False
        return False

    try:
        res = subprocess.run(
            [sys.executable, "-c", "import mlx.core as mx; import mlx_whisper; _ = mx.default_device()"],
            capture_output=True,
            timeout=3
        )
        _MLX_VERIFIED = (res.returncode == 0)
    except Exception:
        _MLX_VERIFIED = False

    return _MLX_VERIFIED


def is_faster_whisper_available() -> bool:
    """Checks if faster-whisper is installed (CPU fallback)."""
    try:
        import faster_whisper  # noqa
        return True
    except ImportError:
        return False


def extract_audio_slice(
    video_url: str,
    start_sec: int,
    end_sec: int,
    output_wav_path: str
) -> bool:
    """Downloads only the specified [start_sec, end_sec] audio slice as a 16kHz mono WAV file."""
    duration_sec = end_sec - start_sec
    if duration_sec <= 0:
        duration_sec = 60

    venv_bin = settings.PROJECT_ROOT / ".venv" / "bin"
    ffmpeg_loc = str(venv_bin) if venv_bin.exists() else None

    # yt-dlp section download: *START-END
    ydl_opts = {
        "format": "bestaudio/best",
        "download_ranges": yt_dlp.utils.download_range_func(None, [(start_sec, end_sec)]),
        "postprocessors": [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": "wav",
            "preferredquality": "192",
        }],
        "outtmpl": output_wav_path.replace(".wav", ""),
        "quiet": True,
        "no_warnings": True,
        "force_keyframes_at_cuts": True,
    }
    if ffmpeg_loc:
        ydl_opts["ffmpeg_location"] = ffmpeg_loc

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([video_url])
        
        # Verify output exists (sometimes extension is appended)
        if not os.path.exists(output_wav_path):
            alt_path = output_wav_path + ".wav"
            if os.path.exists(alt_path):
                shutil.move(alt_path, output_wav_path)
        
        return os.path.exists(output_wav_path)
    except Exception as e:
        logger.error(f"Failed to extract audio slice for {video_url} [{start_sec}-{end_sec}]: {e}")
        return False


def transcribe_audio_slice_with_whisper(
    audio_path: str,
    base_offset_sec: int = 0
) -> List[Dict[str, Any]]:
    """Transcribes a local WAV file slice using mlx-whisper (Apple Silicon) or faster-whisper.
    
    Returns timed chunked segments.
    """
    segments_timed: List[Tuple[float, float, str]] = []

    if is_mlx_whisper_available():
        try:
            import mlx_whisper
            logger.info("Running mlx-whisper on Apple Silicon GPU/ANE")
            # Uses mlx-community/whisper-tiny or whisper-base for fast local processing
            result = mlx_whisper.transcribe(
                audio_path,
                path_or_hf_repo="mlx-community/whisper-tiny",
                verbose=False
            )
            for seg in result.get("segments", []):
                s = base_offset_sec + seg.get("start", 0.0)
                e = base_offset_sec + seg.get("end", 0.0)
                t = seg.get("text", "").strip()
                if t:
                    segments_timed.append((s, e, t))
        except Exception as error:
            logger.error(f"mlx-whisper transcription error: {error}")

    elif is_faster_whisper_available():
        try:
            from faster_whisper import WhisperModel
            logger.info("Running faster-whisper on CPU (int8)")
            model = _get_faster_whisper_model()
            segments, _ = model.transcribe(audio_path, beam_size=1)
            for seg in segments:
                s = base_offset_sec + seg.start
                e = base_offset_sec + seg.end
                t = seg.text.strip()
                if t:
                    segments_timed.append((s, e, t))
        except Exception as error:
            logger.error(f"faster-whisper transcription error: {error}")

    else:
        logger.warning("Neither mlx-whisper nor faster-whisper is available in the environment.")
        return []

    # Flatten segments into words for uniform chunking
    words_timed: List[Tuple[float, float, str]] = []
    for (s, e, text) in segments_timed:
        words = text.split()
        dur = max(0.1, e - s)
        for i, w in enumerate(words):
            w_time = s + (i / max(1, len(words))) * dur
            words_timed.append((w_time, w_time + 0.4, w))

    return _group_words_into_chunks(words_timed)


# ---------------------------------------------------------------------------
# High-Level Orchestrator: Ingest Transcript for Lesson
# ---------------------------------------------------------------------------

async def ingest_lesson_transcript(
    db_conn,
    course_id: str,
    source_id: Optional[str],
    lesson_id: str,
    video_id_or_url: str,
    start_sec: int,
    end_sec: Optional[int]
) -> Tuple[bool, str, int]:
    """Orchestrates caption-first ingestion with lazy Whisper fallback.
    
    Persists resulting chunks into SQLite `chunks` and `chunks_fts` tables.
    Returns: (success: bool, transcript_type: str, chunk_count: int)
    """
    existing = db_conn.execute(
        "SELECT l.transcript_type, COUNT(c.id) FROM lessons l "
        "LEFT JOIN chunks c ON c.lesson_id = l.id WHERE l.id = ? GROUP BY l.id;",
        (lesson_id,),
    ).fetchone()
    if existing and existing[1] and existing[0] != "structured_metadata":
        return True, existing[0] or "existing", existing[1]

    logger.info(f"Ingesting transcript for lesson {lesson_id} (video: {video_id_or_url}, [{start_sec}-{end_sec}])")

    # 1. Try Captions First (Instant, 0 video download)
    try:
        chunks = await fetch_youtube_captions(video_id_or_url, start_sec, end_sec)
    except CaptionRateLimited:
        db_conn.execute(
            "UPDATE lessons SET transcription_status = 'retry_pending' WHERE id = ? AND COALESCE(has_transcript, 0) = 0;",
            (lesson_id,),
        )
        db_conn.commit()
        raise
    transcript_type = "captions"

    # 2. Whisper Fallback if captions are missing and Whisper is available or explicitly enabled
    if not chunks and (is_mlx_whisper_available() or is_faster_whisper_available() or os.environ.get("ENABLE_WHISPER_SYNC", "false").lower() == "true"):
        logger.info(f"Captions missing for {video_id_or_url}. Attempting lazy Whisper audio slice...")
        try:
            with tempfile.TemporaryDirectory() as tmp_dir:
                temp_wav = os.path.join(tmp_dir, f"slice_{lesson_id}.wav")
                extracted = await asyncio.to_thread(
                    extract_audio_slice, video_id_or_url, start_sec, end_sec or start_sec + 900, temp_wav
                )
                if extracted and os.path.exists(temp_wav):
                    chunks = await asyncio.to_thread(transcribe_audio_slice_with_whisper, temp_wav, start_sec)
                    if chunks:
                        transcript_type = "whisper"
        except Exception as e:
            logger.warning(f"Whisper slice extraction error for {lesson_id}: {e}")

    if not chunks:
        db_conn.execute(
            """
            UPDATE lessons 
            SET transcription_status = 'no_captions', has_transcript = 0 
            WHERE id = ?;
            """,
            (lesson_id,)
        )
        db_conn.commit()
        return False, "none", 0

    if not db_conn.in_transaction:
        db_conn.execute("BEGIN IMMEDIATE;")
    latest = db_conn.execute(
        "SELECT l.transcript_type, COUNT(c.id) FROM lessons l "
        "LEFT JOIN chunks c ON c.lesson_id = l.id WHERE l.id = ? GROUP BY l.id;",
        (lesson_id,),
    ).fetchone()
    if not latest:
        return False, "none", 0
    if latest[1] and latest[0] != "structured_metadata":
        return True, latest[0] or "existing", latest[1]
    if latest[0] == "structured_metadata":
        # Retain legacy IDs for existing references, then prefer real captions on read.
        db_conn.execute(
            "UPDATE chunks SET content = '', token_count = 0 WHERE lesson_id = ?;",
            (lesson_id,),
        )
    source_id = source_id or None

    for chunk in chunks:
        chunk_id = f"chk_{uuid.uuid4().hex[:12]}"
        db_conn.execute(
            """
            INSERT INTO chunks (id, course_id, source_id, lesson_id, chunk_index, token_count, start_sec, end_sec, content)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                chunk_id,
                course_id,
                source_id,
                lesson_id,
                chunk["chunk_index"],
                chunk["token_count"],
                chunk["start_sec"],
                chunk["end_sec"],
                chunk["content"]
            )
        )

    # 4. Update Lesson Status
    db_conn.execute(
        """
        UPDATE lessons 
        SET has_transcript = 1, transcript_type = ?, transcription_status = 'completed'
        WHERE id = ?;
        """,
        (transcript_type, lesson_id)
    )
    db_conn.commit()

    logger.info(f"Persisted {len(chunks)} chunks for lesson {lesson_id} ({transcript_type})")
    return True, transcript_type, len(chunks)


async def ingest_video_lesson(
    db: sqlite3.Connection, lesson_id: str, course_id: str
) -> Tuple[bool, str, int]:
    row = db.execute(
        """
        SELECT l.source_id, l.video_id, l.start_sec, l.end_sec, l.video_url, s.url
        FROM lessons l LEFT JOIN sources s ON l.source_id = s.id
        WHERE l.id = ? AND l.course_id = ?
        """,
        (lesson_id, course_id),
    ).fetchone()
    if not row:
        return False, "none", 0
    target = row["video_id"] or row["video_url"] or row["url"]
    if not target:
        return False, "none", 0
    return await ingest_lesson_transcript(
        db, course_id, row["source_id"], lesson_id, target, int(row["start_sec"] or 0), row["end_sec"]
    )
