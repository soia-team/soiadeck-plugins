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
        "desc": "engine.desc.mlx_lm",
        "home": "https://github.com/ml-explore/mlx-lm",
    },
    "dflash": {
        "manager": "pip",
        "package": "dflash-mlx",
        "formats": ["MLX"],
        "desc": "engine.desc.dflash",
        "home": "https://pypi.org/project/dflash-mlx/",
    },
    "omlx": {
        "manager": "brew",
        "package": "omlx",
        "formats": ["MLX"],
        "desc": "engine.desc.omlx",
        "home": "https://github.com/ml-explore/mlx",
    },
    "llama.cpp": {
        "manager": "brew",
        "package": "llama.cpp",
        "formats": ["GGUF"],
        "desc": "engine.desc.llama_cpp",
        "home": "https://github.com/ggml-org/llama.cpp/releases",
        "alt": "engine.alt.llama_cpp",
    },
    "ollama": {
        "manager": "brew",
        "package": "ollama",
        "formats": ["GGUF"],
        "desc": "engine.desc.ollama",
        "home": "https://ollama.com/download",
        "alt": "engine.alt.ollama",
    },
}

INFERENCE_LAUNCHERS = ("mlx_lm.server", "llama-server", "omlx-server", "omlx")

_BASE_TOOLS = (
    ("brew", "brew", "tool.brew", "https://brew.sh"),
    (
        "python3",
        "python3",
        "tool.python3",
        "https://www.python.org/downloads/macos/",
    ),
    ("git", "git", "tool.git", None),
    ("curl", "curl", "tool.curl", None),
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
