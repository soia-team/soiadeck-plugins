from __future__ import annotations

from ..read_models.engine_row import (
    hw_homebrew_prefix,
    hw_is_apple_silicon,
    is_mlx_only_engine,
)
from ..read_models.machine_profile import machine_body, tier_rows


class MarketMachineService:
    def __init__(self, *, hardware, fit, probe, machine, dirs, catalog=None):
        self._hw = hardware
        self._fit = fit
        self._probe = probe
        self._machine = machine
        self._dirs = dirs
        self._catalog = catalog

    def tiers(self):
        return tier_rows(
            self._hw.gpu_limit()["bytes"], self._fit.tiers, self._hw.human_size
        )

    def machine(self):
        apple_silicon = hw_is_apple_silicon(self._hw)
        mem = self._hw.total_mem()
        free = self._machine.model_disk_free()
        limit = self._hw.gpu_limit()
        meta_map = self._catalog.meta if self._catalog is not None else {}
        engines = [
            e
            for e in self._probe.engines()
            if apple_silicon
            or not (
                is_mlx_only_engine(meta_map.get(e.get("name")))
                if meta_map
                else e.get("name") in ("mlx_lm", "dflash", "omlx")
            )
        ]
        return machine_body(
            platform=self._hw.platform,
            limit=limit,
            unsupported_note=self._hw.unsupported_note,
            chip=self._hw.chip(),
            mem=mem,
            mem_human=self._hw.human_size(mem) if mem else None,
            machine_key=self._hw.machine_key(),
            gpu_cores=self._machine.gpu_cores(),
            disk_free=free,
            disk_free_human=self._hw.human_size(free) if free else None,
            engines=engines,
            tiers=self.tiers(),
            models_dirs=self._dirs.models_dirs_rows(),
            downloader="aria2c" if self._probe.has_aria2c() else "urllib",
            is_apple_silicon=apple_silicon,
            homebrew_prefix=hw_homebrew_prefix(self._hw),
        )
