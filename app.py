from flask import Flask, request, jsonify
from dotenv import load_dotenv
import os
import uuid
import hashlib
import shutil
import subprocess
from flask import send_from_directory

# Load environment variables from .env
load_dotenv()
SECRET_TOKEN = os.getenv("UPLOAD_TOKEN")
UPLOAD_FOLDER = os.getenv("UPLOAD_FOLDER")
PUBLIC_URL_BASE = os.getenv("PUBLIC_URL_BASE")

app = Flask(__name__)

# Directory to store uploaded files
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER

# Ensure the directory exists
if not os.path.exists(UPLOAD_FOLDER):
    os.makedirs(UPLOAD_FOLDER)

# create index if not exists
indexPath = UPLOAD_FOLDER + "/index.html"
if not os.path.exists(indexPath):
    with open(indexPath, "w", encoding="utf-8"):
        pass

compound_exts = [".tar.gz", ".tar.bz2", ".tar.xz", ".tar.zst", ".tar.7z", ".tar.Z", ".tar.lz", ".tar.lzma", ".tar.lzo", ".user.js", ".min.js", ".d.ts", ".test.js", ".module.css"]

# Error codes reported in the "errors" array of an upload response
# when a wav conversion cannot be completed
ERR_FFMPEG_MISSING = 1001    # ffmpeg is not installed on the server
ERR_MP3_FAILED = 1002        # conversion to mp3 failed
ERR_OPUS_FAILED = 1003       # conversion to opus failed


def ffmpeg_cause(e):
    """Return the last non-empty stderr line of a failed ffmpeg run."""
    lines = [ln for ln in (e.stderr or "").strip().splitlines() if ln.strip()]
    return lines[-1] if lines else str(e)


# Route to handle file upload
@app.route('/upload', methods=['POST'])
def upload_file():
    token = request.headers.get('X-Auth-Token')
    if token != SECRET_TOKEN:
        return jsonify({"error": "Unauthorized"}), 401

    if 'file' not in request.files:
        return jsonify({"error": "No file part"}), 400
    
    file = request.files['file']
    
    if file.filename == '':
        return jsonify({"error": "No selected file"}), 400

    # CALCULATE EXTENSION
    # Simple, only handle single extension, this also handles filename.
    #   filename = str(uuid.uuid4())[:8] + os.path.splitext(file.filename)[1]
    # Simple extension + handles tar.gz
    #   ext = ".tar.gz" if file.filename.endswith(".tar.gz") else os.path.splitext(file.filename)[1]
    # Handle multiple double extensions from a list:  
    original_filename = file.filename
    lower_filename = original_filename.lower()
    ext = next((ce for ce in compound_exts if lower_filename.endswith(ce)), None)
    if not ext:     # Fallback to single extension or empty string if none
        ext = os.path.splitext(original_filename)[1]  # Includes the leading dot or ''
    
    # BUILD FILE PATH
    filename = str(uuid.uuid4())[:8] + ext
    file_path = os.path.join(app.config['UPLOAD_FOLDER'], filename)
    file.save(file_path)

    public_url = f"{PUBLIC_URL_BASE}/{filename}"
    response = {"public_url": public_url}

    # WAV TRANSCODING: also produce mp3 and opus, same name, different extension.
    # A failed conversion never fails the upload: the original wav is always
    # returned, with an "errors" array explaining what was skipped.
    if ext.lower() == ".wav":
        stem = os.path.splitext(filename)[0]
        mp3_path = os.path.join(app.config['UPLOAD_FOLDER'], f"{stem}.mp3")
        opus_path = os.path.join(app.config['UPLOAD_FOLDER'], f"{stem}.opus")
        errors = []

        if shutil.which("ffmpeg") is None:
            errors.append({
                "code": ERR_FFMPEG_MISSING,
                "cause": "ffmpeg not installed, skipped conversion",
            })
        else:
            conversions = [
                # mp3: LAME VBR V0 (highest quality), keep metadata
                ("mp3", mp3_path, ERR_MP3_FAILED, [
                    "-map_metadata", "0",
                    "-c:a", "libmp3lame",
                    "-q:a", "0",
                ]),
                # opus: 160k VBR in an ogg container
                ("opus", opus_path, ERR_OPUS_FAILED, [
                    "-vn",
                    "-c:a", "libopus",
                    "-application", "audio",
                    "-b:a", "160k",
                    "-compression_level", "10",
                    "-vbr", "on",
                    "-f", "ogg",
                ]),
            ]
            for key, out_path, err_code, codec_args in conversions:
                try:
                    subprocess.run(
                        ["ffmpeg", "-i", file_path, *codec_args, out_path],
                        check=True, capture_output=True, text=True)
                except subprocess.CalledProcessError as e:
                    # Remove any partial output, a broken file must never be served
                    if os.path.exists(out_path):
                        os.remove(out_path)
                    errors.append({
                        "code": err_code,
                        "cause": f"{key} conversion failed: {ffmpeg_cause(e)}",
                    })
                else:
                    response[key] = f"{PUBLIC_URL_BASE}/{stem}.{key}"

        if errors:
            response["errors"] = errors

    return jsonify(response), 200

@app.route('/uploads/<filename>')
def uploaded_file(filename):
    return send_from_directory(app.config['UPLOAD_FOLDER'], filename)

if __name__ == '__main__':
    app.run(debug=False, host="0.0.0.0", port=5011, threaded=True)

