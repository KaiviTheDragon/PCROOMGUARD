import json
from pathlib import Path
import queue
import tempfile
import threading
import time
import unittest
from unittest import mock

from src.common import network, transport_crypto, diagnostics, settings, state, maintenance
from src.common.network import protocol, tasks
from src.admin import peers, remote, update_jobs
from src.common.config import PROTOCOL_VERSION, REMOTE_SCREEN

diagnostics._persist_enabled = False


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'test.sqlite3'
        self.db = settings.Settings(self.path)
        peers.computers = []
        peers.reset()

    def tearDown(self):
        peers.reset()
        self.db.close()
        self.temp.cleanup()

    def test_failed_batch_rolls_back_database_and_cache(self):
        self.db.set('good', 'old')
        self.db.db.execute("CREATE TRIGGER fail_insert BEFORE INSERT ON settings WHEN NEW.key='bad' BEGIN SELECT RAISE(ABORT,'denied'); END")
        self.db.db.commit()
        with self.assertRaises(Exception):
            self.db.set_many({'good': 'new', 'bad': 'value'})
        self.assertEqual(self.db.get('good'), 'old')
        self.assertIsNone(self.db.get('bad'))
        other = settings.Settings(self.path)
        try:
            self.assertEqual(other.get('good'), 'old')
            self.assertIsNone(other.get('bad'))
        finally:
            other.close()

    def test_delete_failure_does_not_change_cache(self):
        self.db.set('kept', 'value')
        self.db.db.execute('PRAGMA query_only=ON')
        with self.assertRaises(Exception):
            self.db.delete('kept')
        self.assertEqual(self.db.get('kept'), 'value')

    def test_identity_survives_reset_and_restart(self):
        identity = self.db.get('device_id')
        self.db.set_many({'one': 1, 'two': 2})
        self.db.clear()
        self.db.close()
        self.db = settings.Settings(self.path)
        self.assertEqual(self.db.get('device_id'), identity)
        self.assertIsNone(self.db.get('one'))

    def test_closed_storage_never_claims_new_cached_values(self):
        self.db.set('value', 'old')
        self.db.close()
        self.assertFalse(self.db.set('value', 'new'))
        self.assertEqual(self.db.get('value'), 'old')

    def test_supplied_value_wins_over_delete_even_when_unchanged(self):
        self.db.set('kept', 'same')
        self.db.set_many({'kept': 'same'}, delete=['kept'])
        self.assertEqual(self.db.get('kept'), 'same')
        self.assertEqual(self.db.db.execute("SELECT value FROM settings WHERE key='kept'").fetchone(), ('same',))

    def test_os_apply_error_restores_saved_settings(self):
        self.db.set_many({'mode': 'test', 'autorun_enabled': '0'})
        with mock.patch.object(state, 'S', self.db), \
             mock.patch.object(maintenance.policy, 'sync_policy'), \
             mock.patch.object(network, 'start'), \
             mock.patch.object(maintenance.autostart, 'enable_autostart', side_effect=OSError('denied')), \
             mock.patch.object(maintenance.autostart, 'disable_autostart') as undo:
            error = maintenance.apply_values({'mode': 'protection', 'autorun_enabled': '1'})
        self.assertIn('denied', error)
        self.assertEqual(self.db.get('mode'), 'test')
        self.assertEqual(self.db.get('autorun_enabled'), '0')
        undo.assert_called_once()

    def test_history_follows_identity_to_new_ip(self):
        with mock.patch.object(state, 'S', self.db):
            peers.observe([('192.0.2.1', {'device_id': 'pc-a', 'name': 'PC-A'})])
            peers.observe([('192.0.2.9', {'device_id': 'pc-a', 'name': 'PC-A'})])
            records = peers.known_records()
            self.assertEqual(list(records), ['pc-a'])
            self.assertEqual(records['pc-a']['ip'], '192.0.2.9')
            with mock.patch.object(peers, 'computers', [('192.0.2.9', {'device_id': 'pc-a'})]):
                self.assertEqual(peers.missing(), [])

    def test_reassigned_ip_does_not_erase_old_pc_history(self):
        with mock.patch.object(state, 'S', self.db):
            peers.observe([('192.0.2.1', {'device_id': 'pc-a', 'name': 'PC-A'})])
            peers.observe([('192.0.2.1', {'device_id': 'pc-b', 'name': 'PC-B'})])
            with mock.patch.object(peers, 'computers', [('192.0.2.1', {'device_id': 'pc-b'})]):
                missing = peers.missing()
                self.assertEqual(missing[0][1]['device_id'], 'pc-a')


    def test_empty_reply_does_not_create_computer_named_by_ip(self):
        """Ученик 3.2.6 сразу после запуска отвечает пустым состоянием."""
        with mock.patch.object(state, 'S', self.db):
            peers.observe([('192.0.2.1', {'secure': True})])
            self.assertEqual(peers.computers, [])
            peers.observe([('192.0.2.1', {'device_id': 'pc-a', 'name': 'PC-A'})])
            peers.observe([('192.0.2.1', {'secure': True})])
            self.assertEqual([info['name'] for _, info in peers.computers], ['PC-A'])
            self.assertEqual(list(peers.known_records()), ['pc-a'])

    def test_saved_records_named_by_ip_are_dropped(self):
        with mock.patch.object(state, 'S', self.db):
            self.db.set(peers.SETTING, json.dumps({
                'legacy:192.0.2.1': {'name': '192.0.2.1', 'ip': '192.0.2.1'},
                'pc-a': {'name': 'PC-A', 'device_id': 'pc-a', 'ip': '192.0.2.1'}}))
            self.assertEqual(list(peers.known_records()), ['pc-a'])

    def test_second_network_card_does_not_duplicate_or_switch_address(self):
        info = {'device_id': 'pc-a', 'name': 'PC-A'}
        with mock.patch.object(state, 'S', self.db), \
             mock.patch.object(network, 'is_local', return_value=True):
            peers.observe([('192.0.2.5', info)])
            peers.observe([('192.0.2.1', info), ('192.0.2.5', info)])
            self.assertEqual([ip for ip, _ in peers.computers], ['192.0.2.5'])

    def test_live_connection_keeps_silent_computer_online(self):
        with mock.patch.object(state, 'S', self.db):
            peers.observe([('192.0.2.1', {'device_id': 'pc-a', 'name': 'PC-A'})])
            for _ in range(peers.MISS_LIMIT * 2):
                peers.touch('192.0.2.1')
                peers.observe([])
            self.assertEqual(len(peers.computers), 1)
            for _ in range(peers.MISS_LIMIT):
                peers.observe([])
            self.assertEqual(peers.computers, [])


class SchedulingTests(unittest.TestCase):
    def test_expired_command_is_removed_before_execution(self):
        ran, result = [], []
        with mock.patch.object(tasks, 'main_queue', queue.Queue()):
            caller = threading.Thread(target=lambda: result.append(network.call_in_main(lambda: ran.append(1), 'test', timeout=0.02)))
            caller.start()
            caller.join(1)
            network.process_queues()
        self.assertEqual(ran, [])
        self.assertFalse(result[0][0])
        self.assertIn('отменена', result[0][1])

    def test_running_command_timeout_does_not_claim_cancellation(self):
        entered, release = threading.Event(), threading.Event()
        result = []
        def operation():
            entered.set()
            release.wait(2)
        with mock.patch.object(tasks, 'main_queue', queue.Queue()):
            # Исполнитель ждёт задачу заранее: под нагрузкой он не должен
            # опоздать к сроку и превратить "выполняется" в "отменена"
            def run_when_queued():
                until = time.monotonic() + 2
                while tasks.main_queue.empty() and time.monotonic() < until:
                    time.sleep(0.001)
                network.process_queues()
            runner = threading.Thread(target=run_when_queued)
            runner.start()
            caller = threading.Thread(target=lambda: result.append(network.call_in_main(operation, 'test', timeout=0.3)))
            caller.start()
            self.assertTrue(entered.wait(2))
            caller.join(1)
            release.set()
            runner.join(1)
        self.assertIn('уже выполняется', result[0][1])

    def test_cancelled_async_response_is_not_delivered(self):
        delivered = []
        with mock.patch.object(tasks, 'ui_queue', queue.Queue()):
            task = network.AsyncTask(lambda: 1, delivered.append)
            task.run()
            task.cancel()
            network.process_queues()
        self.assertEqual(delivered, [])

    def test_stale_editor_answer_cannot_replace_current_selection(self):
        with mock.patch.object(remote, '_generation', 2), \
             mock.patch.object(remote, 'baseline', {'kept': 'yes'}), \
             mock.patch.object(remote.widgets, 'screen_name', REMOTE_SCREEN), \
             mock.patch.object(remote, 'show_editor') as render:
            remote.loaded((True, {'values': {'kept': 'wrong'}}), generation=1)
            self.assertEqual(remote.baseline, {'kept': 'yes'})
            render.assert_not_called()


class EncryptionTests(unittest.TestCase):
    def setUp(self):
        protocol._seen.clear()
        self.key = bytes(range(32))

    def test_encrypted_packet_has_no_plaintext_and_detects_tampering(self):
        packet, _ = protocol.pack(self.key, {'t': 'cmd', 'secret': 'private screen data'})
        self.assertNotIn(b'private screen data', packet)
        self.assertEqual(protocol.unpack(self.key, packet)['secret'], 'private screen data')
        box = json.loads(packet)
        box['c'] = box['c'][:-8] + 'AAAAAAAA'
        self.assertIsNone(protocol.unpack(self.key, json.dumps(box).encode()))

    def test_replay_and_wrong_key_are_rejected(self):
        packet, _ = protocol.pack(self.key, {'t': 'cmd'})
        self.assertIsNone(protocol.unpack(bytes(32), packet))
        self.assertIsNotNone(protocol.unpack(self.key, packet))
        self.assertIsNone(protocol.unpack(self.key, packet))

    def test_legacy_is_only_available_when_explicitly_requested(self):
        packet, _ = protocol.pack(self.key, {'t': 'here'}, legacy=True)
        self.assertIsNone(protocol.unpack(self.key, packet, any_version=True))
        msg = protocol.unpack(self.key, packet, any_version=True, allow_legacy=True)
        self.assertFalse(msg['_secure'])

    def test_patch_version_is_independent_of_protocol_and_capabilities(self):
        info = {'version': '999.4.5', 'protocol': PROTOCOL_VERSION, 'secure': True, 'capabilities': ['status']}
        self.assertTrue(network.supports(info, 'status'))
        self.assertFalse(network.supports(info, 'exec'))
        info['protocol'] += 1
        self.assertFalse(network.supports(info))

    def test_file_blocks_are_bound_to_transfer_and_sequence(self):
        sealed = transport_crypto.seal(self.key, b'file content', b'file', b'transfer:0')
        self.assertEqual(transport_crypto.open_sealed(self.key, sealed, b'file', b'transfer:0'), b'file content')
        with self.assertRaises(ValueError):
            transport_crypto.open_sealed(self.key, sealed, b'file', b'transfer:1')

    def test_truncated_file_record_is_rejected(self):
        class Reader:
            def __init__(self):
                self.parts = iter([b'\0\0\0\x40', b'short', b''])
            def recv(self, size):
                return next(self.parts)
        with self.assertRaises(ConnectionError):
            transport_crypto.receive_block(Reader(), self.key, 'transfer', 0)


class UpdateWorkflowTests(unittest.TestCase):
    def test_parallel_updates_and_launch_confirmation(self):
        barrier = threading.Barrier(3, timeout=2)
        installed = set()
        lock = threading.Lock()
        def status(ip, cmd, **kwargs):
            return {'device_id': ip, 'version': '2' if ip in installed else '1'}
        def send(ip, *args, **kwargs):
            barrier.wait()
            with lock:
                installed.add(ip)
        peers = [(ip, {'device_id': ip, 'protocol': PROTOCOL_VERSION, 'secure': True}) for ip in ('a', 'b', 'c')]
        with mock.patch.object(network, 'send_update', side_effect=send), \
             mock.patch.object(network, 'send_command', side_effect=status):
            report = update_jobs.run('file', '2', 'hash', 'signature', peers,
                                     lambda *args: None, threading.Event(), verify_seconds=0.2)
        self.assertEqual([stage for _, stage, _ in report], ['confirmed']*3)

    def test_cancelled_batch_does_not_send_files(self):
        cancel = threading.Event()
        cancel.set()
        with mock.patch.object(network, 'send_update') as send:
            result = update_jobs.run('file', '2', 'hash', 'sig', [('ip', {})], lambda *args: None, cancel)
        send.assert_not_called()
        self.assertEqual(result[0][1], 'cancelled')

    def test_unconfirmed_launch_is_not_reported_as_success(self):
        with mock.patch.object(network, 'send_command', return_value={'device_id': 'pc', 'version': '1'}):
            stage, _ = update_jobs.verify('ip', '2', 'pc', threading.Event(), lambda *args: None, timeout=0.02, interval=0.001)
        self.assertEqual(stage, 'unconfirmed')

    def test_rollback_and_ip_reassignment_are_reported(self):
        with mock.patch.object(network, 'send_command', return_value={'device_id': 'other', 'version': '2'}):
            stage, text = update_jobs.verify('ip', '2', 'pc', threading.Event(), lambda *args: None, timeout=0.1)
        self.assertEqual(stage, 'failed')
        self.assertIn('другой', text)
        with mock.patch.object(network, 'send_command', return_value={'device_id': 'pc', 'version': '1',
                                  'update': {'status': 'rolled_back', 'error': 'crashed'}}):
            stage, text = update_jobs.verify('ip', '2', 'pc', threading.Event(), lambda *args: None, timeout=0.1)
        self.assertEqual(stage, 'failed')
        self.assertIn('crashed', text)


if __name__ == '__main__':
    unittest.main()
