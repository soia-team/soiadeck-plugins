from __future__ import annotations

import logging

from ..domain.log_sanitization import sanitize_log_text
from ..dto.market_detail_request import MarketDetailRequest
from ..messages import say
from ..read_models.market_row import page_url

_LOG = logging.getLogger("local_llm.market.detail")


class MarketDetailService:
    def __init__(self, *, hf, ms, arch, cache, local_info, market_http):
        self._hf = hf
        self._ms = ms
        self._arch = arch
        self._cache = cache
        self._http = market_http
        self._local_info = local_info

    def detail(self, req):
        if not req.valid:
            return {
                **say("error", "provider.market.invalid_repository_id"),
                "id": req.rid,
            }
        key = req.cache_key
        hit = self._cache.get(key)
        if hit is not None:
            out = dict(hit)
            out["local"] = self._local_info(req.rid)
            return out
        try:
            d = (
                self._hf.detail(req.rid, local_info=self._local_info)
                if req.source == "hf"
                else self._ms.detail(req.rid, local_info=self._local_info)
            )
        except Exception as e:  # noqa: BLE001
            out = {
                **self._http.describe_failure(e).fields("error"),
                "id": req.rid,
                "source": req.source,
            }
        else:
            out = d
            try:
                out.update(self._arch.fit_detail(out))
            except Exception as e:  # noqa: BLE001
                _LOG.warning(
                    "market_fit_check_failed repo=%s error=%s",
                    sanitize_log_text(req.rid, limit=120),
                    sanitize_log_text(f"{type(e).__name__}: {e}", limit=240),
                )
                out.setdefault("basis", "size-only")
                out.setdefault("fit_curve", None)
                out.setdefault("max_ctx", None)
        out["page_url"] = page_url(req.rid, req.source)
        cached = dict(out)
        cached.pop("local", None)
        self._cache.put(key, cached)
        return out

    def detail_by(self, rid, source):
        return self.detail(MarketDetailRequest.parse(rid, source))
