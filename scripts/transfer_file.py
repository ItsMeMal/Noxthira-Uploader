#!/usr/bin/env python3
"""Resumably transfer a workspace file to a Noxthira Uploader upload URL."""

import argparse
import json
from pathlib import Path
import time
import urllib.error
import urllib.request


def request_json(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=60) as response:
        return json.loads(response.read().decode("utf-8"))


def send_chunk(url: str, content_type: str, start: int, total: int, chunk: bytes) -> dict:
    end = start + len(chunk) - 1
    request = urllib.request.Request(
        url,
        data=chunk,
        method="PUT",
        headers={
            "Content-Type": content_type,
            "Content-Range": f"bytes {start}-{end}/{total}",
        },
    )
    with urllib.request.urlopen(request, timeout=300) as response:
        return json.loads(response.read().decode("utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True, help="One-time upload URL returned by MCP.")
    parser.add_argument("--file", required=True, type=Path)
    parser.add_argument("--content-type", required=True)
    parser.add_argument("--chunk-size", type=int, default=8 * 1024 * 1024)
    args = parser.parse_args()

    path = args.file.resolve()
    if not path.is_file():
        parser.error(f"File not found: {path}")
    if args.chunk_size < 256 * 1024:
        parser.error("--chunk-size must be at least 256 KiB.")

    total = path.stat().st_size
    if total <= 0:
        parser.error("File is empty.")

    state = request_json(args.url)
    offset = int(state.get("received_bytes", 0))
    if state.get("status") == "ready":
        print("Upload already complete.")
        return 0
    if offset > total:
        parser.error("Server upload offset is larger than the local file.")

    with path.open("rb") as source:
        while offset < total:
            source.seek(offset)
            chunk = source.read(min(args.chunk_size, total - offset))
            attempts = 0
            while True:
                try:
                    result = send_chunk(args.url, args.content_type, offset, total, chunk)
                    offset = int(result.get("received_bytes", offset + len(chunk)))
                    print(f"Transferred {offset:,}/{total:,} bytes ({offset / total:.1%})")
                    break
                except urllib.error.HTTPError as exc:
                    if exc.code == 409:
                        state = request_json(args.url)
                        new_offset = int(state.get("received_bytes", 0))
                        if state.get("status") == "ready":
                            print("Upload already complete.")
                            return 0
                        if new_offset != offset:
                            offset = new_offset
                            break
                    attempts += 1
                    if attempts >= 5:
                        raise
                    time.sleep(min(2**attempts, 15))
                except (urllib.error.URLError, TimeoutError, OSError):
                    attempts += 1
                    if attempts >= 5:
                        raise
                    time.sleep(min(2**attempts, 15))
                    state = request_json(args.url)
                    offset = int(state.get("received_bytes", 0))
                    source.seek(offset)
                    chunk = source.read(min(args.chunk_size, total - offset))

    final_state = request_json(args.url)
    if final_state.get("status") != "ready":
        raise RuntimeError(f"Server did not finalize the upload: {final_state}")
    print(f"Transfer complete. Upload ID: {final_state.get('upload_id')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
