# SPDX-License-Identifier: GPL-3.0

import hashlib

import pytest

from hearth.hardware import detect_ram_mb, recommend_model
from hearth.llm import LLMError


def test_ram_parser():
    assert detect_ram_mb("MemTotal:       8049124 kB\n") == 7860


def test_model_choice_follows_ram(agent):
    models = agent.llm.models
    assert recommend_model(2048, models) is None
    assert recommend_model(4096, models)["id"] == "qwen2.5-0.5b"
    assert recommend_model(8000, models)["id"] == "qwen2.5-1.5b"
    assert recommend_model(16000, models)["id"] == "qwen2.5-3b"
    assert recommend_model(32000, models)["id"] == "qwen2.5-7b"
    assert recommend_model(8000, models, vram_mb=30000)["id"] == "qwen2.5-7b"


def test_download_checks_the_sha256(agent, tmp_path):
    payload = b"not-a-real-gguf-but-pinned"
    source = tmp_path / "blob.gguf"
    source.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()
    agent.llm.models = [{
        "id": "tiny",
        "name": "Tiny test model",
        "ram_min_mb": 1,
        "license": "Apache-2.0",
        "files": [{
            "filename": "tiny.gguf",
            "url": source.as_uri(),
            "sha256": digest,
            "bytes": len(payload),
        }],
    }]
    path = agent.llm.download("tiny")
    assert path.read_bytes() == payload
    assert agent.llm.progress()["state"] == "ready"
    assert agent.llm.active_model()["id"] == "tiny"

    agent.llm.models[0]["files"][0]["sha256"] = "0" * 64
    with pytest.raises(LLMError):
        agent.llm.download("tiny")
    assert not list(agent.config.models_dir.glob("*.partial"))
