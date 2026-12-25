"""Every sentence the plugin returns, as a stable code with an English fallback.

A field ``x`` that carries a sentence always comes with ``x_code`` and ``x_args``;
pages translate the code and fall back to the English text.
"""

from __future__ import annotations

from typing import Any

MESSAGES: dict[str, str] = {
    # launch configurations and engines
    "engine.found_in_venv": "Python environment ({path})",
    "engine.found_in_path": "PATH ({path})",
    "engine.desc.mlx_lm": "Apple's MLX inference server",
    "engine.desc.dflash": "Speculative decoding; needs a draft model",
    "engine.desc.omlx": "Multi-token prediction (MTP)",
    "engine.desc.llama_cpp": "Cross-platform GGUF inference",
    "engine.desc.ollama": "GGUF runtime with its own model library (library not connected)",
    "engine.alt.llama_cpp": "The official releases include a prebuilt macOS binary",
    "engine.alt.ollama": "The official site has a macOS installer that does not need Homebrew",
    "tool.brew": "Homebrew, installs llama.cpp, omlx and ollama",
    "tool.brew_gguf": "Homebrew, installs llama.cpp and ollama",
    "tool.python3": "Creates the environment for mlx-lm and dflash",
    "tool.git": "A few engines are built from source",
    "tool.curl": "Downloads official installers",
    "venv.from_setting": "MLX_VENV",
    "venv.default": "Default ~/mlx-env (MLX_VENV is not set)",
    "serve_missing": "Used by launch configurations {configs}, but the program was not found",
    "not_found": "Not found",
    "no_brew": "Homebrew is not installed, so this engine cannot be installed from here",
    "venv_missing": "The Python environment {venv} does not exist yet",
    "in_use": "These launch configurations use it: {configs}",
    "uninstall_keep_models": "Only the engine is removed; model files stay",
    "brew_collateral": "Removing it would also remove {hits}, which other engines use",
    "brew_orphans": "Homebrew also removes dependencies nothing else uses: {orphans}",
    "venv_exists": "This environment already exists",
    "venv_created": "Created. Models start from MLX_VENV or ~/mlx-env; set MLX_VENV to use another place",
    "method.pip.name": "pip (Python environment)",
    "method.pip.ready": "Environment ready: {path}",
    "method.pip.can_create": "No environment yet; one can be created",
    "method.pip.no_python": "No usable python3, or it lacks the venv module",
    "method.pip.impact": "Writes one directory; delete it to undo",
    "method.brew.name": "Homebrew",
    "method.brew.ready": "Ready: {version}",
    "method.brew.missing": "Not installed. See brew.sh; it needs an administrator password",
    "method.brew.impact": "Writes to {prefix}; no administrator password",
    "method.brew.impact_generic": "Installs through Homebrew; no administrator password",
    "methods.none": "No way to install engines yet. Install Homebrew, or a python3 with venv",
    "methods.ready": "Engines can be installed with {methods}",
    "methods.partly": "Engines can be installed with {methods}; {count} engines still lack a method",
    "accel.dflash.name": "DFlash speculative decoding",
    "accel.dflash.needs": "The dflash engine and a draft model",
    "accel.dflash.drafts": "Draft models here: {drafts}",
    "accel.dflash.no_draft": "No draft model here yet, so the engine alone does not help",
    "accel.omlx.name": "Multi-token prediction (MTP)",
    "accel.omlx.needs": "The omlx engine and weights with MTP",
    "accel.omlx.note": "Needs -mtp weights; ordinary quantized builds have no MTP head",
    # models
    "accel.mtp": "Multi-token prediction (MTP)",
    "accel.draft": "Draft model for speculative decoding",
    "accel.none": "None",
    "scan.unreadable": "Cannot read {paths}",
    "scan.failed": "Rescanning failed: {detail}",
    "log.not_found": "No service log mentions this model; it may never have been started",
    "test.no_port": "The configuration {config} has no port",
    "test.not_listening": "Port {port} is not listening; the model is stopped or still loading",
    "test.no_model_id": "The model's local path is not known",
    "test.http_status": "The model answered HTTP {status}: {detail}",
    "test.failed": "The test request failed: {detail}",
    "test.empty_answer": "The model answered without any content",
    "model.unsupported_asr_tts": "Architecture {model_type} is for audio/speech tasks and cannot run on {engine} (try {suggested})",
    "model.unsupported_non_chat": "Architecture {model_type} is not a text-generation model supported by {engine}",
    "model.unsupported_model_type": "Engine {engine} does not support model type {model_type}",
    "port_conflict": "Port {port} is already used by {names}",
    # memory budget and fit
    "budget.wired_limit": "iogpu.wired_limit_mb={megabytes}",
    "budget.unified_large": "macOS default: total memory minus a quarter",
    "budget.unified_small": "macOS default: 75% of total memory",
    "budget.unknown_memory": "Total memory cannot be read",
    "budget.vram": "Estimate: dedicated video memory {size}",
    "budget.available": "Estimate: available memory {size}",
    "budget.half": "Estimate: half of system memory; no dedicated video memory found",
    "budget.unsupported": "Fit verdicts need macOS or Linux; this is {platform}",
    "fit.unified": "About {pct}% of the {limit} GPU budget (total memory {total}); weights only, no KV cache",
    "fit.estimated": "About {pct}% of the estimated {limit} budget (system memory {total}); weights only, no KV cache",
    "fit.at_context_unified": "At {context} context about {need}, {pct}% of the {limit} GPU budget",
    "fit.at_context_estimated": "At {context} context about {need}, {pct}% of the estimated {limit} budget",
    "fit.max_context": "Upper limit when the whole budget is used; comfortable contexts are smaller",
    "arch.gguf_unreadable": "The GGUF header cannot be read; judged by size",
    "arch.gguf_invalid": "The GGUF header cannot be parsed; judged by size",
    "arch.gguf_incomplete": "The GGUF header lacks architecture fields; judged by size",
    "arch.gguf_header": "Architecture read from the GGUF header of {file}",
    "arch.gguf_header_of_many": "Architecture read from the GGUF header of {file}; memory is for {picked}, one of {count} builds",
    "arch.config": "Architecture read from config.json",
    "arch.config_incomplete": "config.json lacks architecture fields; judged by size",
    "arch.no_source": "No usable config.json or GGUF file; judged by size",
    "arch.fetch_failed": "Architecture could not be fetched; judged by size",
    # history events
    "event.start": "Service started",
    "event.restart": "Service restarted",
    "event.stop": "Service stopped",
    "event.fail": "Test failed",
    "event.slow": "Slow responses",
    "event.running_for": "Running for {seconds} seconds",
    "event.interrupted_for": "Weights reloaded, interrupted for {seconds} seconds",
    "event.ran_for": "Ran for {seconds} seconds",
    "event.error": "{detail}",
    "event.no_error_text": "No error text was returned",
    "event.slow_first_token": "First token took over {seconds} seconds {count} times in a row",
    # market
    "provider.market.source_timeout": "No answer within {seconds} seconds",
    "provider.market.source_http_error": "The source answered HTTP {status}",
    "provider.market.source_unreachable": "The source cannot be reached: {detail}",
    "provider.market.source_invalid_answer": "The source's answer is not valid JSON",
    "provider.market.source_answer_too_large": "The source's answer is larger than {megabytes} MB",
    "provider.market.source_failed": "The source failed: {detail}",
    "provider.market.invalid_repository_id": "A repository id looks like owner/name",
    "provider.market.invalid_source": "The source must be hf or ms",
    "provider.market.no_model_directories": "No model directory is configured",
    "provider.market.install_directory_not_allowed": "Choose one of the configured model directories",
    "provider.market.target_exists": "{name} already exists in this directory",
    "provider.market.file_list_failed": "The file list could not be fetched",
    "provider.market.empty_repository": "The repository has no files",
    "provider.market.insufficient_space": "{needed} is needed, {free} is free",
    "provider.market.download_failed": "The download failed: {detail}",
    "provider.market.download_verify_failed": "The downloaded files do not match the source: {detail}",
    "source.hf": "Hugging Face",
    "source.ms": "ModelScope",
    "source.cache": "Local cache",
    "hf_no_total": "Hugging Face does not report how many results there are",
    "ms_no_likes_sort": "ModelScope cannot sort by likes; its default order is used",
    "ms_no_size": "ModelScope results have no size, so filtering by fit leaves them out",
    "cache_age": "From the local cache, {minutes} minutes old",
    # removing a model
    "uninstall.running": "The model is running or loading; stop it first",
    "uninstall.loading": "The model is running or loading; stop it first",
    "uninstall.referenced": "A running model uses it as its draft; stop that one first",
    "uninstall.downloading": "It is still downloading; cancel the download first",
    "uninstall.unknown": "It cannot be confirmed that nothing uses this model",
    "uninstall.process_list_unreadable": "The process list cannot be read",
    "uninstall.process_unclear": "An inference process has arguments that cannot be interpreted",
    "uninstall.marker_found": "The directory holds an unfinished download",
    "uninstall.marker_unreadable": "The directory cannot be checked for unfinished downloads",
    "uninstall.target_unclear": "An active download has an unknown target",
    "uninstall.nested_name": "{name} lies inside a publisher directory, which is not managed here",
    "uninstall.invalid_name": "This is not a model name",
    "uninstall.roots_unknown": "The model directories cannot be determined",
    "uninstall.symlink": "{name} is a symbolic link",
    "uninstall.not_directory": "{name} is not a directory",
    "uninstall.not_model": "{name} does not look like a model",
    "uninstall.path_unknown": "The state of {name} cannot be read",
    "uninstall.out_of_bounds": "{name} resolves to a place outside the model directories",
    "uninstall.nested_container": "{name} holds several models; remove them one by one",
    "uninstall.not_found": "No model called {name} was found",
    "uninstall.ambiguous": "{name} exists in more than one model directory",
    "uninstall.changed": "The directory changed while it was being checked",
    "uninstall.delete_failed": "The directory could not be deleted: {detail}",
    # outcomes of long tasks
    "operation.cancelled": "Cancelled",
    "operation.interrupted": "The plugin stopped before this finished",
    "operation.failed": "The task failed: {detail}",
    "provider.model.start_failed": "The model did not start; see its log",
    "provider.model.state_unclear": "It is not known whether this model is running, so nothing was stopped",
    "provider.model.start_timeout": "The model is still loading after three minutes; see its log",
    "provider.model.stop_failed": "{name} is still running (process {pid})",
    "provider.model.not_owned": "Process {pid} on port {port} was not started by this plugin, so it was left alone",
    # gateway
    "provider.gateway.start_failed": "The gateway did not start: {detail}",
    "provider.gateway.stop_failed": "The gateway is still running",
    "provider.gateway.port_occupied": "Port {port} and the ports after it are used by other programs",
    "provider.gateway.port_unknown": "The host has not said which port the gateway should use",
    "already_running": "It is already running",
    "already_stopped": "It was not running",
    "cache.disk_low": "The disk cache is off: {available} GB of disk space is available, and it needs {needed} GB",
    "gateway_port_changed": "Port {wanted} is used by another program, so port {port} is used instead",
    "gateway_token_file": "Requests need the gateway token; read it from the token file and keep it out of logs and shared settings",
    "router_stopped": "The gateway is not running",
    "model_probe_failed": "The gateway does not answer",
    "model_stopped": "This model is not running",
    "model_unrecognized": "The port is in use, but not by this model, or the model is still loading",
    "provider.engine.operation_failed": "The package manager reported an error",
    "provider.engine.venv_create_failed": "The Python environment could not be created",
}


def text(code: str, **args: Any) -> str:
    return MESSAGES[code].format(**args)


def say(field: str, code: str | None, **args: Any) -> dict[str, Any]:
    """Return ``{field, field_code, field_args}`` for one sentence, or all None."""
    if code is None:
        return {field: None, f"{field}_code": None, f"{field}_args": None}
    return {field: text(code, **args), f"{field}_code": code, f"{field}_args": args}


class Message:
    """A sentence on its way to a response; services pass it instead of finished text."""

    __slots__ = ("args", "code")

    def __init__(self, code: str, **args: Any):
        self.code, self.args = code, args

    def __str__(self) -> str:
        return text(self.code, **self.args)

    def fields(self, field: str) -> dict[str, Any]:
        return say(field, self.code, **self.args)


def fields(field: str, message: Message | None) -> dict[str, Any]:
    return message.fields(field) if message is not None else say(field, None)
