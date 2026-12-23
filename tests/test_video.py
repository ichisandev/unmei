"""Tests for video understanding pipeline, store, and inspect_video tool."""

import json
import subprocess
from types import SimpleNamespace

from memory import store
from services.chatbot import media, tools, video


def test_classify_attachment_videos():
    assert media.classify_attachment("clip.mp4", "video/mp4") == "video"
    assert media.classify_attachment("movie.mov", None) == "video"
    assert media.classify_attachment("clip.webm", "video/webm") == "video"
    assert media.classify_attachment("clip.webm", None) == "video"
    assert media.classify_attachment("voice.webm", "audio/webm") == "audio"
    assert media.classify_attachment("voice.ogg", "audio/ogg") == "audio"


def test_compute_sample_timestamps():
    assert video.compute_sample_timestamps(0.0) == [0.0]
    ts_short = video.compute_sample_timestamps(2.0, max_frames=9)
    assert len(ts_short) == 3
    assert all(0.0 <= t < 2.0 for t in ts_short)

    ts_long = video.compute_sample_timestamps(120.0, max_frames=9)
    assert len(ts_long) == 9
    assert ts_long == sorted(ts_long)

    ts_zoom = video.compute_sample_timestamps(120.0, start_sec=30.0, end_sec=40.0, max_frames=6)
    assert len(ts_zoom) == 6
    assert all(30.0 <= t <= 40.0 for t in ts_zoom)


def test_store_video_crud(tmp_path):
    store.init(str(tmp_path / "vid.db"))
    try:
        v1 = store.store_video(
            "ch1", "https://cdn.example.com/a.mp4",
            guild_id="g1", message_id="m1", user_id="u1", author="Alice",
            filename="cat.mp4", caption="kucing lompat", duration=12.5,
        )
        v2 = store.store_video(
            "dm1", "https://cdn.example.com/secret.mp4",
            guild_id=None, message_id="m2", user_id="u2", author="Bob",
            filename="private.mp4",
        )
        rec = store.get_video(v1, guild_id="g1")
        assert rec is not None and rec["filename"] == "cat.mp4" and rec["duration"] == 12.5
        # Cross-guild / DM isolation
        assert store.get_video(v2, guild_id="g1") is None
        assert store.get_video(v1, channel_id="dm1", guild_id=None) is None

        store.update_video_description(v1, "Seekor kucing melompat ke sofa.")
        rows = store.recent_videos("ch1", guild_id="g1", query="sofa")
        assert len(rows) == 1 and rows[0]["id"] == v1
    finally:
        store.close()


def test_analyze_video_storyboard_and_cache(monkeypatch):
    video.clear_cache()
    calls = {"probe": 0, "vision": 0, "stt": 0}

    monkeypatch.setenv("VISION_MODEL", "test-vision")
    monkeypatch.setenv("VIDEO_NATIVE", "0")

    def fake_probe(path):
        calls["probe"] += 1
        return {"duration": 20.0, "width": 1280, "height": 720, "has_audio": True}

    def fake_extract_frames(path, *, duration, start_sec=None, end_sec=None, max_frames=None, tile_width=None):
        return [(2.0, b"\xff\xd8\xff\xe0FAKEJPG1"), (10.0, b"\xff\xd8\xff\xe0FAKEJPG2")]

    def fake_storyboard(frames, *, tile_width=None):
        return b"\xff\xd8\xff\xe0BOARD"

    def fake_extract_audio(path, *, start_sec=None, end_sec=None, max_duration=None):
        return b"ID3FAKEMp3"

    def fake_transcribe(raw, filename="track.mp3"):
        calls["stt"] += 1
        return "Halo semuanya ini demo kucing."

    class FakeResp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"choices": [{"message": {"content": "Di video terlihat seekor kucing oren pada 00:02."}}]}

    def fake_post(url, json=None, headers=None, timeout=None):
        calls["vision"] += 1
        assert json["model"] == "test-vision"
        return FakeResp()

    monkeypatch.setattr(video, "probe_video", fake_probe)
    monkeypatch.setattr(video, "extract_frames", fake_extract_frames)
    monkeypatch.setattr(video, "build_storyboard", fake_storyboard)
    monkeypatch.setattr(video, "extract_audio", fake_extract_audio)
    monkeypatch.setattr(media, "transcribe_audio", fake_transcribe)
    monkeypatch.setattr(video.httpx, "post", fake_post)

    out1 = video.analyze_video(b"FAKEVIDEO", question="Ada hewan apa?", filename="cat.mp4", cache_key="k1")
    assert "kucing oren" in out1
    assert "Halo semuanya" in out1
    assert "1280x720" in out1
    assert calls == {"probe": 1, "vision": 1, "stt": 1}

    # Follow-up question hits extraction cache (no re-probe or re-STT), only calls vision!
    out2 = video.analyze_video(b"FAKEVIDEO", question="Warnanya apa?", filename="cat.mp4", cache_key="k1")
    assert "kucing oren" in out2
    assert calls == {"probe": 1, "vision": 2, "stt": 1}


def test_analyze_video_size_limit(monkeypatch):
    monkeypatch.setenv("VIDEO_MAX_BYTES", "100")
    out = video.analyze_video(b"x" * 200, filename="huge.mp4")
    assert "melebihi batas" in out


def test_inspect_video_tool(tmp_path, monkeypatch):
    store.init(str(tmp_path / "tool_vid.db"))
    try:
        vid = store.store_video(
            "ch1", "https://cdn.example.com/old.mp4",
            guild_id="g1", message_id="m99", user_id="u1", author="Alice",
            filename="bossfight.mp4",
        )
        captured = {}

        def fake_refresh(ch, mid, fn, fallback):
            return "https://cdn.example.com/fresh.mp4"

        def fake_dl(url, max_bytes=None):
            captured["url"] = url
            return b"VIDEOBYTES"

        def fake_analyze(raw, *, question=None, filename="video.mp4", start_sec=None, end_sec=None, cache_key=None):
            captured["start_sec"] = start_sec
            captured["end_sec"] = end_sec
            captured["question"] = question
            return "Boss dikalahkan di 00:45."

        monkeypatch.setattr(video, "download_video_url", fake_dl)
        monkeypatch.setattr(video, "analyze_video", fake_analyze)

        res = tools._execute_tool(
            "inspect_video",
            json.dumps({"video_id": vid, "question": "Menit berapa menang?", "start_sec": 30, "end_sec": 60}),
            guild_id="g1",
            channel_id="ch1",
            caller_user_id="u1",
            resolve_image_url=fake_refresh,
        )
        assert f"Video #{vid}" in res
        assert "Boss dikalahkan" in res
        assert captured == {
            "url": "https://cdn.example.com/fresh.mp4",
            "start_sec": 30.0,
            "end_sec": 60.0,
            "question": "Menit berapa menang?",
        }
        # SSRF guard on direct private URL
        bad = tools._execute_tool(
            "inspect_video",
            json.dumps({"url": "http://127.0.0.1/internal.mp4", "question": "cek"}),
            guild_id="g1",
            channel_id="ch1",
        )
        assert "diblokir" in bad
    finally:
        store.close()


def test_ytdlp_ssrf_and_section_download(monkeypatch):
    import os
    import pytest

    # Private IP and flag-like URLs must be rejected before spawning yt-dlp
    with pytest.raises(ValueError):
        video.download_video_via_ytdlp("http://127.0.0.1/secret.mp4")
    with pytest.raises(ValueError):
        video.download_video_via_ytdlp("--exec=id")

    seen_cmds = []

    def fake_run(cmd, capture_output=True, text=True, timeout=75, check=False):
        seen_cmds.append(cmd)
        out_idx = cmd.index("-o") + 1
        out_path = cmd[out_idx].replace("%(ext)s", "mp4")
        with open(out_path, "wb") as fh:
            fh.write(b"FAKE_YTDLP_MP4")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(video.subprocess, "run", fake_run)
    monkeypatch.setattr(video.urlreader, "_is_public_host", lambda host: host == "www.tiktok.com")

    raw, fname, clipped = video.download_video_via_ytdlp(
        "https://www.tiktok.com/@u/video/123", start_sec=10, end_sec=25
    )
    assert raw == b"FAKE_YTDLP_MP4"
    assert fname == "clip.mp4"
    assert clipped is True
    assert "--download-sections" in seen_cmds[0]
    assert "*10.0-25.0" in seen_cmds[0]
    assert seen_cmds[0][-2:] == ["--", "https://www.tiktok.com/@u/video/123"]


def test_analyze_video_url_uses_ytdlp_and_caches(monkeypatch):
    video.clear_cache()
    dl_calls = {"n": 0}
    monkeypatch.setattr(video.urlreader, "_is_public_host", lambda host: host == "www.instagram.com")

    def fake_ytdlp(url, *, start_sec=None, end_sec=None, max_bytes=None):
        dl_calls["n"] += 1
        return b"REEL_BYTES", "clip.mp4", False

    def fake_analyze(raw, **kwargs):
        ckey = (kwargs["cache_key"], None, None)
        video._cache_put(ckey, {
            "meta": {"duration": 10.0, "width": 720, "height": 1280, "has_audio": False},
            "storyboard": b"JPG",
            "timestamps": [1.0],
            "transcript": None,
            "truncated_note": "",
        })
        return f"analyzed:{kwargs.get('question')}"

    monkeypatch.setattr(video, "download_video_via_ytdlp", fake_ytdlp)
    monkeypatch.setattr(video, "analyze_video", fake_analyze)

    r1 = video.analyze_video_url("https://www.instagram.com/reel/abc/", question="q1")
    r2 = video.analyze_video_url("https://www.instagram.com/reel/abc/", question="q2")
    assert r1 == "analyzed:q1" and r2 == "analyzed:q2"
    assert dl_calls["n"] == 1
