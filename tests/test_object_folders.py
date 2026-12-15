import unittest
from io import BytesIO
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from botocore.exceptions import ClientError
from flask import Flask

from routes.objects import object_bp


class ObjectFolderTests(unittest.TestCase):
    base = "/buckets/demo/objects"
    prefix = "team + reports/2026/"
    key = prefix + "summary.txt"

    def setUp(self):
        app = Flask(__name__)
        app.config.update(TESTING=True, SECRET_KEY="test-only")
        app.register_blueprint(object_bp)
        self.client = app.test_client()
        with self.client.session_transaction() as session:
            session.update(logged_in=True, access_key="demo", secret_key="test",
                           endpoint_url="https://storage.example.com")
        self.enterContext(patch("routes.objects.get_user_type"))
        self.s3 = self.enterContext(patch("routes.objects.get_s3_client")).return_value

    def assert_returned_to_folder(self, response, category, prefix=None):
        self.assertEqual(response.status_code, 302)
        location = urlsplit(response.location)
        self.assertEqual(location.path, self.base)
        self.assertEqual(parse_qs(location.query).get("prefix", [""]),
                         [self.prefix if prefix is None else prefix])
        with self.client.session_transaction() as session:
            self.assertEqual(session["_flashes"][-1][0], category)

    def test_delete_returns_to_parent_with_success_message(self):
        response = self.client.post(f"{self.base}/delete/{self.key}")
        self.s3.delete_object.assert_called_once_with(Bucket="demo", Key=self.key)
        self.assert_returned_to_folder(response, "success")

    def test_failed_delete_stays_in_folder(self):
        self.s3.delete_object.side_effect = ClientError(
            {"Error": {"Code": "AccessDenied"}}, "DeleteObject"
        )
        response = self.client.post(f"{self.base}/delete/{self.key}")
        self.assert_returned_to_folder(response, "danger")

    def test_failed_download_stays_in_folder(self):
        self.s3.get_object.side_effect = ClientError(
            {"Error": {"Code": "NoSuchKey"}}, "GetObject"
        )
        response = self.client.get(f"{self.base}/download/{self.key}")
        self.assert_returned_to_folder(response, "danger")

    def test_delete_at_root_stays_at_root(self):
        response = self.client.post(f"{self.base}/delete/report.txt")
        self.assert_returned_to_folder(response, "success", prefix="")

    def test_upload_preserves_exact_prefix_and_appends_subfolder(self):
        prefix = "reports//"
        response = self.client.post(self.base, data={
            "prefix": prefix,
            "folder": " /monthly/ ",
            "file": (BytesIO(b"data"), "summary.txt"),
        })
        self.assert_returned_to_folder(response, "success", prefix)
        self.s3.upload_fileobj.assert_called_once()
        self.assertEqual(self.s3.upload_fileobj.call_args.args[1:],
                         ("demo", "reports//monthly/summary.txt"))
