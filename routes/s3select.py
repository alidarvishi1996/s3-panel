import csv
from contextlib import closing
from io import StringIO
from itertools import islice

from flask import Response, Blueprint, render_template, request, jsonify, session
from helpers.auth import login_required
from helpers.aws import get_user_type
import boto3

s3_select_bp = Blueprint("s3_select", __name__)

def get_s3_client():
    return boto3.client(
        "s3",
        aws_access_key_id=session.get("access_key"),
        aws_secret_access_key=session.get("secret_key"),
        endpoint_url=session.get("endpoint_url"),
        region_name="default"
    )

@s3_select_bp.route("/s3_select")
@login_required
def s3_select_page():
    user_info = get_user_type(
        session["access_key"],
        session["secret_key"],
        session["endpoint_url"]
    )
    return render_template("s3_select.html", user_info=user_info)

@s3_select_bp.route("/list-buckets")
@login_required
def list_buckets():
    s3 = get_s3_client()
    try:
        response = s3.list_buckets()
        buckets = [b["Name"] for b in response.get("Buckets", [])]
        return jsonify(buckets)
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@s3_select_bp.route("/list-objects")
@login_required
def list_objects():
    bucket = request.args.get("bucket")
    if not bucket:
        return jsonify({"error": "Bucket parameter is required"}), 400

    s3 = get_s3_client()
    try:
        response = s3.list_objects_v2(Bucket=bucket)
        objects = [o["Key"] for o in response.get("Contents", [])]
        return jsonify(objects)
    except Exception as e:
        return jsonify({"error": str(e)}), 500

PREVIEW_ROWS = 200


def csv_preview(output, delimiter):
    text = output.decode("utf-8")
    try:
        reader = csv.reader(StringIO(text, newline=""), delimiter=delimiter, strict=True)
        rows = list(islice(reader, PREVIEW_ROWS + 1))
    except csv.Error:
        return jsonify(csv=text, rows=[], notice="Preview unavailable. Download the CSV to view the result.")

    notice = ""
    if not rows:
        notice = "No rows returned."
    elif len(rows) > PREVIEW_ROWS:
        notice = f"Showing the first {PREVIEW_ROWS} rows. Download the CSV for all rows."
    return jsonify(csv=text, rows=rows[:PREVIEW_ROWS], notice=notice)


@s3_select_bp.route("/run-query", methods=["POST"])
@login_required
def run_query():
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not all(
        isinstance(data.get(field), str) and data[field].strip()
        for field in ("bucket", "key", "expression")
    ):
        return "Bucket, key and expression are required.", 400

    bucket, key, expression = data["bucket"], data["key"], data["expression"]
    delimiter = data.get("delimiter", ",")
    if not isinstance(delimiter, str) or len(delimiter) != 1 or delimiter in "\r\n\x00":
        return "Expected a single CSV field delimiter.", 400

    s3 = get_s3_client()
    try:
        response = s3.select_object_content(
            Bucket=bucket,
            Key=key,
            Expression=expression,
            ExpressionType="SQL",
            InputSerialization={
                "CSV": {
                    "FileHeaderInfo": "USE",
                    "RecordDelimiter": "\n",
                    "FieldDelimiter": delimiter
                },
                "CompressionType": "NONE"
            },
            OutputSerialization={
                "CSV": {
                    "RecordDelimiter": "\n",
                    "FieldDelimiter": delimiter
                }
            }
        )

        # Records can split a UTF-8 character across two events.
        output = bytearray()
        with closing(response["Payload"]) as events:
            for event in events:
                if "Records" in event:
                    output.extend(event["Records"]["Payload"])
                if "End" in event:
                    break
            else:
                return "Incomplete query result.", 502

        if data.get("preview") is True:
            return csv_preview(output, delimiter)
        return Response(bytes(output), mimetype="text/plain")
    except Exception:
        return "Unable to complete the S3 Select query.", 502
