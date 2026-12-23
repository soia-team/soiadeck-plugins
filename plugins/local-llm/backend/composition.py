"""Build every service of the plugin once and hand them to the HTTP layer."""

from __future__ import annotations

from .adapters.discover_config_generator import DiscoverConfigGeneratorAdapter
from .adapters.downloader import DownloaderAdapter
from .adapters.engine_catalog import EngineCatalogAdapter
from .adapters.engine_probe import EngineProbeAdapter
from .adapters.gguf_reader import GgufReaderAdapter
from .adapters.hf_client import HuggingFaceClientAdapter
from .adapters.local_inference_http import LocalInferenceHttpAdapter
from .adapters.machine_probe import MachineProbeAdapter
from .adapters.market_cache import MarketCacheAdapter
from .adapters.market_http import MarketHttpAdapter
from .adapters.model_code_digest import FilesystemModelCodeDigestAdapter
from .adapters.modelscope_client import ModelScopeClientAdapter
from .adapters.persistence.backups import backup_before_first_write
from .adapters.persistence.llm_store import install_store
from .adapters.persistence.market_repository import SqliteMarketRepositoryAdapter
from .adapters.persistence.model_repository import SqliteModelRepositoryAdapter
from .adapters.platform_control import PlatformControl
from .adapters.process_scan import ProcessScanAdapter
from .adapters.task_store import TaskStoreAdapter
from .adapters.write_gate import GATE
from .domain.download_tasks import bind_download_tasks, read_download_tasks
from .domain.rescan_coordinator import shared_rescan_coordinator
from .host.commands import CommandRunnerAdapter
from .host.hardware import (
    FitCalculatorAdapter,
    GpuProbeAdapter,
    HardwareProfileAdapter,
    storage_machine_key,
)
from .host.model_files import AssetFilesystemAdapter, ModelDetailLogAdapter
from .host.process_control import ProcessControlAdapter
from .host.processes import InferenceSnapshotAdapter, RuntimeGenerationAdapter
from .host.serve_config import (
    ModelPathsAdapter,
    ServeConfigAdapter,
    model_key,
    service_rows,
)
from .lifecycle import Lifecycle
from .runtime_context import RuntimeContext
from .service.base_env_service import BaseEnvService
from .service.catalog_service import CatalogService
from .service.engine_service import EngineService
from .service.market_arch_service import MarketArchService
from .service.market_detail_service import MarketDetailService
from .service.market_install_service import MarketInstallService
from .service.market_machine_service import MarketMachineService
from .service.market_search_service import MarketSearchService
from .service.market_uninstall_service import MarketUninstallService
from .service.model_dir_service import ModelDirService
from .service.model_runtime_service import ModelRuntimeService
from .service.refresh_gate import RefreshGate
from .service.usage_service import UsageService

DATABASE_NAME = "plugin.db"
STATE_INTERVAL_S = 5


class _NoReceipts:
    """Downloads report through their task row; nothing else has to be settled."""

    def settle_completed(self, operation_id):
        return None

    settle_cancelled = settle_completed
    settle_rejected = settle_completed


class _ModelIndex:
    """The two catalog calls market services make, bound once the catalog exists."""

    def __init__(self):
        self.runtime: ModelRuntimeService | None = None

    def rescan(self):
        return self.runtime.api_models(refresh=True)

    def list(self):
        return self.runtime.api_models(probe_missing=False)


class Services:
    """Everything a request handler may use."""

    def __init__(self, context: RuntimeContext):
        self.context = context
        self.platform = PlatformControl.from_environment()
        self.store = install_store(context.data_dir / DATABASE_NAME)
        self.store.bind_machine_key(storage_machine_key)
        self.store.open_for_read()
        self.lifecycle = Lifecycle(context.data_dir / "writer.lock", GATE, prepare=self._prepare_storage)

        self.hardware = HardwareProfileAdapter()
        self.fit = FitCalculatorAdapter()
        self.paths = ModelPathsAdapter()
        self.serve = ServeConfigAdapter()
        self.snapshot = InferenceSnapshotAdapter()
        self.runner = CommandRunnerAdapter()
        self.gguf = GgufReaderAdapter()
        self.engine_catalog = EngineCatalogAdapter()
        self.engine_probe = EngineProbeAdapter(self.runner, self.paths)
        models = _ModelIndex()
        self._build_market(models)
        self.runtime = models.runtime = self._build_runtime()
        self.engines = EngineService(
            runner=self.runner,
            probe=self.engine_probe,
            paths=self.paths,
            models=models,
            hardware=self.hardware,
            catalog=self.engine_catalog,
        )
        self.base_env = BaseEnvService(
            runner=self.runner, probe=self.engine_probe, hardware=self.hardware, catalog=self.engine_catalog
        )
        self.usage = UsageService(snapshot=self.snapshot, store=self.store, serve=self.serve, model_key=model_key)
        self.catalog = CatalogService(
            runtime=self.runtime,
            usage=self.usage,
            snapshot=self.snapshot,
            store=self.store,
            serve=self.serve,
            platform=self.platform,
            service_rows=service_rows,
        )

    def _prepare_storage(self) -> None:
        context = self.context
        if not backup_before_first_write(
            self.store.path, context.data_dir / "backups", version=context.plugin_version
        ):
            self.store.block("backup_failed")
            return
        self.store.open_for_write(app_version=f"local-llm/{context.plugin_version}")

    def _build_runtime(self) -> ModelRuntimeService:
        load_probe = RefreshGate("models-load-probe", min_interval_s=2.0, timeout_s=8.0)
        return ModelRuntimeService(
            fs=AssetFilesystemAdapter(),
            serve=self.serve,
            snapshot=self.snapshot,
            generation=RuntimeGenerationAdapter(),
            hardware=self.hardware,
            fit=self.fit,
            paths=self.paths,
            log=ModelDetailLogAdapter(),
            gpu=GpuProbeAdapter(),
            db=SqliteModelRepositoryAdapter(),
            http=LocalInferenceHttpAdapter(),
            model_info={},
            runtime_interval=STATE_INTERVAL_S,
            model_key=model_key,
            config_generator=DiscoverConfigGeneratorAdapter(),
            rescan_coordinator=shared_rescan_coordinator(),
            download_tasks=read_download_tasks,
            gguf=self.gguf,
            code_digest=FilesystemModelCodeDigestAdapter(),
            probe_gate=load_probe.run,
        )

    def _build_market(self, models: _ModelIndex) -> None:
        cache, tasks, http = MarketCacheAdapter(), TaskStoreAdapter(), MarketHttpAdapter()
        dirs = ModelDirService(self.paths)
        machine = MachineProbeAdapter(self.runner, self.paths)

        def rescan():
            return shared_rescan_coordinator().trigger_bound(wait=True)

        self.market_uninstall = MarketUninstallService(
            dirs=dirs,
            tasks=tasks,
            cache=cache,
            models=models,
            hardware=self.hardware,
            process_scan=ProcessScanAdapter(),
            rescan_sync=rescan,
        )
        hf = HuggingFaceClientAdapter(
            human_size=self.hardware.human_size, machine_fit=self.fit.machine_fit, installed=dirs.installed
        )
        ms = ModelScopeClientAdapter(human_size=self.hardware.human_size, machine_fit=self.fit.machine_fit)
        arch = MarketArchService(hardware=self.hardware, fit=self.fit, gguf=self.gguf, market_http=http)
        self.market_detail = MarketDetailService(
            hf=hf, ms=ms, arch=arch, cache=cache, local_info=self.market_uninstall.local_info, market_http=http
        )
        self.market_search = MarketSearchService(
            hf=hf,
            ms=ms,
            repository=SqliteMarketRepositoryAdapter(),
            cache=cache,
            dirs=dirs,
            hardware=self.hardware,
            fit=self.fit,
            market_http=http,
            arch=arch,
        )
        self.market_install = MarketInstallService(
            dirs=dirs,
            tasks=tasks,
            downloader=DownloaderAdapter(ProcessControlAdapter()),
            machine=machine,
            detail=self.market_detail.detail_by,
            cache=cache,
            models=models,
            host_actions=_NoReceipts(),
            hardware=self.hardware,
            has_aria2c=self.engine_probe.has_aria2c,
            gguf=self.gguf,
            market_http=http,
            rescan_sync=rescan,
        )
        self.market_machine = MarketMachineService(
            hardware=self.hardware,
            fit=self.fit,
            probe=self.engine_probe,
            machine=machine,
            dirs=dirs,
            catalog=self.engine_catalog,
        )
        bind_download_tasks(lambda: self.market_install.tasks()[1].get("tasks", []))

    def gateway_state(self) -> dict:
        """The gateway is not part of this version yet; report it as not running."""
        return {"port": self.context.gateway_port, "running": False, "healthy": False, "compatible": False}

    def active_work(self) -> list[dict]:
        """Work that stopping the plugin would end, for the host's confirmation dialog."""
        return [
            {"kind": "download", "label": task["id"]}
            for task in read_download_tasks()
            if task.get("state") in ("downloading", "verifying")
        ]
