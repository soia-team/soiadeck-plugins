"""The facts read from a model's config.json, kept only where they have the expected type.

The file comes with a downloaded model. One odd value must cost that model a detail, never
the whole list its place.
"""

from __future__ import annotations

_NUMBERS = ("num_hidden_layers", "n_layers", "max_position_embeddings", "max_context", "context_length", "bits")
_TEXTS = ("model_type", "dtype")
_OBJECTS = ("text_config", "quantization", "quantization_config")


def _fits(key: str, value: object) -> bool:
    if key in _NUMBERS:
        return isinstance(value, int | float) and not isinstance(value, bool)
    if key in _TEXTS:
        return isinstance(value, str)
    if key == "architectures":
        return isinstance(value, list) and all(isinstance(item, str) for item in value)
    return True


def known_facts(document: object) -> dict:
    """Return the document without values of the wrong type; anything but an object is empty."""
    if not isinstance(document, dict):
        return {}
    kept = {key: value for key, value in document.items() if _fits(key, value)}
    for key in _OBJECTS:
        if key in kept:
            kept[key] = known_facts(kept[key]) if isinstance(kept[key], dict) else {}
    return kept
