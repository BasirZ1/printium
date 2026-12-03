import unittest
from unittest.mock import Mock, patch

from dispatch import print_document, submission_timeout


class DispatchTests(unittest.TestCase):
    def test_deadline_grows_with_pages_bytes_and_copies(self):
        short = {'pages': [b'x'], 'copies': 1}
        report = {'pages': [b'x'] * 15, 'copies': 1}
        self.assertGreater(submission_timeout(report), submission_timeout(short))
        self.assertGreater(submission_timeout(dict(report, copies=2)), submission_timeout(report))
        self.assertGreater(submission_timeout({'pages': [b'x' * 20000000], 'copies': 1}), submission_timeout(short))
        self.assertLessEqual(submission_timeout(dict(report, copies=100)), 1800)

    def test_hung_driver_is_terminated(self):
        context = Mock()
        parent, child = Mock(), Mock()
        context.Pipe.return_value = (parent, child)
        process = context.Process.return_value
        process.is_alive.return_value = True
        with patch('dispatch.multiprocessing.get_context', return_value=context):
            with self.assertRaises(TimeoutError):
                print_document('printer', {}, Mock(), timeout=0)
        process.terminate.assert_called_once()
        process.join.assert_called_once_with(5)

    def test_journal_boundary_precedes_child_dispatch(self):
        context = Mock()
        parent, child = Mock(), Mock()
        context.Pipe.return_value = (parent, child)
        parent.recv.side_effect = [('dispatch', ''), ('done', '')]
        process = context.Process.return_value
        process.is_alive.return_value = True
        order = []
        parent.send.side_effect = lambda value: order.append(value)
        with patch('dispatch.multiprocessing.get_context', return_value=context):
            print_document('printer', {}, lambda: order.append('journal'))
        self.assertEqual(order, ['journal', 'continue'])


if __name__ == '__main__':
    unittest.main()
