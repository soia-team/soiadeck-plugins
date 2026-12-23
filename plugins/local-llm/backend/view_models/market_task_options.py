from __future__ import annotations

MARKET_TASKS_LIST = [
    {"slug": "text-generation", "hot": True},
    {"slug": "image-text-to-text", "hot": True},
    {"slug": "automatic-speech-recognition"},
    {"slug": "text-to-speech"},
    {"slug": "text-to-image"},
    {"slug": "feature-extraction"},
    {"slug": "text-to-video"},
]


def task_options():
    return {"tasks": [dict(t) for t in MARKET_TASKS_LIST]}
