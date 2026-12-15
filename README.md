# 🪣 S3 Panel

**S3 Panel** is a lightweight web-based management tool built with **Flask** and **Boto3** that allows you to easily manage S3-compatible object storage systems such as **AWS S3**, **MinIO**, or **Ceph Object Gateway**.

It provides an intuitive interface to handle users, groups, bucket policies, IAM rules, lifecycle management, versioning, and replication — all in one place.

---

## 🚀 Features

- 🧱 **Bucket Management**
  - Create, list, and delete buckets
  - Configure bucket policies
  - Enable/disable versioning and lifecycle rules
  - Manage replication rules

- 📁 **File Operations**
  - Upload and download files directly from the panel
  - View object metadata

- 👥 **User & Group Management**
  - Create IAM users and groups
  - Attach and detach policies
  - Manage user credentials and permissions

- 🔐 **Security**
  - Manage STS tokens for temporary access
  - Control access policies for users, groups, and buckets

- ⚙️ **Other Features**
  - Simple SQLite3 backend for local data persistence
  - Compatible with custom S3 endpoints
  - Lightweight, fast, and Docker-ready

---

## 🧩 Tech Stack

- **Backend:** Python, Flask  
- **Cloud SDK:** Boto3  
- **Database:** SQLite3  
- **Frontend:** Jinja2 (Flask templates)  
- **Containerization:** Docker  

---

## 🐳 Run with Docker

You can quickly run **S3 Panel** using Docker:

```bash
docker run --rm -itd \
  --name s3 \
  -p 5000:5000 \
  -v /root/database:/app/database \
  ghcr.io/alidarvishi1374/s3-panel:latest

```

### Session signing

Set `S3_PANEL_SECRET_KEY` to a random secret shared by all workers of one
deployment. Generate it once with `python -c "import secrets; print(secrets.token_hex(32))"`
and keep it in your deployment's secret store. To pass an exported value
to Docker, add `-e S3_PANEL_SECRET_KEY` to the run command.

Without this setting, each app instance generates its own key. Restarting
the app signs users out, and separate workers cannot share sessions.
Rotating the key also signs out existing users.

### STS permissions

Open **Admin Permission** as the root account to refresh the local role
and user lists. The panel tracks explicit IAM user ARNs from Allow
statements. STS evaluates the actual role policy when issuing credentials.
Use a separate deployment and database for each trusted storage endpoint.
