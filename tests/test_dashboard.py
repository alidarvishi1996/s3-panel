import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app import create_app


class DashboardTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(patch("routes.manage_sts_permission.DB_FILE", f"{directory}/roles.db"))
        app = create_app()
        app.testing = True
        self.client = app.test_client()
        with self.client.session_transaction() as session:
            session.update(logged_in=True, access_key="demo", secret_key="test",
                           endpoint_url="https://storage.example.com")
        self.iam = self.enterContext(patch("routes.bucket_routes.get_iam_client"))

    def test_home_renders_without_scanning_buckets_or_listing_iam(self):
        with patch("routes.bucket_routes.get_user_type", return_value={"type": "IAM User"}), \
                patch("routes.bucket_routes.get_bucket_data") as scan:
            response = self.client.get("/home")
        self.assertEqual(response.status_code, 200)
        scan.assert_not_called()
        self.iam.assert_not_called()
        self.assertIn(b'id="totalSizeValue">&mdash;', response.data)
        self.assertIn(b"/api/overview_stats", response.data)
