# Employee Management System - End-to-End DevOps CI/CD Project

A complete **Flask + MySQL** admin application with a full **Git → GitHub → Jenkins → Docker → AWS EC2** delivery pipeline.
Everything (application, Docker, Jenkins pipeline, Nginx proxy) is already in this repository - you only perform the DevOps tasks.

---

## 1. Project Overview

Employees are managed through a modern, responsive admin dashboard. Every `git push` to GitHub starts a Jenkins pipeline that tests the code,
builds a Docker image, ships it over SSH to an AWS EC2 server and starts it with Docker Compose.

**What runs on the EC2 server (3 containers, one private Docker network):**

| Container | Purpose | Public? |
|-----------|---------|---------|
| `ems-nginx` | Reverse proxy, listens on **port 80** | Yes (HTTP 80) |
| `ems-web` | Flask app served by Gunicorn on port 8000 | No (only via Nginx) |
| `ems-mysql` | MySQL 8.0 with a persistent volume | **No** (no published port) |

## 2. Features

- Admin login / logout (hashed passwords, session timeout, login throttling, CSRF protection)
- Dashboard: total employees, departments, payroll, average salary, department chart, recent hires
- Add, view, update and delete employees
- Search (ID, name, email, phone, department, position), department filter and pagination
- Fields: Employee ID, Name, Email, Phone, Department, Job Position, Salary, Joining Date
- Input validation (browser + server), parameterised SQL queries, secure headers
- `/health` endpoint that also checks the database (used by Docker and Jenkins)
- Automated tests that run in Jenkins without needing MySQL

## 3. Technologies Used

Python 3.12 · Flask · PyMySQL · MySQL 8 · Gunicorn · Nginx · HTML5 · CSS3 · Bootstrap 5 · Docker · Docker Compose · Git · GitHub · Jenkins · AWS EC2 (Ubuntu)

## 4. Architecture

```
Developer
   |  git push
   v
Git & GitHub  (repository: this project)
   |  webhook (or manual "Build Now")
   v
Jenkins CI/CD Pipeline (Jenkinsfile)
   |-- 1. Checkout source code
   |-- 2. Install dependencies (virtualenv)
   |-- 3. Run Python tests (pytest)
   |-- 4. Build Docker image  employee-management:<build-number>
   |-- 5. Prepare deployment files (image.tar.gz + compose + nginx config)
   |-- 6. SSH deploy to AWS EC2  (scp + ssh, credentials from Jenkins)
   |-- 7. Verify deployment      (docker compose ps + curl /health)
   v
AWS EC2 (Ubuntu) - Docker Compose
   +---------------------- docker network: ems-network ----------------------+
   |  [ems-nginx :80]  -->  [ems-web :8000 Flask+Gunicorn]  -->  [ems-mysql] |
   +------------------------------------------------------------------------+
   v
Live application:  http://<EC2-PUBLIC-IP>/
```

## 5. Project Structure

```
employee-management-system/
├── app.py                  Flask application (routes, validation, security, CLI commands)
├── requirements.txt        Python dependencies (pinned versions)
├── Dockerfile              Production image (Python 3.12 slim, non-root, Gunicorn)
├── docker-compose.yml      Nginx + Flask + MySQL, network, volume, health checks
├── Jenkinsfile             7-stage CI/CD pipeline
├── .dockerignore           Files excluded from the Docker image
├── .gitignore              Files excluded from Git (.env is excluded!)
├── .env.example            Template for your secrets (copy to .env)
├── README.md               This guide
├── nginx/
│   └── default.conf        Nginx reverse-proxy configuration
├── templates/
│   ├── base.html  login.html  dashboard.html  employees.html
│   ├── add_employee.html  edit_employee.html
│   └── _employee_form.html  error.html   (shared form + error page)
├── static/
│   ├── css/style.css
│   └── js/script.js
└── tests/
    └── test_app.py         30 automated tests
```

---

## 6. Before You Start - Requirements

| You need | Used for |
|----------|----------|
| A GitHub account + Git installed on your PC | Source code hosting |
| An AWS account | EC2 server for the application |
| A machine for Jenkins (Ubuntu 22.04/24.04, 2 GB+ RAM; a second small EC2 instance or a local VM works) | Runs the pipeline |

> The browser loads Bootstrap from the jsDelivr CDN, so the users' browsers need internet access.

---

## 7. GitHub Setup

1. On https://github.com click **New repository**. Name it `employee-management-system`. Leave "Add README/.gitignore" **unchecked**. Click **Create repository** and copy the repository URL.
2. Unzip the project, open a terminal in the folder and run:

```bash
cd employee-management-system

git init
git add .
git commit -m "Initial commit"
git branch -M main
git remote add origin YOUR_GITHUB_REPOSITORY_URL
git push -u origin main
```

3. Check on GitHub that **`.env` is NOT in the repository** (only `.env.example` should be there).

> First time using Git? Set your identity once: `git config --global user.name "Your Name"` and `git config --global user.email "you@example.com"`.
> GitHub asks for a Personal Access Token instead of a password when you push over HTTPS (GitHub → Settings → Developer settings → Personal access tokens).

Daily workflow after the first push:

```bash
git add .
git commit -m "Describe your change"
git push
```

---

## 8. Docker Setup (try it on your own computer first)

```bash
cp .env.example .env          # then edit .env and replace every "change-me" value
docker compose up -d --build  # build the image and start Nginx, Flask and MySQL
docker compose ps             # all three containers should be "running"/"healthy"
docker compose exec web flask create-admin     # create your admin user (asks for a password)
```

Open **http://localhost** and log in.

Generate a strong `SECRET_KEY`:

```bash
python3 -c "import secrets; print(secrets.token_hex(32))"
```

Useful Docker commands:

```bash
docker compose logs -f web        # follow application logs
docker compose logs db            # MySQL logs
docker compose restart web        # restart the Flask container
docker compose down               # stop containers (database data is kept)
docker compose down -v            # stop AND delete the database volume (all data lost!)
docker build -t employee-management:test .   # build only the image
docker images                     # list images
```

### Creating the first admin (no default password is published)

There is **no built-in default account**. Pick one method:

- **Recommended:** `docker compose exec web flask create-admin` - the password is typed hidden and never stored in a file.
- **Optional:** put `ADMIN_USERNAME` and `ADMIN_PASSWORD` in `.env` before the first start. The admin is created only if no admin exists yet. Remove `ADMIN_PASSWORD` afterwards.

Passwords must have 10+ characters with letters and numbers. They are stored hashed (scrypt via Werkzeug).

### Running without Docker (optional, for development)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env     # set DB_HOST=localhost and point it at a MySQL server you own
flask init-db            # creates tables
flask create-admin
flask run                # http://127.0.0.1:5000
python -m pytest tests -v    # tests need no MySQL
```

---

## 9. AWS EC2 Setup (application server)

### 9.1 Launch the instance

1. AWS Console → **EC2 → Launch instance**.
2. Name: `ems-app-server`. AMI: **Ubuntu Server 24.04 LTS**. Type: **t3.micro** or **t3.small** (small is more comfortable for MySQL).
3. **Key pair**: create a new key pair (RSA, `.pem`) and **download it - you cannot download it again**.
4. **Network settings → Security group** - create one with exactly these inbound rules:

| Type | Port | Source | Why |
|------|------|--------|-----|
| SSH | 22 | **My IP** (and your Jenkins server's IP) | Administration and Jenkins deployment |
| HTTP | 80 | Anywhere (0.0.0.0/0) | Public access to the application |

   **Do NOT add port 3306.** MySQL stays private inside Docker.
5. Storage: 20 GB gp3. Click **Launch instance**.
6. (Recommended) **Elastic IPs → Allocate → Associate** with the instance so the public IP never changes.

### 9.2 Connect with SSH

```bash
chmod 400 ems-key.pem
ssh -i ems-key.pem ubuntu@YOUR_EC2_PUBLIC_IP
```

### 9.3 Install Docker and the Docker Compose plugin (on the EC2 server)

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "${UBUNTU_CODENAME:-$VERSION_CODENAME}") stable" | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin

sudo usermod -aG docker $USER      # lets user "ubuntu" run docker without sudo
exit                               # log out ...
```

Log in again, then verify:

```bash
ssh -i ems-key.pem ubuntu@YOUR_EC2_PUBLIC_IP
docker --version
docker compose version
docker run --rm hello-world
```

The server is ready. **You do not copy any project files by hand** - Jenkins deploys them.

---

## 10. Jenkins Setup

### 10.1 Install Jenkins (on the Jenkins machine - Ubuntu)

```bash
# Java 21 first (Jenkins requires Java), plus Git, Python tools and Docker
sudo apt-get update
sudo apt-get install -y fontconfig openjdk-21-jre git python3 python3-venv python3-pip curl

# Jenkins LTS repository (current 2026 signing key)
sudo mkdir -p /etc/apt/keyrings
sudo wget -O /etc/apt/keyrings/jenkins-keyring.asc https://pkg.jenkins.io/debian-stable/jenkins.io-2026.key
echo "deb [signed-by=/etc/apt/keyrings/jenkins-keyring.asc] https://pkg.jenkins.io/debian-stable binary/" | sudo tee /etc/apt/sources.list.d/jenkins.list > /dev/null
sudo apt-get update
sudo apt-get install -y jenkins
```

Install Docker on the Jenkins machine too (same commands as section 9.3), then allow Jenkins to use it:

```bash
sudo usermod -aG docker jenkins
sudo systemctl restart jenkins
sudo systemctl status jenkins          # should say "active (running)"
sudo cat /var/lib/jenkins/secrets/initialAdminPassword
```

> If the official instructions change, always compare with https://www.jenkins.io/doc/book/installing/linux/ .

Open **http://JENKINS_MACHINE_IP:8080**, paste the initial password, choose **Install suggested plugins**, and create your Jenkins admin user.
(On AWS, open port 8080 in that machine's security group **only for your own IP**.)

### 10.2 Required plugins

*Manage Jenkins → Plugins → Installed plugins.* These are all part of "suggested plugins"; install any that are missing:

| Plugin | Needed for |
|--------|-----------|
| Pipeline | Declarative pipeline / `Jenkinsfile` |
| Git | Checkout from GitHub |
| GitHub | `githubPush()` webhook trigger |
| Credentials + Credentials Binding | `withCredentials` |
| SSH Credentials | "SSH Username with private key" credential type |
| JUnit | Test result report |
| Timestamper | Timestamps in the console log |

### 10.3 Create the credentials (nothing is stored in Git)

*Manage Jenkins → Credentials → System → Global credentials → Add Credentials.*

| ID (type exactly) | Kind | Content |
|-------------------|------|---------|
| `ec2-ssh-key` | **SSH Username with private key** | Username `ubuntu`; Private key → *Enter directly* → paste the whole content of `ems-key.pem` |
| `ec2-host` | **Secret text** | Secret = the EC2 public IP (or Elastic IP / DNS name) |
| `ems-env-file` | **Secret file** | Upload your production `.env` file (see below) |

**Create the production `.env` on your PC** (it never goes to GitHub):

```bash
cp .env.example .env
```

Edit `.env` and set strong random values:

```
SECRET_KEY=<output of: python3 -c "import secrets; print(secrets.token_hex(32))">
DB_NAME=employee_db
DB_USER=ems_user
DB_PASSWORD=<a strong password>
DB_ROOT_PASSWORD=<a different strong password>
SESSION_COOKIE_SECURE=false
CURRENCY_SYMBOL=USD
ADMIN_USERNAME=
ADMIN_PASSWORD=
```

Upload this file as the `ems-env-file` Secret file. Jenkins copies it to the server as `~/employee-management/.env` (permissions 600) and adds the `APP_TAG` of the build.
Set `SESSION_COOKIE_SECURE=true` only after you put HTTPS in front of the site.

### 10.4 Create the pipeline job

1. **New Item** → name `employee-management-pipeline` (no spaces) → **Pipeline** → OK.
2. *Build Triggers*: tick **GitHub hook trigger for GITScm polling**.
3. *Pipeline* section: **Definition = Pipeline script from SCM**, **SCM = Git**, **Repository URL** = your GitHub URL, **Branch Specifier** `*/main`, **Script Path** `Jenkinsfile`.
   - Private repository? First add a credential of kind *Username with password* (username = GitHub user, password = a Personal Access Token with `repo` scope) and select it under *Credentials*.
4. **Save**, then click **Build Now**.

### 10.5 Automatic builds on every push (GitHub webhook)

GitHub repository → **Settings → Webhooks → Add webhook**
- Payload URL: `http://JENKINS_MACHINE_IP:8080/github-webhook/` (keep the trailing slash)
- Content type: `application/json` → event: *Just the push event* → **Add webhook**.

GitHub must be able to reach Jenkins. If your Jenkins is not reachable from the internet, use polling instead:
in the job tick **Poll SCM** with schedule `H/5 * * * *`.

### 10.6 What each pipeline stage does

| # | Stage | What happens |
|---|-------|--------------|
| 1 | Checkout Source Code | `checkout scm` clones the commit from GitHub |
| 2 | Install Dependencies | Creates `.venv` and runs `pip install -r requirements.txt` |
| 3 | Run Python Tests | `pytest` (30 tests, no database needed); results appear in Jenkins |
| 4 | Build Docker Image | `docker build` → `employee-management:<build-number>` |
| 5 | Prepare Deployment Files | Bundles `docker-compose.yml`, `nginx/default.conf` and the image (`docker save`) |
| 6 | Deploy to AWS EC2 | `scp` the bundle and `.env`, then over `ssh`: `docker load` and `docker compose up -d` |
| 7 | Verify Application Deployment | Shows `docker compose ps` and calls `http://<EC2>/health` until it answers `ok` |

The image is transferred directly to the server, so you do **not** need Docker Hub.

---

## 11. First Deployment - Step by Step

1. Complete sections 7, 9 and 10.
2. In Jenkins click **Build Now** on `employee-management-pipeline`. All 7 stages turn green.
3. Create the admin user on the server:

```bash
ssh -i ems-key.pem ubuntu@YOUR_EC2_PUBLIC_IP
cd ~/employee-management
docker compose ps
docker compose exec web flask create-admin
```

4. Open **http://YOUR_EC2_PUBLIC_IP/** in your browser and log in.

### Deployment workflow after that

```
edit code → git add . → git commit -m "..." → git push → Jenkins builds, tests, deploys → refresh the browser
```

Check the running application on the server at any time:

```bash
cd ~/employee-management
docker compose ps                 # container status
docker compose logs -f web        # application logs
docker compose logs nginx
curl http://localhost/health      # {"status":"ok"}
```

---

## 12. Security Summary

- Secrets live only in Jenkins credentials and the server's `.env` (chmod 600). `.env` is git-ignored and docker-ignored.
- Admin passwords are hashed; a first admin is created by you, never by a published default.
- Sessions: HttpOnly, SameSite=Lax, optional Secure flag, 30-minute lifetime; CSRF tokens on every POST form.
- All SQL uses parameter placeholders; search wildcards are escaped; inputs are validated on the server.
- Login attempts are limited (5 failures → 5-minute lock per IP). Credentials are never written to logs.
- MySQL has **no published port**; only Nginx (port 80) is public. The app container runs as a non-root user.
- Next hardening step for production: add a domain name + HTTPS (for example Let's Encrypt/Certbot or an AWS load balancer), then set `SESSION_COOKIE_SECURE=true`.

---

## 13. Troubleshooting

| Problem | Fix |
|---------|-----|
| Jenkins: `permission denied ... /var/run/docker.sock` | `sudo usermod -aG docker jenkins && sudo systemctl restart jenkins` |
| Jenkins: `python3 -m venv` fails / `ensurepip is not available` | `sudo apt-get install -y python3-venv` on the Jenkins machine |
| Jenkins: `docker: command not found` | Install Docker on the Jenkins machine (section 9.3 commands) |
| Stage 6: `Permission denied (publickey)` | Check credential `ec2-ssh-key`: username `ubuntu`, full `.pem` content including the BEGIN/END lines |
| Stage 6: `Connection timed out` | EC2 security group must allow port 22 from the **Jenkins** machine's IP |
| Stage 6: `docker: permission denied` on EC2 | Run `sudo usermod -aG docker ubuntu`, then log out and in once |
| Stage 6: `DB_PASSWORD must be set in .env` | The `ems-env-file` credential is missing a value - re-upload it |
| Stage 7 fails but containers run | Wait 1 minute (MySQL first start is slow) and click Build Now; check `docker compose logs web` |
| Browser cannot open the site | Security group needs inbound **HTTP 80** from 0.0.0.0/0; use `http://` not `https://` |
| `web` container keeps restarting | `docker compose logs web` - usually a wrong `SECRET_KEY` (too short) or DB password mismatch |
| Changed `DB_PASSWORD` but app cannot connect | MySQL stores the password inside its volume on first start. Either restore the old password or reset with `docker compose down -v` (**deletes all data**) |
| "Too many failed attempts" at login | Wait 5 minutes or `docker compose restart web` |
| Forgot admin password | `docker compose exec web flask create-admin` with a new username (or reset via MySQL) |
| Site IP changed after stop/start | Associate an Elastic IP and update the `ec2-host` credential |
| Disk full on EC2 | `docker system prune -af` (running containers are kept) |
| GitHub push does not trigger Jenkins | Check the webhook "Recent Deliveries" in GitHub; Jenkins must be reachable, or use Poll SCM |
| `git push` rejected | `git pull --rebase origin main` and push again |

## 14. Cleaning Up (avoid AWS charges)

```bash
cd ~/employee-management && docker compose down -v     # removes containers and the database volume
```

Then in the AWS console: terminate the instances and release the Elastic IP.

## 15. Application Access Instructions

- URL: `http://<EC2-PUBLIC-IP>/` (port 80)
- Log in with the admin account you created in section 11.
- Pages: **Dashboard**, **All Employees** (search/filter/edit/delete), **Add Employee**, **Logout** (sidebar).
- Health check for monitoring: `http://<EC2-PUBLIC-IP>/health`
