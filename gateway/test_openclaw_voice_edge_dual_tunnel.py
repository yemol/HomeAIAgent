#!/usr/bin/env python3
"""Offline regression tests for shared OpenClaw + Voice Edge AsyncSSH forwards."""
import asyncio
import unittest

import openclaw_transport as tr


class FakeListener:
    def __init__(self):
        self._closed = asyncio.Event()

    def close(self):
        self._closed.set()

    async def wait_closed(self):
        await self._closed.wait()


class FakeConnection:
    def __init__(self, *, fail_voice=False):
        self.fail_voice = fail_voice
        self.forwards = []
        self.listeners = []
        self._closed = asyncio.Event()

    async def forward_local_port(self, local_host, local_port, remote_host, remote_port):
        self.forwards.append((local_host, local_port, remote_host, remote_port))
        if self.fail_voice and local_port == 18791:
            raise OSError("simulated Voice Edge forward failure")
        listener = FakeListener()
        self.listeners.append(listener)
        return listener

    async def wait_closed(self):
        await self._closed.wait()

    def close(self):
        self._closed.set()
        for listener in self.listeners:
            listener.close()


class FakeAsyncSSH:
    def __init__(self, connections):
        self.connections = list(connections)
        self.calls = 0

    async def connect(self, host, **kwargs):
        index = min(self.calls, len(self.connections) - 1)
        self.calls += 1
        return self.connections[index]


async def wait_until(predicate, timeout=2.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        if predicate():
            return True
        await asyncio.sleep(0.02)
    return bool(predicate())


class DualTunnelTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.old_asyncssh = tr.asyncssh

    def tearDown(self):
        tr.asyncssh = self.old_asyncssh

    def cfg(self):
        return tr.OpenClawTransportConfig(
            ssh_user="yuanxiang",
            ssh_host="air.tailnet.test",
            reconnect_min_sec=0.5,
            reconnect_max_sec=0.5,
            voice_edge_enabled=True,
            voice_edge_retry_sec=0.5,
        )

    async def run_manager(self, conn):
        tr.asyncssh = FakeAsyncSSH([conn])
        manager = tr.OpenClawTransportManager(self.cfg())

        async def port_free(host, port):
            return False

        manager._local_port_is_open = port_free
        task = asyncio.create_task(manager.run())
        self.addAsyncCleanup(self.cleanup_manager, manager, task)
        return manager, task

    async def cleanup_manager(self, manager, task):
        await manager.close()
        try:
            await asyncio.wait_for(task, 1.0)
        except asyncio.CancelledError:
            pass
        except asyncio.TimeoutError:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_both_forwards_share_one_connection(self):
        conn = FakeConnection()
        manager, _ = await self.run_manager(conn)
        self.assertTrue(await manager.wait_ready(1.0))
        self.assertTrue(await manager.wait_voice_edge_ready(1.0))
        self.assertIn(("127.0.0.1", 18790, "127.0.0.1", 18789), conn.forwards)
        self.assertIn(("127.0.0.1", 18791, "127.0.0.1", 8765), conn.forwards)

    async def test_voice_edge_failure_does_not_drop_openclaw(self):
        conn = FakeConnection(fail_voice=True)
        manager, task = await self.run_manager(conn)
        self.assertTrue(await manager.wait_ready(1.0))
        self.assertTrue(await wait_until(lambda: bool(manager.voice_edge_last_error), 1.0))
        self.assertFalse(manager.voice_edge_ready.is_set())
        self.assertTrue(manager.ready.is_set())
        self.assertFalse(task.done())
        self.assertIn("simulated Voice Edge forward failure", manager.voice_edge_last_error)

    async def test_ssh_reconnect_rebuilds_both_forwards(self):
        conn1 = FakeConnection()
        conn2 = FakeConnection()
        fake = FakeAsyncSSH([conn1, conn2])
        tr.asyncssh = fake
        manager = tr.OpenClawTransportManager(self.cfg())

        async def port_free(host, port):
            return False

        manager._local_port_is_open = port_free
        task = asyncio.create_task(manager.run())
        self.addAsyncCleanup(self.cleanup_manager, manager, task)

        self.assertTrue(await manager.wait_ready(1.0))
        self.assertTrue(await manager.wait_voice_edge_ready(1.0))
        conn1.close()

        self.assertTrue(await wait_until(lambda: fake.calls >= 2, 2.0))
        self.assertTrue(await wait_until(
            lambda: ("127.0.0.1", 18790, "127.0.0.1", 18789) in conn2.forwards,
            1.0,
        ))
        self.assertTrue(await wait_until(
            lambda: ("127.0.0.1", 18791, "127.0.0.1", 8765) in conn2.forwards,
            1.0,
        ))
        self.assertTrue(manager.ready.is_set())
        self.assertTrue(manager.voice_edge_ready.is_set())


if __name__ == "__main__":
    unittest.main(verbosity=2)
