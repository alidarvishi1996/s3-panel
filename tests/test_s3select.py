import unittest
from unittest.mock import MagicMock, patch

from flask import Flask

from routes.s3select import s3_select_bp


class SelectTests(unittest.TestCase):
    query = {"bucket": "demo", "key": "report.csv", "expression": "SELECT * FROM S3Object"}

    def setUp(self):
        app = Flask(__name__)
        app.config.update(TESTING=True, SECRET_KEY="test-only")
        app.register_blueprint(s3_select_bp)
        self.client = app.test_client()
        with self.client.session_transaction() as session:
            session["logged_in"] = True
        self.s3 = self.enterContext(patch("routes.s3select.get_s3_client")).return_value
        self.events = MagicMock()
        self.s3.select_object_content.return_value = {"Payload": self.events}

    def test_split_unicode_and_progress_events_preserve_csv_bytes(self):
        csv = "سلام,تهران\n".encode()
        self.events.__iter__.return_value = [
            {"Records": {"Payload": csv[:1]}}, {"Progress": {}},
            {"Records": {"Payload": csv[1:]}}, {"End": {}},
        ]
        response = self.client.post("/run-query", json=self.query)
        self.assertEqual(response.data, csv)
        self.assertEqual(response.mimetype, "text/plain")
        self.events.close.assert_called_once()

    def test_incomplete_stream_is_not_a_successful_download(self):
        self.events.__iter__.return_value = [{"Records": {"Payload": b"partial"}}]
        response = self.client.post("/run-query", json=self.query)
        self.assertEqual(response.status_code, 502)
        self.assertNotIn(b"partial", response.data)
        self.events.close.assert_called_once()

    def test_stream_error_closes_payload_and_hides_internal_details(self):
        self.events.__iter__.side_effect = RuntimeError("internal detail")
        response = self.client.post("/run-query", json=self.query)
        self.assertEqual(response.status_code, 502)
        self.assertNotIn(b"internal detail", response.data)
        self.events.close.assert_called_once()

    def test_invalid_queries_are_rejected_before_select(self):
        for data in ([], {}, self.query | {"expression": " "}, self.query | {"key": 12},
                     self.query | {"delimiter": "\n"}, self.query | {"delimiter": "::"}):
            with self.subTest(data=data):
                self.assertEqual(self.client.post("/run-query", json=data).status_code, 400)
        self.s3.select_object_content.assert_not_called()
