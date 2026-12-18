"""Employee Management System - Flask + MySQL admin application."""
import logging
import math
import os
import re
import secrets
import time
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from functools import wraps

import click
import pymysql
from flask import (Flask, abort, flash, jsonify, redirect, render_template,
                   request, session, url_for)
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

try:  # optional: load variables from a local .env file when running without Docker
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:  # pragma: no cover
    pass

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)


def env_bool(name, default=False):
    return os.environ.get(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


# --------------------------------------------------------------------------
# Application configuration (everything sensitive comes from the environment)
# --------------------------------------------------------------------------
app = Flask(__name__)

_secret = os.environ.get("SECRET_KEY", "")
if len(_secret) < 16:
    raise RuntimeError(
        "SECRET_KEY is missing or too short (min 16 characters). "
        "Copy .env.example to .env and set a long random value."
    )

app.config.update(
    SECRET_KEY=_secret,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=env_bool("SESSION_COOKIE_SECURE", False),
    PERMANENT_SESSION_LIFETIME=timedelta(minutes=30),
    MAX_CONTENT_LENGTH=1024 * 1024,
)
# The app runs behind Nginx: trust one proxy hop for client IP / scheme headers.
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

DEPARTMENTS = ["Engineering", "Human Resources", "Finance", "Marketing", "Sales",
               "Operations", "IT Support", "Design", "Customer Support"]
PER_PAGE = 10
MAX_FAILED_LOGINS = 5
LOCKOUT_SECONDS = 300
_failed_logins = {}  # ip -> (count, first_failure_timestamp)
DUMMY_HASH = generate_password_hash("not-a-real-password")


# --------------------------------------------------------------------------
# Database helpers - ALL queries are parameterised (%s placeholders)
# --------------------------------------------------------------------------
def db_config():
    return dict(
        host=os.environ.get("DB_HOST", "localhost"),
        port=int(os.environ.get("DB_PORT", "3306")),
        user=os.environ.get("DB_USER", "ems_user"),
        password=os.environ.get("DB_PASSWORD", ""),
        database=os.environ.get("DB_NAME", "employee_db"),
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        connect_timeout=5,
        autocommit=False,
    )


def get_connection():
    return pymysql.connect(**db_config())


def run(sql, params=(), fetch=None):
    """Execute one parameterised statement.

    fetch="one"/"all" returns rows; otherwise the change is committed and the
    affected row count is returned.
    """
    conn = get_connection()
    try:
        cur = conn.cursor()
        try:
            cur.execute(sql, params)
            if fetch == "one":
                return cur.fetchone()
            if fetch == "all":
                return cur.fetchall()
            conn.commit()
            return cur.rowcount
        finally:
            cur.close()
    except Exception:
        try:
            conn.rollback()
        except Exception:  # pragma: no cover
            pass
        raise
    finally:
        conn.close()


SCHEMA = [
    """CREATE TABLE IF NOT EXISTS admins (
        id INT AUTO_INCREMENT PRIMARY KEY,
        username VARCHAR(50) NOT NULL UNIQUE,
        password_hash VARCHAR(255) NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS employees (
        id INT AUTO_INCREMENT PRIMARY KEY,
        employee_id VARCHAR(20) NOT NULL UNIQUE,
        name VARCHAR(100) NOT NULL,
        email VARCHAR(120) NOT NULL UNIQUE,
        phone VARCHAR(20) NOT NULL,
        department VARCHAR(50) NOT NULL,
        job_position VARCHAR(100) NOT NULL,
        salary DECIMAL(12,2) NOT NULL,
        joining_date DATE NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
]


def init_db(retries=30, delay=2):
    """Create tables (waiting for MySQL to accept connections) and the optional first admin."""
    for attempt in range(1, retries + 1):
        try:
            for statement in SCHEMA:
                run(statement)
            break
        except pymysql.err.OperationalError as exc:
            code = exc.args[0] if exc.args else "unknown"
            app.logger.warning("Database not ready (attempt %s/%s, error code %s)", attempt, retries, code)
            if attempt == retries:
                raise
            time.sleep(delay)
    bootstrap_admin_from_env()


# --------------------------------------------------------------------------
# Admin account management
# --------------------------------------------------------------------------
def validate_admin_credentials(username, password):
    errors = []
    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,50}", username or ""):
        errors.append("Username must be 3-50 characters: letters, numbers, dot, dash or underscore.")
    if len(password or "") < 10 or not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        errors.append("Password must be at least 10 characters and contain letters and numbers.")
    return errors


def create_admin(username, password):
    errors = validate_admin_credentials(username, password)
    if errors:
        raise ValueError(" ".join(errors))
    run("INSERT INTO admins (username, password_hash) VALUES (%s, %s)",
        (username, generate_password_hash(password)))


def bootstrap_admin_from_env():
    username = os.environ.get("ADMIN_USERNAME", "").strip()
    password = os.environ.get("ADMIN_PASSWORD", "")
    if not username or not password:
        return
    if run("SELECT COUNT(*) AS c FROM admins", fetch="one")["c"] > 0:
        return
    try:
        create_admin(username, password)
        app.logger.info("Initial admin account '%s' created from environment variables.", username)
    except ValueError as exc:
        app.logger.error("Initial admin NOT created: %s", exc)


@app.cli.command("init-db")
def init_db_command():
    """Create database tables (and the optional first admin)."""
    init_db()
    click.echo("Database is ready.")


@app.cli.command("create-admin")
@click.option("--username", prompt=True, help="Admin username")
@click.password_option(help="Admin password (min 10 chars, letters + numbers)")
def create_admin_command(username, password):
    """Create an admin account interactively (password is never echoed or logged)."""
    try:
        create_admin(username.strip(), password)
    except ValueError as exc:
        raise click.ClickException(str(exc))
    except pymysql.err.IntegrityError:
        raise click.ClickException("That username already exists.")
    click.echo("Admin '%s' created." % username.strip())


# --------------------------------------------------------------------------
# Security: CSRF, headers, login throttling, auth decorator
# --------------------------------------------------------------------------
def csrf_token():
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_hex(32)
    return session["_csrf"]


app.jinja_env.globals["csrf_token"] = csrf_token


@app.before_request
def protect_from_csrf():
    if request.method == "POST":
        sent = request.form.get("csrf_token", "")
        if not sent or not secrets.compare_digest(sent, session.get("_csrf", "")):
            abort(400, description="Your session expired or the form was invalid. Please go back and try again.")


@app.after_request
def set_security_headers(resp):
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    resp.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self' https://cdn.jsdelivr.net; "
        "style-src 'self' https://cdn.jsdelivr.net; font-src 'self' https://cdn.jsdelivr.net; "
        "img-src 'self' data:; frame-ancestors 'none'; form-action 'self'"
    )
    if session.get("admin_id"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


def is_locked(ip):
    record = _failed_logins.get(ip)
    if not record:
        return False
    count, first = record
    if time.time() - first > LOCKOUT_SECONDS:
        _failed_logins.pop(ip, None)
        return False
    return count >= MAX_FAILED_LOGINS


def register_failure(ip):
    count, first = _failed_logins.get(ip, (0, time.time()))
    if time.time() - first > LOCKOUT_SECONDS:
        count, first = 0, time.time()
    _failed_logins[ip] = (count + 1, first)


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("admin_id"):
            return redirect(url_for("login", next=request.path))
        return view(*args, **kwargs)
    return wrapped


def safe_next(target):
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return url_for("dashboard")


# --------------------------------------------------------------------------
# Template helpers
# --------------------------------------------------------------------------
def _to_decimal(value):
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return Decimal("0")


@app.template_filter("money")
def money_filter(value):
    return "{}{:,.2f}".format(os.environ.get("CURRENCY_SYMBOL", "USD") + " ", _to_decimal(value))


@app.template_filter("fmtdate")
def date_filter(value):
    return value.strftime("%d %b %Y") if hasattr(value, "strftime") else str(value or "")


def to_iso(value):
    return value.isoformat() if hasattr(value, "isoformat") else str(value or "")


# --------------------------------------------------------------------------
# Validation
# --------------------------------------------------------------------------
FIELDS = ["employee_id", "name", "email", "phone", "department", "job_position", "salary", "joining_date"]


def parse_employee_form(form):
    data = {key: (form.get(key) or "").strip() for key in FIELDS}
    data["employee_id"] = data["employee_id"].upper()
    data["email"] = data["email"].lower()
    errors = []

    if not re.fullmatch(r"[A-Z0-9][A-Z0-9-]{1,19}", data["employee_id"]):
        errors.append("Employee ID must be 2-20 characters (letters, numbers, dash), e.g. EMP-0001.")
    if not (2 <= len(data["name"]) <= 100) or not re.fullmatch(r"[^\W\d_]+(?:[ .'\-]+[^\W\d_]+)*\.?", data["name"]):
        errors.append("Name must be 2-100 characters and contain letters, spaces, dots, dashes or apostrophes only.")
    if len(data["email"]) > 120 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}", data["email"]):
        errors.append("Enter a valid email address.")
    if not re.fullmatch(r"\+?[0-9][0-9 ()\-]{5,18}[0-9]", data["phone"]):
        errors.append("Phone number must be 7-20 digits (spaces, dashes, brackets and a leading + are allowed).")
    if data["department"] not in DEPARTMENTS:
        errors.append("Select a valid department.")
    if not re.fullmatch(r"[A-Za-z0-9 .,&/()+#'\-]{2,100}", data["job_position"]):
        errors.append("Job position must be 2-100 characters.")

    try:
        salary = Decimal(data["salary"])
        if not salary.is_finite() or salary < 0 or salary > Decimal("99999999.99"):
            raise InvalidOperation
        data["salary"] = str(salary.quantize(Decimal("0.01")))
    except (InvalidOperation, ValueError):
        errors.append("Salary must be a number between 0 and 99,999,999.99.")

    try:
        joined = date.fromisoformat(data["joining_date"])
        if joined < date(1970, 1, 1) or joined > date.today() + timedelta(days=365):
            raise ValueError
    except ValueError:
        errors.append("Enter a valid joining date (not before 1970 and not more than a year ahead).")
    return data, errors


def find_conflicts(data, exclude_id=0):
    rows = run("SELECT employee_id, email FROM employees WHERE (employee_id = %s OR email = %s) AND id <> %s",
               (data["employee_id"], data["email"], exclude_id), fetch="all")
    errors = []
    for row in rows:
        if row["employee_id"] == data["employee_id"]:
            errors.append("Employee ID '%s' is already in use." % data["employee_id"])
        if row["email"] == data["email"]:
            errors.append("Email '%s' is already registered." % data["email"])
    return errors


def next_employee_id():
    current = run("SELECT COALESCE(MAX(id), 0) AS m FROM employees", fetch="one")["m"]
    for number in range(int(current) + 1, int(current) + 200):
        candidate = "EMP-%04d" % number
        if not run("SELECT id FROM employees WHERE employee_id = %s", (candidate,), fetch="one"):
            return candidate
    return ""


def escape_like(text):
    return text.replace("!", "!!").replace("%", "!%").replace("_", "!_")


# --------------------------------------------------------------------------
# Routes
# --------------------------------------------------------------------------
@app.route("/")
def index():
    return redirect(url_for("dashboard" if session.get("admin_id") else "login"))


@app.route("/health")
def health():
    try:
        run("SELECT 1 AS ok", fetch="one")
    except Exception as exc:
        app.logger.error("Health check failed: %s", type(exc).__name__)
        return jsonify(status="unavailable"), 503
    return jsonify(status="ok"), 200


@app.route("/login", methods=["GET", "POST"])
def login():
    if session.get("admin_id"):
        return redirect(url_for("dashboard"))
    next_url = request.values.get("next", "")
    if request.method == "POST":
        ip = request.remote_addr or "unknown"
        if is_locked(ip):
            flash("Too many failed attempts. Please wait a few minutes and try again.", "danger")
            return render_template("login.html", next_url=next_url), 429
        username = (request.form.get("username") or "").strip()[:50]
        password = request.form.get("password") or ""
        admin = run("SELECT id, username, password_hash FROM admins WHERE username = %s",
                    (username,), fetch="one") if username else None
        password_ok = check_password_hash(admin["password_hash"] if admin else DUMMY_HASH, password[:256])
        if admin and password_ok:
            _failed_logins.pop(ip, None)
            session.clear()
            session["admin_id"] = admin["id"]
            session["admin_username"] = admin["username"]
            session.permanent = True
            return redirect(safe_next(next_url))
        register_failure(ip)
        app.logger.warning("Failed admin login attempt from %s", ip)
        flash("Invalid username or password.", "danger")
    return render_template("login.html", next_url=next_url)


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("login"))


@app.route("/dashboard")
@login_required
def dashboard():
    stats = run("""SELECT COUNT(*) AS total, COALESCE(SUM(salary), 0) AS payroll,
                          COALESCE(AVG(salary), 0) AS avg_salary,
                          COUNT(DISTINCT department) AS departments FROM employees""", fetch="one")
    by_department = run("""SELECT department, COUNT(*) AS cnt FROM employees
                           GROUP BY department ORDER BY cnt DESC, department""", fetch="all")
    recent = run("SELECT * FROM employees ORDER BY joining_date DESC, id DESC LIMIT 5", fetch="all")
    biggest = max([row["cnt"] for row in by_department], default=1)
    return render_template("dashboard.html", stats=stats, by_department=by_department,
                           recent=recent, biggest=biggest)


@app.route("/employees")
@login_required
def employees():
    q = (request.args.get("q") or "").strip()[:100]
    department = request.args.get("department", "")
    if department not in DEPARTMENTS:
        department = ""
    where, params = [], []
    if q:
        like = "%" + escape_like(q) + "%"
        where.append("(employee_id LIKE %s ESCAPE '!' OR name LIKE %s ESCAPE '!' OR email LIKE %s ESCAPE '!' "
                     "OR phone LIKE %s ESCAPE '!' OR department LIKE %s ESCAPE '!' OR job_position LIKE %s ESCAPE '!')")
        params += [like] * 6
    if department:
        where.append("department = %s")
        params.append(department)
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""  # fixed fragments only, values are bound

    total = run("SELECT COUNT(*) AS c FROM employees" + where_sql, params, fetch="one")["c"]
    pages = max(math.ceil(total / PER_PAGE), 1)
    page = min(max(request.args.get("page", 1, type=int) or 1, 1), pages)
    rows = run("SELECT * FROM employees" + where_sql + " ORDER BY name, id LIMIT %s OFFSET %s",
               params + [PER_PAGE, (page - 1) * PER_PAGE], fetch="all")
    return render_template("employees.html", employees=rows, q=q, department=department,
                           departments=DEPARTMENTS, page=page, pages=pages, total=total)


@app.route("/employees/add", methods=["GET", "POST"])
@login_required
def add_employee():
    if request.method == "POST":
        data, errors = parse_employee_form(request.form)
        if not errors:
            errors = find_conflicts(data)
        if not errors:
            try:
                run("""INSERT INTO employees (employee_id, name, email, phone, department, job_position, salary, joining_date)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""", [data[k] for k in FIELDS])
                flash("Employee %s was added successfully." % data["name"], "success")
                return redirect(url_for("employees"))
            except pymysql.err.IntegrityError:
                errors.append("Employee ID or email already exists.")
        return render_template("add_employee.html", form=data, errors=errors, departments=DEPARTMENTS), 400
    form = {"employee_id": next_employee_id(), "joining_date": date.today().isoformat()}
    return render_template("add_employee.html", form=form, errors=[], departments=DEPARTMENTS)


@app.route("/employees/<int:emp_id>/edit", methods=["GET", "POST"])
@login_required
def edit_employee(emp_id):
    employee = run("SELECT * FROM employees WHERE id = %s", (emp_id,), fetch="one")
    if not employee:
        abort(404)
    if request.method == "POST":
        data, errors = parse_employee_form(request.form)
        if not errors:
            errors = find_conflicts(data, exclude_id=emp_id)
        if not errors:
            try:
                run("""UPDATE employees SET employee_id=%s, name=%s, email=%s, phone=%s, department=%s,
                       job_position=%s, salary=%s, joining_date=%s WHERE id=%s""",
                    [data[k] for k in FIELDS] + [emp_id])
                flash("Employee %s was updated." % data["name"], "success")
                return redirect(url_for("employees"))
            except pymysql.err.IntegrityError:
                errors.append("Employee ID or email already exists.")
        return render_template("edit_employee.html", form=data, errors=errors, emp_id=emp_id,
                               departments=DEPARTMENTS), 400
    form = {key: to_iso(employee[key]) if key == "joining_date" else str(employee[key]) for key in FIELDS}
    return render_template("edit_employee.html", form=form, errors=[], emp_id=emp_id, departments=DEPARTMENTS)


@app.route("/employees/<int:emp_id>/delete", methods=["POST"])
@login_required
def delete_employee(emp_id):
    employee = run("SELECT name FROM employees WHERE id = %s", (emp_id,), fetch="one")
    if not employee:
        abort(404)
    run("DELETE FROM employees WHERE id = %s", (emp_id,))
    flash("Employee %s was deleted." % employee["name"], "success")
    return redirect(url_for("employees"))


@app.errorhandler(400)
@app.errorhandler(404)
@app.errorhandler(405)
@app.errorhandler(413)
def client_error(error):
    return render_template("error.html", code=error.code, message=error.description), error.code


@app.errorhandler(500)
def server_error(error):
    return render_template("error.html", code=500, message="Something went wrong on our side."), 500


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "5000")), debug=env_bool("FLASK_DEBUG", False))
