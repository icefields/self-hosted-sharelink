"""Unit tests for the sharelink upload server.

Run from the repo root with the venv active:

    python -m pytest test_app.py -v

Each test gets a fresh app instance with an isolated temporary upload
folder: no running server and no network access are needed. Tests that
need ffmpeg (or ffprobe) are skipped automatically when it is not on
PATH, so the suite also passes on a box without it.
"""

import importlib
import io
import os
import shutil
import struct
import subprocess
import wave

import pytest

TEST_TOKEN = "testtoken"
PUBLIC_URL_BASE = "https://example.test"

HAS_FFMPEG = shutil.which("ffmpeg") is not None
HAS_FFPROBE = shutil.which("ffprobe") is not None


def make_wav_bytes(frames=8000):
    """Build a small in-memory mono 8 kHz 16-bit wav (no ffmpeg needed)."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(struct.pack("<h", 0) * frames)
    return buf.getvalue()


@pytest.fixture
def server(tmp_path, monkeypatch):
    """Fresh app bound to an isolated upload folder.

    Yields (client, upload_dir, module); module is the reloaded app module,
    useful for asserting on the ERR_* constants.
    """
    monkeypatch.setenv("UPLOAD_TOKEN", TEST_TOKEN)
    monkeypatch.setenv("PUBLIC_URL_BASE", PUBLIC_URL_BASE)
    monkeypatch.setenv("UPLOAD_FOLDER", str(tmp_path))
    import app as app_module
    module = importlib.reload(app_module)
    module.app.config["TESTING"] = True
    with module.app.test_client() as client:
        yield client, tmp_path, module


def post_upload(client, filename, content=b"hello world", token=TEST_TOKEN):
    """POST a single file to /upload with the given auth token."""
    return client.post(
        "/upload",
        data={"file": (io.BytesIO(content), filename)},
        headers={"X-Auth-Token": token},
    )


def url_stem(public_url):
    """Generated file name without extension, taken from a public_url."""
    return os.path.splitext(os.path.basename(public_url))[0]


# --- authentication ----------------------------------------------------------

def test_wrong_token_rejected(server):
    client, _, _ = server
    r = post_upload(client, "a.txt", token="wrongtoken")
    assert r.status_code == 401
    assert r.get_json() == {"error": "Unauthorized"}


# --- request validation -----------------------------------------------------

def test_missing_file_part_rejected(server):
    client, _, _ = server
    r = client.post("/upload", headers={"X-Auth-Token": TEST_TOKEN})
    assert r.status_code == 400
    assert r.get_json() == {"error": "No file part"}


def test_empty_filename_rejected(server):
    client, _, _ = server
    r = client.post("/upload",
                    data={"file": (io.BytesIO(b"x"), "")},
                    headers={"X-Auth-Token": TEST_TOKEN})
    assert r.status_code == 400
    assert r.get_json() == {"error": "No selected file"}


# --- plain uploads (no transcoding) -----------------------------------------

def test_plain_file_upload(server):
    client, upload_dir, _ = server
    r = post_upload(client, "notes.txt", b"just text")
    assert r.status_code == 200
    data = r.get_json()
    assert set(data) == {"public_url"}
    assert data["public_url"].startswith(PUBLIC_URL_BASE)
    assert data["public_url"].endswith(".txt")
    saved = [p.name for p in upload_dir.iterdir()]
    assert saved == [os.path.basename(data["public_url"])]


def test_compound_extension_preserved(server):
    client, _, _ = server
    r = post_upload(client, "archive.tar.gz", b"\x1f\x8b nothing")
    assert r.status_code == 200
    assert r.get_json()["public_url"].endswith(".tar.gz")


def test_stored_file_is_served(server):
    client, upload_dir, _ = server
    (upload_dir / "deadbeef.txt").write_bytes(b"served content")
    r = client.get("/uploads/deadbeef.txt")
    assert r.status_code == 200
    assert r.data == b"served content"


# --- wav transcoding ---------------------------------------------------------

@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg not on PATH")
def test_wav_upload_converts_to_mp3_and_opus(server):
    client, upload_dir, _ = server
    r = post_upload(client, "song.wav", make_wav_bytes())
    assert r.status_code == 200
    data = r.get_json()
    # upload succeeded: public url always present, both conversions done
    assert set(data) == {"public_url", "mp3", "opus"}
    stem = url_stem(data["public_url"])
    assert data["public_url"].endswith(".wav")
    assert data["mp3"] == f"{PUBLIC_URL_BASE}/{stem}.mp3"
    assert data["opus"] == f"{PUBLIC_URL_BASE}/{stem}.opus"
    files_on_disk = sorted(p.name for p in upload_dir.iterdir())
    assert files_on_disk == sorted([f"{stem}.wav", f"{stem}.mp3", f"{stem}.opus"])
    for name in files_on_disk:
        assert (upload_dir / name).stat().st_size > 0
    # container sanity: mp3 = mpeg frame sync or ID3 header, opus = ogg magic
    mp3_head = (upload_dir / f"{stem}.mp3").read_bytes()[:3]
    ogg_head = (upload_dir / f"{stem}.opus").read_bytes()[:4]
    assert (mp3_head[0] == 0xFF and (mp3_head[1] & 0xE0) == 0xE0) or \
        mp3_head[:3] == b"ID3"
    assert ogg_head == b"OggS"


@pytest.mark.skipif(not HAS_FFPROBE, reason="ffprobe not on PATH")
def test_converted_files_have_expected_codecs(server):
    client, upload_dir, _ = server
    r = post_upload(client, "song.wav", make_wav_bytes())
    stem = url_stem(r.get_json()["public_url"])

    def codec_of(path):
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "a:0",
             "-show_entries", "stream=codec_name", "-of", "csv=p=0", str(path)],
            check=True, capture_output=True, text=True)
        return probe.stdout.strip()

    assert codec_of(upload_dir / f"{stem}.mp3") == "mp3"
    assert codec_of(upload_dir / f"{stem}.opus") == "opus"


@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg not on PATH")
def test_uppercase_wav_extension_converted(server):
    client, _, _ = server
    r = post_upload(client, "SONG.WAV", make_wav_bytes())
    assert r.status_code == 200
    data = r.get_json()
    assert data["public_url"].endswith(".WAV")
    assert data["mp3"].endswith(".mp3")
    assert data["opus"].endswith(".opus")
    assert "errors" not in data


# --- conversion failures (upload still succeeds) -----------------------------

@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg not on PATH")
def test_corrupt_wav_reports_both_conversion_errors(server):
    client, upload_dir, module = server
    r = post_upload(client, "fake.wav", b"not really audio at all")
    assert r.status_code == 200
    data = r.get_json()
    # public url is still returned, the original file is still kept
    assert data["public_url"].endswith(".wav")
    assert "mp3" not in data
    assert "opus" not in data
    assert [e["code"] for e in data["errors"]] == \
        [module.ERR_MP3_FAILED, module.ERR_OPUS_FAILED]
    for e in data["errors"]:
        assert e["cause"]
    # only the wav remains, no partial conversions left on disk
    assert [p.name for p in upload_dir.iterdir()] == \
        [os.path.basename(data["public_url"])]


def test_ffmpeg_missing_skips_conversion(server, monkeypatch):
    client, upload_dir, module = server
    monkeypatch.setenv("PATH", "/nonexistent")
    r = post_upload(client, "song.wav", make_wav_bytes())
    assert r.status_code == 200
    data = r.get_json()
    assert data["public_url"].endswith(".wav")
    assert "mp3" not in data
    assert "opus" not in data
    assert data["errors"] == [{
        "code": module.ERR_FFMPEG_MISSING,
        "cause": "ffmpeg not installed, skipped conversion",
    }]
    # the wav itself is saved and served regardless
    assert [p.name for p in upload_dir.iterdir()] == \
        [os.path.basename(data["public_url"])]


@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg not on PATH")
def test_opus_failure_still_returns_mp3(server, monkeypatch):
    client, upload_dir, module = server
    real_run = subprocess.run

    def failing_run(args, **kwargs):
        if str(args[-1]).endswith(".opus"):
            # simulate ffmpeg dying half way, leaving partial output behind
            with open(args[-1], "wb") as fh:
                fh.write(b"partial garbage")
            raise subprocess.CalledProcessError(
                1, args, stderr="Error opening input: boom")
        return real_run(args, **kwargs)

    monkeypatch.setattr(subprocess, "run", failing_run)

    r = post_upload(client, "song.wav", make_wav_bytes())
    assert r.status_code == 200
    data = r.get_json()
    stem = url_stem(data["public_url"])
    # mp3 succeeded, opus failed: one url + one error
    assert "mp3" in data
    assert "opus" not in data
    assert [e["code"] for e in data["errors"]] == [module.ERR_OPUS_FAILED]
    assert "boom" in data["errors"][0]["cause"]
    # partial opus output is removed, mp3 and wav stay
    assert (upload_dir / f"{stem}.mp3").exists()
    assert (upload_dir / f"{stem}.wav").exists()
    assert not (upload_dir / f"{stem}.opus").exists()
