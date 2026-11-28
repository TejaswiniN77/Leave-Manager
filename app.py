
from flask import Flask, render_template, request, redirect, session, flash
import sqlite3
from functools import wraps
from datetime import date, timedelta

app = Flask(__name__)
app.secret_key = "leave_manager_secret_key"


# Database connection
def get_db():
    conn = sqlite3.connect("leave.db")
    conn.row_factory = sqlite3.Row
    return conn


# Create database tables
def create_tables():
    conn = get_db()

    conn.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE,
            password TEXT,
            role TEXT,
            leave_balance INTEGER DEFAULT 12
        )
    """)

    # Demo employee account
    conn.execute("""
        INSERT OR IGNORE INTO users
        (username, password, role, leave_balance)
        VALUES ('tejaswini', '090626', 'employee', 12)
    """)

    # Demo manager account
    conn.execute("""
        INSERT OR IGNORE INTO users
        (username, password, role, leave_balance)
        VALUES ('manager', '1234', 'manager', 12)
    """)

    # Leave requests table
    conn.execute("""
        CREATE TABLE IF NOT EXISTS leave_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            employee_id INTEGER,
            from_date TEXT,
            to_date TEXT,
            reason TEXT,
            days INTEGER,
            status TEXT DEFAULT 'Pending',
            FOREIGN KEY(employee_id) REFERENCES users(id)
        )
    """)

    conn.commit()
    conn.close()


# Protect pages from unauthorized access
def login_required(role=None):
    def decorator(function):
        @wraps(function)
        def wrapper(*args, **kwargs):

            if "user_id" not in session:
                return redirect("/")

            if role and session.get("role") != role:
                return redirect("/dashboard")

            return function(*args, **kwargs)

        return wrapper
    return decorator


# Login page
@app.route("/", methods=["GET", "POST"])
def login():

    if request.method == "POST":

        username = request.form["username"]
        password = request.form["password"]

        conn = get_db()

        user = conn.execute("""
            SELECT * FROM users
            WHERE username=? AND password=?
        """, (username, password)).fetchone()

        conn.close()

        if user:
            session.clear()
            session["user_id"] = user["id"]
            session["username"] = user["username"]
            session["role"] = user["role"]

            return redirect("/dashboard")

        flash("Invalid username or password!")

    return render_template("login.html")


# Dashboard
@app.route("/dashboard")
@login_required()
def dashboard():

    conn = get_db()

    # Employee dashboard
    if session["role"] == "employee":

        employee = conn.execute("""
            SELECT * FROM users WHERE id=?
        """, (session["user_id"],)).fetchone()

        requests = conn.execute("""
            SELECT * FROM leave_requests
            WHERE employee_id=?
            ORDER BY id DESC
        """, (session["user_id"],)).fetchall()

        conn.close()

        return render_template(
            "employee_dashboard.html",
            employee=employee,
            requests=requests
        )

    # Manager dashboard
    elif session["role"] == "manager":

        requests = conn.execute("""
            SELECT leave_requests.*, users.username
            FROM leave_requests
            JOIN users
            ON leave_requests.employee_id = users.id
            WHERE leave_requests.status = 'Pending'
            ORDER BY leave_requests.id DESC
        """).fetchall()

        conn.close()

        return render_template(
            "manager_dashboard.html",
            requests=requests
        )

    conn.close()
    return redirect("/")


# Apply for leave
@app.route("/apply-leave", methods=["GET", "POST"])
@login_required(role="employee")
def apply_leave():

    if request.method == "POST":

        from_date = request.form["from_date"]
        to_date = request.form["to_date"]
        reason = request.form["reason"].strip()

        # Check reason
        if not reason:
            flash("Please enter a reason for leave.")
            return redirect("/apply-leave")

        # Validate dates
        try:
            start = date.fromisoformat(from_date)
            end = date.fromisoformat(to_date)

        except ValueError:
            flash("Please enter valid dates.")
            return redirect("/apply-leave")

        # From date cannot be in the past
        if start < date.today():
            flash("From date cannot be in the past.")
            return redirect("/apply-leave")

        # To date cannot be before from date
        if end < start:
            flash("To date cannot be before from date.")
            return redirect("/apply-leave")

        # Calculate leave days excluding Sundays
        days = 0
        current = start

        while current <= end:

            if current.weekday() != 6:
                days += 1

            current += timedelta(days=1)

        # Check working days
        if days == 0:
            flash("Leave request must contain at least one working day.")
            return redirect("/apply-leave")

        conn = get_db()

        # Check overlapping pending or approved requests
        existing = conn.execute("""
            SELECT * FROM leave_requests
            WHERE employee_id=?
            AND status IN ('Pending', 'Approved')
            AND from_date <= ?
            AND to_date >= ?
        """, (
            session["user_id"],
            to_date,
            from_date
        )).fetchone()

        if existing:
            conn.close()
            flash("Your leave dates overlap with an existing request.")
            return redirect("/apply-leave")

        # Insert new leave request
        conn.execute("""
            INSERT INTO leave_requests
            (employee_id, from_date, to_date, reason, days, status)
            VALUES (?, ?, ?, ?, ?, 'Pending')
        """, (
            session["user_id"],
            from_date,
            to_date,
            reason,
            days
        ))

        conn.commit()
        conn.close()

        flash("Leave request submitted successfully!")
        return redirect("/dashboard")

    return render_template("apply_leave.html")


# Approve leave
@app.route("/approve/<int:request_id>")
@login_required(role="manager")
def approve_leave(request_id):

    conn = get_db()
    conn.execute("BEGIN IMMEDIATE")

    leave = conn.execute("""
        SELECT * FROM leave_requests
        WHERE id=? AND status='Pending'
    """, (request_id,)).fetchone()

    if leave is None:
        conn.rollback()
        conn.close()
        flash("Request not found or already processed.")
        return redirect("/dashboard")

    employee = conn.execute("""
        SELECT * FROM users WHERE id=?
    """, (leave["employee_id"],)).fetchone()

    if employee is None or employee["leave_balance"] < leave["days"]:
        conn.rollback()
        conn.close()
        flash("Insufficient leave balance. Cannot approve.")
        return redirect("/dashboard")

    conn.execute("""
        UPDATE users
        SET leave_balance = leave_balance - ?
        WHERE id=?
    """, (leave["days"], leave["employee_id"]))

    conn.execute("""
        UPDATE leave_requests
        SET status='Approved'
        WHERE id=? AND status='Pending'
    """, (request_id,))

    conn.commit()
    conn.close()

    flash("Leave request approved successfully!")
    return redirect("/dashboard")


# Reject leave
@app.route("/reject/<int:request_id>")
@login_required(role="manager")
def reject_leave(request_id):

    conn = get_db()

    result = conn.execute("""
        UPDATE leave_requests
        SET status='Rejected'
        WHERE id=? AND status='Pending'
    """, (request_id,))

    conn.commit()
    conn.close()

    if result.rowcount == 0:
        flash("Request not found or already processed.")
    else:
        flash("Leave request rejected.")

    return redirect("/dashboard")


# Logout
@app.route("/logout")
@login_required()
def logout():

    session.clear()
    return redirect("/")


# Run application
if __name__ == "__main__":
    create_tables()
    app.run(debug=True)
