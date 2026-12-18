"""Automated tests for the Employee Management System.

The tests do NOT need a MySQL server: the database layer is replaced by an
in-memory SQLite database through a small adapter, so they run in Jenkins
before any Docker image is built.
"""
import os
import re
import sqlite3
import sys
import unittest
from unittest import mock

os.environ.setdefault("SECRET_KEY", "unit-test-secret-key-not-used-in-production")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pymysql  # noqa: E402

import app as ems  # noqa: E402


# ---------------------------------------------------------------------------
# SQLite adapter that mimics the small part of the PyMySQL API used by app.py
# ---------------------------------------------------------------------------
def _translate(sql):
    sql = sql.replace("%s", "?")
    sql = sql.replace("INT AUTO_INCREMENT PRIMARY KEY", "INTEGER PRIMARY KEY AUTOINCREMENT")
    sql = re.sub(r"\)\s*ENGINE=.*$", ")", sql, flags=re.S)
    return sql.replace(" ON UPDATE CURRENT_TIMESTAMP", "")


def _dict_factory(cursor, row):
    return {col[0]: row[i] for i, col in enumerate(cursor.description)}


class _Cursor:
    def __init__(self, conn):
        self._cur = conn.cursor()

    def execute(self, sql, params=()):
        try:
            self._cur.execute(_translate(sql), tuple(params))
        except sqlite3.IntegrityError as exc:
            raise pymysql.err.IntegrityError(1062, str(exc))
        return self

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()

    @property
    def rowcount(self):
        return self._cur.rowcount

    def close(self):
        self._cur.close()


class _Connection:
    def __init__(self, raw):
        self._raw = raw

    def cursor(self):
        return _Cursor(self._raw)

    def commit(self):
        self._raw.commit()

    def rollback(self):
        self._raw.rollback()

    def close(self):  # keep the in-memory database alive between requests
        pass


VALID = {
    "employee_id": "EMP-0100", "name": "Asha Nair", "email": "asha.nair@example.com",
    "phone": "+91 98765 43210", "department": "Engineering", "job_position": "Backend Developer",
    "salary": "55000.50", "joining_date": "2024-03-15",
}
ADMIN_PASSWORD = "StrongPass123"


class BaseCase(unittest.TestCase):
    def setUp(self):
        raw = sqlite3.connect(":memory:", check_same_thread=False)
        raw.row_factory = _dict_factory
        patcher = mock.patch.object(ems, "get_connection", lambda: _Connection(raw))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(raw.close)
        ems._failed_logins.clear()
        ems.init_db()
        ems.create_admin("admin", ADMIN_PASSWORD)
        ems.app.config.update(TESTING=True)
        self.client = ems.app.test_client()

    # helpers ---------------------------------------------------------------
    def token(self, url="/login"):
        html = self.client.get(url).get_data(as_text=True)
        return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)

    def login(self, username="admin", password=ADMIN_PASSWORD):
        return self.client.post("/login", data={"username": username, "password": password,
                                                "csrf_token": self.token()})

    def add(self, **overrides):
        data = dict(VALID, **overrides)
        data["csrf_token"] = self.token("/employees/add")
        return self.client.post("/employees/add", data=data)


class AuthTests(BaseCase):
    def test_root_redirects_to_login(self):
        self.assertEqual(self.client.get("/").headers["Location"], "/login")

    def test_protected_pages_require_login(self):
        for url in ("/dashboard", "/employees", "/employees/add", "/employees/1/edit"):
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 302, url)
            self.assertIn("/login", resp.headers["Location"])

    def test_login_page_renders(self):
        resp = self.client.get("/login")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("Admin console", resp.get_data(as_text=True).replace("admin console", "Admin console"))

    def test_login_success_and_dashboard(self):
        resp = self.login()
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp.headers["Location"].endswith("/dashboard"))
        self.assertEqual(self.client.get("/dashboard").status_code, 200)

    def test_login_wrong_password(self):
        resp = self.login(password="WrongPassword1")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("Invalid username or password", resp.get_data(as_text=True))

    def test_login_unknown_user(self):
        self.assertIn("Invalid username or password", self.login(username="ghost").get_data(as_text=True))

    def test_password_is_hashed(self):
        stored = ems.run("SELECT password_hash FROM admins WHERE username = %s", ("admin",), fetch="one")
        self.assertNotIn(ADMIN_PASSWORD, stored["password_hash"])
        self.assertTrue(ems.check_password_hash(stored["password_hash"], ADMIN_PASSWORD))

    def test_csrf_token_required(self):
        resp = self.client.post("/login", data={"username": "admin", "password": ADMIN_PASSWORD})
        self.assertEqual(resp.status_code, 400)

    def test_open_redirect_is_blocked(self):
        resp = self.client.post("/login", data={"username": "admin", "password": ADMIN_PASSWORD,
                                                "csrf_token": self.token(), "next": "//evil.example.com"})
        self.assertTrue(resp.headers["Location"].endswith("/dashboard"))

    def test_lockout_after_repeated_failures(self):
        for _ in range(ems.MAX_FAILED_LOGINS):
            self.login(password="WrongPassword1")
        self.assertEqual(self.login().status_code, 429)

    def test_logout(self):
        self.login()
        resp = self.client.post("/logout", data={"csrf_token": self.token("/dashboard")})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self.client.get("/dashboard").status_code, 302)

    def test_security_headers_and_cookie_flags(self):
        resp = self.client.get("/login")
        self.assertEqual(resp.headers["X-Frame-Options"], "DENY")
        self.assertIn("default-src 'self'", resp.headers["Content-Security-Policy"])
        self.assertIn("HttpOnly", resp.headers["Set-Cookie"])
        self.assertIn("SameSite=Lax", resp.headers["Set-Cookie"])


class EmployeeTests(BaseCase):
    def setUp(self):
        super().setUp()
        self.login()

    def test_add_view_edit_delete_flow(self):
        resp = self.add()
        self.assertEqual(resp.status_code, 302)
        listing = self.client.get("/employees").get_data(as_text=True)
        self.assertIn("Asha Nair", listing)
        self.assertIn("EMP-0100", listing)

        emp = ems.run("SELECT id FROM employees WHERE employee_id = %s", ("EMP-0100",), fetch="one")
        edit_url = "/employees/%d/edit" % emp["id"]
        self.assertIn("Backend Developer", self.client.get(edit_url).get_data(as_text=True))

        update = dict(VALID, job_position="Senior Developer", salary="70000", csrf_token=self.token(edit_url))
        self.assertEqual(self.client.post(edit_url, data=update).status_code, 302)
        row = ems.run("SELECT job_position, salary FROM employees WHERE id = %s", (emp["id"],), fetch="one")
        self.assertEqual(row["job_position"], "Senior Developer")
        self.assertEqual(float(row["salary"]), 70000.0)

        delete = self.client.post("/employees/%d/delete" % emp["id"], data={"csrf_token": self.token("/employees")})
        self.assertEqual(delete.status_code, 302)
        self.assertIn("0 employees found", self.client.get("/employees").get_data(as_text=True))

    def test_add_form_suggests_employee_id(self):
        self.assertIn("EMP-0001", self.client.get("/employees/add").get_data(as_text=True))

    def test_validation_errors(self):
        resp = self.add(email="not-an-email", salary="-5", phone="abc", department="Nope", name="X1")
        body = resp.get_data(as_text=True)
        self.assertEqual(resp.status_code, 400)
        for text in ("valid email", "Salary must be", "Phone number", "valid department", "Name must be"):
            self.assertIn(text, body)

    def test_future_joining_date_rejected(self):
        self.assertEqual(self.add(joining_date="2999-01-01").status_code, 400)

    def test_duplicate_employee_id_and_email(self):
        self.add()
        resp = self.add()
        self.assertEqual(resp.status_code, 400)
        body = resp.get_data(as_text=True)
        self.assertIn("already in use", body)
        self.assertIn("already registered", body)

    def test_sql_injection_attempt_is_harmless(self):
        self.add()
        resp = self.client.get("/employees", query_string={"q": "' OR '1'='1' -- "})
        self.assertEqual(resp.status_code, 200)
        self.assertIn("0 employees found", resp.get_data(as_text=True))
        self.assertEqual(ems.run("SELECT COUNT(*) AS c FROM employees", fetch="one")["c"], 1)

    def test_search_and_department_filter(self):
        self.add()
        self.add(employee_id="EMP-0101", name="Ravi Menon", email="ravi@example.com", department="Finance")
        by_name = self.client.get("/employees", query_string={"q": "ravi"}).get_data(as_text=True)
        self.assertIn("1 employee found", by_name)
        self.assertIn("ravi@example.com", by_name)
        by_dept = self.client.get("/employees", query_string={"department": "Engineering"}).get_data(as_text=True)
        self.assertIn("1 employee found", by_dept)
        self.assertIn("asha.nair@example.com", by_dept)

    def test_wildcards_in_search_are_literal(self):
        self.add()
        body = self.client.get("/employees", query_string={"q": "%"}).get_data(as_text=True)
        self.assertIn("0 employees found", body)

    def test_pagination(self):
        for i in range(12):
            self.add(employee_id="EMP-%04d" % (200 + i), name="Person Number", email="p%d@example.com" % i)
        page2 = self.client.get("/employees", query_string={"page": 2}).get_data(as_text=True)
        self.assertIn("Page 2 of 2", page2)

    def test_dashboard_statistics(self):
        self.add()
        self.add(employee_id="EMP-0101", name="Ravi Menon", email="ravi@example.com", salary="40000", department="Finance")
        body = self.client.get("/dashboard").get_data(as_text=True)
        self.assertIn("Total Employees", body)
        self.assertIn("95,000.50", body)
        self.assertIn("Finance", body)

    def test_unknown_employee_returns_404(self):
        self.assertEqual(self.client.get("/employees/9999/edit").status_code, 404)

    def test_delete_requires_csrf(self):
        self.add()
        emp = ems.run("SELECT id FROM employees", fetch="one")
        self.assertEqual(self.client.post("/employees/%d/delete" % emp["id"]).status_code, 400)


class HelperTests(unittest.TestCase):
    def test_admin_credential_rules(self):
        self.assertEqual(ems.validate_admin_credentials("admin", "StrongPass123"), [])
        self.assertTrue(ems.validate_admin_credentials("a", "StrongPass123"))
        self.assertTrue(ems.validate_admin_credentials("admin", "short1"))
        self.assertTrue(ems.validate_admin_credentials("admin", "onlyletterslong"))

    def test_parse_employee_form_normalises_values(self):
        data, errors = ems.parse_employee_form(dict(VALID, employee_id="emp-7", email="A@B.CO", salary="100"))
        self.assertEqual(errors, [])
        self.assertEqual(data["employee_id"], "EMP-7")
        self.assertEqual(data["email"], "a@b.co")
        self.assertEqual(data["salary"], "100.00")

    def test_escape_like(self):
        self.assertEqual(ems.escape_like("50%_!"), "50!%!_!!")


class HealthTests(BaseCase):
    def test_health_ok(self):
        resp = self.client.get("/health")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json(), {"status": "ok"})

    def test_health_reports_database_failure(self):
        with mock.patch.object(ems, "get_connection", side_effect=pymysql.err.OperationalError(2003, "down")):
            self.assertEqual(self.client.get("/health").status_code, 503)

    def test_bootstrap_admin_from_environment(self):
        ems.run("DELETE FROM admins")
        with mock.patch.dict(os.environ, {"ADMIN_USERNAME": "boss", "ADMIN_PASSWORD": "AnotherPass99"}):
            ems.bootstrap_admin_from_env()
        self.assertEqual(ems.run("SELECT username FROM admins", fetch="one")["username"], "boss")


if __name__ == "__main__":
    unittest.main()
