import json
import threading
import unittest
from io import BytesIO
from unittest.mock import Mock, patch
from zipfile import ZipFile, ZIP_STORED

from client import ApiError, Client


class PreviewRequestTests(unittest.TestCase):
    def client(self):
        client = Client('https://example.test', 'pmtest'); client.tokens = {'accessToken': 'access'}
        self.addCleanup(client.http.close)
        return client

    def response(self, status=200, data=None, chunks=None):
        response = Mock(status_code=status, headers={'X-Printium-Protocol':'2'})
        response.json.return_value = data
        response.iter_content.return_value = chunks or [b'PNG bytes']
        return response

    def test_preview_downloads_metadata_then_only_requested_pages_and_caches_them(self):
        client = self.client(); cancel = threading.Event()
        with patch.object(client, 'request', side_effect=[{'pages': 15}, b'page']) as request:
            document = client.preview_document('job', cancel)
            self.assertEqual(request.call_count, 1)
            self.assertEqual(len(document['pages']), 15)
            self.assertEqual(document['loadPage'](4, cancel), b'page')
            self.assertEqual(document['loadPage'](4, cancel), b'page')
            self.assertEqual(request.call_count, 2)
            self.assertIn('/pages/4', request.call_args.args[1])

    def test_cancel_during_stream_closes_response(self):
        client = self.client(); cancel = threading.Event()
        def chunks():
            yield b'first'; cancel.set(); yield b'last'
        response = self.response(chunks=chunks())
        with patch.object(client.http, 'request', return_value=response):
            self.assertIsNone(client.request('GET', 'page', binary=True, cancel=cancel))
        response.close.assert_called_once()
        with patch.object(client.http, 'request') as request:
            self.assertIsNone(client.request('GET', 'page', binary=True, cancel=cancel)); request.assert_not_called()

    def test_slow_download_does_not_hold_auth_lock_or_block_another_request(self):
        client = self.client(); entered, release = threading.Event(), threading.Event()
        slow = self.response()
        def chunks(*args): entered.set(); release.wait(2); yield b'page'
        slow.iter_content.side_effect = chunks
        session = Mock(); session.request.return_value = slow
        errors = []
        def download():
            try: client.request('GET', 'page', binary=True)
            except Exception as error: errors.append(error)
        with patch('client.requests.Session', return_value=session), patch.object(client.http, 'request', return_value=self.response(data={'ok': True})):
            thread = threading.Thread(target=download); thread.start()
            try:
                self.assertTrue(entered.wait(1))
                self.assertEqual(client.request('POST', 'heartbeat'), {'ok': True})
            finally: release.set(); thread.join(2)
        self.assertEqual(errors, [])

    def test_refresh_is_reused_and_queue_304_reuses_cached_metadata(self):
        client = self.client(); first = self.response(data=[{'id':'job'}]); first.headers['ETag'] = 'tag'
        with patch.object(client.http, 'request', side_effect=[first, self.response(status=304)]):
            jobs = client.request('GET', 'printium/queue')
            self.assertIs(client.request('GET', 'printium/queue'), jobs)
        with patch.object(client.http, 'request', side_effect=[self.response(status=401), self.response(data={'ok':True})]), patch.object(client, 'refresh') as refresh:
            refresh.side_effect = lambda: setattr(client, 'tokens', {'accessToken':'new'})
            self.assertEqual(client.request('POST', 'heartbeat'), {'ok':True})
            refresh.assert_called_once()

    def test_binary_bundle_preserves_page_order_and_rejects_wrong_job(self):
        client = self.client(); output = BytesIO()
        with ZipFile(output, 'w', ZIP_STORED) as archive:
            archive.writestr('manifest.json', json.dumps({'requestId':'job', 'pages':2, 'encoding':'png-pages-v2'}))
            archive.writestr('0.png', b'first'); archive.writestr('1.png', b'second')
        with patch.object(client, 'request', return_value=output.getvalue()):
            self.assertEqual(client.download_document('job')['pages'], [b'first',b'second'])
            with self.assertRaises(ValueError): client.download_document('other')


    def test_an_old_api_is_rejected_before_claiming_jobs(self):
        client = self.client(); response = self.response(data=[]); response.headers = {}
        with patch.object(client.http, 'request', return_value=response):
            with self.assertRaises(ApiError) as error: client.request('GET', 'printium/queue')
        self.assertEqual(error.exception.status, 426)

    def test_finished_thread_sessions_are_closed_and_removed(self):
        client = self.client(); session = client.http
        with patch.object(session, 'close') as close:
            client.close_thread_session()
        close.assert_called_once(); self.assertEqual(client.sessions, [])


if __name__ == '__main__': unittest.main()
