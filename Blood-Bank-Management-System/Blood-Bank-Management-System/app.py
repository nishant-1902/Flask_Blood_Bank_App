from flask import Flask, render_template, request, redirect, session, url_for, flash, send_file
import sqlite3
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime, date
from functools import wraps
import os
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import letter
from io import BytesIO
import io

app = Flask(__name__)
app.secret_key = "bloodbank_secret_key"  # session secret key

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "blood_bank.db")


# ---------- DATABASE CONNECTION ----------
def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


# ---------- LOGIN DECORATORS ----------
def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if "user_id" not in session:
            flash("Please login first", "warning")
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated_function

def admin_login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get("admin_logged_in"):
            flash("Please login as admin first", "warning")
            return redirect(url_for("admin_login"))
        return f(*args, **kwargs)
    return decorated_function


# ---------- UTIL: parse date ----------
def parse_date(date_string):
    """
    Try multiple date formats and return a datetime.date or None.
    """
    if not date_string:
        return None

    formats = [
        "%Y-%m-%d",
        "%Y-%m-%d %H:%M:%S",
        "%d/%m/%Y",
        "%d/%m/%Y %H:%M:%S"
    ]
    for fmt in formats:
        try:
            return datetime.strptime(date_string, fmt).date()
        except:
            pass
    return None


# ---------- HOME PAGE ----------
@app.route("/")
def home():
    return render_template("home.html", title="Home")


# ---------- DONOR REGISTRATION ----------
@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        blood_group = request.form.get("blood_group", "").strip()
        mobile = request.form.get("mobile", "").strip()
        email = request.form.get("email", "").strip()
        password = request.form.get("password", "")

        if not (name and blood_group and mobile and email and password):
            flash("Please fill all required fields.", "warning")
            return redirect(url_for("register"))

        hashed_pass = generate_password_hash(password)

        conn = get_db()
        cur = conn.cursor()
        try:
            cur.execute(
                "INSERT INTO donors(name, blood_group, mobile, email, password) VALUES (?, ?, ?, ?, ?)",
                (name, blood_group, mobile, email, hashed_pass)
            )
            conn.commit()
            flash("✅ Registration successful! Please login.", "success")
            return redirect(url_for("login"))
        except sqlite3.IntegrityError:
            flash("❌ Email already exists. Try another.", "danger")
            return redirect(url_for("register"))
        finally:
            conn.close()

    return render_template("register.html", title="Register")


# ---------- DONOR LOGIN ----------
@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip()
        password = request.form.get("password", "")

        conn = get_db()
        user = conn.execute("SELECT * FROM donors WHERE email = ?", (email,)).fetchone()
        conn.close()

        if user and check_password_hash(user["password"], password):
            session["user_id"] = user["id"]
            session["user_name"] = user["name"]
            flash(f"Welcome {user['name']}!", "success")
            return redirect(url_for("user_dashboard"))
        else:
            flash("❌ Invalid email or password", "danger")
            return redirect(url_for("login"))

    return render_template("login.html", title="Login")


# ---------- USER DASHBOARD ----------
@app.route("/dashboard")
@login_required
def user_dashboard():
    conn = get_db()
    user = conn.execute("SELECT * FROM donors WHERE id = ?", (session["user_id"],)).fetchone()
    conn.close()

    last_donation = user["last_donation"] if user else None

    if last_donation:
        last_date = parse_date(last_donation)

        if last_date:
            diff_days = (date.today() - last_date).days

            if diff_days >= 365:
                eligible = True
                months_left = 0
            else:
                eligible = False
                months_left = (365 - diff_days) // 30
        else:
            eligible = True
            months_left = None
    else:
        eligible = True
        months_left = None

    return render_template(
        "dashboard.html",
        user=user,
        eligible=eligible,
        months_left=months_left
    )


# ---------- DONATE BLOOD ----------
@app.route("/donate", methods=["GET", "POST"])
@login_required
def donate():
    if request.method == "POST":
        try:
            units = int(request.form.get("units", "0"))
        except ValueError:
            flash("Units must be an integer.", "danger")
            return redirect(url_for("donate"))

        location = request.form.get("location", "").strip()
        donation_date = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        conn = get_db()
        donor = conn.execute("SELECT blood_group FROM donors WHERE id = ?", (session["user_id"],)).fetchone()

        if donor is None:
            flash("Donor not found.", "danger")
            conn.close()
            return redirect(url_for("user_dashboard"))

        blood_group = donor["blood_group"]

        conn.execute(
            "INSERT INTO donation_history(donor_id, donation_date, units, location, blood_group) VALUES(?,?,?,?,?)",
            (session["user_id"], donation_date, units, location, blood_group)
        )
        conn.execute("UPDATE donors SET last_donation = ? WHERE id = ?", (donation_date, session["user_id"]))
        conn.commit()
        conn.close()

        flash("✅ Thank you for donating blood!", "success")
        return redirect(url_for("user_dashboard"))

    return render_template("donate.html")


# ---------- BLOOD STOCK (public user view) ----------
@app.route("/blood-stock")
@login_required
def blood_stock():
    conn = get_db()
    stock = conn.execute("""
        SELECT blood_group, SUM(units) AS total_units
        FROM donation_history
        GROUP BY blood_group
    """).fetchall()
    conn.close()
    return render_template("blood_stock.html", stock=stock, current_year=datetime.utcnow().year)


# ---------- PROFILE ----------
@app.route("/profile")
@login_required
def profile():
    conn = get_db()
    user = conn.execute("SELECT * FROM donors WHERE id = ?", (session["user_id"],)).fetchone()
    conn.close()
    return render_template("profile.html", user=user)


# ---------- USER LOGOUT ----------
@app.route("/logout")
@login_required
def logout():
    session.clear()
    flash("Logged out successfully!", "info")
    return redirect(url_for("home"))


# ---------- ADMIN LOGIN ----------
@app.route("/admin", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        conn = get_db()
        admin_data = conn.execute("SELECT * FROM admin WHERE username = ?", (username,)).fetchone()
        conn.close()

        if admin_data and check_password_hash(admin_data["password"], password):
            session["admin_logged_in"] = True
            session["admin_username"] = username
            flash(f"Welcome Admin {username}!", "success")
            return redirect(url_for("admin_dashboard"))
        else:
            flash("❌ Invalid Admin Credentials", "danger")
            return redirect(url_for("admin_login"))

    return render_template("admin_login.html", title="Admin Login")


# ---------- ADMIN DASHBOARD ----------
@app.route("/admin/dashboard")
@admin_login_required
def admin_dashboard():
    conn = get_db()
    total_donors = conn.execute("SELECT COUNT(*) AS count FROM donors").fetchone()["count"]
    total_units = conn.execute("SELECT SUM(units) AS total FROM donation_history").fetchone()["total"] or 0
    # corrected table name (singular)
    total_requests = conn.execute("SELECT COUNT(*) AS count FROM blood_request").fetchone()["count"]
    conn.close()

    return render_template(
        "admin_dashboard.html",
        total_donors=total_donors,
        total_units=total_units,
        total_requests=total_requests
    )


# ---------- MANAGE DONORS (Search & Filter) ----------
@app.route("/admin/manage-donors")
@admin_login_required
def manage_donors():
    search = request.args.get("search", "").strip()
    group = request.args.get("group", "").strip()

    conn = get_db()
    query = "SELECT * FROM donors WHERE 1=1"
    params = []

    if search:
        query += " AND (name LIKE ? OR email LIKE ?)"
        params += [f"%{search}%", f"%{search}%"]

    if group:
        query += " AND blood_group = ?"
        params.append(group)

    donors = conn.execute(query, params).fetchall()
    conn.close()

    return render_template("manage_donors.html", donors=donors)


# (Delete Donors)
@app.route("/admin/delete-donor/<int:id>")
@admin_login_required
def delete_donor(id):
    conn = get_db()
    conn.execute("DELETE FROM donors WHERE id = ?", (id,))
    conn.commit()
    conn.close()

    flash("Donor deleted successfully!", "info")
    return redirect(url_for("manage_donors"))


# (Update donors)
@app.route("/admin/update-donor/<int:donor_id>", methods=["POST"])
@admin_login_required
def update_donor(donor_id):
    conn = get_db()

    name = request.form.get("name", "").strip()
    mobile = request.form.get("mobile", "").strip()
    email = request.form.get("email", "").strip()
    blood_group = request.form.get("blood_group", "").strip()
    last_donation = request.form.get("last_donation", None)

    conn.execute("""
        UPDATE donors
        SET name=?, mobile=?, email=?, blood_group=?, last_donation=?
        WHERE id=?
    """, (name, mobile, email, blood_group, last_donation, donor_id))

    conn.commit()
    conn.close()

    flash("Donor updated successfully!", "success")
    return redirect(url_for("manage_donors"))


# (Edit Donors)
@app.route("/admin/edit-donor/<int:id>", methods=["GET"])
@admin_login_required
def edit_donor(id):
    conn = get_db()
    donor = conn.execute("SELECT * FROM donors WHERE id=?", (id,)).fetchone()
    conn.close()

    if donor is None:
        flash("Donor not found!", "danger")
        return redirect(url_for("manage_donors"))

    return render_template("edit_donor.html", donor=donor)


# ---------- EXPORT DONORS PDF ----------
@app.route("/export_pdf")
@admin_login_required
def export_pdf():
    conn = get_db()
    donors = conn.execute("SELECT * FROM donors").fetchall()
    conn.close()

    # PDF creation
    output = io.BytesIO()
    pdf = canvas.Canvas(output, pagesize=letter)

    pdf.setFont("Helvetica-Bold", 16)
    pdf.drawString(220, 800, "Donor List Report")

    pdf.setFont("Helvetica", 10)
    y = 760

    for d in donors:
        pdf.drawString(40, y,
            f"ID: {d['id']} | Name: {d['name']} | Blood: {d['blood_group']} | "
            f"Mobile: {d['mobile']} | Email: {d['email']} | Last Donation: {d['last_donation'] or 'Not Yet'}"
        )
        y -= 20

        if y < 50:  # New Page
            pdf.showPage()
            y = 760
            pdf.setFont("Helvetica", 10)

    pdf.save()
    output.seek(0)

    return send_file(output, as_attachment=True,
                     download_name="donors_report.pdf",
                     mimetype="application/pdf")


# ------------------ MANAGE BLOOD STOCK (ADMIN) ---------------------
@app.route("/admin/manage-blood-stock", methods=["GET", "POST"])
@admin_login_required
def manage_blood_stock():

    conn = get_db()

    # ---------- ADD NEW STOCK ----------
    if request.method == "POST":
        bg = request.form["blood_group"]
        qty = int(request.form["quantity"])

        conn.execute("""
        INSERT INTO blood_stock (blood_group, quantity)
        VALUES (?, ?)
        ON CONFLICT(blood_group)
        DO UPDATE SET quantity = quantity + excluded.quantity;
        """, (bg, qty))

        conn.commit()
        flash("Stock updated successfully!", "success")
        return redirect(url_for("manage_blood_stock"))


    # ---------- SEARCH & FILTER ----------
    search = request.args.get("search", "")
    filter_bg = request.args.get("filter", "")

    query = "SELECT * FROM blood_stock WHERE 1=1"
    params = []

    if search:
        query += " AND blood_group LIKE ?"
        params.append(f"%{search}%")

    if filter_bg:
        query += " AND blood_group = ?"
        params.append(filter_bg)

    stock = conn.execute(query, params).fetchall()
    conn.close()

    return render_template("manage_blood_stock.html",
                           stock=stock,
                           search=search,
                           filter_bg=filter_bg)


@app.route("/admin/edit-stock/<int:id>", methods=["POST"])
@admin_login_required
def edit_stock(id):
    qty = request.form["quantity"]
    conn = get_db()

    conn.execute("UPDATE blood_stock SET quantity=? WHERE id=?", (qty, id))
    conn.commit()
    conn.close()

    flash("Stock updated successfully!", "success")
    return redirect(url_for("manage_blood_stock"))


@app.route("/admin/delete-stock/<int:id>")
@admin_login_required
def delete_stock(id):
    conn = get_db()

    conn.execute("DELETE FROM blood_stock WHERE id=?", (id,))
    conn.commit()
    conn.close()

    flash("Stock deleted!", "success")
    return redirect(url_for("manage_blood_stock"))


@app.route("/admin/export-stock-pdf")
@admin_login_required
def export_stock_pdf():
    conn = get_db()
    stock = conn.execute("SELECT * FROM blood_stock").fetchall()
    conn.close()

    pdf_file = io.BytesIO()
    p = canvas.Canvas(pdf_file)

    p.drawString(200, 800, "Blood Stock Report")
    y = 760

    for s in stock:
        p.drawString(50, y, f"{s['blood_group']} - {s['quantity']} units")
        y -= 20

    p.save()
    pdf_file.seek(0)

    return send_file(pdf_file, as_attachment=True, download_name="blood_stock.pdf")


# ---------- ADMIN: Manage Requests ----------
@app.route("/manage-requests")
@admin_login_required
def manage_requests():
    conn = get_db()
    # corrected table name (singular) and order by id desc (no request_date column)
    requests = conn.execute("SELECT * FROM blood_request ORDER BY id DESC").fetchall()
    conn.close()
    return render_template("manage_requests.html", requests=requests)


# ---------- ADMIN: Manage stock (summary view) ----------
@app.route("/admin/manage-stock")
@admin_login_required
def manage_stock():
    conn = get_db()
    stock = conn.execute("""
        SELECT blood_group, SUM(units) AS total_units
        FROM donation_history
        GROUP BY blood_group
    """).fetchall()
    conn.close()
    return render_template("manage_stock.html", stock=stock)


# ---------- ADMIN LOGOUT ----------
@app.route("/admin/logout")
@admin_login_required
def admin_logout():
    session.pop("admin_logged_in", None)
    session.pop("admin_username", None)
    flash("Admin logged out successfully!", "info")
    return redirect(url_for("admin_login"))


# ---------- RAISE BLOOD REQUEST ----------
@app.route("/request-blood", methods=["GET", "POST"])
@login_required
def request_blood():
    if request.method == "POST":
        donor_id = session["user_id"]   # <-- auto saves user ID
        patient_name = request.form["patient_name"]
        patient_age = request.form["age"]
        blood_group = request.form["blood_group"]
        units = request.form["units"]
        hospital = request.form["hospital"]
        reason = request.form["reason"]
        request_date = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        conn = get_db()
        conn.execute("""
            INSERT INTO blood_request
            (donor_id, patient_name, patient_age, blood_group, units_required, hospital_name, reason, status, request_date)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'Pending', ?)
        """, (donor_id, patient_name, patient_age, blood_group, units, hospital, reason, request_date))

        conn.commit()
        conn.close()

        flash("Blood Request Submitted Successfully", "success")
        return redirect(url_for("request_blood"))

    return render_template("request_blood.html")


# ---------- VIEW MY BLOOD REQUESTS ----------
@app.route("/my-requests")
@login_required
def my_requests():
    conn = get_db()
    # show requests where patient_name matches the logged-in donor name
    user_name = session.get("user_name", "")
    user_requests = conn.execute(
        "SELECT * FROM blood_request WHERE patient_name = ? ORDER BY id DESC",
        (user_name,)
    ).fetchall()
    conn.close()
    return render_template("my_requests.html", requests=user_requests)

@app.route("/approve-request/<int:id>")
@admin_login_required
def approve_request(id):
    conn = get_db()
    conn.execute("UPDATE blood_request SET status='Approved' WHERE id=?", (id,))
    conn.commit()
    conn.close()
    flash("Request Approved!", "success")
    return redirect(url_for("manage_requests"))


@app.route("/reject-request/<int:id>")
@admin_login_required
def reject_request(id):
    conn = get_db()
    conn.execute("UPDATE blood_request SET status='Rejected' WHERE id=?", (id,))
    conn.commit()
    conn.close()
    flash("Request Rejected!", "danger")
    return redirect(url_for("manage_requests"))




# ---------- START SERVER ----------
if __name__ == "__main__":
    app.run(debug=True, port=1234)
