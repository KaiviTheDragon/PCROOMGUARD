import os
import socket
import threading
import unittest
from unittest import mock

from src.common import network, screen_stream, screenshot, widgets
from src.common.network import client, protocol, server
from src.admin import screen_tile


class RoleState:
    @property
    def ROLE(self):
        return 'student' if threading.current_thread().name.startswith('student-') else 'admin'


class TransportTests(unittest.TestCase):
    def setUp(self):
        protocol._seen.clear()
        self.key = bytes(range(32))
        self.listener = socket.socket()
        self.listener.bind(('127.0.0.1', 0))
        self.listener.listen(8)
        self.listener.settimeout(0.1)
        self.accepted = 0
        self.workers = []
        self.stopping = threading.Event()
        self.handler = mock.Mock(side_effect=lambda value: {'value': value})
        self.patches = [mock.patch.object(protocol, 'state', RoleState()),
                        mock.patch.object(protocol, 'class_key', return_value=self.key),
                        mock.patch.dict(network.thread_handlers, {'echo': self.handler}),
                        mock.patch.object(client, 'connect', side_effect=self.connect)]
        for patch in self.patches:
            patch.start()
        self.server = threading.Thread(target=self.accept, name='student-accept', daemon=True)
        self.server.start()

    def connect(self, ip, tries=1):
        conn = socket.create_connection(self.listener.getsockname(), timeout=2)
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        return conn

    def accept(self):
        while not self.stopping.is_set():
            try:
                conn, _ = self.listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            self.accepted += 1
            worker = threading.Thread(target=server.serve, args=(conn,),
                                      name='student-worker', daemon=True)
            self.workers.append(worker)
            worker.start()

    def tearDown(self):
        self.stopping.set()
        self.listener.close()
        self.server.join(2)
        for worker in self.workers:
            worker.join(2)
        for patch in reversed(self.patches):
            patch.stop()

    def test_multiple_commands_reuse_connection_and_rotate_challenge(self):
        with network.CommandSession('local') as session:
            self.assertEqual(session.send('echo', value=1), {'value': 1})
            challenge = session.challenge
            self.assertEqual(session.send('echo', value=2), {'value': 2})
            self.assertNotEqual(challenge, session.challenge)
        self.assertEqual(self.accepted, 1)
        self.assertEqual(self.handler.call_count, 2)

    def test_legacy_response_reconnects_without_replaying_commands(self):
        pack = protocol.pack
        def without_keepalive(key, obj):
            obj = dict(obj)
            obj.pop('keepalive', None)
            return pack(key, obj)
        with mock.patch.object(protocol, 'pack', side_effect=without_keepalive):
            with network.CommandSession('local') as session:
                self.assertEqual(session.send('echo', value=1), {'value': 1})
                self.assertIsNone(session.conn)
                self.assertEqual(session.send('echo', value=2), {'value': 2})
        self.assertEqual(self.accepted, 2)
        self.assertEqual(self.handler.call_count, 2)

    def test_wrong_key_does_not_execute_command(self):
        with self.connect('local') as conn:
            challenge = protocol.read_line(conn).decode('ascii')
            packet, _ = protocol.pack(bytes(32), {'t': 'cmd', 'cmd': 'echo',
                                                 'args': {'value': 1}, 'challenge': challenge})
            conn.sendall(packet + b'\n')
            self.assertIsNone(protocol.read_line(conn))
        self.handler.assert_not_called()

    def test_previous_challenge_cannot_be_reused(self):
        with network.CommandSession('local') as session:
            session.send('echo', value=1)
            old_challenge = session.challenge
            session.send('echo', value=2)
            packet, _ = protocol.pack(self.key, {'t': 'cmd', 'cmd': 'echo',
                                                'args': {'value': 3}, 'challenge': old_challenge})
            session.conn.sendall(packet + b'\n')
            self.assertIsNone(protocol.read_line(session.conn))
        self.assertEqual(self.handler.call_count, 2)

    def test_application_error_closes_session_without_retry(self):
        with network.CommandSession('local') as session:
            self.handler.side_effect = ValueError('failed')
            with self.assertRaisesRegex(RuntimeError, 'failed'):
                session.send('echo', value=1)
            self.assertIsNone(session.conn)
        self.assertEqual(self.handler.call_count, 1)

class RenderingTests(unittest.TestCase):
    """Кадры трансляции: полосы, сборка и защита канала."""

    def setUp(self):
        self.w, self.h = 16, 128
        self.bgr = bytes(self.w * self.h * 3)

    def channels(self):
        left, right = socket.socketpair()
        self.addCleanup(left.close)
        self.addCleanup(right.close)
        key = bytes(range(32))
        return (screen_stream._Channel(left, key, 'n1', b'>', b'<'),
                screen_stream._Channel(right, key, 'n1', b'<', b'>'))

    def test_adjacent_changed_strips_are_merged_and_reconstruct_exactly(self):
        changed = bytearray(self.bgr)
        changed[:self.w * 32 * 3] = bytes([120]) * (self.w * 32 * 3)
        regions = screen_stream._changed(self.bgr, bytes(changed), self.w, self.h)
        self.assertEqual(regions, [[0, 32]])
        frame = screen_stream.decode_frame(screen_stream.encode_frame(
            1, bytes(changed), self.w, self.h, self.w, self.h, 0, 0, regions)[1:])
        (y, h, rgb), = frame['strips']
        self.assertEqual((y, h), (0, 32))
        self.assertEqual(rgb, screenshot.bgr_to_rgb(bytes(changed[:self.w * 32 * 3])))

    def test_unchanged_screen_has_no_regions(self):
        self.assertEqual(screen_stream._changed(self.bgr, self.bgr, self.w, self.h), [])

    def test_large_frames_survive_tcp_fragmentation(self):
        sender, receiver = self.channels()
        pixels = os.urandom(800 * 600 * 3)
        record = screen_stream.encode_frame(7, pixels, 800, 600, 800, 600, 0, 0,
                                            [[0, 600]])
        thread = threading.Thread(target=sender.send, args=(record,))
        thread.start()
        kind, body = receiver.receive()
        thread.join()
        frame = screen_stream.decode_frame(body)
        self.assertEqual(kind, screen_stream.FRAME)
        self.assertEqual(frame['seq'], 7)
        self.assertEqual(frame['strips'][0][2], screenshot.bgr_to_rgb(pixels))

    def test_replayed_or_tampered_record_is_rejected(self):
        sender, receiver = self.channels()
        sender.send(screen_stream.PING)
        receiver.receive()
        # Повтор той же записи: номер записи уже другой - не откроется
        sender.sent = 0
        sender.send(screen_stream.PING)
        with self.assertRaises(ValueError):
            receiver.receive()

    def test_picture_applies_strips_onto_full_frame(self):
        from src.common import ui
        root = ui.Root()
        self.addCleanup(root.destroy)
        picture = screen_stream.Picture()
        rgb = bytes(self.w * self.h * 3)
        self.assertIsNone(picture.apply({'w': self.w, 'h': self.h,
                                         'strips': [(0, 16, rgb[:self.w * 48])]}))
        picture.apply({'w': self.w, 'h': self.h, 'strips': [(0, self.h, rgb)]})
        image = picture.apply({'w': self.w, 'h': self.h,
                               'strips': [(32, 16, bytes([90]) * (self.w * 48))]})
        self.assertEqual(image.get(0, 40), (90, 90, 90))
        self.assertEqual(image.get(0, 10), (0, 0, 0))

    def test_background_refresh_never_raises_or_focuses_window(self):
        root, content = mock.Mock(), mock.Mock()
        shell = {'active': 'Class', 'pending': None, 'holder': mock.Mock()}
        with mock.patch.object(widgets.state, 'root', root), \
             mock.patch.object(widgets, '_shell', shell), \
             mock.patch.object(widgets, 'screen_name', 'Class'), \
             mock.patch.object(widgets, '_content_job', None), \
             mock.patch.object(widgets, '_shell_alive', return_value=True), \
             mock.patch.object(widgets, 'plain', return_value=content), \
             mock.patch.object(widgets, 'lbl'), \
             mock.patch.object(widgets, 'touch') as touch:
            widgets.open_page('Class', 'Class', '', [], [])
            root.deiconify.assert_not_called()
            root.lift.assert_not_called()
            root.focus_force.assert_not_called()
            touch.assert_not_called()

    def test_commands_fan_out_and_preserve_individual_errors(self):
        barrier = threading.Barrier(3, timeout=2)
        def command(ip, cmd, **args):
            barrier.wait()
            if ip == 'offline':
                raise OSError('offline')
            return ip
        with mock.patch.object(client, 'send_command', side_effect=command):
            results = network.send_many(['one', 'offline', 'two'], 'status')
        self.assertEqual(results, [('one', True, 'one'), ('offline', False, 'offline'),
                                   ('two', True, 'two')])

    def test_buffer_keeps_all_changes_until_window_takes_them(self):
        """Окно забирает кадры реже, чем они приходят: ничего не теряется."""
        row = self.w * 3
        frame = {'seq': 1, 'w': self.w, 'h': self.h}
        buffer = screen_stream.FrameBuffer()
        self.assertFalse(buffer.apply(dict(frame, strips=[(0, 16, bytes(row * 16))])))
        self.assertTrue(buffer.apply(dict(frame, strips=[(0, self.h, bytes(row * self.h))])))
        self.assertEqual(buffer.take()['strips'], [(0, self.h, bytes(row * self.h))])
        self.assertIsNone(buffer.take())
        first, second = b'\x10' * row * 16, b'\x20' * row * 16
        buffer.apply(dict(frame, seq=2, strips=[(0, 16, first)]))
        buffer.apply(dict(frame, seq=3, strips=[(64, 16, second)]))
        taken = buffer.take()
        self.assertEqual(taken['seq'], 3)
        self.assertEqual(taken['strips'], [(0, 16, first), (64, 16, second)])

    def test_lost_stream_keeps_picture_and_reconnects_later(self):
        tile = screen_tile.Tile.__new__(screen_tile.Tile)
        tile.ip, tile.size, tile.online = '192.0.2.1', (320, 180), True
        tile.photo, tile.text, tile.lost_at = object(), '', None
        tile.retry_at, tile.retry_delay = 0, screen_tile.RETRY_FIRST
        tile.draw = mock.Mock()
        tile.client = mock.Mock(alive=False, error='ПК не отвечает')
        tile.client.take.return_value = None
        with mock.patch.object(screen_tile.screen_stream, 'Client') as factory:
            tile.poll(100, 2)
            self.assertEqual(tile.text, '')
            tile.poll(100.5, 2)
            factory.assert_not_called()
            tile.poll(100 + screen_tile.RETRY_FIRST, 2)
            factory.assert_called_once()


if __name__ == '__main__':
    unittest.main()
