import unittest
from unittest import mock

from app import notify


class NotifyTests(unittest.TestCase):
    def test_send_posts_joined_messages_with_title(self):
        with mock.patch("app.notify.urllib.request.urlopen") as urlopen:
            self.assertTrue(notify.send("http://ntfy.local/garage", ["A: Oil is overdue", "B: Chain is due soon"]))
        req = urlopen.call_args.args[0]
        self.assertEqual(req.data, b"A: Oil is overdue\nB: Chain is due soon")
        self.assertEqual(req.get_header("Title"), "GarageLog")

    def test_send_skips_when_nothing_due(self):
        with mock.patch("app.notify.urllib.request.urlopen") as urlopen:
            self.assertFalse(notify.send("http://ntfy.local/garage", []))
        urlopen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
