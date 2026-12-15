import unittest
from io import BytesIO
from unittest.mock import patch

from botocore.response import StreamingBody
from flask import Flask

from routes.objects import object_bp


class DownloadTests(unittest.TestCase):
    url = "/buckets/demo/objects/download/docs/report.bin"

    def setUp(self):
        app = Flask(__name__)
        app.config.update(TESTING=True, SECRET_KEY="test-only")
        app.register_blueprint(object_bp)
        self.client = app.test_client()
        with self.client.session_transaction() as session:
            session["logged_in"] = True

        self.s3 = self.enterContext(patch("routes.objects.get_s3_client")).return_value
        self.data = b"demo" * 262144
        self.source = BytesIO(self.data)
        self.s3.get_object.return_value = {
            "Body": StreamingBody(self.source, len(self.data)),
            "ContentLength": len(self.data),
        }

    def test_streams_before_reading_entire_file(self):
        with self.client.get(self.url, buffered=False) as response:
            self.s3.get_object.assert_called_once_with(Bucket="demo", Key="docs/report.bin")
            self.assertEqual(response.status_code, 200)
            self.assertLess(self.source.tell(), len(self.data))
            self.assertEqual(response.content_length, len(self.data))
            self.assertEqual(response.headers["Content-Disposition"], "attachment; filename=report.bin")
            self.assertEqual(response.data, self.data)
        self.assertTrue(self.source.closed)

    def test_closes_stream_on_interrupted_download(self):
        response = self.client.get(self.url, buffered=False)
        response.close()
        self.assertTrue(self.source.closed)

    def test_closes_stream_if_response_creation_fails(self):
        with patch("routes.objects.send_file", side_effect=ValueError("invalid name")):
            response = self.client.get(self.url)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(self.source.closed)
