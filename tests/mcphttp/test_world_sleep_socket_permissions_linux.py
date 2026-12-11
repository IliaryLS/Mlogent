"""Real Linux filesystem permission tests for the world-control Unix socket.

Run as root in an isolated Linux test environment so the test can create a
temporary group and drop client subprocesses to an unrelated UID/GID.
"""
import asyncio
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

if sys.platform == 'linux':
    import grp
    import pwd
else:
    grp = pwd = None

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
import world_sleep as sleep


class LinuxWorldControlSocketPermissions(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        if sys.platform != 'linux' or os.geteuid() != 0:
            raise unittest.SkipTest('requires root on Linux; run in the isolated CI job')
        if not shutil.which('groupadd') or not shutil.which('groupdel'):
            raise unittest.SkipTest('groupadd/groupdel are required for the isolated group test')
        cls.group_name = 'mcpwc' + format(os.getpid(), 'x')
        subprocess.run(['groupadd', cls.group_name], check=True, capture_output=True, text=True)
        cls.group_gid = grp.getgrnam(cls.group_name).gr_gid
        nobody = pwd.getpwnam('nobody')
        cls.client_uid = nobody.pw_uid
        cls.client_primary_gid = nobody.pw_gid
        if cls.client_uid == 0:
            raise RuntimeError('nobody account must be non-root')

    @classmethod
    def tearDownClass(cls):
        if getattr(cls, 'group_name', None):
            subprocess.run(['groupdel', cls.group_name], check=False, capture_output=True, text=True)

    async def asyncSetUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='mlogent-world-socket-')
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        # Let the unrelated UID traverse the directory so connect() is tested
        # against the socket inode's mode bits, not a parent-directory denial.
        os.chmod(self.directory, 0o711)
        self.path = self.directory / 'sleep.sock'
        self.env_patch = patch.dict(os.environ, {'MLOG_WORLD_CONTROL_GROUP': self.group_name})
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)

    async def _serve(self):
        async def handler(reader, writer):
            try:
                message = await reader.readline()
                writer.write(b'accepted:' + message)
                await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()

        configure = sleep.configure_control_socket_permissions

        def observe_initial_private_mode(path):
            before = Path(path).stat()
            self.assertEqual(stat.S_IMODE(before.st_mode), 0o600,
                             'the bound pathname must start owner-only before group access is applied')
            configure(path)

        with patch.object(sleep, 'configure_control_socket_permissions', side_effect=observe_initial_private_mode):
            return await sleep.start_control_server(handler, self.path)

    async def _connect_as_client(self, supplementary_groups):
        code = r"""
import socket, sys
client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
client.settimeout(3)
try:
    client.connect(sys.argv[1])
except PermissionError:
    print('denied')
else:
    client.sendall(b'probe\n')
    print(client.recv(128).decode('ascii').strip())
finally:
    client.close()
"""

        def drop_privileges():
            os.setgroups(list(supplementary_groups))
            os.setgid(self.client_primary_gid)
            os.setuid(self.client_uid)

        process = await asyncio.create_subprocess_exec(
            sys.executable, '-c', code, str(self.path),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            preexec_fn=drop_privileges,
        )
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=5)
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
            raise
        self.assertEqual(process.returncode, 0, stderr.decode('utf-8', errors='replace'))
        return stdout.decode('ascii').strip()

    async def test_group_access_denial_and_permissions_survive_socket_recreation(self):
        for generation in range(2):
            server = await self._serve()
            try:
                info = self.path.stat()
                self.assertEqual(stat.S_IMODE(info.st_mode), 0o660)
                self.assertEqual(info.st_gid, self.group_gid)

                denied = await self._connect_as_client(())
                self.assertEqual(denied, 'denied')

                allowed = await self._connect_as_client((self.group_gid,))
                self.assertEqual(allowed, 'accepted:probe')
            finally:
                server.close()
                await server.wait_closed()
                self.path.unlink(missing_ok=True)
            self.assertFalse(self.path.exists(), f'socket generation {generation} was not removed')

    async def test_default_socket_is_owner_only_and_denies_other_uid(self):
        with patch.dict(os.environ):
            os.environ.pop('MLOG_WORLD_CONTROL_GROUP', None)
            server = await self._serve_default()
            try:
                info = self.path.stat()
                self.assertEqual(stat.S_IMODE(info.st_mode), 0o600)
                self.assertEqual(info.st_uid, 0)
                self.assertEqual(await self._connect_as_client(()), 'denied')
            finally:
                server.close()
                await server.wait_closed()
                self.path.unlink(missing_ok=True)

    async def _serve_default(self):
        async def handler(reader, writer):
            writer.close()
            await writer.wait_closed()

        return await sleep.start_control_server(handler, self.path)

    async def test_permission_failure_removes_bound_path_without_starting_listener(self):
        start_server = AsyncMock()
        def fail_group_lookup(group_name):
            self.assertEqual(group_name, 'missing-mlogent-world-test-group')
            probe = sleep.socket.socket(sleep.socket.AF_UNIX, sleep.socket.SOCK_STREAM)
            try:
                with self.assertRaises(ConnectionRefusedError):
                    probe.connect(str(self.path))
            finally:
                probe.close()
            raise ValueError('MLOG_WORLD_CONTROL_GROUP names an unknown local group')

        with patch.dict(os.environ, {'MLOG_WORLD_CONTROL_GROUP': 'missing-mlogent-world-test-group'}):
            with patch.object(sleep, '_lookup_control_group_gid', side_effect=fail_group_lookup):
                with patch.object(sleep.asyncio, 'start_unix_server', start_server):
                    with self.assertRaisesRegex(ValueError, 'unknown local group'):
                        await sleep.start_control_server(lambda *_: None, self.path)
        start_server.assert_not_awaited()
        self.assertFalse(self.path.exists())


if __name__ == '__main__':
    unittest.main()
