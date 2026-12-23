"""Lightweight local ONNX model downloader and cache for Project TARA voice models (~/.tara/models)."""

from __future__ import annotations

import os
import tarfile
import urllib.request
from pathlib import Path
from typing import Callable

MODELS_DIR = Path.home() / ".tara" / "models"

GTCRN_MODEL_NAME = "gtcrn_simple.onnx"
GTCRN_MODEL_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
    "speech-enhancement-models/gtcrn_simple.onnx"
)

SPEAKER_MODEL_NAME = "wespeaker_en_voxceleb_resnet34_LM.onnx"
SPEAKER_MODEL_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
    "speaker-recongition-models/wespeaker_en_voxceleb_resnet34_LM.onnx"
)

KWS_DIR_NAME = "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01"
KWS_ARCHIVE_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
    f"kws-models/{KWS_DIR_NAME}.tar.bz2"
)


def download_model(
    url: str,
    dest: Path,
    *,
    timeout: int = 45,
    on_progress: Callable[[int, int], None] | None = None,
) -> Path:
    """Atomically download a model file to `dest` if it does not already exist."""
    if dest.exists() and dest.stat().st_size > 10_000:
        return dest

    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")

    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Project-TARA/0.2.3"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            total = int(resp.headers.get("Content-Length") or 0)
            downloaded = 0
            with part.open("wb") as fh:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    fh.write(chunk)
                    downloaded += len(chunk)
                    if on_progress is not None:
                        on_progress(downloaded, total)
        os.replace(part, dest)
        return dest
    except Exception:
        try:
            if part.exists():
                part.unlink()
        except Exception:
            pass
        raise


def ensure_gtcrn_model(
    models_dir: Path | None = None,
    on_progress: Callable[[int, int], None] | None = None,
) -> Path:
    """Return path to cached GTCRN speech denoiser ONNX (~535 KB), downloading if needed."""
    root = models_dir or MODELS_DIR
    return download_model(GTCRN_MODEL_URL, root / GTCRN_MODEL_NAME, on_progress=on_progress)


def ensure_speaker_model(
    models_dir: Path | None = None,
    on_progress: Callable[[int, int], None] | None = None,
) -> Path:
    """Return path to cached WeSpeaker ResNet34-LM ONNX (~25 MB), downloading if needed."""
    root = models_dir or MODELS_DIR
    return download_model(SPEAKER_MODEL_URL, root / SPEAKER_MODEL_NAME, on_progress=on_progress)


def ensure_kws_model(
    models_dir: Path | None = None,
    on_progress: Callable[[int, int], None] | None = None,
) -> Path:
    """Return directory of cached English Zipformer KWS model (~17 MB), downloading & extracting if needed."""
    root = models_dir or MODELS_DIR
    target_dir = root / KWS_DIR_NAME
    if (target_dir / "tokens.txt").exists() and any(target_dir.glob("encoder*.onnx")):
        return target_dir

    archive = root / f"{KWS_DIR_NAME}.tar.bz2"
    download_model(KWS_ARCHIVE_URL, archive, timeout=90, on_progress=on_progress)
    try:
        with tarfile.open(archive, "r:bz2") as tf:
            # Safe extraction inside `root`
            root_res = root.resolve()
            for member in tf.getmembers():
                dest = (root / member.name).resolve()
                try:
                    dest.relative_to(root_res)
                except ValueError:
                    continue
                tf.extract(member, path=root)
    finally:
        try:
            if archive.exists():
                archive.unlink()
        except Exception:
            pass
    return target_dir
