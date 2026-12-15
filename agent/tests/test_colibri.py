# SPDX-License-Identifier: GPL-3.0

from hearth.llm import COLIBRI_NOTE, colibri_model_id, inference_choice


def test_inference_prefers_cloud_then_colibri_then_llama():
    assert inference_choice(True, True, True) == "cloud"
    assert inference_choice(False, True, True) == "colibri"
    assert inference_choice(False, False, True) == "local"
    assert inference_choice(False, False, False) == "builtin"


def test_colibri_model_id_uses_the_first_listed_model():
    assert colibri_model_id({"data": [{"id": "qwen36-35b"}, {"id": "glm-5.2"}]}) == "qwen36-35b"
    assert colibri_model_id({}) == "colibri"
    assert colibri_model_id(None) == "colibri"


def test_colibri_note_warns_about_the_large_model():
    assert "430 GB" in COLIBRI_NOTE
    assert "laptop" in COLIBRI_NOTE
