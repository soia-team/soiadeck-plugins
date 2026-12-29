from __future__ import annotations

import os
import subprocess
import tempfile
import time
import urllib.request

from ..host.process_control import end_child
from ..runtime_context import current

MARKET_CHUNK = 1 << 16
MARKET_STALL = 90


def _stat_sig(path):
    try:
        st = os.stat(path)
        return (st.st_size, getattr(st, "st_blocks", 0), st.st_mtime_ns)
    except OSError:
        return None


class DownloaderAdapter:
    def __init__(self, stall=MARKET_STALL):
        self._stall = stall

    def urllib_get(self, url, dest, stopping, want):
        have = os.path.getsize(dest) if os.path.exists(dest) else 0
        if want is not None and have == want:
            return True
        if want is not None and have > want:
            have = 0
        timeout = max(30, min(900, (want or 0) // (1024 * 1024)))
        req = urllib.request.Request(url, headers={"User-Agent": "SoiaDeck"})
        mode = "wb"
        if have > 0:
            req.add_header("Range", f"bytes={have}-")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            if have > 0 and r.status == 206:
                mode = "ab"
            else:
                have = 0
            if stopping.is_set():
                return False
            fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | (os.O_APPEND if mode == "ab" else os.O_TRUNC), 0o644)
            with os.fdopen(fd, mode) as fh:
                while True:
                    if stopping.is_set():
                        return False
                    chunk = r.read(MARKET_CHUNK)
                    if not chunk:
                        break
                    # Discard bytes arriving after hand-over so the next process owns the partial file.
                    if stopping.is_set():
                        return False
                    fh.write(chunk)
                    fh.flush()
        return True

    def aria2c(self, url, destdir, name, stopping):
        sub = os.path.dirname(name)
        out = os.path.basename(name)
        d = os.path.join(destdir, sub) if sub else destdir
        os.makedirs(d, exist_ok=True)
        dest = os.path.join(d, out)
        ctrl = f"{dest}.aria2"
        cmd = [
            "aria2c",
            "-c",
            "-x8",
            "-s8",
            "-k1M",
            "--file-allocation=none",
            "--auto-file-renaming=false",
            "--allow-overwrite=true",
            "--console-log-level=warn",
            "--summary-interval=0",
            "--timeout=30",
            "--max-tries=3",
            "--retry-wait=2",
            "--lowest-speed-limit=16K",
            "-d",
            d,
            "-o",
            out,
            url,
        ]
        with tempfile.TemporaryFile() as err_fh:
            p = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=err_fh,
                start_new_session=True,
                env=current().child_env(),
            )

            def _activity():
                return (_stat_sig(dest), _stat_sig(ctrl))

            last_sig, stall_since = _activity(), time.time()
            while p.poll() is None:
                if stopping.is_set():
                    end_child(p)
                    return False
                time.sleep(0.3)
                now, cur_sig = time.time(), _activity()
                if cur_sig != last_sig:
                    last_sig, stall_since = cur_sig, now
                elif now - stall_since > self._stall:
                    end_child(p)
                    raise RuntimeError(
                        f"aria2c stalled for {self._stall}s without write activity"
                    )
            if p.returncode != 0:
                err_fh.seek(0)
                err = (err_fh.read() or b"").decode("utf-8", "replace").strip()
                raise RuntimeError(
                    f"aria2c exited with code {p.returncode}: {err[-300:] or 'no stderr'}"
                )
        if os.path.exists(ctrl):
            raise RuntimeError(f"aria2c left control file behind: {out}.aria2")
        if not os.path.isfile(dest):
            raise RuntimeError(f"aria2c did not produce output file: {out}")
        return True
