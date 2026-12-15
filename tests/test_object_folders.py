import re
import unittest
from html import unescape
from pathlib import Path
from io import BytesIO
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from botocore.exceptions import ClientError
from flask import Flask, render_template

from routes.objects import object_bp


class ObjectFolderTests(unittest.TestCase):
    base = "/buckets/demo/objects"
    prefix = "team + reports/2026/"
    key = prefix + "summary.txt"

    def setUp(self):
        app = Flask(__name__, template_folder=str(Path(__file__).resolve().parents[1] / "templates"))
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

    def render_listing(self, url):
        def render_component(template, **context):
            return render_template("components/objects_list.html", **context)

        with patch("routes.objects.render_template", side_effect=render_component):
            response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        return response.get_data(as_text=True)

    def test_next_batch_preserves_opaque_token_and_folder(self):
        token = "A+b/c==&part#2"
        self.s3.list_objects_v2.side_effect = [
            {"IsTruncated": True, "NextContinuationToken": token,
             "CommonPrefixes": [{"Prefix": self.prefix + "docs/"}]},
            {"IsTruncated": False, "Contents": [{"Key": self.key, "Size": 12}]},
        ]
        first = self.render_listing(self.base + "?prefix=team+%2B+reports/2026/")
        self.s3.list_objects_v2.assert_called_once_with(
            Bucket="demo", Prefix=self.prefix, Delimiter="/"
        )
        self.assertIn('data-name="docs"', first)
        link = re.search(r'rel="next" href="([^"]+)"', first)
        self.assertIsNotNone(link)
        last = self.render_listing(unescape(link.group(1)))
        self.s3.list_objects_v2.assert_called_with(
            Bucket="demo", Prefix=self.prefix, Delimiter="/", ContinuationToken=token
        )
        self.assertIn('data-name="summary.txt"', last)
        self.assertNotIn('rel="next"', last)
        self.assertIn("First batch", last)

    def test_single_batch_orders_folders_and_skips_folder_markers(self):
        self.s3.list_objects_v2.return_value = {
            "CommonPrefixes": [{"Prefix": "docs/" + name} for name in ("z/", "a/", "a/")],
            "Contents": [{"Key": "docs/"}, {"Key": "docs/a/nested.txt"}],
        }
        html = self.render_listing(self.base + "?prefix=docs/")
        self.assertEqual(re.findall(r'data-name="([^"]*)"', html), ["a", "z"])
        self.assertNotIn("Next batch", html)
        self.assertNotIn("First batch", html)

    def test_invalid_token_offers_restart_in_same_folder(self):
        self.s3.list_objects_v2.side_effect = ClientError(
            {"Error": {"Code": "InvalidArgument", "Message": "Invalid token"}},
            "ListObjectsV2",
        )
        html = self.render_listing(self.base + "?prefix=docs/&continuation_token=old")
        self.assertIn('href="/buckets/demo/objects?prefix=docs/">First batch', html)
        self.assertNotIn('rel="next"', html)

    def test_access_denied_on_later_batch_returns_forbidden(self):
        self.s3.list_objects_v2.side_effect = ClientError(
            {"Error": {"Code": "AccessDenied"}}, "ListObjectsV2"
        )
        response = self.client.get(self.base + "?continuation_token=next")
        self.assertEqual(response.status_code, 403)
