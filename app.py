import os
import secrets
import sqlite3
from functools import wraps

from flask import Flask, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)
app.secret_key = secrets.token_hex(32)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "db.sqlite")
TEACHER_CODE = "KLEBCA2026"   # required to register as a teacher
SUBJECTS = ["Python Programming", "Database Management", "Web Technology",
            "Operating Systems", "Computer Networks"]


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(error=None):
    db = g.pop("db", None)
    if db:
        db.close()


def init_db():
    if os.path.exists(DB_PATH):
        os.remove(DB_PATH)
    conn = sqlite3.connect(DB_PATH)
    conn.executescript("""
        CREATE TABLE users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            role TEXT NOT NULL,
            name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            phone TEXT NOT NULL,
            reg_no TEXT UNIQUE,
            password TEXT NOT NULL
        );
        CREATE TABLE marks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL REFERENCES users(id),
            semester INTEGER NOT NULL,
            m1 INTEGER, m2 INTEGER, m3 INTEGER, m4 INTEGER, m5 INTEGER,
            total INTEGER, average REAL, grade TEXT,
            UNIQUE (student_id, semester)
        );
    """)
    conn.close()


def calculate(scores):
    total = sum(scores)
    average = round(total / len(scores), 2)
    if min(scores) < 35:
        grade = "F"
    elif average >= 90:
        grade = "A+"
    elif average >= 80:
        grade = "A"
    elif average >= 70:
        grade = "B"
    elif average >= 60:
        grade = "C"
    else:
        grade = "D"
    return total, average, grade


@app.before_request
def load_user():
    g.user = None
    if "user_id" in session:
        g.user = get_db().execute(
            "SELECT * FROM users WHERE id = ?", (session["user_id"],)).fetchone()


def login_required(role=None):
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not g.user:
                flash("Please log in first.", "warning")
                return redirect(url_for("student_login"))
            if role and g.user["role"] != role:
                flash("You are not allowed to open that page.", "danger")
                return redirect(url_for("index"))
            return view(*args, **kwargs)
        return wrapped
    return decorator


def read_profile(role):
    """Read and check the fields shared by registration and profile."""
    data = {f: request.form.get(f, "").strip()
            for f in ("name", "email", "phone", "reg_no")}
    data["email"] = data["email"].lower()
    data["reg_no"] = data["reg_no"].upper() if role == "student" else None
    valid = (len(data["name"]) >= 3 and "@" in data["email"]
             and len(data["phone"]) == 10 and data["phone"].isdigit()
             and (role == "teacher" or data["reg_no"]))
    return data if valid else None


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        role = request.form.get("role")
        password = request.form.get("password", "")
        data = read_profile(role)
        if role not in ("student", "teacher") or not data or len(password) < 6:
            flash("Please fill in all fields correctly.", "danger")
        elif role == "teacher" and request.form.get("teacher_code") != TEACHER_CODE:
            flash("Wrong teacher registration code.", "danger")
        else:
            try:
                db = get_db()
                db.execute(
                    "INSERT INTO users (role, name, email, phone, reg_no, password) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (role, data["name"], data["email"], data["phone"],
                     data["reg_no"], generate_password_hash(password)))
                db.commit()
                flash("Registration successful. Please log in.", "success")
                return redirect(url_for(f"{role}_login"))
            except sqlite3.IntegrityError:
                flash("Email or register number is already in use.", "danger")
    return render_template("student_teacher_registration.html")


def do_login(role):
    if request.method == "POST":
        user = get_db().execute(
            "SELECT * FROM users WHERE email = ? AND role = ?",
            (request.form.get("email", "").strip().lower(), role)).fetchone()
        if user and check_password_hash(user["password"],
                                        request.form.get("password", "")):
            session.clear()
            session["user_id"] = user["id"]
            return redirect(url_for("dashboard"))
        flash("Invalid email or password.", "danger")
    return render_template(f"{role}_login.html")


@app.route("/student/login", methods=["GET", "POST"])
def student_login():
    return do_login("student")


@app.route("/teacher/login", methods=["GET", "POST"])
def teacher_login():
    return do_login("teacher")


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("index"))


@app.route("/profile", methods=["GET", "POST"])
@login_required()
def profile():
    if request.method == "POST":
        data = read_profile(g.user["role"])
        password = request.form.get("password", "")
        if not data or (password and len(password) < 6):
            flash("Please fill in all fields correctly.", "danger")
        else:
            hashed = (generate_password_hash(password) if password
                      else g.user["password"])
            try:
                db = get_db()
                db.execute(
                    "UPDATE users SET name=?, email=?, phone=?, reg_no=?, password=? "
                    "WHERE id=?",
                    (data["name"], data["email"], data["phone"], data["reg_no"],
                     hashed, g.user["id"]))
                db.commit()
                flash("Profile updated.", "success")
                return redirect(url_for("profile"))
            except sqlite3.IntegrityError:
                flash("Email or register number is already in use.", "danger")
    return render_template("profile.html")


@app.route("/marks/add", methods=["GET", "POST"])
@login_required("teacher")
def add_marks():
    db = get_db()
    students = db.execute(
        "SELECT id, name, reg_no FROM users WHERE role='student' ORDER BY reg_no"
    ).fetchall()

    if request.method == "POST":
        try:
            student_id = int(request.form["student_id"])
            semester = int(request.form["semester"])
            scores = [int(request.form[f"m{i}"]) for i in range(1, 6)]
            if (student_id not in [s["id"] for s in students]
                    or not 1 <= semester <= 6
                    or not all(0 <= s <= 100 for s in scores)):
                raise ValueError
        except (ValueError, KeyError):
            flash("Choose a student and enter marks from 0 to 100.", "danger")
        else:
            db.execute("""
                INSERT INTO marks (student_id, semester, m1, m2, m3, m4, m5,
                                   total, average, grade)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (student_id, semester) DO UPDATE SET
                    m1=excluded.m1, m2=excluded.m2, m3=excluded.m3,
                    m4=excluded.m4, m5=excluded.m5, total=excluded.total,
                    average=excluded.average, grade=excluded.grade
            """, (student_id, semester, *scores, *calculate(scores)))
            db.commit()
            flash("Marks saved.", "success")
            return redirect(url_for("view_marks"))

    return render_template("add_marks.html", students=students, subjects=SUBJECTS)


def fetch_marks():
    """Teachers get every record; students get only their own."""
    query = ("SELECT marks.*, users.name, users.reg_no FROM marks "
             "JOIN users ON users.id = marks.student_id")
    args = ()
    if g.user["role"] == "student":
        query += " WHERE student_id = ?"
        args = (g.user["id"],)
    return get_db().execute(query + " ORDER BY semester, reg_no", args).fetchall()


@app.route("/marks")
@login_required()
def view_marks():
    return render_template("view_marks.html", rows=fetch_marks(), subjects=SUBJECTS)


@app.route("/dashboard")
@login_required()
def dashboard():
    rows = fetch_marks()
    subject_avg = [round(sum(r[f"m{i}"] for r in rows) / len(rows), 2) if rows else 0
                   for i in range(1, 6)]
    grades = ["A+", "A", "B", "C", "D", "F"]
    grade_count = [sum(r["grade"] == x for r in rows) for x in grades]
    semesters = sorted({r["semester"] for r in rows})
    sem_avg = []
    for s in semesters:
        values = [r["average"] for r in rows if r["semester"] == s]
        sem_avg.append(round(sum(values) / len(values), 2))

    return render_template(
        "dashboard.html", count=len(rows), subjects=SUBJECTS,
        subject_avg=subject_avg, grades=grades, grade_count=grade_count,
        semesters=[f"Sem {s}" for s in semesters], sem_avg=sem_avg)


if __name__ == "__main__":
    init_db()
    app.run(debug=False)