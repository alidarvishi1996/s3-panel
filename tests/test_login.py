import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from botocore.exceptions import ClientError, EndpointConnectionError
from flask import Flask

from routes.auth_routes import auth_bp
from routes.bucket_routes import bucket_bp


class LoginTests(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__)
        app.config.update(TESTING=True, SECRET_KEY="test-only")
        app.register_blueprint(auth_bp)
        app.register_blueprint(bucket_bp)
        self.client = app.test_client()
        self.session_factory = self.enterContext(patch("helpers.aws.boto3.Session"))
        self.iam = self.session_factory.return_value.client.return_value
        self.iam.get_user.return_value = {"User": {"UserName": "demo"}}

    def test_incomplete_credentials_never_reach_aws(self):
        for fields in (
            {},
            {"access_key": "demo"},
            {"secret_key": "secret"},
            {"access_key": "", "secret_key": "secret"},
            {"access_key": "demo", "secret_key": ""},
            {"access_key": "  ", "secret_key": "secret"},
            {"access_key": "demo", "secret_key": "  "},
        ):
            with self.subTest(fields=fields):
                response = self.client.post("/", data=fields)
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response.location, "/")
                with self.client.session_transaction() as session:
                    self.assertNotIn("logged_in", session)
        self.session_factory.assert_not_called()

    def login(self, endpoint="https://storage.example.com"):
        return self.client.post("/", data={
            "access_key": "demo",
            "secret_key": "secret",
            "endpoint_url": endpoint,
        })

    def assert_login_rejected(self, response):
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, "/")
        with self.client.session_transaction() as session:
            for key in ("logged_in", "access_key", "secret_key", "endpoint_url"):
                self.assertNotIn(key, session)
            self.assertEqual(session["_flashes"][-1][0], "danger")

    def test_invalid_endpoint_is_rejected_before_aws_call(self):
        for endpoint in ("storage.example.com", "ftp://storage.example.com", "https://"):
            with self.subTest(endpoint=endpoint):
                self.assert_login_rejected(self.login(endpoint))
        self.session_factory.assert_not_called()

    def test_iam_access_denied_does_not_expose_provider_details(self):
        self.iam.get_user.side_effect = ClientError(
            {"Error": {"Code": "AccessDenied", "Message": "internal policy details"}},
            "GetUser",
        )
        self.assert_login_rejected(self.login())
        with self.client.session_transaction() as session:
            message = session["_flashes"][-1][1]
            self.assertIn("AccessDenied", message)
            self.assertNotIn("internal policy details", message)

    def test_unreachable_endpoint_does_not_start_session(self):
        self.iam.get_user.side_effect = EndpointConnectionError(
            endpoint_url="https://storage.example.com"
        )
        self.assert_login_rejected(self.login())
        self.iam.get_user.assert_called_once_with()

    def test_anonymous_requests_redirect_to_login_with_original_path(self):
        with patch("routes.bucket_routes.get_s3_client") as s3:
            for path in ("/buckets", "/api/overview_stats"):
                with self.subTest(path=path):
                    response = self.client.get(path)
                    self.assertEqual(response.status_code, 302)
                    location = urlsplit(response.location)
                    self.assertEqual(location.path, "/")
                    self.assertEqual(parse_qs(location.query), {"next": [path]})
            s3.assert_not_called()

    def test_logout_clears_credentials_and_revokes_bucket_access(self):
        self.login()
        with self.client.session_transaction() as session:
            self.assertTrue(session["logged_in"])
            self.assertEqual(session["secret_key"], "secret")
        response = self.client.get("/logout")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, "/")
        with self.client.session_transaction() as session:
            self.assertFalse(session)
        self.assertEqual(self.client.get("/buckets").status_code, 302)

    def test_switching_accounts_clears_previous_bucket_cache(self):
        with self.client.session_transaction() as session:
            session.update(logged_in=True, access_key="previous", buckets_info=[{"Name": "old"}])
        self.login()
        with self.client.session_transaction() as session:
            self.assertEqual(session["access_key"], "demo")
            self.assertNotIn("buckets_info", session)

    def test_login_uses_submitted_credentials(self):
        response = self.login()
        self.session_factory.assert_called_once_with(
            aws_access_key_id="demo", aws_secret_access_key="secret"
        )
        self.iam.get_user.assert_called_once_with()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location.split("?")[0], "/buckets")
        with self.client.session_transaction() as session:
            self.assertTrue(session["logged_in"])
