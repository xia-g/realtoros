"""Launch contract for the managed local LLM server (ai.llm.* settings)."""

from __future__ import annotations

import asyncio
import os
import socket
import stat
import time
from pathlib import Path

import pytest

from backend.ai.llm_launcher import (
    LlmLaunchConfig,
    LlmLauncher,
    build_command,
)
from backend.ai.task_config import get_task_ai_config
from backend.core.settings.registry import REGISTRY, SettingValueError

FAKE_SERVER = """#!/usr/bin/env python3
import http.server, json, signal, sys, threading
args = sys.argv[1:]
host = args[args.index('--host') + 1]
port = int(args[args.index('--port') + 1])

class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == '/health':
            body = json.dumps({'status': 'ok'}).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()
    def log_message(self, *a):
        pass

srv = http.server.ThreadingHTTPServer((host, port), H)
signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=srv.shutdown).start())
srv.serve_forever()
"""


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _base_cfg(**overrides) -> LlmLaunchConfig:
    data = dict(
        launch_mode="managed",
        engine="llama.cpp",
        binary_path="/home/xiag/llama.cpp/build/bin/llama-server",
        model_path="/home/xiag/models/qwen.gguf",
        host="127.0.0.1",
        port=8088,
        threads=0,
        context_size=16384,
        parallel=1,
        batch_size=1024,
        ubatch_size=512,
        gpu_layers=0,
        numa="numactl",
        cpu_node=0,
        cache_type_k="q8_0",
        cache_type_v="q8_0",
        jinja=True,
        warm_mmap=False,
        extra_args="",
        startup_timeout_s=20,
    )
    data.update(overrides)
    return LlmLaunchConfig(**data)


def test_registry_declares_llm_launch_keys_global_only():
    keys = {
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
    }
    for key in keys:
        spec = REGISTRY[key]
        assert spec.tenant_overridable is False, key
        assert spec.category == "ai"
    assert REGISTRY["ai.llm.launch_mode"].coerce("managed") == "managed"
    with pytest.raises(SettingValueError):
        REGISTRY["ai.llm.launch_mode"].coerce("docker")
    with pytest.raises(SettingValueError):
        REGISTRY["ai.llm.engine"].coerce("vllm")


def test_llm_keys_seeded_by_093_and_126():
    repo = Path(__file__).resolve().parents[4]
    registry_llm = sorted(k for k in REGISTRY if k.startswith("ai.llm."))
    for name in ("093_settings_registry.sql", "126_llm_runtime_settings.sql"):
        sql = (repo / "backend" / "migrations" / "ddl" / name).read_text()
        missing = [k for k in registry_llm if f"'{k}'" not in sql]
        assert not missing, f"{name} misses {missing}"


def test_build_command_maps_every_setting(monkeypatch):
    monkeypatch.setattr("backend.ai.llm_launcher.shutil.which", lambda name: "/usr/bin/numactl")
    cmd = build_command(_base_cfg(threads=24, extra_args="--spec-type draft-mtp --spec-draft-n-max 4"))
    assert cmd[:2] == ["numactl", "--membind=0"]
    assert "--cpunodebind=0" not in cmd
    assert cmd[2] == "/home/xiag/llama.cpp/build/bin/llama-server"
    for flag, value in [
        ("-m", "/home/xiag/models/qwen.gguf"),
        ("--host", "127.0.0.1"),
        ("--port", "8088"),
        ("-c", "16384"),
        ("-np", "1"),
        ("-b", "1024"),
        ("-ub", "512"),
        ("-ngl", "0"),
        ("-t", "24"),
        ("--cache-type-k", "q8_0"),
        ("--cache-type-v", "q8_0"),
    ]:
        assert cmd[cmd.index(flag) + 1] == value, flag
    assert "--jinja" in cmd
    assert cmd[cmd.index("--numa") + 1] == "numactl"
    assert cmd[-4:] == ["--spec-type", "draft-mtp", "--spec-draft-n-max", "4"]


def test_build_command_numa_variants(monkeypatch):
    monkeypatch.setattr("backend.ai.llm_launcher.shutil.which", lambda name: "/usr/bin/numactl")

    auto = build_command(_base_cfg(threads=0, numa="off"))
    assert auto[0].endswith("llama-server")
    assert "-t" not in auto
    assert "--numa" not in auto

    interleave = build_command(_base_cfg(numa="interleave"))
    assert interleave[:2] == ["numactl", "--interleave=all"]

    distribute = build_command(_base_cfg(numa="distribute"))
    assert distribute[0].endswith("llama-server")
    assert distribute[distribute.index("--numa") + 1] == "distribute"

    unbound = build_command(_base_cfg(numa="numactl", cpu_node=-1))
    assert unbound[0].endswith("llama-server")

    node1 = build_command(_base_cfg(numa="numactl", cpu_node=1))
    assert node1[:3] == ["numactl", "--cpunodebind=1", "--membind=1"]


def test_build_command_rejects_unknown_engine():
    with pytest.raises(ValueError):
        build_command(_base_cfg(engine="vllm"))


def test_empty_endpoint_follows_launch_port(monkeypatch):
    values = {key: spec.default for key, spec in REGISTRY.items()}

    async def fake_effective(session):
        return values

    monkeypatch.setattr("backend.ai.task_config.get_effective_settings", fake_effective)

    async def resolve():
        return await get_task_ai_config(None, "post_ocr")

    values["ai.post_ocr.endpoint"] = ""
    values["ai.llm.port"] = 9099
    assert asyncio.run(resolve()).endpoint == "http://127.0.0.1:9099/v1"

    values["ai.post_ocr.endpoint"] = "http://llm.internal:8000/v1"
    assert asyncio.run(resolve()).endpoint == "http://llm.internal:8000/v1"

    values["ai.post_ocr.endpoint"] = ""
    values["ai.llm.launch_mode"] = "off"
    assert asyncio.run(resolve()).endpoint == ""


def _write_fake_server(tmp_path: Path) -> Path:
    binary = tmp_path / "fake-llama-server"
    binary.write_text(FAKE_SERVER)
    binary.chmod(binary.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return binary


def _settings(binary: Path, model: Path, port: int, **extra) -> dict:
    values = {key: spec.default for key, spec in REGISTRY.items()}
    values.update(
        {
            "ai.llm.launch_mode": "managed",
            "ai.llm.binary_path": str(binary),
            "ai.llm.model_path": str(model),
            "ai.llm.host": "127.0.0.1",
            "ai.llm.port": port,
            "ai.llm.numa": "off",
            "ai.llm.warm_mmap": False,
            "ai.llm.extra_args": "",
            "ai.llm.startup_timeout_s": 15,
        }
    )
    values.update(extra)
    return values


async def _wait_state(launcher: LlmLauncher, wanted: set[str], timeout: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        st = launcher.status()
        if st["state"] in wanted:
            return st
        await asyncio.sleep(0.1)
    raise AssertionError(f"state {launcher.status()['state']!r} not in {wanted}: {launcher.status()}")


def test_managed_lifecycle_with_fake_server(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.ai.llm_launcher.LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr("backend.ai.llm_launcher.LOG_FILE", tmp_path / "logs" / "llm.log")
    binary = _write_fake_server(tmp_path)
    model = tmp_path / "model.gguf"
    model.write_bytes(b"GGUF")
    port = _free_port()

    async def scenario():
        launcher = LlmLauncher()
        st = await launcher.start_from_settings(_settings(binary, model, port))
        assert st["state"] == "starting"
        st = await _wait_state(launcher, {"running", "failed"})
        assert st["state"] == "running", st
        assert st["owned"] is True
        assert st["pid"] is not None
        assert st["endpoint"] == f"http://127.0.0.1:{port}/v1"
        assert str(binary) in st["command"]

        # A second launcher sees the running server as external and does not spawn.
        other = LlmLauncher()
        st2 = await other.start_from_settings(_settings(binary, model, port))
        assert st2["state"] == "external"
        assert st2["owned"] is False

        # Stop request from the non-owner cannot stop it.
        assert launcher.status()["pid"] == st["pid"]

        # Restart picks up a changed parameter.
        changed = _settings(binary, model, port, **{"ai.llm.threads": 7})
        st3 = await launcher.apply_settings_change(changed)
        assert st3["state"] in ("starting", "running")
        st3 = await _wait_state(launcher, {"running", "failed"})
        assert st3["state"] == "running", st3
        assert "-t" in st3["command"] and st3["command"][st3["command"].index("-t") + 1] == "7"

        stopped = await launcher.stop()
        assert stopped["state"] == "stopped"
        assert stopped["owned"] is False
        await asyncio.sleep(0.3)
        assert launcher.status()["pid"] is None

    asyncio.run(scenario())


def test_missing_binary_reports_failed(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.ai.llm_launcher.LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr("backend.ai.llm_launcher.LOG_FILE", tmp_path / "logs" / "llm.log")
    model = tmp_path / "model.gguf"
    model.write_bytes(b"GGUF")

    async def scenario():
        launcher = LlmLauncher()
        await launcher.start_from_settings(
            _settings(tmp_path / "no-such-binary", model, _free_port())
        )
        st = await _wait_state(launcher, {"failed"})
        assert "binary not found" in (st["error"] or "")

    asyncio.run(scenario())


def test_off_and_external_modes(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.ai.llm_launcher.LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr("backend.ai.llm_launcher.LOG_FILE", tmp_path / "logs" / "llm.log")
    binary = _write_fake_server(tmp_path)
    model = tmp_path / "model.gguf"
    model.write_bytes(b"GGUF")

    async def scenario():
        off = LlmLauncher()
        st = await off.start_from_settings(_settings(binary, model, _free_port(), **{"ai.llm.launch_mode": "off"}))
        assert st["state"] == "disabled"

        external = LlmLauncher()
        st = await external.start_from_settings(
            _settings(binary, model, _free_port(), **{"ai.llm.launch_mode": "external"})
        )
        assert st["state"] == "failed"
        assert st["owned"] is False

    asyncio.run(scenario())
