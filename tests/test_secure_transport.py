"""Реальный TCP на loopback: команды и первый переход со старого протокола."""
import hashlib
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest import mock

from src.common import diagnostics, network, transport_crypto
from src.common.network import protocol, server

diagnostics._persist_enabled = False


class Roles:
    @property
    def ROLE(self):
        return 'student' if threading.current_thread().name == 'student-transport' else 'admin'


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.key = bytes(range(32))
        self.listener = socket.socket()
        self.listener.bind(('127.0.0.1', 0))
        self.listener.listen(1)
        self.listener.settimeout(2)
        self.port = self.listener.getsockname()[1]
        self.errors = []
        self.worker = None
        self.patches = [mock.patch.object(protocol, 'state', Roles()),
                        mock.patch.object(protocol, 'class_key', return_value=self.key)]
        for patch in self.patches:
            patch.start()
        protocol._seen.clear()

    def tearDown(self):
        self.listener.close()
        if self.worker:
            self.worker.join(3)
            self.assertFalse(self.worker.is_alive())
        for patch in reversed(self.patches):
            patch.stop()
        self.assertEqual(self.errors, [])

    def start(self, handler):
        def serve():
            try:
                conn, _ = self.listener.accept()
                with conn:
                    conn.settimeout(2)
                    handler(conn)
            except Exception as error:
                self.errors.append(error)
        self.worker = threading.Thread(target=serve, name='student-transport', daemon=True)
        self.worker.start()

    def test_other_exe_version_can_execute_encrypted_command(self):
        called = []
        with mock.patch.dict(network.thread_handlers, {'test': lambda: called.append(True) or 'done'}), \
             mock.patch.object(protocol, 'APP_VERSION', '999.0.0'):
            self.start(server.serve)
            with socket.create_connection(('127.0.0.1', self.port), timeout=2) as conn:
                challenge = protocol.read_line(conn).decode('ascii')
                packet, nonce = protocol.pack(self.key, dict(t='cmd', cmd='test', challenge=challenge))
                # Получатель имеет другую версию приложения, но тот же протокол.
                with mock.patch.object(protocol, 'APP_VERSION', '1.0.0'):
                    conn.sendall(packet + b'\n')
                    answer = protocol.unpack(self.key, protocol.read_line(conn))
            self.assertEqual(answer['reply_to'], nonce)
            self.assertEqual(answer['data'], 'done')
            self.assertEqual(called, [True])

    def test_plaintext_command_is_rejected_by_new_student(self):
        called = []
        with mock.patch.dict(network.thread_handlers, {'test': lambda: called.append(True)}):
            self.start(server.serve)
            with socket.create_connection(('127.0.0.1', self.port), timeout=2) as conn:
                challenge = protocol.read_line(conn).decode('ascii')
                packet, _ = protocol.pack(self.key, dict(t='cmd', cmd='test', challenge=challenge), legacy=True)
                conn.sendall(packet + b'\n')
                self.assertFalse(conn.recv(1))
            self.assertEqual(called, [])

    def test_explicit_first_upgrade_uses_legacy_wire_format(self):
        payload = b'legacy signed upgrade payload' * 12000
        received = []
        def old_student(conn):
            conn.sendall(b'old-challenge\n')
            message = protocol.unpack(self.key, protocol.read_line(conn), any_version=True, allow_legacy=True)
            self.assertFalse(message['_secure'])
            self.assertEqual(message['challenge'], 'old-challenge')
            self.assertEqual(message['signature'], 'signed-metadata')
            conn.sendall(b'READY\n')
            received.append(transport_crypto._read_exact(conn, message['size']))
            answer, _ = protocol.pack(self.key, dict(t='result', reply_to=message['nonce'],
                                                    ok=True, data={'version': '3.1.0'}), legacy=True)
            conn.sendall(answer + b'\n')
        self.start(old_student)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'student.exe'
            path.write_bytes(payload)
            result = network.send_update('127.0.0.1', str(path), '3.1.0', hashlib.sha256(payload).hexdigest(),
                                         'signed-metadata', port=self.port, legacy=True)
        self.assertEqual(result['version'], '3.1.0')
        self.assertEqual(received, [payload])
