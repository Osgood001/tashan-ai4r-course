#!/usr/bin/env python3
"""Publish course files to the existing Gallery using its web HTTP API.

The public /openapi/v1/galleries endpoint only creates Galleries; updating an
existing Gallery currently requires /api/v1/gallery and its draft/publish APIs.
Credentials come exclusively from MODELSCOPE_API_TOKEN, never repository files.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys
import time
from urllib.parse import urlsplit

import requests

BASE = "https://modelscope.cn"


class SyncError(RuntimeError):
    pass


def safe_path(name):
    parts = PurePosixPath(name).parts
    if not name or "\\" in name or name.startswith("/") or any(p in {".", ".."} or p.startswith(".") for p in parts):
        raise SyncError(f"Unsafe or hidden repository path: {name}")
    return name


def manifest(root, config):
    import fnmatch
    entry = safe_path(config["entry_file"])
    category = config.get("category", "website")
    suffixes = {"notebook": ".ipynb", "website": ".html", "pdf": ".pdf", "file": None}
    if category not in suffixes or (suffixes[category] and Path(entry).suffix.lower() != suffixes[category]):
        raise SyncError("Configured entry/category mismatch")
    tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=root).decode().split("\0")
    generated = []
    for directory in config.get("generated_dirs", []):
        folder = root / safe_path(directory)
        if not folder.resolve().is_relative_to(root):
            raise SyncError("Generated directory escapes repository")
        generated += [p.relative_to(root).as_posix() for p in folder.rglob("*") if p.is_file()]
    include, exclude = config["include"], config.get("exclude", [])
    paths = []
    for name in sorted(set(tracked + generated)):
        if not name or not any(fnmatch.fnmatchcase(name, pattern) for pattern in include):
            continue
        if any(fnmatch.fnmatchcase(name, pattern) for pattern in exclude):
            continue
        if any(part.startswith(".") or part == "__pycache__" for part in PurePosixPath(name).parts):
            continue
        safe_path(name)
        p = root / name
        if not p.is_file():
            continue
        if p.is_symlink() or not p.resolve().is_relative_to(root):
            raise SyncError(f"Unsupported symlink/path: {name}")
        if p.stat().st_size > config.get("max_file_bytes", 5 * 1024 * 1024):
            raise SyncError(f"File exceeds configured size budget: {name}")
        if p.suffix.lower() == ".ipynb":
            nb = json.loads(p.read_text())
            if not any("".join(c.get("source", [])).strip() for c in nb.get("cells", [])):
                raise SyncError(f"Notebook has no content: {name}")
        paths.append(name)
    if not paths or config["entry_file"] not in paths:
        raise SyncError("The configured entry file must be in the publication manifest")
    if len(paths) > config.get("max_files", 50):
        raise SyncError(f"Selected {len(paths)} files, exceeding the configured client budget")
    return paths


class GalleryClient:
    def __init__(self, token: str, gid: str):
        self.gid = gid
        self.session = requests.Session()
        self.session.headers["Authorization"] = "Bearer " + token
        # ModelScope's legacy Gallery API uses m_session_id for owner permissions.
        self.session.cookies.set("m_session_id", token, domain="modelscope.cn", path="/")

    def api(self, method: str, path: str, **kwargs):
        try:
            response = self.session.request(method, BASE + path, timeout=(15, 180), **kwargs)
            if not response.ok:
                raise SyncError(f"Gallery {method} {path}: HTTP {response.status_code}")
            body = response.json()
        except (requests.RequestException, ValueError) as exc:
            # Do not log exception text: it may contain credentials or signed URLs.
            raise SyncError(f"Gallery {method} {path}: {type(exc).__name__}") from None
        if body.get("Success") is False or str(body.get("Code", 200)) != "200":
            raise SyncError(f"Gallery {method} {path}: API error code {body.get('Code')}")
        if "Data" not in body:
            raise SyncError(f"Gallery {method} {path}: missing Data")
        return body["Data"]

    def gallery(self):
        return self.api("GET", "/api/v1/gallery", params={"Gid": self.gid})["Gallery"]

    def upload_urls(self, names):
        data = self.api("POST", "/api/v1/gallery/square/files/upload", json={"Gid": self.gid, "FileNames": names})
        urls = {item["Filename"]: item.get("Url", "") for item in data["Urls"]}
        if set(urls) != set(names) or any(urlsplit(u).scheme != "https" or not urlsplit(u).hostname for u in urls.values()):
            raise SyncError("Upload API returned missing or invalid upload URLs")
        return urls

    def upload(self, root, name, url):
        for attempt in range(3):
            try:
                # A separate request prevents the ModelScope credential being sent to OSS.
                # Stream smaller chunks instead of sending a large bytes object
                # in one socket write. Reopen for each retry so the body restarts.
                with (root / name).open("rb") as body:
                    response = requests.put(url, data=body, headers={
                        "Content-Type": "application/octet-stream", "x-oss-meta-author": "aliy",
                    }, timeout=(60, 180), allow_redirects=False)
                if response.ok:
                    print(f"Uploaded: {name}", flush=True)
                    return
                status = response.status_code
                if status not in {403, 408, 429, 500, 502, 503, 504}:
                    raise SyncError(f"Upload failed: {name}, HTTP {status}")
            except requests.RequestException as exc:
                status = type(exc).__name__
            if attempt < 2:
                print(f"Retrying upload: {name}, {status}, attempt {attempt + 2}/3", flush=True)
                time.sleep(2 ** attempt)
                # Refresh expiring signed URLs before retrying the idempotent PUT.
                url = self.upload_urls([name])[name]
        raise SyncError(f"Upload failed after retries: {name}, {status}")


def fingerprint(gallery):
    # Abort if a person changes published content/metadata during the upload.
    keys = ("Name", "Owner", "Path", "Category", "EntryFile", "Files", "Label", "Private", "GmtUpdated")
    return {key: gallery.get(key) for key in keys}


def publish(client, root, paths, config):
    original = client.gallery()
    if original.get("Owner") != config["owner"] or original.get("Role") not in {"admin", "write"}:
        raise SyncError("Token must have admin or write access to the configured owner Gallery")
    entry = safe_path(config["entry_file"])
    category = config.get("category", "website")
    suffixes = {"notebook": ".ipynb", "website": ".html", "pdf": ".pdf", "file": None}
    if entry not in paths or category not in suffixes or (suffixes[category] and Path(entry).suffix.lower() != suffixes[category]):
        raise SyncError("Gallery entry/category is incompatible with the selected files")
    # Request URLs in small batches and use them immediately, before they expire.
    for start in range(0, len(paths), 6):
        batch = paths[start:start + 6]
        urls = client.upload_urls(batch)
        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(lambda name: client.upload(root, name, urls[name]), batch))
    draft = client.api("GET", "/api/v1/gallery/square/files", params={"Gid": client.gid, "Draft": True})
    sizes = {f["FileName"]: f.get("Size") for f in draft["Files"]}
    if any(sizes.get(name) != (root / name).stat().st_size for name in paths):
        raise SyncError("Draft is incomplete or has incorrect file sizes; publication aborted")
    if fingerprint(client.gallery()) != fingerprint(original):
        raise SyncError("Gallery changed during upload; publication aborted. Run the workflow again.")
    client.api("PUT", "/api/v1/gallery", json={
        "Gid": client.gid, "Name": original["Name"], "Owner": original["Owner"],
        "Category": category, "EntryFile": entry,
        "Files": json.dumps(paths, ensure_ascii=False),
        "Label": json.dumps(original.get("Label", []), ensure_ascii=False),
        "Private": int(config.get("private", False)), "Action": "open",
    })
    client.api("PUT", "/api/v1/gallery/publish", json={"Gid": client.gid})
    result = client.gallery()
    if set(result["Files"]) != set(paths) or bool(result.get("Private")) != config.get("private", False) or result.get("EntryFile") != entry or result.get("Category") != category:
        raise SyncError("Published Gallery metadata does not match the expected course")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--config", default="gallery-sync.json")
    parser.add_argument("--dry-run", action="store_true", help="Validate/list without network or credentials")
    args = parser.parse_args()
    root = args.root.resolve()
    config = json.loads((root / args.config).read_text())
    if not isinstance(config.get("private", False), bool):
        raise SyncError("private must be a JSON boolean")
    for field in ("owner", "gallery_id", "entry_file", "include"):
        if not config.get(field):
            raise SyncError(f"Missing configuration: {field}")
    paths = manifest(root, config)
    print(f"Gallery manifest: {len(paths)} files")
    if args.dry_run:
        print("\n".join(paths))
        return
    token = os.environ.get("MODELSCOPE_API_TOKEN", "").strip()
    if not token:
        raise SyncError("Set the MODELSCOPE_API_TOKEN repository Actions Secret")
    result = publish(GalleryClient(token, config["gallery_id"]), root, paths, config)
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    summary = f"Published {len(paths)} files from commit `{commit}` to Gallery `{config['gallery_id']}`.\n"
    if result.get("CsiPending"):
        summary += "\nAwaiting content review (download URLs can be empty):\n" + "\n".join(f"- `{p}`" for p in result["CsiPending"]) + "\n"
    print(summary)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as out:
            out.write(summary)


if __name__ == "__main__":
    try:
        main()
    except SyncError as exc:
        print(f"Gallery sync failed: {exc}", file=sys.stderr)
        sys.exit(1)
