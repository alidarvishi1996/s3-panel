import unittest
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from botocore.exceptions import ClientError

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

    def overview(self, users, groups):
        def paginator(operation):
            pages = {"list_users": users, "list_groups": groups}
            return Mock(paginate=Mock(return_value=pages[operation]))

        self.iam.return_value.get_paginator.side_effect = paginator
        with patch("routes.bucket_routes.get_s3_client") as s3:
            s3.return_value.list_buckets.return_value = {"Buckets": []}
            response = self.client.get("/api/overview_stats")
        self.assertEqual(response.status_code, 200)
        return response.get_json()

    def test_overview_counts_all_iam_pages(self):
        result = self.overview([{"Users": [{}]}, {"Users": [{}, {}]}],
                               [{"Groups": [{}]}, {"Groups": [{}]}])
        self.assertEqual(result["iam_users_count"], 3)
        self.assertEqual(result["iam_groups_count"], 2)

    def test_incomplete_count_is_distinct_from_empty_group_list(self):
        def interrupted():
            yield {"Users": [{}]}
            raise ClientError({"Error": {"Code": "AccessDenied"}}, "ListUsers")

        result = self.overview(interrupted(), [{"Groups": []}])
        self.assertIsNone(result["iam_users_count"])
        self.assertEqual(result["iam_groups_count"], 0)

    def test_chart_request_supplies_sizes_and_object_counts_together(self):
        with patch("routes.bucket_routes.get_user_type", return_value={"type": "IAM User"}):
            page = self.client.get("/home").data
        self.assertNotIn(b"/api/object_count_data", page)
        self.assertIn(b"/api/bucket_data", page)
        with patch("helpers.dashboard.get_s3_client") as s3, \
                patch("helpers.dashboard.get_bucket_size_and_count", return_value=(1024, 7)) as scan:
            s3.return_value.list_buckets.return_value = {"Buckets": [{"Name": "logs"}, {"Name": "docs"}]}
            result = self.client.get("/api/bucket_data?search=LOG").get_json()
        scan.assert_called_once_with("logs")
        self.assertEqual(result[0]["Object_Count"], 7)
        self.assertEqual(result[0]["Size_Bytes"], 1024)
