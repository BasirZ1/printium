import queue
import threading
import time
import unittest
from unittest.mock import Mock, patch

from worker import Worker


class PollingTests(unittest.TestCase):
    def test_queue_keeps_refreshing_while_dispatch_waits(self):
        client = Mock(server='https://example.test', tenant='pmtest', initial_jobs=None)
        job = {'id':'job', 'state':'queued', 'kind':'invoice', 'widthMm':148, 'heightMm':210}
        polls = []
        def request(method, path):
            self.assertEqual(path, 'printium/queue')
            polls.append(path)
            return [job]
        client.request.side_effect = request
        journal = Mock(); journal.pending.return_value = []; journal.get.return_value = None
        entered, release = threading.Event(), threading.Event()
        with patch('worker.Journal', return_value=journal), patch('worker.POLL_INTERVAL', .01):
            worker = Worker(client, {'clientId':'client', 'invoicePrinter':'printer', 'loadedPaper':{'printer':'A5'}}, queue.Queue())
            worker.paused.clear()
            worker.process = Mock(side_effect=lambda job: (entered.set(), release.wait(2)))
            worker.thread.start()
            try:
                self.assertTrue(entered.wait(1))
                deadline = time.monotonic()+1
                while len(polls) < 3 and time.monotonic() < deadline: time.sleep(.01)
                self.assertGreaterEqual(len(polls), 3)
                worker.process.assert_called_once()
            finally:
                worker.stop.set(); release.set(); worker.thread.join(2)
            self.assertFalse(worker.thread.is_alive())

    def test_active_dispatch_is_not_recovered_as_an_interrupted_print(self):
        journal = Mock(); journal.pending.return_value = [{'id':'active','state':'dispatching'}]
        with patch('worker.Journal', return_value=journal):
            worker = Worker(Mock(server='server',tenant='tenant'), {}, queue.Queue())
            worker.active_job = 'active'
            worker.acknowledge = Mock()
            worker.recover()
            worker.acknowledge.assert_not_called()


    def test_blocked_paper_does_not_starve_a_ready_job(self):
        client = Mock(server='server', tenant='tenant', initial_jobs=None)
        jobs = [dict(id='blocked', state='queued', kind='invoice', widthMm=148, heightMm=210),
                dict(id='ready', state='queued', kind='labels', widthMm=210, heightMm=297)]
        client.request.return_value = jobs
        journal = Mock(); journal.pending.return_value = []; journal.get.return_value = None
        with patch('worker.Journal', return_value=journal):
            worker = Worker(client, dict(invoicePrinter='invoice', labelPrinter='labels',
                                        loadedPaper={'invoice':'A4', 'labels':'A4'}), queue.Queue())
            worker.paused.clear()
            worker.process = Mock(side_effect=lambda job: worker.stop.set())
            worker.thread.start(); worker.thread.join(2); worker.stop.set(); worker.wake.set()
            self.assertEqual(worker.process.call_args.args[0]['id'], 'ready')

    def test_finished_job_wakes_queue_without_waiting_for_poll_interval(self):
        client = Mock(server='server', tenant='tenant', initial_jobs=None)
        jobs = [dict(id=str(i), state='queued', kind='invoice', widthMm=148, heightMm=210) for i in range(2)]
        client.request.side_effect = lambda *args: [jobs[min(client.request.call_count - 1, 1)]]
        journal = Mock(); journal.pending.return_value = []; journal.get.return_value = None
        with patch('worker.Journal', return_value=journal), patch('worker.POLL_INTERVAL', 5):
            worker = Worker(client, dict(invoicePrinter='invoice', loadedPaper={'invoice':'A5'}), queue.Queue())
            worker.paused.clear(); finished = threading.Event()
            def process(job):
                if job['id'] == '1': worker.stop.set(); finished.set()
            worker.process = Mock(side_effect=process)
            worker.thread.start()
            try: self.assertTrue(finished.wait(1), 'completion should wake scheduling immediately')
            finally: worker.stop.set(); worker.wake.set(); worker.thread.join(2)


    def test_removing_the_last_blocked_job_clears_its_paper_warning(self):
        client = Mock(server='server', tenant='tenant', initial_jobs=None)
        job = dict(id='job', state='queued', kind='invoice', widthMm=148, heightMm=210)
        journal = Mock(); journal.pending.return_value = []; journal.get.return_value = None
        with patch('worker.Journal', return_value=journal), patch('worker.POLL_INTERVAL', .01):
            events = queue.Queue(); worker = Worker(client, {}, events)
            worker.paused.clear()
            def request(*args):
                if client.request.call_count == 1: return [job]
                worker.stop.set(); return []
            client.request.side_effect = request
            worker.thread.start(); worker.thread.join(2); worker.stop.set(); worker.wake.set()
            kinds = []
            while not events.empty(): kinds.append(events.get()[0])
            self.assertIn('paper_wait', kinds); self.assertIn('paper_clear', kinds)


if __name__ == '__main__':
    unittest.main()
