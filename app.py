import io
import os
import re
import shutil
import subprocess
import tempfile
from urllib.parse import urlparse

from flask import Flask, jsonify, render_template, request, send_file
import yt_dlp

app = Flask(__name__)

ALLOWED_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
}


def is_valid_youtube_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
        return parsed.scheme in ("http", "https") and parsed.netloc.lower() in ALLOWED_HOSTS
    except ValueError:
        return False


def sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/*?:"<>|]', "", name).strip()
    return cleaned or "audio"


def parse_timestamp(value: str):
    """Parse SS, MM:SS, or HH:MM:SS into total seconds (float), or None if empty."""
    value = (value or "").strip()
    if not value:
        return None
    parts = value.split(":")
    if len(parts) > 3:
        raise ValueError("Use SS, MM:SS, or HH:MM:SS format.")
    try:
        nums = [float(p) for p in parts]
    except ValueError as exc:
        raise ValueError("Timestamps must contain only numbers and colons.") from exc
    if any(n < 0 for n in nums):
        raise ValueError("Timestamps cannot be negative.")
    if len(nums) == 1:
        return nums[0]
    if len(nums) == 2:
        return nums[0] * 60 + nums[1]
    return nums[0] * 3600 + nums[1] * 60 + nums[2]


def format_tag(seconds: float) -> str:
    total = int(seconds)
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}-{m:02d}-{s:02d}" if h else f"{m:02d}-{s:02d}"


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/download", methods=["POST"])
def download():
    if not shutil.which("ffmpeg"):
        return jsonify({"error": "FFmpeg is not installed or not in PATH."}), 500

    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    fmt = (data.get("format") or "mp3").lower()
    raw_start = data.get("start_time") or ""
    raw_end = data.get("end_time") or ""

    if not url or not is_valid_youtube_url(url):
        return jsonify({"error": "Please enter a valid YouTube URL."}), 400

    if fmt not in ("mp3", "wav"):
        return jsonify({"error": "Format must be 'mp3' or 'wav'."}), 400

    try:
        start_sec = parse_timestamp(raw_start)
        end_sec = parse_timestamp(raw_end)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    if start_sec is not None and end_sec is not None and end_sec <= start_sec:
        return jsonify({"error": "End time must be greater than start time."}), 400

    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            ydl_opts = {
                "format": "bestaudio/best",
                "noplaylist": True,
                "outtmpl": os.path.join(tmpdir, "source.%(ext)s"),
                "quiet": True,
                "no_warnings": True,
            }

            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=True)
                title = sanitize_filename(info.get("title", "audio"))

            source_files = [
                f for f in os.listdir(tmpdir) if f.startswith("source.")
            ]
            if not source_files:
                return jsonify({"error": "Source audio download failed."}), 500
            source_path = os.path.join(tmpdir, source_files[0])

            output_path = os.path.join(tmpdir, f"output.{fmt}")
            cmd = ["ffmpeg", "-y", "-i", source_path, "-vn"]
            if start_sec is not None:
                cmd.extend(["-ss", str(start_sec)])
            if end_sec is not None:
                cmd.extend(["-to", str(end_sec)])

            if fmt == "mp3":
                cmd.extend(["-c:a", "libmp3lame", "-b:a", "320k"])
            else:
                cmd.extend(["-c:a", "pcm_s16le"])

            cmd.append(output_path)

            result = subprocess.run(cmd, capture_output=True, text=True)
            if result.returncode != 0 or not os.path.exists(output_path):
                err_tail = (result.stderr or "").strip().splitlines()
                msg = err_tail[-1] if err_tail else "FFmpeg conversion failed."
                return jsonify({"error": f"Conversion error: {msg}"}), 500

            with open(output_path, "rb") as f:
                audio_bytes = io.BytesIO(f.read())

        suffix = ""
        if start_sec is not None or end_sec is not None:
            s_lbl = format_tag(start_sec) if start_sec is not None else "start"
            e_lbl = format_tag(end_sec) if end_sec is not None else "end"
            suffix = f"_{s_lbl}_to_{e_lbl}"

        audio_bytes.seek(0)
        mimetype = "audio/mpeg" if fmt == "mp3" else "audio/wav"
        return send_file(
            audio_bytes,
            mimetype=mimetype,
            as_attachment=True,
            download_name=f"{title}{suffix}.{fmt}",
        )

    except yt_dlp.utils.DownloadError as e:
        return jsonify({"error": f"Download error: {e}"}), 400
    except Exception as e:
        return jsonify({"error": f"Server error: {e}"}), 500


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=True)
