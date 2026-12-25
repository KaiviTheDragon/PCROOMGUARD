import hashlib
import os
from pathlib import Path
import queue
import socket
import struct
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock

from Crypto.PublicKey import RSA
from src.common import network, settings, signing, diagnostics, transport_crypto
from src.common.network import protocol, server, tasks, updates
from src.student import agent
from src.common.config import UPDATE_PUBLIC

diagnostics._persist_enabled = False


class Roles:
    @property
    def ROLE(self):
        return 'student' if threading.current_thread().name.startswith('student-') else 'admin'


class EncryptedUpdateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        key = RSA.generate(2048)
        cls.private = {name: getattr(key, name) for name in ('n', 'e', 'd', 'p', 'q')}

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.target = Path(self.temp.name) / 'student.exe'
        self.target.write_bytes(b'old executable')
        self.source = Path(self.temp.name) / 'new.exe'
        self.payload = os.urandom(700000)
        self.source.write_bytes(self.payload)
        self.db = settings.Settings(Path(self.temp.name) / 'settings.sqlite3')
        self.db.set(UPDATE_PUBLIC, signing.key_to_text(signing.public_part(self.private)))
        self.key = bytes(range(32))
        self.listener = socket.socket()
        self.listener.bind(('127.0.0.1', 0))
        self.listener.listen(1)
        self.listener.settimeout(2)
        self.patches = [
            mock.patch.object(protocol, 'state', Roles()),
            mock.patch.object(protocol, 'class_key', return_value=self.key),
            mock.patch.object(tasks, 'main_queue', queue.Queue()),
            mock.patch.object(tasks, 'ui_queue', queue.Queue()),
            mock.patch.object(tasks.logs, 'log_error'),
            mock.patch.dict(network.update_handlers, {'check': agent.update_check, 'install': agent.update_install}),
            mock.patch.object(agent, 'state', SimpleNamespace(S=self.db, root=mock.Mock())),
            mock.patch.object(agent, 'sys', SimpleNamespace(executable=str(self.target), frozen=True)),
            mock.patch.object(agent.journal, 'add'),
        ]
        for patch in self.patches:
            patch.start()
        protocol._seen.clear()
        updates._install_pending.clear()
        self.server = threading.Thread(target=self.serve, name='student-update', daemon=True)
        self.server.start()

    def serve(self):
        try:
            conn, _ = self.listener.accept()
        except OSError:
            return
        server.serve(conn)

    def tearDown(self):
        self.listener.close()
        self.server.join(2)
        for patch in reversed(self.patches):
            patch.stop()
        self.db.close()
        self.temp.cleanup()

    def transfer(self, digest=None, signature=None, **kwargs):
        digest = digest or hashlib.sha256(self.payload).hexdigest()
        signature = signature or signing.sign(self.private, signing.update_message('9.0.0', digest))
        result = []
        def send():
            try:
                result.append(network.send_update('127.0.0.1', str(self.source), '9.0.0', digest, signature,
                                                  port=self.listener.getsockname()[1], **kwargs))
            except Exception as error:
                result.append(error)
        caller = threading.Thread(target=send, daemon=True)
        caller.start()
        deadline = time.monotonic()+6
        while (caller.is_alive() or self.server.is_alive()) and time.monotonic() < deadline:
            network.process_queues()
            time.sleep(0.001)
        caller.join(0.1)
        self.server.join(0.1)
        self.assertFalse(caller.is_alive())
        self.assertFalse(self.server.is_alive())
        self.assertEqual(len(result), 1)
        return result[0]

    def test_real_signature_encrypted_transfer_and_atomic_replacement(self):
        result = self.transfer()
        self.assertEqual(result, {'version': '9.0.0'})
        self.assertEqual(self.target.read_bytes(), self.payload)
        self.assertEqual(Path(str(self.target)+'.old').read_bytes(), b'old executable')
        self.assertFalse(Path(str(self.target)+'.new').exists())
        self.assertEqual(self.db.get('update_status'), 'restarting')

    def test_invalid_signature_never_replaces_executable(self):
        result = self.transfer(signature='bad')
        self.assertIsInstance(result, RuntimeError)
        self.assertEqual(self.target.read_bytes(), b'old executable')
        self.assertFalse(Path(str(self.target)+'.new').exists())

    def test_failed_rollback_does_not_claim_original_was_restored(self):
        with mock.patch.object(agent.os, 'rename', side_effect=OSError('locked')), \
             mock.patch.object(agent.security, 'acquire_single_instance'), \
             mock.patch.object(network, 'start'), \
             mock.patch.object(agent.logs, 'log_error'):
            agent.roll_back('did not start', attempt=agent.ROLLBACK_TRIES)
        self.assertEqual(self.db.get('update_status'), 'rollback_failed')
        self.assertIn('did not start', self.db.get('update_error'))

    def test_cancelled_partial_transfer_cleans_staging_file(self):
        cancel = threading.Event()
        def progress(stage, percent, message):
            if stage == 'sending':
                cancel.set()
        result = self.transfer(cancel=cancel, progress=progress)
        self.assertIsInstance(result, network.TransferCancelled)
        self.assertEqual(self.target.read_bytes(), b'old executable')
        self.assertFalse(Path(str(self.target)+'.new').exists())

    def test_hash_mismatch_never_installs_file(self):
        result = self.transfer(digest='0'*64)
        self.assertIsInstance(result, RuntimeError)
        self.assertEqual(self.target.read_bytes(), b'old executable')
        self.assertFalse(Path(str(self.target)+'.new').exists())

    def test_tampered_encrypted_block_is_rejected(self):
        original = transport_crypto.send_block
        def corrupted(conn, key, data, transfer, index):
            if index:
                return original(conn, key, data, transfer, index)
            context = transfer.encode('ascii') + struct.pack('!Q', index)
            record = bytearray(transport_crypto.seal(key, data, b'file', context))
            record[20] ^= 1
            conn.sendall(struct.pack('!I', len(record)) + record)
        with mock.patch.object(transport_crypto, 'send_block', side_effect=corrupted):
            result = self.transfer()
        self.assertIsInstance(result, Exception)
        self.assertEqual(self.target.read_bytes(), b'old executable')
        self.assertFalse(Path(str(self.target)+'.new').exists())

    def test_rename_failure_restores_old_file(self):
        rename = os.rename
        def fail_new(source, target):
            if str(source).endswith('.new'):
                raise OSError('simulated replacement failure')
            return rename(source, target)
        with mock.patch.object(agent.os, 'rename', side_effect=fail_new):
            result = self.transfer()
        self.assertIsInstance(result, RuntimeError)
        self.assertEqual(self.target.read_bytes(), b'old executable')
        self.assertFalse(Path(str(self.target)+'.new').exists())

    def test_cancel_after_last_byte_does_not_claim_installation_cancelled(self):
        self.payload = b'complete small update'
        self.source.write_bytes(self.payload)
        cancel = threading.Event()
        result = self.transfer(cancel=cancel, progress=lambda stage, percent, message:
                               cancel.set() if stage == 'sending' and percent == 100 else None)
        self.assertEqual(result, {'version': '9.0.0'})
        self.assertEqual(self.target.read_bytes(), self.payload)


if __name__ == '__main__':
    unittest.main()
