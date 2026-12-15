from flask import Blueprint, render_template, request, session
from helpers.auth import login_required
import sqlite3
import boto3
from helpers.principals import role_user_arns
import json
import datetime
from zoneinfo import ZoneInfo
from helpers.aws import get_user_type


assume_bp = Blueprint("assume_roles", __name__)
DB_FILE = "database/roles.db"
TEHRAN_TZ = ZoneInfo("Asia/Tehran")


def user_in_principal(user_arn, principal_json):
    try:
        return user_arn in role_user_arns(json.loads(principal_json))
    except (TypeError, json.JSONDecodeError):
        return False


def get_roles_for_user(user_arn):
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    cur.execute("SELECT role_name, role_arn, create_date, max_session_duration, principal, assumed_users, assume_history, assume_permission FROM roles")
    roles = []
    for row in cur.fetchall():
        role_name, role_arn, create_date, max_duration, principal_json, assumed_users_json, assume_history_json, assume_perm_json = row
        if user_in_principal(user_arn, principal_json):
            roles.append({
                "role_name": role_name,
                "role_arn": role_arn,
                "create_date": create_date,
                "max_session_duration": max_duration,
                "assumed_users": json.loads(assumed_users_json) if assumed_users_json else [],
                "assume_history": json.loads(assume_history_json) if assume_history_json else [],
                "assume_permission": json.loads(assume_perm_json) if assume_perm_json else {}
            })
    conn.close()
    return roles


def check_expiration_before_assume(role_arn, user_arn):
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    cur.execute("SELECT assume_history, assume_permission FROM roles WHERE role_arn = ?", (role_arn,))
    row = cur.fetchone()
    conn.close()

    if not row:
        return "not_exists", False

    assume_history_json, assume_perm_json = row
    assume_history_list = json.loads(assume_history_json) if assume_history_json else []
    assume_perm = json.loads(assume_perm_json) if assume_perm_json else {}

    user_history = [h for h in assume_history_list if h.get("user") == user_arn]
    now = datetime.datetime.now(TEHRAN_TZ)

    if user_history:
        latest = user_history[-1]
        expiration = datetime.datetime.fromisoformat(latest["expiration"])
        if now < expiration:
            return "active", False

    status = "expired" if user_history else "not_exists"
    return status, assume_perm.get(user_arn) == "yes"


def assume_role(role_arn, session_name, duration_seconds):
    access_key = session.get("access_key")
    secret_key = session.get("secret_key")
    endpoint = session.get("endpoint_url")
    client = boto3.client(
        'sts',
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        endpoint_url=endpoint,
        region_name='default'
    )
    response = client.assume_role(
        RoleArn=role_arn,
        RoleSessionName=session_name,
        DurationSeconds=duration_seconds
    )
    credentials = response['Credentials']
    return {
        'AccessKeyId': credentials['AccessKeyId'],
        'SecretAccessKey': credentials['SecretAccessKey'],
        'SessionToken': credentials['SessionToken'],
        'Expiration': str(credentials['Expiration'])
    }


def register_assume(role_arn, user_arn, duration_seconds):
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    cur.execute("SELECT assumed_users, assume_history, assume_permission FROM roles WHERE role_arn = ?", (role_arn,))
    row = cur.fetchone()
    if row:
        assumed_users_json, assume_history_json, assume_perm_json = row
        assumed_users_list = json.loads(assumed_users_json) if assumed_users_json else []
        assume_history_list = json.loads(assume_history_json) if assume_history_json else []
        assume_perm = json.loads(assume_perm_json) if assume_perm_json else {}

        if user_arn not in assumed_users_list:
            assumed_users_list.append(user_arn)

        now = datetime.datetime.now(TEHRAN_TZ)
        expiration_time = now + datetime.timedelta(seconds=duration_seconds)

        assume_history_list.append({
            "user": user_arn,
            "timestamp": now.isoformat(),
            "expiration": expiration_time.isoformat()
        })

        assume_perm[user_arn] = "no"

        cur.execute("""
            UPDATE roles 
            SET assumed_users = ?, assume_history = ?, assume_permission = ?
            WHERE role_arn = ?
        """, (json.dumps(assumed_users_list), json.dumps(assume_history_list), json.dumps(assume_perm), role_arn))
        conn.commit()
    conn.close()


@assume_bp.route("/assume_roles", methods=["GET", "POST"])
@login_required
def assume_roles_page():
    assumed_creds = None
    error = None

    user_info = get_user_type(
        session.get("access_key"),
        session.get("secret_key"),
        session.get("endpoint_url")
    )

    user_arn = user_info.get("Arn")
    if not user_arn:
        error = "User information not found in session."
        roles = []
    else:
        roles = get_roles_for_user(user_arn)

    if request.method == "POST" and user_arn:
        assumed_creds, error = request_role_token(roles, user_arn, request.form)

    return render_template("assume_roles.html", roles=roles, error=error, assumed_creds=assumed_creds, user_info=user_info)


def request_role_token(roles, user_arn, form):
    role_arn = form.get("role_arn")
    role = next((r for r in roles if r["role_arn"] == role_arn), None)
    if role is None:
        return None, "This role is not available to your account."

    maximum = role["max_session_duration"]
    try:
        duration = int(form.get("duration_seconds", maximum))
    except (TypeError, ValueError):
        return None, "Duration must be a whole number of seconds."
    if not 900 <= duration <= maximum:
        return None, f"Duration must be between 900 and {maximum} seconds."

    status, has_permission = check_expiration_before_assume(role_arn, user_arn)
    if status == "active":
        return None, "Your token is still active and cannot be requested again."
    if not has_permission:
        return None, "You do not have permission to create a token. Please contact an admin."

    credentials = assume_role(role_arn, "temp-session", duration)
    register_assume(role_arn, user_arn, duration)
    return credentials, None
