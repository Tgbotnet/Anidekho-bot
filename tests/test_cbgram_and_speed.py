"""Regression tests for CBGram migration and download/upload speed fixes."""

import asyncio
import os
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


def test_bot_telegram_uses_cbgram_and_exports_helpers():
    import bot.telegram as tg

    assert tg.FRAMEWORK_NAME == "CBGram"
    assert hasattr(tg, "StopTransmission")
    core = tg.get_cbcrypto_status()
    assert core["installed"] is True
    assert core["enabled"] is True
    assert os.environ.get("CBGRAM_RUST_CORE") == "1"
    assert os.environ.get("CBGRAM_DL_MAX_CONNECTIONS") == "16"
    assert os.environ.get("CBGRAM_DL_POOL_BOT") == "8"
    assert os.environ.get("CBGRAM_DL_WORKERS_BOT") == "4"
    if sys.platform != "win32":
        assert os.environ.get("CBGRAM_UVLOOP") == "1"
    assert tg.get_max_concurrent_transmissions(16) >= 1


@pytest.mark.anyio
async def test_is_direct_file_url_accepts_content_type_and_cdns():
    from bot import downloader as dl

    assert dl._is_direct_file_url("https://cdn.example/signed?token=abc", content_type="video/mp4")
    assert dl._is_direct_file_url("https://cdn.example/blob", content_type="application/octet-stream")
    assert dl._is_direct_file_url("https://zone.b-cdn.net/stream/file")
    assert not dl._is_direct_file_url("https://cdn.example/master", content_type="application/vnd.apple.mpegurl")
    assert not dl._is_direct_file_url("https://cdn.example/video.m3u8", content_type="video/mp4")


@pytest.mark.anyio
async def test_parallel_hls_download_fetches_segments_and_remuxes(tmp_path):
    from bot import downloader as dl

    playlist = (
        "#EXTM3U\n"
        "#EXT-X-VERSION:3\n"
        "#EXT-X-TARGETDURATION:4\n"
        "#EXTINF:4.0,\nseg0.ts\n"
        "#EXTINF:4.0,\nseg1.ts\n"
        "#EXTINF:4.0,\nseg2.ts\n"
        "#EXT-X-ENDLIST\n"
    )
    segs = {
        "https://cdn.example/hls/seg0.ts": b"SEG0" * 100,
        "https://cdn.example/hls/seg1.ts": b"SEG1" * 100,
        "https://cdn.example/hls/seg2.ts": b"SEG2" * 100,
    }
    seen_urls = []

    class _Resp:
        def __init__(self, url: str, body: bytes = b"", text: str = ""):
            self.status = 200
            self.url = url
            self._body = body
            self._text = text

        async def text(self, errors="ignore"):
            return self._text

        async def read(self):
            return self._body

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

    class _Session:
        def __init__(self, *args, **kwargs):
            pass

        def get(self, url, **kwargs):
            seen_urls.append(url)
            if url.endswith("index.m3u8"):
                return _Resp(url, text=playlist)
            return _Resp(url, body=segs[url])

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

    out = tmp_path / "out.mp4"
    merged_bytes = []

    async def fake_run_ffmpeg(cmd, **kwargs):
        ts_in = cmd[cmd.index("-i") + 1]
        merged_bytes.append(open(ts_in, "rb").read())
        out.write_bytes(b"MP4OK")
        return True, []

    with (
        patch("shutil.which", return_value="/usr/bin/ffmpeg"),
        patch("aiohttp.ClientSession", _Session),
        patch("bot.downloader._run_ffmpeg", fake_run_ffmpeg),
    ):
        ok = await dl.parallel_hls_download(
            "https://cdn.example/hls/index.m3u8",
            str(out),
            None,
            "Demo",
            "1080p",
            connections=3,
        )

    assert ok is True
    assert set(segs.keys()).issubset(set(seen_urls))
    assert merged_bytes == [segs["https://cdn.example/hls/seg0.ts"] + segs["https://cdn.example/hls/seg1.ts"] + segs["https://cdn.example/hls/seg2.ts"]]


def test_create_app_sets_max_concurrent_transmissions(monkeypatch):
    import bot.app as app_mod

    monkeypatch.setenv("MTPROTO_MAX_CONCURRENT_TRANSMISSIONS", "24")
    captured = {}

    def recording_client(*args, **kwargs):
        captured.update(kwargs)
        return MagicMock()

    monkeypatch.setattr(app_mod, "Client", recording_client)
    app_mod.create_app()
    assert captured["max_concurrent_transmissions"] == 24


@pytest.mark.anyio
async def test_aria2c_download_attaches_process_and_parses_cr_progress(tmp_path):
    from bot import downloader as dl

    out = tmp_path / "ep1.mkv"
    progress_lines = [
        b"[#abc123 1MiB/10MiB(10%) CN:16 DL:5MiB ETA:2s]\r[#abc123 5MiB/10MiB(50%) CN:16 DL:8MiB ETA:1s]\n",
        b"",
    ]

    class _FakeStdout:
        def __init__(self, lines):
            self._lines = list(lines)

        async def readline(self):
            return self._lines.pop(0) if self._lines else b""

    fake_proc = MagicMock()
    fake_proc.stdout = _FakeStdout(progress_lines)
    fake_proc.returncode = 0
    fake_proc.wait = AsyncMock(side_effect=lambda: out.write_bytes(b"x" * 60_000) or 0)
    fake_proc.kill = MagicMock()

    job_id = dl.download_job_manager.create_job(1, "aria-test")
    progress_msg = MagicMock()
    progress_msg.edit_text = AsyncMock()
    try:
        with (
            patch("shutil.which", return_value="/usr/bin/aria2c"),
            patch("asyncio.create_subprocess_exec", AsyncMock(return_value=fake_proc)) as mock_exec,
            patch.object(dl.download_job_manager, "attach_process", wraps=dl.download_job_manager.attach_process) as mock_attach,
        ):
            ok = await dl.aria2c_download(
                "https://cdn.example/ep1.mkv",
                str(out),
                progress_msg=progress_msg,
                title="Demo",
                quality="1080p",
                job_id=job_id,
            )

        assert ok is True
        mock_attach.assert_called_once_with(job_id, fake_proc)
        cmd = mock_exec.await_args.args
        assert "--console-log-level=notice" in cmd
        assert "--stream-piece-selector=geom" in cmd
        assert "--disable-ipv6=true" in cmd
        assert progress_msg.edit_text.await_count >= 1
    finally:
        dl.download_job_manager.remove_job(job_id)


@pytest.mark.anyio
async def test_upload_cancel_raises_stop_transmission_without_doc_fallback():
    from bot import downloader as dl
    from bot.telegram import StopTransmission

    job_id = dl.download_job_manager.create_job(12345, "cancel-upload")
    mock_client = MagicMock()

    async def fake_send_video(**kwargs):
        dl.download_job_manager._cancelled_ids.add(job_id)
        progress = kwargs["progress"]
        await progress(1024, 10240)
        raise AssertionError("progress should have raised StopTransmission")

    mock_client.send_video = AsyncMock(side_effect=fake_send_video)
    mock_client.send_document = AsyncMock()
    mock_client.send_message = AsyncMock()

    progress_msg = MagicMock()
    progress_msg.edit_text = AsyncMock()

    mock_db = MagicMock()
    mock_db.get_dump_channel = AsyncMock(return_value=-100999999999)
    mock_db.get_main_channel = AsyncMock(return_value=-100111111111)
    mock_db.get_upload_mode = AsyncMock(return_value="video")
    mock_db.get_post_style = AsyncMock(return_value="modern")
    mock_db.get_auto_thumb = AsyncMock(return_value=False)
    mock_db.get_custom_thumbnail = AsyncMock(return_value=None)

    with (
        patch("bot.database.db", mock_db),
        patch("bot.downloader.download_media", AsyncMock(return_value=True)),
        patch("bot.downloader.validate_video_file", AsyncMock(return_value=(True, "", {"duration": 100, "width": 1280, "height": 720}))),
        patch("bot.downloader.fix_or_verify_video_resolution", AsyncMock(return_value=(True, "", {"duration": 100, "width": 1280, "height": 720}))),
        patch("os.path.exists", return_value=True),
        patch("os.path.getsize", return_value=500_000),
    ):
        ok, sent = await dl.download_and_upload(
            chat_id=12345,
            stream_url="https://example.com/ep1.mp4",
            quality="720p",
            filename="Test_S1E01_720p.mp4",
            title="Test S1E01",
            progress_msg=progress_msg,
            client=mock_client,
            job_id=job_id,
        )

    assert ok is False
    assert sent is None
    mock_client.send_video.assert_awaited_once()
    mock_client.send_document.assert_not_awaited()
    assert issubclass(StopTransmission, Exception)


@pytest.mark.anyio
async def test_parallel_range_download_resumes_offset_on_retry(tmp_path):
    from bot import downloader as dl

    payload = bytes((i % 251) for i in range(4 * 1024 * 1024 + 128))
    seen_ranges = []
    fail_once = {"done": False}

    class _FlakyContent:
        def __init__(self, data: bytes, fail_mid: bool):
            self._data = data
            self._fail_mid = fail_mid

        async def iter_chunked(self, size: int):
            sent = 0
            for off in range(0, len(self._data), size):
                yield self._data[off:off + size]
                sent += 1
                if self._fail_mid and sent == 1:
                    raise RuntimeError("simulated drop")

    class _RangeResp:
        def __init__(self, data: bytes, fail_mid: bool):
            self.status = 206
            self.headers = {"Content-Type": "video/mp4"}
            self.content = _FlakyContent(data, fail_mid)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

    class _Session:
        def get(self, url, headers=None, **kwargs):
            rng = (headers or {}).get("Range", "")
            seen_ranges.append(rng)
            s_str, e_str = rng.replace("bytes=", "").split("-", 1)
            s, e = int(s_str), int(e_str)
            should_fail = (s == 0 and not fail_once["done"])
            if should_fail:
                fail_once["done"] = True
            return _RangeResp(payload[s:e + 1], should_fail)

    out = tmp_path / "resume.mp4"
    ok = await dl._parallel_range_download(
        _Session(),
        "https://cdn.example/resume.mp4",
        str(out),
        len(payload),
        None,
        "Demo",
        "1080p",
        None,
        connections=2,
    )
    assert ok is True
    assert out.read_bytes() == payload
    # Retry for the first worker must start at 1 MiB, not 0.
    assert any(r.startswith(f"bytes={1024 * 1024}-") for r in seen_ranges)
