"""Real Linux UID/GID tests for the world-control Unix socket.

Run as root in an isolated Linux test environment. The test harness creates a
temporary control group, then runs both the socket supervisor and clients as
distinct non-root accounts with explicitly configured supplementary groups.
"""
import asyncio
import json
import os
from pathlib import Path
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

if sys.platform == 'linux':
    import grp
    import pwd
else:
    grp = pwd = None

TOOLS = Path(__file__).resolve().parents[2] / 'tools'
SERVER_CODE = r"""
import asyncio, json, os, sys
sys.path.insert(0, sys.argv[2])
import world_sleep

async def handler(reader, writer):
    try:
        message = await reader.readline()
        writer.write(b'accepted:' + message)
        await writer.drain()
    finally:
        writer.close()
        await writer.wait_closed()

async def main():
    server = await world_sleep.start_control_server(handler, sys.argv[1])
    print('READY ' + json.dumps({
        'uid': os.getuid(), 'gid': os.getgid(), 'groups': sorted(os.getgroups())
    }), flush=True)
    await asyncio.get_running_loop().run_in_executor(None, sys.stdin.readline)
    server.close()
    await server.wait_closed()
    os.unlink(sys.argv[1])

asyncio.run(main())
"""

CLIENT_CODE = r"""
import os, socket, sys
action, path = sys.argv[1:3]
if action == 'write-parent':
    target = os.path.join(os.path.dirname(path), 'client-created')
    try:
        fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except PermissionError:
        print('parent-write-denied')
    else:
        os.close(fd)
        print('parent-write-allowed')
    raise SystemExit(0)

client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
client.settimeout(3)
try:
    client.connect(path)
except PermissionError:
    print('denied')
except FileNotFoundError:
    print('absent')
except ConnectionRefusedError:
    print('refused')
else:
    client.sendall(b'probe\n')
    print(client.recv(128).decode('ascii').strip())
finally:
    client.close()
"""


class LinuxWorldControlSocketPermissions(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        required = os.environ.get('MLOG_REQUIRE_WORLD_SOCKET_LINUX_TESTS') == '1'

        def unavailable(message):
            if required:
                raise RuntimeError(message)
            raise unittest.SkipTest(message)

        if sys.platform != 'linux':
            unavailable('real socket UID/GID tests require Linux')
        if os.geteuid() != 0:
            unavailable('real socket UID/GID tests require the isolated root CI job')
        if not shutil.which('groupadd') or not shutil.which('groupdel'):
            unavailable('groupadd/groupdel are required for the isolated group test')

        # Ubuntu CI provides distinct unprivileged service and client accounts.
        # Using two UIDs is essential: otherwise owner bits could mask a bad ACL.
        cls.server_account = pwd.getpwnam('nobody')
        cls.client_account = pwd.getpwnam('daemon')
        if (cls.server_account.pw_uid == 0 or cls.client_account.pw_uid == 0 or
                cls.server_account.pw_uid == cls.client_account.pw_uid):
            raise RuntimeError('nobody and daemon must be distinct non-root accounts')

        cls.group_name = 'mcpwc' + format(os.getpid(), 'x') + secrets.token_hex(3)
        subprocess.run(['groupadd', cls.group_name], check=True, capture_output=True, text=True)
        try:
            cls.group_gid = grp.getgrnam(cls.group_name).gr_gid
        except BaseException:
            subprocess.run(['groupdel', cls.group_name], check=False, capture_output=True, text=True)
            raise

    @classmethod
    def tearDownClass(cls):
        if getattr(cls, 'group_name', None):
            subprocess.run(['groupdel', cls.group_name], check=False, capture_output=True, text=True)

    async def asyncSetUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='mlogent-world-socket-')
        self.addCleanup(self.temporary.cleanup)
        self.trusted_root = Path(self.temporary.name)
        # The trusted parent is searchable but not writable by the socket group.
        os.chmod(self.trusted_root, 0o711)
        # GitHub's workspace parent is not guaranteed to be searchable by the
        # unprivileged service account. Stage only the import modules beneath
        # this root-owned, readable test directory so the test exercises socket
        # permissions rather than checkout-path access.
        self.module_dir = self.trusted_root / 'python'
        self.module_dir.mkdir(mode=0o755)
        for name in ('world_sleep.py', 'world_client.py', 'world_sleep_protocol.py', 'world_ops_bridge.py'):
            staged_module = self.module_dir / name
            shutil.copyfile(TOOLS / name, staged_module)
            os.chmod(staged_module, 0o644)
        self.directory = self.trusted_root / 'world-runtime'
        self.directory.mkdir(mode=0o700)
        os.chown(self.directory, self.server_account.pw_uid, self.group_gid)
        os.chmod(self.directory, 0o710)
        self.path = self.directory / 'sleep.sock'

        trusted_info = self.trusted_root.stat()
        runtime_info = self.directory.stat()
        self.assertEqual(trusted_info.st_uid, 0)
        self.assertEqual(stat.S_IMODE(trusted_info.st_mode), 0o711)
        self.assertEqual(runtime_info.st_uid, self.server_account.pw_uid)
        self.assertEqual(runtime_info.st_gid, self.group_gid)
        self.assertEqual(stat.S_IMODE(runtime_info.st_mode), 0o710)
        self.assertFalse(stat.S_IMODE(trusted_info.st_mode) & 0o020)
        self.assertFalse(stat.S_IMODE(runtime_info.st_mode) & 0o020)

    def _drop_to(self, account, supplementary_groups):
        def drop_privileges():
            os.setgroups(list(supplementary_groups))
            os.setgid(account.pw_gid)
            os.setuid(account.pw_uid)
        return drop_privileges

    async def _start_server(self, *, configured_group, supplementary_groups):
        env = os.environ.copy()
        env.pop('MLOG_WORLD_CONTROL_GROUP', None)
        if configured_group:
            env['MLOG_WORLD_CONTROL_GROUP'] = configured_group
        process = await asyncio.create_subprocess_exec(
            sys.executable, '-c', SERVER_CODE, str(self.path), str(self.module_dir),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            preexec_fn=self._drop_to(self.server_account, supplementary_groups),
        )
        try:
            line = await asyncio.wait_for(process.stdout.readline(), timeout=5)
            if not line.startswith(b'READY '):
                stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=5)
                raise AssertionError(
                    'non-root supervisor failed before readiness; '
                    f'exit={process.returncode}, stdout={stdout!r}, stderr={stderr!r}'
                )
            state = json.loads(line[len(b'READY '):])
            self.assertEqual(state['uid'], self.server_account.pw_uid)
            self.assertEqual(state['gid'], self.server_account.pw_gid)
            self.assertEqual(state['groups'], sorted(set(supplementary_groups)))
            return process
        except BaseException:
            if process.returncode is None:
                process.kill()
                await process.wait()
            raise

    async def _stop_server(self, process):
        if process.returncode is None:
            process.stdin.write(b'stop\n')
            await process.stdin.drain()
        try:
            _, stderr = await asyncio.wait_for(process.communicate(), timeout=5)
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
            self.fail('non-root supervisor did not stop cleanly')
        self.assertEqual(process.returncode, 0, stderr.decode('utf-8', errors='replace'))

    async def _run_client(self, action, supplementary_groups):
        def drop_privileges():
            os.setgroups(list(supplementary_groups))
            os.setgid(self.client_account.pw_gid)
            os.setuid(self.client_account.pw_uid)

        process = await asyncio.create_subprocess_exec(
            sys.executable, '-c', CLIENT_CODE, action, str(self.path),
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

    async def test_non_root_supervisor_group_access_and_recreation(self):
        membership = (self.group_gid,)
        for generation in range(2):
            server = await self._start_server(
                configured_group=self.group_name,
                supplementary_groups=membership,
            )
            try:
                info = self.path.stat()
                self.assertEqual(info.st_uid, self.server_account.pw_uid)
                self.assertEqual(info.st_gid, self.group_gid)
                self.assertEqual(stat.S_IMODE(info.st_mode), 0o660)
                self.assertEqual(await self._run_client('write-parent', membership), 'parent-write-denied')
                self.assertEqual(await self._run_client('connect', ()), 'denied')
                self.assertEqual(await self._run_client('connect', membership), 'accepted:probe')
            finally:
                await self._stop_server(server)
            self.assertFalse(self.path.exists(), f'socket generation {generation} was not removed')

    async def test_non_root_supervisor_without_group_membership_fails_before_listen(self):
        # The owner can bind in its own directory, but cannot chown the socket
        # to a group it does not belong to. start_control_server must fail closed.
        process = await asyncio.create_subprocess_exec(
            sys.executable, '-c', SERVER_CODE, str(self.path), str(self.module_dir),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env={**os.environ, 'MLOG_WORLD_CONTROL_GROUP': self.group_name},
            preexec_fn=self._drop_to(self.server_account, ()),
        )
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=5)
        self.assertNotEqual(process.returncode, 0, stdout.decode(errors='replace'))
        self.assertIn('PermissionError', stderr.decode('utf-8', errors='replace'))
        self.assertFalse(self.path.exists(), 'failed permission setup left a socket pathname')
        self.assertEqual(await self._run_client('connect', (self.group_gid,)), 'absent')

    async def test_non_root_default_socket_remains_private(self):
        server = await self._start_server(configured_group=None, supplementary_groups=())
        try:
            info = self.path.stat()
            self.assertEqual(info.st_uid, self.server_account.pw_uid)
            self.assertEqual(stat.S_IMODE(info.st_mode), 0o600)
            self.assertEqual(await self._run_client('connect', ()), 'denied')
        finally:
            await self._stop_server(server)
        self.assertFalse(self.path.exists())


if __name__ == '__main__':
    unittest.main()
