from __future__ import annotations

MARKET_TASKS_LIST = [
    {"slug": "text-generation", "label": "文本生成", "hot": True},
    {"slug": "image-text-to-text", "label": "视觉多模态", "hot": True},
    {"slug": "automatic-speech-recognition", "label": "语音识别"},
    {"slug": "text-to-speech", "label": "语音合成"},
    {"slug": "text-to-image", "label": "文生图"},
    {"slug": "feature-extraction", "label": "向量嵌入"},
    {"slug": "text-to-video", "label": "文生视频"},
]


def task_options():
    return {"tasks": [dict(t) for t in MARKET_TASKS_LIST]}
