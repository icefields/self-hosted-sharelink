# Simple Share - Upload Tool

This is a small Python/Flask-based file upload server. It stores uploaded files in a local folder and returns a public URL. Uploads with a `.wav` extension are automatically transcoded to **mp3** and **opus** (via ffmpeg) alongside the original. A simple token-based authentication mechanism is included.

## 🔧 Setup Instructions

1. Clone the repository
2. Create and activate a Python virtual environment
3. Install dependencies

```bash
pip install flask python-dotenv
```

4. Install **ffmpeg** (required for the wav transcoding, see the WAV section below)

```bash
# Debian / Ubuntu
sudo apt install ffmpeg

# Arch
sudo pacman -S ffmpeg
```

The server also runs without ffmpeg: wav uploads still work, but both conversions are skipped and reported in the response with error code `1001` (see the conversion errors section).

## ⚙️ Configuration

Create a `.env` file in the same directory as `app.py` with the following content:

```
UPLOAD_TOKEN=abcde1234
PUBLIC_URL_BASE=https://yourdomain.net:port
UPLOAD_FOLDER=/home/youruser/shared-uploads
```

PUBLIC_URL_BASE is the url exposed to the public and will be returned by the script after upload (`PUBLIC_URL_BASE}/{filename}`). Point it at the built-in serving route or at a separate file server, see "Serving Uploaded Files".

UPLOAD_TOKEN is an arbitrary string to be used as authentication. It must be sent in the `X-Auth-Token` header of every upload request.

UPLOAD_FOLDER is the location on your server where the files will live. This directory will be served by the file server. 
Make sure the upload folder exists and is writable by the user running the app:

```bash
mkdir -p /home/youruser/shared-uploads
chmod 755 /home/youruser/shared-uploads
```

## 🚀 Run the Server

Activate your virtual environment:

```bash
source venv/bin/activate
```

Then run the app:

```bash
python app.py
```

The server will listen on `http://0.0.0.0:5011`.

## 🔐 Uploading a File (with Auth Token)

Use the following `curl` command to upload a file:

```bash
curl -k -X POST \
  -H "X-Auth-Token: abcde1234" \
  -F "file=@/path/to/your/file.mp4" \
  https://yourdomain.net:5011/upload
```

If the token is valid, you’ll receive a response like:

```json
{"public_url": "https://yourdomain.net:port/uuid-filename.mp4"}
```

(Actual key order in the response is alphabetical, `jsonify` sorts keys. Only the keys matter.)

## 🎵 WAV Auto-Transcoding

If the uploaded file has the `.wav` extension (case-insensitive: `.wav`, `.WAV`, ...), the server also converts it with ffmpeg and returns two extra urls. The converted files use the same generated name as the original, only the extension changes:

- **mp3** - `libmp3lame`, VBR highest quality (`-q:a 0`), metadata preserved (`-map_metadata 0`)
- **opus** - `libopus`, 160k VBR, `-application audio`, `-compression_level 10`, ogg container

Example:

```bash
curl -k -X POST \
  -H "X-Auth-Token: ***" \
  -F "file=@/path/to/your/song.wav" \
  https://yourdomain.net:5011/upload
```

Response:

```json
{"mp3": "https://yourdomain.net:port/3c561cfc.mp3",
 "opus": "https://yourdomain.net:port/3c561cfc.opus",
 "public_url": "https://yourdomain.net:port/3c561cfc.wav"}
```

The `"mp3"` and `"opus"` keys are only present when the corresponding conversion succeeded. Non-wav uploads return the plain `{"public_url": ...}` shown above.

### ⚠️ Conversion errors

A failed conversion never fails the upload: the original wav is always saved and `"public_url"` is always returned. Any conversion that could not be completed is reported in an `"errors"` array:

```json
{"errors": [
   {"cause": "mp3 conversion failed: Invalid data found when processing input",
    "code": 1002},
   {"cause": "opus conversion failed: Invalid data found when processing input",
    "code": 1003}],
 "public_url": "https://yourdomain.net:port/fc2f58f5.wav"}
```

Error codes:

- `1001` - ffmpeg is not installed on the server, both conversions were skipped
- `1002` - the mp3 conversion failed, see `cause` for the last ffmpeg error line
- `1003` - the opus conversion failed, see `cause` for the last ffmpeg error line

Partial output of a failed conversion is deleted, only complete files are served.

## 📂 Serving Uploaded Files

There are two ways to expose the stored files, choose one and point `PUBLIC_URL_BASE` accordingly:

1. **Built-in route (simplest).** The app serves stored files itself on the same port, at `GET /uploads/<filename>`. In this case set `PUBLIC_URL_BASE` to `https://yourdomain.net:5011/uploads`.

2. **Separate file server (recommended for public exposure).** Run any static file server against `UPLOAD_FOLDER` and point `PUBLIC_URL_BASE` at it. Example using Python’s built-in HTTP server:

```bash
cd /home/youruser/shared-uploads
python3 -m http.server 6011
```

With `PUBLIC_URL_BASE=https://yourdomain.net:6011`. In production prefer nginx or Caddy: proper HTTPS, caching and range requests for big files.

Make sure the chosen port is accessible and served over HTTPS, if needed.

## ✅ Running the Tests

Activate your virtual environment and install the test dependency:

```bash
source venv/bin/activate
pip install pytest
```

Then run the suite from the repository root:

```bash
python -m pytest test_app.py -v
```

Each test runs against an isolated Flask test client with its own temporary upload folder: no running server, no network access needed. Tests that require ffmpeg (or ffprobe) are skipped automatically when it is not on PATH, so the suite also passes on a machine without it.

## Auto Cleanup

You might want to periodically cleanup the upload directory.

```
sudo vim /etc/tmpfiles.d/upload-cleanup.conf
```
add this line (replace the amount of days to keep the files, path, user and group)
```
D /home/youruser/shared-uploads 0755 youruser youruser 7d
```
To apply it immediately:
```
sudo systemd-tmpfiles --clean
```
systemd will take care of running this, without further configuration.

## 🛡️ Security Notes

* Authentication uses a static token passed via the `X-Auth-Token` header.
* Do not expose this service directly to the internet without:

  * HTTPS
  * Firewall rules
  * Possibly IP whitelisting or rate limiting
* For production, consider stronger authentication mechanisms (e.g. API keys, OAuth, or JWT).

## ✅ To-Do

* Add file size/type restrictions
* Add logging or rate limiting
* Dockerize the application
* Systemd service integration for persistence
