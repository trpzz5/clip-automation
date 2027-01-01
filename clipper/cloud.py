"""Cloud helpers: encrypted secrets kept between GitHub Actions runs, and clip storage in a GitHub Release."""
from __future__ import annotations

import json
import os
import subprocess
import time

STATE_DIR = os.environ.get("STATE_DIR", "")
IS_CLOUD = bool(os.environ.get("GITHUB_ACTIONS"))
CLIP_RELEASE = "clip-storage"


def _fernet():
    from cryptography.fernet import Fernet
    key = os.environ.get("STATE_KEY")
    if not key:
        raise RuntimeError("STATE_KEY secret is not set")
    return Fernet(key.encode())


def save_secret(name: str, value: str) -> None:
    """Store a value encrypted in the state folder (committed to the state branch)."""
    path = os.path.join(STATE_DIR, f"{name}.enc")
    with open(path, "wb") as f:
        f.write(_fernet().encrypt(value.encode()))


def load_secret(name: str) -> str | None:
    path = os.path.join(STATE_DIR, f"{name}.enc")
    if not os.path.exists(path):
        return None
    with open(path, "rb") as f:
        return _fernet().decrypt(f.read()).decode()


# ---------- Instagram token with automatic 60-day renewal ----------

def instagram_token() -> str | None:
    from . import igapi
    meta_path = os.path.join(STATE_DIR, "ig_token_meta.json")
    token = load_secret("ig_token") if STATE_DIR else None
    meta = json.load(open(meta_path)) if os.path.exists(meta_path) else {}
    if not token:
        token = os.environ.get("IG_TOKEN")
        meta = {"saved": time.time()}
        if token and STATE_DIR:
            save_secret("ig_token", token)
            json.dump(meta, open(meta_path, "w"))
    if token and STATE_DIR and time.time() - meta.get("saved", 0) > 7 * 86400:
        try:
            token = igapi.refresh_token(token)
            save_secret("ig_token", token)
            json.dump({"saved": time.time()}, open(meta_path, "w"))
            print("  [ig] access token renewed for another 60 days")
        except Exception as e:
            print(f"  [ig] token renewal failed: {e}")
    return token


# ---------- Content Rewards browser session ----------

def rewards_storage_state_path() -> str | None:
    """Path to a Playwright storage_state JSON for Content Rewards (state branch first, then the secret)."""
    if not STATE_DIR:
        return None
    path = os.path.join(STATE_DIR, "cr_state.json.tmp")
    val = None
    for cand in (load_secret("cr_state"), os.environ.get("CR_STATE")):
        if not cand:
            continue
        try:
            json.loads(cand.lstrip("﻿"))
            val = cand.lstrip("﻿")
            break
        except Exception:
            print("  [cr] a saved Content Rewards session was unreadable; trying the next one")
    if not val:
        return None
    with open(path, "w", encoding="utf-8") as f:
        f.write(val)
    return path


def save_rewards_storage_state(path: str) -> None:
    if STATE_DIR and os.path.exists(path):
        save_secret("cr_state", open(path, encoding="utf-8").read())


# ---------- clip storage (GitHub Release assets) ----------

def _gh(*args, check=True) -> subprocess.CompletedProcess:
    return subprocess.run(["gh", *args], capture_output=True, text=True, check=check)


def _private_storage(name):
    import re
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*\.mp4", name):
        raise ValueError("Invalid release asset")
    result = _gh("release", "view", CLIP_RELEASE, "--json", "isDraft")
    if json.loads(result.stdout).get("isDraft") is not True:
        raise RuntimeError("Storage must be an existing draft release. No public upload allowed.")


def store_clip(local_path: str, name: str) -> str:
    """Only unpublished release assets. Never overwrite an earlier reviewed file."""
    import shutil
    import tempfile
    _private_storage(name)
    with tempfile.TemporaryDirectory() as folder:
        tmp = os.path.join(folder, name)
        shutil.copy2(local_path, tmp)
        _gh("release", "upload", CLIP_RELEASE, tmp)
    return name


def fetch_clip(name: str, dest_dir: str) -> str:
    _private_storage(name)
    os.makedirs(dest_dir, exist_ok=True)
    _gh("release", "download", CLIP_RELEASE, "--pattern", name, "--dir", dest_dir, "--clobber")
    return os.path.join(dest_dir, name)


def delete_clip(name: str) -> None:
    _private_storage(name)
    _gh("release", "delete-asset", CLIP_RELEASE, name, "--yes", check=False)
