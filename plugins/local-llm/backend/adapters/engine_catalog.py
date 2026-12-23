from __future__ import annotations

ENGINE_EXECS = (
    ("mlx_lm", ("mlx_lm.server",)),
    ("dflash", ("dflash",)),
    ("omlx", ("omlx", "omlx-server", "omlx.server")),
    ("llama.cpp", ("llama-server",)),
    ("ollama", ("ollama",)),
)

ENGINE_META = {
    "mlx_lm": {
        "manager": "pip",
        "package": "mlx-lm",
        "formats": ["MLX"],
        "desc": "Apple MLX 官方推理服务",
        "home": "https://github.com/ml-explore/mlx-lm",
    },
    "dflash": {
        "manager": "pip",
        "package": "dflash-mlx",
        "formats": ["MLX"],
        "desc": "投机解码，要配 draft 模型",
        "home": "https://pypi.org/project/dflash-mlx/",
    },
    "omlx": {
        "manager": "brew",
        "package": "omlx",
        "formats": ["MLX"],
        "desc": "MTP 多 token 预测",
        "home": "https://github.com/ml-explore/mlx",
    },
    "llama.cpp": {
        "manager": "brew",
        "package": "llama.cpp",
        "formats": ["GGUF"],
        "desc": "GGUF 推理，跨平台",
        "home": "https://github.com/ggml-org/llama.cpp/releases",
        "alt": "官方 release 有编译好的 macOS 二进制，下下来解压就能用",
    },
    "ollama": {
        "manager": "brew",
        "package": "ollama",
        "formats": ["GGUF"],
        "desc": "自带模型库的 GGUF 运行时（模型库未接入）",
        "home": "https://ollama.com/download",
        "alt": "官方站有 macOS 安装包（.dmg），不需要 Homebrew",
    },
}

INFERENCE_LAUNCHERS = ("mlx_lm.server", "llama-server", "omlx-server", "omlx")

_BASE_TOOLS = (
    ("brew", "brew", "Homebrew，装 llama.cpp / omlx / ollama 用", "https://brew.sh"),
    (
        "python3",
        "python3",
        "建 venv 装 mlx-lm / dflash 用",
        "https://www.python.org/downloads/macos/",
    ),
    ("git", "git", "少数引擎要从源码拉", None),
    ("curl", "curl", "下载官方安装包用", None),
)

BASE_TOOLS = _BASE_TOOLS

ENGINE_OP_TIMEOUT = 900


class EngineCatalogAdapter:
    @property
    def execs(self):
        return ENGINE_EXECS

    @property
    def meta(self):
        return ENGINE_META

    @property
    def base_tools(self):
        return BASE_TOOLS

    @property
    def op_timeout(self):
        return ENGINE_OP_TIMEOUT
