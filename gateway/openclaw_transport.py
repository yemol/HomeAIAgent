#!/usr/bin/env python3
"""Managed SSH transport for HomeAIAgent.

The Mac mini Gateway owns one AsyncSSH connection to the Air and keeps the
critical OpenClaw local forward alive. Optional loopback-only auxiliary
forwards (currently Voice Edge) share the same SSH connection but are isolated:
an auxiliary bind/forward failure never tears down the OpenClaw path.
"""

from __future__ import annotations

import asyncio
import warnings
from dataclasses import dataclass
from typing import Any

# AsyncSSH 2.14.2 is intentionally pinned for the current Python 3.9 runtime.
# Newer cryptography releases emit deprecation notices for legacy ciphers which
# HomeAIAgent never selects. Suppress only those two third-party notices while
# keeping all other warnings visible.
warnings.filterwarnings("ignore", message=r"ARC4 has been moved.*")
warnings.filterwarnings("ignore", message=r"TripleDES has been moved.*")

try:
    import asyncssh  # type: ignore
except Exception:  # pragma: no cover - surfaced clearly at runtime
    asyncssh = None  # type: ignore


@dataclass(frozen=True)
class OpenClawTransportConfig:
    mode: str = "embedded_ssh"
    ssh_user: str = ""
    ssh_host: str = ""
    local_host: str = "127.0.0.1"
    local_port: int = 18790
    remote_host: str = "127.0.0.1"
    remote_port: int = 18789
    connect_timeout_sec: float = 10.0
    reconnect_min_sec: float = 2.0
    reconnect_max_sec: float = 30.0
    keepalive_interval_sec: float = 30.0
    keepalive_count_max: int = 3

    # Optional Voice Edge auxiliary forward. Both endpoints intentionally stay
    # loopback-only: mini 127.0.0.1:18791 -> Air 127.0.0.1:8765.
    voice_edge_enabled: bool = False
    voice_edge_local_host: str = "127.0.0.1"
    voice_edge_local_port: int = 18791
    voice_edge_remote_host: str = "127.0.0.1"
    voice_edge_remote_port: int = 8765
    voice_edge_retry_sec: float = 3.0


class OpenClawTransportManager:
    """Own the SSH connection and its local forwards inside HomeAIAgent."""

    def __init__(self, config: OpenClawTransportConfig) -> None:
        self.config = config
        # Critical readiness remains OpenClaw-only for backward compatibility.
        self.ready = asyncio.Event()
        self.voice_edge_ready = asyncio.Event()
        self._stopping = False
        self._conn: Any | None = None
        self._listener: Any | None = None
        self._voice_edge_listener: Any | None = None
        self._voice_edge_task: asyncio.Task[Any] | None = None
        self._last_error = ""
        self._voice_edge_last_error = ""

    @property
    def last_error(self) -> str:
        return self._last_error

    @property
    def voice_edge_last_error(self) -> str:
        return self._voice_edge_last_error

    async def wait_ready(self, timeout: float | None = None) -> bool:
        if self.config.mode == "direct":
            return True
        return await self._wait_event(self.ready, timeout)

    async def wait_voice_edge_ready(self, timeout: float | None = None) -> bool:
        if not self.config.voice_edge_enabled:
            return True
        if self.config.mode == "direct":
            return True
        return await self._wait_event(self.voice_edge_ready, timeout)

    @staticmethod
    async def _wait_event(event: asyncio.Event, timeout: float | None) -> bool:
        if event.is_set():
            return True
        try:
            if timeout is None:
                await event.wait()
            else:
                await asyncio.wait_for(event.wait(), timeout=timeout)
            return True
        except asyncio.TimeoutError:
            return False

    async def _local_port_is_open(self, host: str, port: int) -> bool:
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port),
                timeout=0.35,
            )
        except Exception:
            return False
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            pass
        return True

    async def _run_voice_edge_forward(self, conn: Any) -> None:
        """Maintain Voice Edge forward without impacting the critical tunnel."""
        cfg = self.config
        delay = max(0.5, cfg.voice_edge_retry_sec)
        while not self._stopping and conn is self._conn:
            self.voice_edge_ready.clear()
            self._voice_edge_last_error = ""
            listener: Any | None = None
            try:
                if await self._local_port_is_open(
                    cfg.voice_edge_local_host, cfg.voice_edge_local_port
                ):
                    raise RuntimeError(
                        f"local Voice Edge port {cfg.voice_edge_local_host}:"
                        f"{cfg.voice_edge_local_port} is already in use"
                    )

                listener = await conn.forward_local_port(
                    cfg.voice_edge_local_host,
                    cfg.voice_edge_local_port,
                    cfg.voice_edge_remote_host,
                    cfg.voice_edge_remote_port,
                )
                self._voice_edge_listener = listener
                self.voice_edge_ready.set()
                print(
                    "[VOICE-EDGE-SSH] tunnel ready "
                    f"{cfg.voice_edge_local_host}:{cfg.voice_edge_local_port} -> "
                    f"{cfg.voice_edge_remote_host}:{cfg.voice_edge_remote_port}"
                )

                # The listener is tied to the shared SSH connection. If only
                # this auxiliary listener closes, retry it in-place; if the SSH
                # connection closes, run() cancels this task and rebuilds both.
                await listener.wait_closed()
                if not self._stopping and conn is self._conn:
                    raise RuntimeError("Voice Edge local forward closed")

            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._voice_edge_last_error = f"{type(exc).__name__}: {exc}"
                print(
                    f"[VOICE-EDGE-SSH-WARN] {self._voice_edge_last_error}; "
                    f"OpenClaw tunnel remains active; retry_in={delay:.1f}s"
                )
                if not self._stopping and conn is self._conn:
                    await asyncio.sleep(delay)
            finally:
                self.voice_edge_ready.clear()
                if listener is not None:
                    try:
                        listener.close()
                        await listener.wait_closed()
                    except Exception:
                        pass
                if self._voice_edge_listener is listener:
                    self._voice_edge_listener = None

    async def _stop_voice_edge_forward(self) -> None:
        self.voice_edge_ready.clear()
        task = self._voice_edge_task
        self._voice_edge_task = None
        if task is not None:
            task.cancel()
        if self._voice_edge_listener is not None:
            try:
                self._voice_edge_listener.close()
                await self._voice_edge_listener.wait_closed()
            except Exception:
                pass
            self._voice_edge_listener = None
        if task is not None:
            await asyncio.gather(task, return_exceptions=True)

    async def run(self) -> None:
        mode = self.config.mode.strip().lower()
        if mode == "direct":
            self.ready.set()
            if self.config.voice_edge_enabled:
                self.voice_edge_ready.set()
            print("[OPENCLAW-TRANSPORT] mode=direct; embedded SSH disabled")
            await asyncio.Future()
            return
        if mode != "embedded_ssh":
            raise RuntimeError(f"unsupported OPENCLAW_TRANSPORT={self.config.mode!r}")
        if not self.config.ssh_user or not self.config.ssh_host:
            raise RuntimeError(
                "embedded SSH requires OPENCLAW_SSH_USER and OPENCLAW_SSH_HOST"
            )
        if asyncssh is None:
            raise RuntimeError(
                "embedded SSH transport requires asyncssh==2.14.2; "
                "run ./run_full.sh so the persistent runtime can sync requirements"
            )

        delay = max(0.5, self.config.reconnect_min_sec)
        print(
            "[OPENCLAW-SSH] manager enabled "
            f"local={self.config.local_host}:{self.config.local_port} "
            f"remote={self.config.ssh_user}@{self.config.ssh_host}:"
            f"{self.config.remote_host}:{self.config.remote_port}"
        )
        if self.config.voice_edge_enabled:
            print(
                "[VOICE-EDGE-SSH] auxiliary forward enabled "
                f"local={self.config.voice_edge_local_host}:"
                f"{self.config.voice_edge_local_port} "
                f"remote={self.config.voice_edge_remote_host}:"
                f"{self.config.voice_edge_remote_port}"
            )

        while not self._stopping:
            self.ready.clear()
            self.voice_edge_ready.clear()
            self._last_error = ""
            try:
                if await self._local_port_is_open(
                    self.config.local_host, self.config.local_port
                ):
                    raise RuntimeError(
                        f"local port {self.config.local_host}:{self.config.local_port} "
                        "is already in use. Stop the legacy openclaw_air_tunnel.sh "
                        "or any old HomeAIAgent service before starting HomeAIAgent."
                    )

                print(
                    f"[OPENCLAW-SSH] connecting "
                    f"{self.config.ssh_user}@{self.config.ssh_host}"
                )
                self._conn = await asyncio.wait_for(
                    asyncssh.connect(
                        self.config.ssh_host,
                        username=self.config.ssh_user,
                        keepalive_interval=self.config.keepalive_interval_sec,
                        keepalive_count_max=self.config.keepalive_count_max,
                    ),
                    timeout=self.config.connect_timeout_sec,
                )
                print("[OPENCLAW-SSH] SSH connected")

                # Critical OpenClaw tunnel is created first. Only this tunnel
                # controls self.ready and therefore OpenClaw transport health.
                self._listener = await self._conn.forward_local_port(
                    self.config.local_host,
                    self.config.local_port,
                    self.config.remote_host,
                    self.config.remote_port,
                )
                self.ready.set()
                delay = max(0.5, self.config.reconnect_min_sec)
                print(
                    "[OPENCLAW-SSH] tunnel ready "
                    f"{self.config.local_host}:{self.config.local_port} -> "
                    f"{self.config.remote_host}:{self.config.remote_port}"
                )

                if self.config.voice_edge_enabled:
                    self._voice_edge_task = asyncio.create_task(
                        self._run_voice_edge_forward(self._conn)
                    )

                await self._conn.wait_closed()
                if not self._stopping:
                    print("[OPENCLAW-SSH-WARN] SSH connection closed; transport unavailable")

            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._last_error = f"{type(exc).__name__}: {exc}"
                print(
                    f"[OPENCLAW-SSH-WARN] {self._last_error}; "
                    f"retry_in={delay:.1f}s"
                )
            finally:
                self.ready.clear()
                await self._stop_voice_edge_forward()
                if self._listener is not None:
                    try:
                        self._listener.close()
                        await self._listener.wait_closed()
                    except Exception:
                        pass
                    self._listener = None
                if self._conn is not None:
                    try:
                        self._conn.close()
                        await self._conn.wait_closed()
                    except Exception:
                        pass
                    self._conn = None

            if not self._stopping:
                await asyncio.sleep(delay)
                delay = min(
                    max(self.config.reconnect_min_sec, delay * 2.0),
                    self.config.reconnect_max_sec,
                )

    async def close(self) -> None:
        self._stopping = True
        self.ready.clear()
        self.voice_edge_ready.clear()
        await self._stop_voice_edge_forward()
        if self._listener is not None:
            try:
                self._listener.close()
                await self._listener.wait_closed()
            except Exception:
                pass
            self._listener = None
        if self._conn is not None:
            try:
                self._conn.close()
                await self._conn.wait_closed()
            except Exception:
                pass
            self._conn = None
