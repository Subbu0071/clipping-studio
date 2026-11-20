"""Safely import local or permitted online videos into the input directory."""

import argparse
import hashlib
import ipaddress
import json
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from core.batch_clips import run_batch
from core.clip_video import ClipError, media_duration, probe_media
from core.detect_highlights import detect_candidates


VIDEO_EXTENSIONS = {".avi", ".m4v", ".mkv", ".mov", ".mp4", ".webm"}
PROGRESS_RE = re.compile(r"\[download\].*?(\d+(?:\.\d+)?)%")


def run_command(command):
    try:
        return subprocess.run(command, capture_output=True, text=True, check=False)
    except OSError as exc:
        raise ClipError(f"Could not execute {command[0]}: {exc}") from exc


def _host_is_public(hostname):
    if not hostname:
        raise ClipError("URL must include a hostname")
    try:
        addresses = {item[4][0] for item in socket.getaddrinfo(hostname, None)}
    except socket.gaierror as exc:
        raise ClipError(f"Could not resolve URL host: {hostname}") from exc
    for address in addresses:
        parsed = ipaddress.ip_address(address)
        if parsed.is_private or parsed.is_loopback or parsed.is_link_local or parsed.is_multicast or parsed.is_reserved or parsed.is_unspecified:
            raise ClipError("URL resolves to a private or internal-network address")
    return True


def validate_url(url, check_redirects=True):
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme.lower() not in {"http", "https"} or parsed.username or parsed.password:
        raise ClipError("URL must use http or https without embedded credentials")
    _host_is_public(parsed.hostname)
    if not check_redirects:
        return url

    class SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, request, newurl, code, msg, headers, origin_req_host, unverifiable):
            validate_url(newurl, check_redirects=False)
            return super().redirect_request(request, newurl, code, msg, headers, origin_req_host, unverifiable)

    opener = urllib.request.build_opener(SafeRedirectHandler)
    request = urllib.request.Request(url, method="HEAD")
    try:
        with opener.open(request, timeout=10):
            pass
    except urllib.error.HTTPError as exc:
        if exc.code not in {405, 501}:
            raise ClipError(f"URL preflight failed: HTTP {exc.code}") from exc
        try:
            with opener.open(urllib.request.Request(url, headers={"Range": "bytes=0-0"}), timeout=10):
                pass
        except urllib.error.URLError as fallback_exc:
            raise ClipError(f"URL preflight failed: {fallback_exc.reason}") from fallback_exc
    except urllib.error.URLError as exc:
        raise ClipError(f"URL preflight failed: {exc.reason}") from exc
    return url


def _safe_name(name):
    candidate = Path(name).name
    if candidate != name or candidate in {"", ".", ".."} or "\x00" in candidate:
        raise ClipError(f"Unsafe video filename: {name}")
    suffix = Path(candidate).suffix.lower()
    if suffix not in VIDEO_EXTENSIONS:
        raise ClipError(f"Unsupported video filename extension: {candidate}")
    return candidate


def _hash_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as video_file:
        for block in iter(lambda: video_file.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def validate_video(path):
    metadata = probe_media(path)
    if not any(stream.get("codec_type") == "video" for stream in metadata.get("streams", [])):
        raise ClipError("Imported file has no playable video stream")
    duration = media_duration(metadata)
    if duration <= 0:
        raise ClipError("Imported video has no positive duration")
    return metadata


def _store_file(source, input_dir, filename=None, reuse_existing=False):
    input_dir.mkdir(parents=True, exist_ok=True)
    name = _safe_name(filename or source.name)
    destination = (input_dir / name).resolve()
    if destination == source.resolve():
        raise ClipError("Source file is already in the input directory")
    source_hash = _hash_file(source)
    for existing in input_dir.iterdir():
        if existing.is_file() and existing.resolve() != source.resolve() and existing.suffix.lower() in VIDEO_EXTENSIONS:
            if _hash_file(existing) == source_hash:
                if reuse_existing:
                    validate_video(existing)
                    return existing
                raise ClipError(f"Duplicate video already exists: {existing}")
    if destination.exists():
        if _hash_file(destination) == source_hash:
            if reuse_existing:
                validate_video(destination)
                return destination
            raise ClipError(f"Duplicate video already exists: {destination}")
        raise ClipError(f"Destination already exists and will not be overwritten: {destination}")
    shutil.copy2(source, destination)
    return destination


def check_ytdlp():
    executable = shutil.which("yt-dlp")
    if executable is None:
        raise ClipError("yt-dlp is required for URL imports; install it separately and retry")
    return executable


def download_url(url, input_dir):
    validate_url(url)
    executable = check_ytdlp()
    input_dir.mkdir(parents=True, exist_ok=True)
    temporary_dir = Path(tempfile.mkdtemp(prefix=".video-import-", dir=input_dir))
    try:
        template = temporary_dir / f"download-{uuid.uuid4().hex}.%(ext)s"
        command = [executable, "--no-playlist", "--newline", "--progress", "--output", str(template), url]
        result = run_command(command)
        for line in (result.stdout + result.stderr).splitlines():
            match = PROGRESS_RE.search(line)
            if match:
                print(f"Download progress: {match.group(1)}%")
        if result.returncode != 0:
            detail = result.stderr.strip() or "yt-dlp failed"
            raise ClipError(detail)
        downloads = [path for path in temporary_dir.iterdir() if path.is_file() and path.suffix.lower() in VIDEO_EXTENSIONS]
        if len(downloads) != 1:
            raise ClipError("yt-dlp did not produce exactly one video file")
        downloaded = downloads[0]
        extension = downloaded.suffix.lower()
        filename = f"imported_{_hash_file(downloaded)[:12]}{extension}"
        return _store_file(downloaded, input_dir, filename)
    finally:
        shutil.rmtree(temporary_dir, ignore_errors=True)


def import_local(path, input_dir, reuse_existing=False):
    source = path.resolve()
    if not source.is_file():
        raise ClipError(f"Local video does not exist: {path}")
    _safe_name(source.name)
    validate_video(source)
    destination = _store_file(source, input_dir, reuse_existing=reuse_existing)
    validate_video(destination)
    return destination


def write_manifest(path, manifest):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def parse_args():
    parser = argparse.ArgumentParser(description="Import a local or permitted online video safely.")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--file", type=Path, help="Local video file")
    source.add_argument("--url", help="HTTP(S) video URL you own or may download")
    parser.add_argument("--input-dir", type=Path, default=Path("input"))
    parser.add_argument("--detect-highlights", action="store_true")
    parser.add_argument("--output-manifest", type=Path)
    parser.add_argument("--clips-output-dir", type=Path)
    parser.add_argument("--max-clips", type=int, default=5)
    parser.add_argument("--min-duration", type=float, default=3.0)
    parser.add_argument("--max-duration", type=float, default=8.0)
    return parser.parse_args()


def main():
    args = parse_args()
    try:
        destination = import_local(args.file, args.input_dir) if args.file else download_url(args.url, args.input_dir)
        print(f"Imported: {destination}")
        if args.detect_highlights:
            if not args.output_manifest or not args.clips_output_dir:
                raise ClipError("--detect-highlights requires --output-manifest and --clips-output-dir")
            manifest = detect_candidates(destination, args.max_clips, args.min_duration, args.max_duration)
            write_manifest(args.output_manifest, manifest)
            results = run_batch(destination, args.output_manifest, args.clips_output_dir)
            if any(not success for _, success, _ in results):
                return 1
    except (ClipError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
