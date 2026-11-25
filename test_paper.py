import unittest
from paper import paper_ready, paper_size


class PaperTests(unittest.TestCase):
    def test_orientation_and_exact_media(self):
        self.assertEqual(paper_size(297, 210), 'A4')
        self.assertEqual(paper_size(148, 210), 'A5')
        self.assertEqual(paper_size(54, 85.6), 'Custom')

    def test_shared_printer_has_one_feed_and_mismatch_is_blocked(self):
        settings = dict(invoicePrinter='Shared', labelPrinter='Shared', loadedPaper={'Shared': 'A5'})
        invoice = dict(kind='invoice', widthMm=148, heightMm=210)
        sheet = dict(kind='labels', widthMm=210, heightMm=297)
        self.assertTrue(paper_ready(settings, invoice))
        self.assertFalse(paper_ready(settings, sheet))
        settings['loadedPaper']['Shared'] = 'A4'
        self.assertFalse(paper_ready(settings, invoice))
        self.assertTrue(paper_ready(settings, sheet))
        settings['loadedPaper'] = {}
        self.assertFalse(paper_ready(settings, sheet))


if __name__ == '__main__':
    unittest.main()
