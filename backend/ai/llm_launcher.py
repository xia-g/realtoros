"""Managed launch of the local llama-server process.

The backend owns the lifecycle of the local LLM server when
``ai.llm.launch_mode`` is ``managed``: every launch parameter comes from the
platform settings (the panel), the process is started with the application and
stopped with it. An already running server on the configured port (for example
the legacy systemd unit) is detected through ``/health`` and adopted as
``external`` instead of being started twice.

``launch_mode``:
  - ``managed``  — start the configured binary, wait for /health;
  - ``external`` — never start anything, only report whether the port answers;
  - ``off``      — do nothing.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import shlex
import shutil
import socket
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

import httpx

from backend.core.logging import get_logger

logger = get_logger("ai.llm_launcher")

PROJECT_ROOT = Path(__file__).resolve().parents[2]
LOG_DIR = PROJECT_ROOT / "storage" / "logs"
LOG_FILE = LOG_DIR / "llm-server.log"

MANAGED = "managed"
EXTERNAL = "external"
OFF = "off"
DRY_RUN = "dry_run"

KEY_PREFIX = "ai.llm."
ALL_LLM_KEYS = (
    "ai.llm.launch_mode",
    "ai.llm.engine",
    "ai.llm.binary_path",
    "ai.llm.model_path",
    "ai.llm.host",
    "ai.llm.port",
    "ai.llm.threads",
    "ai.llm.context_size",
    "ai.llm.parallel",
    "ai.llm.batch_size",
    "ai.llm.ubatch_size",
    "ai.llm.gpu_layers",
    "ai.llm.numa",
    "ai.llm.cpu_node",
    "ai.llm.cache_type_k",
    "ai.llm.cache_type_v",
    "ai.llm.jinja",
    "ai.llm.warm_mmap",
    "ai.llm.extra_args",
    "ai.llm.startup_timeout_s",
)


@dataclass
class LlmLaunchConfig:
    launch_mode: str = MANAGED
    engine: str = "llama.cpp"
    binary_path: str = ""
    model_path: str = ""
    host: str = "127.0.0.1"
    port: int = 8088
    threads: int = 0
    context_size: int = 32768
    parallel: int = 1
    batch_size: int = 2048
    ubatch_size: int = 1024
    gpu_layers: int = 0
    numa: str = "numactl"
    cpu_node: int = 0
    cache_type_k: str = "q8_0"
    cache_type_v: str = "q8_0"
    jinja: bool = True
    warm_mmap: bool = True
    extra_args: str = ""
    startup_timeout_s: int = 300

    @classmethod
    def from_settings(cls, values: Mapping[str, Any]) -> "LlmLaunchConfig":
        defaults = cls()
        data: dict[str, Any] = {}
        for name in defaults.__dataclass_fields__:
            key = KEY_PREFIX + name
            data[name] = values.get(key, getattr(defaults, name))
        return cls(**data)

    def probe_host(self) -> str:
        if self.host in ("", "0.0.0.0", "::", "[::]"):
            return "127.0.0.1"
        return self.host

    @property
    def base_url(self) -> str:
        host = self.host if self.host not in ("0.0.0.0", "::", "") else "127.0.0.1"
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        return f"http://{host}:{self.port}"


def build_command(cfg: LlmLaunchConfig) -> list[str]:
    """Build the argv for llama-server from the settings (validates the engine)."""
    if cfg.engine != "llama.cpp":
        raise ValueError(f"unsupported LLM engine {cfg.engine!r}; expected 'llama.cpp'")
    if not cfg.binary_path.strip():
        raise ValueError("ai.llm.binary_path is empty")
    if not cfg.model_path.strip():
        raise ValueError("ai.llm.model_path is empty")

    argv: list[str] = []
    if cfg.numa == "numactl":
        if cfg.cpu_node >= 0:
            if not shutil.which("numactl"):
                raise ValueError("ai.llm.numa=numactl, but the numactl binary is not installed")
            argv += ["numactl"]
            if cfg.cpu_node > 0:
                argv.append(f"--cpunodebind={cfg.cpu_node}")
            argv.append(f"--membind={cfg.cpu_node}")
    elif cfg.numa == "interleave":
        if not shutil.which("numactl"):
            raise ValueError("ai.llm.numa=interleave, but the numactl binary is not installed")
        argv += ["numactl", "--interleave=all"]

    argv += [
        cfg.binary_path,
        "-m",
        cfg.model_path,
        "--host",
        cfg.host,
        "--port",
        str(cfg.port),
        "-c",
        str(cfg.context_size),
        "-np",
        str(cfg.parallel),
        "-b",
        str(cfg.batch_size),
        "-ub",
        str(cfg.ubatch_size),
        "-ngl",
        str(cfg.gpu_layers),
        "--cache-type-k",
        cfg.cache_type_k,
        "--cache-type-v",
        cfg.cache_type_v,
    ]
    if cfg.threads > 0:
        argv += ["-t", str(cfg.threads)]
    if cfg.jinja:
        argv.append("--jinja")
    if cfg.numa == "distribute":
        argv += ["--numa", "distribute"]
    elif cfg.numa == "numactl":
        argv += ["--numa", "numactl"]

    if cfg.extra_args.strip():
        argv += shlex.split(cfg.extra_args)
    return argv


def _model_shards(model_path: str) -> list[Path]:
    path = Path(model_path)
    shards = [path]
    with contextlib.suppress(Exception):
        for sibling in path.parent.glob(f"{path.stem.rsplit('-', 2)[0]}-*.gguf"):
            if sibling not in shards:
                shards.append(sibling)
    return shards


def warm_page_cache(model_path: str) -> int:
    """Read model files once so the server start is not disk-bound."""
    total = 0
    for path in _model_shards(model_path):
        if not path.is_file():
            continue
        with path.open("rb") as fh:
            while True:
                chunk = fh.read(4 * 1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
    return total


def _port_accepts_connection(host: str, port: int, timeout: float = 1.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _log_tail(path: Path, lines: int = 12) -> str:
    try:
        content = path.read_text(errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(content[-lines:])


@dataclass
class LlmStatus:
    state: str = "stopped"
    mode: str = MANAGED
    owned: bool = False
    pid: int | None = None
    host: str = "127.0.0.1"
    port: int = 8088
    endpoint: str = "http://127.0.0.1:8088/v1"
    command: list[str] = field(default_factory=list)
    started_at: str | None = None
    ready_in_s: float | None = None
    error: str | None = None
    log_file: str = str(LOG_FILE)


class LlmLauncher:
    """Single process-wide owner of the managed llama-server child."""

    def __init__(self) -> None:
        self._proc: asyncio.subprocess.Process | None = None
        self._state = "stopped"
        self._owned = False
        self._config = LlmLaunchConfig()
        self._applied: dict[str, Any] | None = None
        self._command: list[str] = []
        self._started_at: datetime | None = None
        self._ready_in_s: float | None = None
        self._error: str | None = None
        self._log_path = LOG_FILE
        self._lock = asyncio.Lock()
        self._ready_task: asyncio.Task | None = None
        self._last_values: dict[str, Any] = {}

    # ── introspection ─────────────────────────────────────────────────────
    def status(self) -> dict[str, Any]:
        if self._owned and self._proc is not None and self._proc.returncode is not None:
            if self._state in ("starting", "running"):
                self._state = "failed"
                self._error = (
                    f"llama-server exited with code {self._proc.returncode}: "
                    f"{_log_tail(self._log_path)}"
                )
        cfg = self._config
        return {
            "state": self._state,
            "mode": cfg.launch_mode,
            "owned": self._owned,
            "pid": self._proc.pid if self._owned and self._proc is not None else None,
            "host": cfg.host,
            "port": cfg.port,
            "endpoint": f"{cfg.base_url}/v1",
            "command": list(self._command),
            "started_at": self._started_at.isoformat() if self._started_at else None,
            "ready_in_s": self._ready_in_s,
            "error": self._error,
            "log_file": str(self._log_path),
        }

    async def health(self, cfg: LlmLaunchConfig, timeout: float = 2.0) -> bool:
        url = f"{cfg.base_url}/health"
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.get(url)
            return resp.status_code == 200
        except Exception:
            return False

    # ── lifecycle ─────────────────────────────────────────────────────────
    async def start_from_settings(self, values: Mapping[str, Any]) -> dict[str, Any]:
        """Apply settings and (for managed mode) launch in the background."""
        cfg = LlmLaunchConfig.from_settings(values)
        self._config = cfg
        self._last_values = dict(values)
        self._applied = self._llm_slice(values)
        if cfg.launch_mode == OFF:
            self._state = "disabled"
            return self.status()
        if cfg.launch_mode == EXTERNAL:
            healthy = await self.health(cfg)
            self._state = "external" if healthy else "failed"
            self._owned = False
            self._error = None if healthy else f"no LLM server answering at {cfg.base_url}/health"
            return self.status()
        if self._owned and self._proc is not None and self._proc.returncode is None:
            return self.status()
        if await self.health(cfg):
            self._state = "external"
            self._owned = False
            self._error = None
            logger.info("llm_external_server_detected", url=cfg.base_url, port=cfg.port)
            return self.status()
        self._state = "starting"
        self._schedule_ready()
        return self.status()

    def _schedule_ready(self) -> None:
        if self._ready_task is not None and not self._ready_task.done():
            return
        self._ready_task = asyncio.create_task(self._start_managed())

    async def ensure_started(self) -> dict[str, Any]:
        async with self._lock:
            cfg = self._config
            if cfg.launch_mode == OFF:
                self._state = "disabled"
                return self.status()
            if cfg.launch_mode == EXTERNAL:
                if await self.health(cfg):
                    self._state = "external"
                    self._error = None
                else:
                    self._state = "failed"
                    self._error = f"no LLM server answering at {cfg.base_url}/health"
                self._owned = False
                return self.status()
            if self._owned and self._proc is not None and self._proc.returncode is None:
                return self.status()
            if await self.health(cfg):
                self._state = "external"
                self._owned = False
                self._error = None
                return self.status()
            self._state = "starting"
            task = asyncio.create_task(self._start_managed())
            await asyncio.sleep(0)
            if task.done() and self._state == "failed":
                return self.status()
            return self.status()

    async def _start_managed(self) -> None:
        cfg = self._config
        if cfg.warm_mmap and Path(cfg.model_path).is_file():
            try:
                await asyncio.to_thread(warm_page_cache, cfg.model_path)
            except Exception as exc:  # noqa: BLE001 — warm-up is best-effort
                logger.warning("llm_warm_mmap_failed", error=str(exc))
        async with self._lock:
            if self._config is not cfg:
                return  # settings changed while warming; the newer task owns the start
            self._error = None
            self._ready_in_s = None
            try:
                argv = build_command(cfg)
            except ValueError as exc:
                self._state = "failed"
                self._error = str(exc)
                logger.error("llm_launch_config_invalid", error=str(exc))
                return

            binary = Path(argv[0]) if not argv[0].endswith("numactl") else Path(cfg.binary_path)
            if not binary.is_file() or not os.access(binary, os.X_OK):
                self._state = "failed"
                self._error = f"binary not found or not executable: {cfg.binary_path}"
                logger.error("llm_launch_binary_missing", path=cfg.binary_path)
                return
            if not Path(cfg.model_path).is_file():
                self._state = "failed"
                self._error = f"model file not found: {cfg.model_path}"
                logger.error("llm_launch_model_missing", path=cfg.model_path)
                return
            if _port_accepts_connection(cfg.probe_host(), cfg.port):
                self._state = "failed"
                self._error = (
                    f"port {cfg.port} is already in use by a process that does not "
                    f"answer /health as llama-server"
                )
                logger.error("llm_launch_port_busy", port=cfg.port)
                return

            self._command = argv
            self._state = "starting"
            self._started_at = datetime.now(timezone.utc)
            self._owned = False

            try:
                LOG_DIR.mkdir(parents=True, exist_ok=True)
                log_fh = open(self._log_path, "ab")
            except OSError as exc:
                self._state = "failed"
                self._error = f"cannot open log file {self._log_path}: {exc}"
                return
            try:
                env = dict(os.environ)
                proc = await asyncio.create_subprocess_exec(
                    *argv,
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=log_fh,
                    stderr=asyncio.subprocess.STDOUT,
                    env=env,
                )
            except OSError as exc:
                self._state = "failed"
                self._error = f"failed to start {argv[0]}: {exc}"
                log_fh.close()
                return
            finally:
                with contextlib.suppress(Exception):
                    log_fh.close()
            self._proc = proc
            self._owned = True
            logger.info("llm_server_spawned", pid=proc.pid, port=cfg.port)

        t0 = time.monotonic()
        deadline = t0 + max(1, cfg.startup_timeout_s)
        while time.monotonic() < deadline:
            if proc.returncode is not None:
                self._state = "failed"
                self._owned = False
                self._error = (
                    f"llama-server exited with code {proc.returncode}: "
                    f"{_log_tail(self._log_path)}"
                )
                logger.error("llm_server_exited", code=proc.returncode)
                return
            if await self.health(cfg, timeout=1.5):
                self._state = "running"
                self._ready_in_s = round(time.monotonic() - t0, 1)
                logger.info("llm_server_ready", pid=proc.pid, ready_in_s=self._ready_in_s)
                return
            await asyncio.sleep(1.0)
        self._state = "failed"
        self._error = (
            f"llama-server did not answer /health within {cfg.startup_timeout_s}s: "
            f"{_log_tail(self._log_path)}"
        )
        logger.error("llm_server_timeout", port=cfg.port)

    async def stop(self) -> dict[str, Any]:
        async with self._lock:
            task, self._ready_task = self._ready_task, None
            if task is not None and not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
            proc = self._proc
            if self._owned and proc is not None and proc.returncode is None:
                proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), timeout=15.0)
                except asyncio.TimeoutError:
                    proc.kill()
                    with contextlib.suppress(Exception):
                        await proc.wait()
                logger.info("llm_server_stopped", pid=proc.pid)
            self._proc = None
            self._owned = False
            self._command = []
            self._started_at = None
            self._ready_in_s = None
            self._error = None
            self._state = "disabled" if self._config.launch_mode == OFF else "stopped"
            return self.status()

    async def restart(self) -> dict[str, Any]:
        cfg = self._config
        if cfg.launch_mode == EXTERNAL:
            return await self.ensure_started()
        was_managed = cfg.launch_mode == MANAGED
        await self.stop()
        if not was_managed:
            return await self.ensure_started()
        # stop() resets the state; reload the last known settings and launch.
        return await self.start_from_settings(self._last_values)

    # ── settings change hook ──────────────────────────────────────────────
    @staticmethod
    def _llm_slice(values: Mapping[str, Any]) -> dict[str, Any]:
        return {key: values.get(key) for key in ALL_LLM_KEYS}

    async def apply_settings_change(self, changed: Mapping[str, Any]) -> dict[str, Any] | None:
        """Restart or reconfigure when a launch setting changed via the panel."""
        if not any(key.startswith(KEY_PREFIX) for key in changed):
            return None
        if self._last_values:
            merged = dict(self._last_values)
            merged.update(changed)
        else:
            merged = dict(changed)
        new_cfg = LlmLaunchConfig.from_settings(merged)
        old_cfg = self._config
        self._last_values = merged
        self._config = new_cfg
        self._applied = self._llm_slice(merged)

        if new_cfg.launch_mode == OFF:
            return await self.stop()
        if new_cfg.launch_mode == EXTERNAL:
            return await self.ensure_started()

        endpoint_or_cmd_changed = build_command_or_none(old_cfg) != build_command_or_none(new_cfg) or (
            old_cfg.launch_mode != new_cfg.launch_mode
        )
        if self._owned and self._proc is not None and self._proc.returncode is None:
            if endpoint_or_cmd_changed:
                return await self.restart()
            return self.status()
        # owned server was not running — start it with the new parameters
        return await self.ensure_started()

    async def on_shutdown(self) -> None:
        if self._owned:
            await self.stop()


def build_command_or_none(cfg: LlmLaunchConfig) -> list[str] | None:
    try:
        return build_command(cfg)
    except ValueError:
        return None


llm_launcher = LlmLauncher()
