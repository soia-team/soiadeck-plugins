"""Pure-stdlib compatibility check between a model architecture and its target engine."""

from __future__ import annotations

import ast
import os
import re
from pathlib import Path

from ..messages import text as message_text

_AUDIO_ASR_TTS_TYPES = frozenset({
    "qwen3_asr",
    "qwen2_audio",
    "qwen3_tts",
    "whisper",
    "wav2vec2",
    "wav2vec2_bert",
    "hubert",
    "wavlm",
    "unispeech",
    "unispeech_sat",
    "sew",
    "sew_d",
    "data2vec_audio",
    "seamless_m4t",
    "seamless_m4t_v2",
    "speech_to_text",
    "speech_to_text_2",
    "speecht5",
    "bark",
    "vits",
    "fastspeech",
    "tacotron",
    "musicgen",
    "musicgen_melody",
    "encodec",
    "dac",
    "snac",
    "kokoro",
    "chatterbox",
    "f5_tts",
    "cosyvoice",
    "canary",
    "parakeet",
    "sensevoice",
    "funasr",
})

_NON_CHAT_TYPES = frozenset({
    "bert",
    "roberta",
    "xlm_roberta",
    "deberta",
    "deberta_v2",
    "electra",
    "albert",
    "bge",
    "e5",
    "jina_embeddings",
    "reranker",
})

_AUDIO_TOKEN_RE = re.compile(r"(?:^|[_-])(asr|tts|stt|whisper|audio|speech|vocoder)(?:$|[_-])")
_NON_CHAT_ARCH_SUFFIXES = (
    "ForCTC",
    "ForSpeechSeq2Seq",
    "ForAudioClassification",
    "ForAudioFrameClassification",
    "ForSequenceClassification",
    "ForTokenClassification",
    "ForQuestionAnswering",
    "ForMaskedLM",
)
_TEXT_ENGINES = frozenset({"mlx", "mlx_lm", "dflash", "omlx", "llama.cpp", "ollama"})
_MLX_ENGINES = frozenset({"mlx", "mlx_lm", "dflash"})

_MLX_SUPPORT_CACHE: dict[str, tuple[float, frozenset[str] | None]] = {}


def _canonical_engine(engine: str | None) -> str:
    value = (engine or "").strip()
    if value == "mlx":
        return "mlx_lm"
    return value


def _installed_mlx_lm_types(mlx_venv: str | None) -> frozenset[str] | None:
    """Read supported model type names from mlx_lm files without importing third-party code."""
    if not mlx_venv:
        return None
    lib_dir = Path(mlx_venv) / "lib"
    if not lib_dir.is_dir():
        return None
    candidates = sorted(lib_dir.glob("python*/site-packages/mlx_lm"))
    if not candidates:
        return None
    pkg_dir = candidates[0]
    models_dir = pkg_dir / "models"
    utils_file = pkg_dir / "utils.py"
    if not models_dir.is_dir() or not utils_file.is_file():
        return None
    try:
        stamp = max(models_dir.stat().st_mtime, utils_file.stat().st_mtime)
    except OSError:
        return None
    cache_key = str(pkg_dir)
    cached = _MLX_SUPPORT_CACHE.get(cache_key)
    if cached and cached[0] == stamp:
        return cached[1]
    remapping = _read_literal_string_dict(utils_file, "MODEL_REMAPPING")
    if remapping is None:
        # Skip dynamic rejection if remapping cannot be parsed safely to avoid false positives.
        _MLX_SUPPORT_CACHE[cache_key] = (stamp, None)
        return None
    supported: set[str] = {k.lower() for k in remapping}
    try:
        for entry in os.scandir(models_dir):
            if entry.is_file() and entry.name.endswith(".py") and not entry.name.startswith("_"):
                supported.add(entry.name[:-3].lower())
            elif (
                entry.is_dir()
                and not entry.name.startswith(("_", "."))
                and (Path(entry.path) / "__init__.py").is_file()
            ):
                supported.add(entry.name.lower())
    except OSError:
        return None
    result = frozenset(supported)
    _MLX_SUPPORT_CACHE[cache_key] = (stamp, result)
    return result


def _read_literal_string_dict(path: Path, name: str) -> dict[str, str] | None:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, SyntaxError):
        return None
    for node in tree.body:
        target_name = None
        value_node = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            target_name, value_node = node.targets[0].id, node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            target_name, value_node = node.target.id, node.value
        if target_name == name and value_node is not None:
            try:
                parsed = ast.literal_eval(value_node)
            except (ValueError, TypeError):
                return None
            if isinstance(parsed, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in parsed.items()):
                return parsed
            return None
    return None


def _is_audio_arch(model_type: str, architectures: list[str] | None) -> bool:
    if model_type in _AUDIO_ASR_TTS_TYPES or _AUDIO_TOKEN_RE.search(model_type):
        return True
    for arch in architectures or []:
        if isinstance(arch, str) and arch.endswith(("ForCTC", "ForSpeechSeq2Seq", "ForAudioClassification", "ForAudioFrameClassification")):
            return True
    return False


def _is_non_chat_arch(model_type: str, architectures: list[str] | None) -> bool:
    if model_type in _NON_CHAT_TYPES:
        return True
    for arch in architectures or []:
        if isinstance(arch, str) and arch.endswith(_NON_CHAT_ARCH_SUFFIXES):
            return True
    return False


def assess_compatibility(
    *,
    model_type: str | None,
    engine: str | None,
    architectures: list[str] | None = None,
    custom_code_detected: bool = False,
    mlx_venv: str | None = None,
) -> dict:
    """Return runnable status, localized reason fields, and suggested engines."""
    raw_type = str(model_type or "").strip()
    norm_type = raw_type.lower().replace("-", "_")
    target = _canonical_engine(engine) or "mlx_lm"
    ok = {
        "runnable": True,
        "model_type": raw_type or None,
        "engine": target,
        "unsupported_reason": None,
        "unsupported_reason_code": None,
        "unsupported_reason_args": None,
        "suggested_engines": [],
    }
    if target not in _TEXT_ENGINES:
        return ok
    if norm_type and _is_audio_arch(norm_type, architectures):
        suggested = ["mlx-audio"] if target in _MLX_ENGINES or target == "omlx" else []
        code = "model.unsupported_asr_tts" if suggested else "model.unsupported_non_chat"
        args = {"model_type": raw_type, "engine": target}
        if suggested:
            args["suggested"] = ", ".join(suggested)
        return {
            "runnable": False,
            "model_type": raw_type,
            "engine": target,
            "unsupported_reason": message_text(code, **args),
            "unsupported_reason_code": code,
            "unsupported_reason_args": args,
            "suggested_engines": suggested,
        }
    if norm_type and _is_non_chat_arch(norm_type, architectures):
        code = "model.unsupported_non_chat"
        args = {"model_type": raw_type, "engine": target}
        return {
            "runnable": False,
            "model_type": raw_type,
            "engine": target,
            "unsupported_reason": message_text(code, **args),
            "unsupported_reason_code": code,
            "unsupported_reason_args": args,
            "suggested_engines": [],
        }
    if norm_type and target in _MLX_ENGINES and not custom_code_detected:
        installed = _installed_mlx_lm_types(mlx_venv)
        if installed is not None and norm_type not in installed and raw_type.lower() not in installed:
            code = "model.unsupported_model_type"
            args = {"model_type": raw_type, "engine": target}
            return {
                "runnable": False,
                "model_type": raw_type,
                "engine": target,
                "unsupported_reason": message_text(code, **args),
                "unsupported_reason_code": code,
                "unsupported_reason_args": args,
                "suggested_engines": [],
            }
    return ok
