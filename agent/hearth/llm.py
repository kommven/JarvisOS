# SPDX-License-Identifier: GPL-3.0
"""Local llama.cpp completions, optional cloud completions, and checked model downloads."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .config import HearthConfig
from .hardware import recommend_model
from .util import read_json, write_json

DEFAULT_SETTINGS = {
    "backend": "local",
    "cloud_enabled": False,
    "cloud_base_url": "",
    "cloud_model": "",
    "voice_enabled": False,
    "model_id": "",
}


class LLMError(RuntimeError):
    pass


def _listen_port(url: str) -> int:
    parsed = urllib.parse.urlparse(url)
    if parsed.port:
        return parsed.port
    return 443 if parsed.scheme == "https" else 80


class LLM:
    def __init__(self, config: HearthConfig, transport=None):
        self.config = config
        self.transport = transport
        self.override = None
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self.models = json.loads((config.package_dir / "data" / "models.json").read_text())["models"]

    def settings(self) -> dict:
        data = read_json(self.config.settings_path, dict(DEFAULT_SETTINGS))
        if not isinstance(data, dict):
            data = dict(DEFAULT_SETTINGS)
        merged = dict(DEFAULT_SETTINGS)
        merged.update({key: data.get(key, default) for key, default in DEFAULT_SETTINGS.items()})
        return merged

    def key_present(self) -> bool:
        return self.config.cloud_key_path.is_file() and bool(self.config.cloud_key_path.read_text().strip())

    def backend(self) -> str:
        if self.override is not None:
            return "local"
        settings = self.settings()
        if settings.get("backend") == "cloud" and settings.get("cloud_enabled") and self.key_present():
            return "cloud"
        if self.active_path() is not None and (self._healthy() or shutil.which("llama-server")):
            return "local"
        return "builtin"

    def recommend(self, ram_mb: int, vram_mb: int = 0) -> dict | None:
        return recommend_model(ram_mb, self.models, vram_mb)

    def model_by_id(self, model_id: str) -> dict | None:
        return next((model for model in self.models if model["id"] == model_id), None)

    def active_path(self) -> Path | None:
        chosen = self.settings().get("model_id") or ""
        ordered = []
        if chosen:
            match = self.model_by_id(chosen)
            if match:
                ordered.append(match)
        ordered.extend(model for model in self.models if model["id"] != chosen)
        for model in ordered:
            files = model["files"]
            paths = [self.config.models_dir / item["filename"] for item in files]
            if all(path.is_file() for path in paths):
                return paths[0]
        return None

    def active_model(self) -> dict | None:
        path = self.active_path()
        if path is None:
            return None
        for model in self.models:
            names = {item["filename"] for item in model["files"]}
            if path.name in names:
                return {"id": model["id"], "name": model["name"], "license": model["license"], "path": str(path)}
        return None

    def complete(self, messages: list[dict]) -> str:
        if self.override is not None:
            return self.override(messages)
        settings = self.settings()
        if settings.get("backend") == "cloud" and settings.get("cloud_enabled"):
            return self._cloud(messages, settings)
        if not self.ensure_local_server():
            raise LLMError("The local model is not running. Download one from the Hearth window, then try again.")
        return self._chat(self.config.llama_url.rstrip("/") + "/v1/chat/completions", messages, "local", {})

    def ensure_local_server(self) -> bool:
        if self._healthy():
            return True
        binary = shutil.which("llama-server")
        model = self.active_path()
        if not binary or model is None:
            return False
        if self._proc is not None and self._proc.poll() is None:
            return self._healthy()
        layers = os.environ.get("HEARTH_GPU_LAYERS", "0")
        self._proc = subprocess.Popen(
            [
                binary,
                "-m", str(model),
                "--host", "127.0.0.1",
                "--port", str(_listen_port(self.config.llama_url)),
                "-c", "2048",
                "-ngl", layers,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for _ in range(40):
            if self._healthy():
                return True
            if self._proc.poll() is not None:
                return False
            time.sleep(0.25)
        return False

    def _healthy(self) -> bool:
        url = self.config.llama_url.rstrip("/") + "/health"
        try:
            with urllib.request.urlopen(url, timeout=0.5) as response:
                return response.status == 200
        except (urllib.error.URLError, TimeoutError, OSError):
            return False

    def _cloud(self, messages: list[dict], settings: dict) -> str:
        if not self.key_present():
            raise LLMError("Cloud models are off until you save an API key.")
        base = str(settings.get("cloud_base_url") or "").rstrip("/")
        model = str(settings.get("cloud_model") or "")
        if not base.startswith("https://") or not model:
            raise LLMError("Set an https:// base URL and a model name before using a cloud model.")
        key = self.config.cloud_key_path.read_text().strip()
        return self._chat(
            base + "/chat/completions",
            messages,
            model,
            {"Authorization": f"Bearer {key}"},
        )

    def _chat(self, url: str, messages: list[dict], model: str, headers: dict) -> str:
        payload = {"model": model, "messages": messages, "temperature": 0.2}
        if self.transport is not None:
            body = self.transport(url, payload, headers)
        else:
            data = json.dumps(payload).encode()
            request = urllib.request.Request(
                url,
                data=data,
                headers={"Content-Type": "application/json", "User-Agent": "HearthOS/0.1", **headers},
                method="POST",
            )
            try:
                with urllib.request.urlopen(request, timeout=120) as response:
                    body = json.loads(response.read().decode("utf-8", "replace"))
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", "replace")[:300]
                raise LLMError(f"The model request failed ({exc.code}). {detail}") from exc
            except urllib.error.URLError as exc:
                raise LLMError(f"The model service is not reachable. {exc.reason}") from exc
        try:
            return str(body["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError("The model reply was not in the expected format.") from exc

    def progress(self) -> dict:
        data = read_json(self.config.download_status_path, {"state": "idle"})
        return data if isinstance(data, dict) else {"state": "idle"}

    def cancel_download(self) -> None:
        self._cancel.set()

    def download(self, model_id: str) -> Path:
        model = self.model_by_id(model_id)
        if model is None:
            raise LLMError("That model is not in the pinned catalog.")
        with self._lock:
            self._cancel.clear()
            files = model["files"]
            total = sum(int(item["bytes"]) for item in files)
            done = 0
            self._status("downloading", model_id, 0, total, "Starting the download.")
            first: Path | None = None
            for item in files:
                if self._cancel.is_set():
                    self._status("cancelled", model_id, done, total, "Download cancelled.")
                    raise LLMError("Download cancelled.")
                dest = self.config.models_dir / item["filename"]
                self._download_file(item, dest, model_id, done, total)
                done += int(item["bytes"])
                if first is None:
                    first = dest
            self._status("ready", model_id, total, total, "Download finished and the checksum matched.")
            settings = self.settings()
            settings["model_id"] = model_id
            write_json(self.config.settings_path, settings)
            if first is None:
                raise LLMError("The catalog entry has no files.")
            return first

    def _download_file(self, item: dict, dest: Path, model_id: str, done: int, total: int) -> None:
        partial = dest.with_suffix(dest.suffix + ".partial")
        expected = item["sha256"]
        digest = hashlib.sha256()
        read = 0
        limit = int(item["bytes"]) + 1024 * 1024
        request = urllib.request.Request(item["url"], headers={"User-Agent": "HearthOS/0.1"})
        try:
            response = urllib.request.urlopen(request, timeout=60)
        except urllib.error.URLError as exc:
            self._status("error", model_id, done, total, f"Download failed: {exc.reason}")
            raise LLMError(f"Download failed: {exc.reason}") from exc
        with response, partial.open("wb") as handle:
            while True:
                if self._cancel.is_set():
                    partial.unlink(missing_ok=True)
                    raise LLMError("Download cancelled.")
                chunk = response.read(1024 * 256)
                if not chunk:
                    break
                read += len(chunk)
                if read > limit:
                    partial.unlink(missing_ok=True)
                    raise LLMError("The download is larger than the pinned file.")
                digest.update(chunk)
                handle.write(chunk)
                self._status("downloading", model_id, done + read, total, f"Downloading {item['filename']}.")
        if digest.hexdigest() != expected:
            partial.unlink(missing_ok=True)
            self._status("error", model_id, done, total, "The checksum did not match. The file was deleted.")
            raise LLMError("The checksum did not match. The file was deleted.")
        partial.replace(dest)

    def _status(self, state: str, model_id: str, done: int, total: int, message: str) -> None:
        percent = 0.0 if total <= 0 else round(min(100.0, (done / total) * 100), 1)
        write_json(
            self.config.download_status_path,
            {
                "state": state,
                "model": model_id,
                "bytes_read": done,
                "bytes_total": total,
                "percent": percent,
                "message": message,
            },
        )

