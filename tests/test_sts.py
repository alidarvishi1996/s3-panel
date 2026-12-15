import json
import os
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app import create_app
from routes import assume_roles, manage_sts_permission as manage


class StsTests(unittest.TestCase):
    user = "arn:aws:iam::123456789012:user/ali"
    root = "arn:aws:iam::123456789012:root"
    role = "arn:aws:iam::123456789012:role/reports"

    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.db = str(Path(directory) / "database" / "roles.db")
        for module in (manage, assume_roles):
            self.enterContext(patch.object(module, "DB_FILE", self.db))
        app = create_app()
        app.testing = True
        self.client = app.test_client()
        self.enterContext(patch("app.get_user_type", return_value={"type": "IAM User"}))
        self.admin_identity = self.enterContext(patch.object(manage, "get_user_type"))
        self.admin_identity.return_value = {"Arn": self.root, "type": "Root Account"}
        self.enterContext(patch.object(assume_roles, "get_user_type", return_value={"Arn": self.user}))
        self.issue = self.enterContext(patch.object(assume_roles, "assume_role", return_value={}))
        self.enterContext(patch.object(assume_roles, "render_template", side_effect=lambda _, **kw: kw["error"] or "ok"))
        with self.client.session_transaction() as session:
            session.update(logged_in=True, access_key="demo", secret_key="test",
                           endpoint_url="https://storage.example.com")
        self.request_data = dict(user_arn=self.user, role_arn=self.role, value="yes")
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute(
                "INSERT INTO roles (role_arn, principal, assume_permission, max_session_duration) "
                "VALUES (?, ?, ?, ?)",
                (self.role, json.dumps([{"Effect": "Allow", "Principal": {"AWS": self.user}}]),
                 json.dumps({self.user: "no"}), 3600),
            )

    def permissions(self):
        with closing(sqlite3.connect(self.db)) as conn:
            return json.loads(conn.execute("SELECT assume_permission FROM roles").fetchone()[0])

    def test_only_root_can_view_or_update_permissions(self):
        for identity in ({"Arn": self.user}, {}, {"Arn": None}):
            with self.subTest(identity=identity):
                self.admin_identity.return_value = identity
                self.assertEqual(self.client.get("/manage_sts_permissions").status_code, 403)
                response = self.client.post("/update_permission", json=self.request_data)
                self.assertEqual(response.status_code, 403)
        self.assertEqual(self.permissions(), {self.user: "no"})

    def test_logout_does_not_depend_on_iam(self):
        self.assertEqual(self.client.get("/logout").status_code, 302)
        response = self.client.post("/update_permission", json=self.request_data)
        self.assertEqual(response.status_code, 302)
        self.admin_identity.assert_not_called()

    def test_invalid_updates_leave_permissions_intact(self):
        for data in ([], {}, self.request_data | {"value": "maybe"},
                     self.request_data | {"user_arn": self.user + "ce"}):
            with self.subTest(data=data):
                self.assertEqual(self.client.post("/update_permission", json=data).status_code, 400)
        self.assertEqual(self.permissions(), {self.user: "no"})

    def test_explicit_user_principal_requires_exact_match(self):
        for aws in (self.user, [self.user]):
            statement = {"Effect": "Allow", "Principal": {"AWS": aws}}
            self.assertTrue(assume_roles.user_in_principal(self.user, json.dumps(statement)))
            self.assertFalse(assume_roles.user_in_principal(self.user[:-1], json.dumps([statement])))
            statement["Effect"] = "Deny"
            self.assertFalse(assume_roles.user_in_principal(self.user, json.dumps([statement])))

    def test_invalid_role_or_duration_cannot_consume_permission(self):
        self.client.post("/update_permission", json=self.request_data)
        for data in ({"role_arn": self.role + "-other"}, *(
            {"role_arn": self.role, "duration_seconds": value}
            for value in ("899", "3601", "invalid", "")
        )):
            with self.subTest(data=data):
                response = self.client.post("/assume_roles", data=data)
                self.assertNotEqual(response.data, b"ok")
        self.issue.assert_not_called()
        self.assertEqual(self.permissions(), {self.user: "yes"})

    def test_grant_allows_one_token(self):
        response = self.client.post("/update_permission", json=self.request_data)
        self.assertEqual(response.status_code, 200)
        data = {"role_arn": self.role, "duration_seconds": "900"}
        self.assertEqual(self.client.post("/assume_roles", data=data).data, b"ok")
        self.assertEqual(self.permissions(), {self.user: "no"})
        self.assertIn(b"still active", self.client.post("/assume_roles", data=data).data)
        self.issue.assert_called_once_with(self.role, "temp-session", 900)

    def test_root_refresh_keeps_grants_for_existing_users(self):
        self.client.post("/update_permission", json=self.request_data)
        with patch.object(manage, "get_iam_client") as iam:
            pages = iam.return_value.get_paginator.return_value.paginate
            pages.side_effect = [
                [{"Users": [{"UserName": "ali", "Arn": self.user}]}],
                [{"Roles": [{
                    "RoleName": "reports", "Arn": self.role, "CreateDate": "2026-01-01",
                    "AssumeRolePolicyDocument": {"Statement": {
                        "Effect": "Allow", "Principal": {"AWS": [self.user, self.root]},
                    }},
                }]}],
            ]
            response = self.client.get("/manage_sts_permissions")
        self.assertEqual(response.status_code, 200)
        self.assertIn(self.role.encode(), response.data)
        self.assertEqual(self.permissions(), {self.user: "yes"})

    def test_role_without_a_grant_cannot_issue_credentials(self):
        response = self.client.post("/assume_roles", data={"role_arn": self.role})
        self.assertIn(b"do not have permission", response.data)
        self.issue.assert_not_called()

    def test_session_key_can_be_configured_or_generated(self):
        with patch.dict(os.environ, S3_PANEL_SECRET_KEY="test-only"):
            self.assertEqual(create_app().secret_key, "test-only")
        with patch.dict(os.environ, S3_PANEL_SECRET_KEY=""):
            self.assertNotEqual(create_app().secret_key, create_app().secret_key)
