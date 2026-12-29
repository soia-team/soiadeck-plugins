"""Build every service of the plugin once and hand them to the HTTP layer."""

from __future__ import annotations

import logging

from .adapters.discover_config_generator import DiscoverConfigGeneratorAdapter
from .adapters.downloader import DownloaderAdapter
from .adapters.engine_catalog import EngineCatalogAdapter
from .adapters.engine_probe import EngineProbeAdapter
from .adapters.gateway_credential import FILE_NAME as TOKEN_FILE_NAME
from .adapters.gateway_credential import CredentialUnavailableError, GatewayCredential
from .adapters.gguf_reader import GgufReaderAdapter
from .adapters.hf_client import HuggingFaceClientAdapter
from .adapters.local_inference_http import LocalInferenceHttpAdapter
from .adapters.machine_probe import MachineProbeAdapter
from .adapters.market_cache import MarketCacheAdapter
from .adapters.market_http import MarketHttpAdapter
from .adapters.model_code_digest import FilesystemModelCodeDigestAdapter
from .adapters.modelscope_client import ModelScopeClientAdapter
from .adapters.persistence.backups import backup_before_first_write
from .adapters.persistence.llm_store import DATABASE_NAME, install_store
from .adapters.persistence.market_repository import SqliteMarketRepositoryAdapter
from .adapters.persistence.model_repository import SqliteModelRepositoryAdapter
from .adapters.persistence.operations_store import (
    OperationsStore,
    OperationsUnavailableError,
)
from .adapters.platform_control import PlatformControl
from .adapters.process_ledger import ROLE_MODEL, ProcessLedger, ProcessTableError
from .adapters.process_scan import ProcessScanAdapter
from .adapters.serve_trust_guard import ServeTrustGuardAdapter
from .adapters.task_store import TaskStoreAdapter
from .adapters.write_gate import GATE, NotActiveError
from .domain.download_tasks import bind_download_tasks, read_download_tasks
from .domain.rescan_coordinator import shared_rescan_coordinator
from .dto.market_install_request import MarketInstallRequest
from .host.commands import CommandRunnerAdapter
from .host.hardware import (
    FitCalculatorAdapter,
    GpuProbeAdapter,
    HardwareProfileAdapter,
    storage_machine_key,
)
from .host.model_files import AssetFilesystemAdapter, ModelDetailLogAdapter
from .host.model_upstream import ModelUpstream
from .host.processes import InferenceSnapshotAdapter, RuntimeGenerationAdapter
from .host.runtime_lock import RuntimeLock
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
from .service.chat_service import ChatService
from .service.engine_service import EngineService
from .service.gateway_service import GatewayService
from .service.market_arch_service import MarketArchService
from .service.market_detail_service import MarketDetailService
from .service.market_install_service import MarketInstallService
from .service.market_machine_service import MarketMachineService
from .service.market_search_service import MarketSearchService
from .service.market_uninstall_service import MarketUninstallService
from .service.model_dir_service import ModelDirService
from .service.model_runtime_service import ModelRuntimeService
from .service.operations import Operations, Task
from .service.refresh_gate import RefreshGate
from .service.serving_service import ServingService
from .service.trust_service import TrustService
from .service.usage_service import UsageService

STATE_INTERVAL_S = 5
_DAY_S = 86400
_LOG = logging.getLogger("local_llm")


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
        earlier = context.data_dir.parent / TOKEN_FILE_NAME
        self.gateway_credential = GatewayCredential(context.data_dir, GATE, earlier=earlier)
        self.ledger = ProcessLedger(context.data_dir / "owned-processes.json", GATE)
        self.operations_store = OperationsStore(context.data_dir / "operations.db", GATE)
        self.operations = Operations(self.operations_store, after_each=self._maintain)
        generation = RuntimeGenerationAdapter()
        self.serve = ServeConfigAdapter()
        trust_guard = ServeTrustGuardAdapter()
        self.runtime_lock = RuntimeLock(context.data_dir)
        self.upstream = ModelUpstream(self.serve, self.runtime_lock, trust_guard)
        self.gateway = GatewayService(
            context=context,
            ledger=self.ledger,
            credential=self.gateway_credential,
            upstream=self.upstream,
            platform=self.platform,
            generation=generation,
        )
        self.lifecycle = Lifecycle(
            context.data_dir / "writer.lock",
            GATE,
            prepare=self._prepare,
            on_active=self._resume,
            on_release=self._hand_over,
        )

        self.hardware = HardwareProfileAdapter()
        self.fit = FitCalculatorAdapter()
        self.paths = ModelPathsAdapter()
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
            ledger=self.ledger,
            operations=self.operations,
        )
        self.serving = ServingService(
            ledger=self.ledger,
            catalog=self.catalog,
            generation=generation,
            trust_guard=trust_guard,
            lock=self.runtime_lock,
            stop_gateway=self.gateway.close,
        )
        self.trust = TrustService(runtime=self.runtime, platform=self.platform, catalog=self.catalog)
        self.chat = ChatService(
            serve=self.serve,
            snapshot=self.snapshot,
            http=LocalInferenceHttpAdapter(),
            store=self.operations_store,
            runtime=self.runtime,
            generation=generation,
            upstream=self.upstream,
            lock=self.runtime_lock,
            gateway=self.gateway,
        )

    def _prepare(self) -> None:
        try:
            self._prepare_storage()
        finally:
            self.gateway.autostart()

    def _hand_over(self) -> None:
        self.gateway.release()
        self.operations.hand_over()

    def _prepare_storage(self) -> None:
        context = self.context
        try:
            self.operations_store.prepare()
        except OperationsUnavailableError as exc:
            _LOG.error("task record cannot be used: %s", exc)
        try:
            self.gateway_credential.ensure()
        except (CredentialUnavailableError, OSError) as exc:
            _LOG.error("gateway token cannot be used: %s", type(exc).__name__)
        if not self.ledger.repair():
            self._tidy_ledger()
        if not backup_before_first_write(
            self.store.path, context.data_dir / "backups", version=context.plugin_version
        ):
            self.store.block("backup_failed")
            return
        self.store.open_for_write(app_version=f"local-llm/{context.plugin_version}")

    def _tidy_ledger(self) -> None:
        try:
            self.ledger.tidy()
        except ProcessTableError as exc:
            _LOG.warning("process ledger not checked: %s", exc)

    def _resume(self) -> None:
        """Pick up what an earlier process left behind, then do the daily clean-up."""
        try:
            self.operations.resume(
                {
                    "model_start": (lambda _params: "models", self.serving.continue_start),
                    "market_install": (self.download_group, self.download),
                }
            )
            self._maintain()
        except (NotActiveError, OperationsUnavailableError) as exc:
            _LOG.warning("unfinished work was not picked up: %s", type(exc).__name__)

    def _maintain(self) -> None:
        if self.operations_store.due("retention", _DAY_S):
            self.store.run_retention()
            self.operations_store.prune()

    @staticmethod
    def download_group(params: dict) -> str:
        """One download per target folder, whichever source it comes from."""
        return f"download:{params['dir']}:{params['id'].rsplit('/', 1)[-1]}"

    def download(self, task: Task) -> dict:
        params = task.params
        request = MarketInstallRequest.parse(params["id"], params["source"], params["dir"])
        return self.market_install.run(request, task)

    def _build_runtime(self) -> ModelRuntimeService:
        load_probe = RefreshGate("models-load-probe", min_interval_s=2.0, timeout_s=25.0)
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
            downloader=DownloaderAdapter(),
            machine=machine,
            detail=self.market_detail.detail_by,
            cache=cache,
            models=models,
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
        state = self.gateway.state()
        return {key: state[key] for key in ("port", "running", "healthy", "compatible")}

    def active_work(self) -> list[dict]:
        """Work that stopping the plugin would end, for the host's confirmation dialog."""
        running = [
            {"kind": "download" if kind == "market_install" else "operation", "label": label}
            for kind, label in self.operations.running()
        ]
        return [{"kind": "model", "label": name} for name in self.ledger.running_names(ROLE_MODEL)] + running
