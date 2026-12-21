import os, secrets, sqlite3
from contextlib import closing
from functools import wraps
from flask import Flask, abort, flash, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)
app.secret_key = secrets.token_hex(32)
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "db.sqlite3")
MANAGER_CODE = "manager123"   # required to register as a manager
TOTAL = "(SELECT COALESCE(SUM(price*qty),0) FROM costs WHERE event_id=e.id)"
EVENTS = f"SELECT e.*, u.name AS guest, {TOTAL} AS total FROM events e JOIN users u ON u.id=e.guest_id"

def db(sql, args=()):
    with closing(sqlite3.connect(DB)) as con, con:
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        cur = con.execute(sql, args)
        return cur.fetchall() if cur.description else cur.rowcount

def init_db():
    if os.path.exists(DB):
        os.remove(DB)
    with closing(sqlite3.connect(DB)) as con, con:
        con.executescript("""
        CREATE TABLE users(id INTEGER PRIMARY KEY, name TEXT, email TEXT UNIQUE, phone TEXT, password TEXT, role TEXT);
        CREATE TABLE events(id INTEGER PRIMARY KEY, guest_id INTEGER REFERENCES users(id), title TEXT, type TEXT,
          date TEXT, venue TEXT, people INTEGER, budget REAL DEFAULT 0, final_cost REAL, status TEXT DEFAULT 'Pending');
        CREATE TABLE prices(id INTEGER PRIMARY KEY, item TEXT UNIQUE, price REAL);
        CREATE TABLE costs(id INTEGER PRIMARY KEY, event_id INTEGER REFERENCES events(id) ON DELETE CASCADE,
          item TEXT, price REAL, qty INTEGER);
        """)
    for name, email, role in [("Demo Manager", "manager@demo.com", "manager"), ("Demo Guest", "guest@demo.com", "guest")]:
        db("INSERT INTO users(name,email,phone,password,role) VALUES(?,?,?,?,?)",
           (name, email, "9999999999", generate_password_hash("demo123"), role))
    for item, price in [("Hall rent", 20000), ("Catering per plate", 300), ("Decoration", 8000)]:
        db("INSERT INTO prices(item,price) VALUES(?,?)", (item, price))
    db("INSERT INTO events(guest_id,title,type,date,venue,people,budget) VALUES(2,'Anita Wedding','Wedding','2027-02-14','Grand Hall',200,100000)")
    db("INSERT INTO costs(event_id,item,price,qty) VALUES(1,'Hall rent',20000,1),(1,'Catering per plate',300,200)")

def login_required(role=None):
    def wrap(view):
        @wraps(view)
        def inner(*args, **kwargs):
            if "uid" not in session:
                flash("Please log in first.", "warning")
                return redirect(url_for("index"))
            if role and session["role"] != role:
                abort(403)
            return view(*args, **kwargs)
        return inner
    return wrap

def num(name, cast=float, low=0):
    try:
        value = cast(request.form[name])
    except ValueError:
        abort(400)
    if not low <= value <= 1e9:
        abort(400)
    return value

def scope():
    if session["role"] == "manager":
        return "1=1", []
    return "e.guest_id=?", [session["uid"]]

def my_events():
    where, args = scope()
    return db(f"{EVENTS} WHERE {where} ORDER BY e.date", args)

def own_event(eid):
    rows = db(f"{EVENTS} WHERE e.id=? AND e.guest_id=?", (eid, session["uid"]))
    return rows[0] if rows else abort(404)

@app.before_request
def same_origin():
    origin = request.headers.get("Origin")
    if request.method == "POST" and origin and origin != request.host_url.rstrip("/"):
        abort(403)

@app.errorhandler(400)
def bad_input(_):
    flash("Invalid or missing input.", "danger")
    return redirect(request.path)

@app.route("/")
def index():
    return render_template("index.html")

@app.route("/about")
def about():
    return render_template("about.html")

@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        f = request.form
        name, email, role = f["name"].strip(), f["email"].strip().lower(), f["role"]
        if not name or "@" not in email or len(f["password"]) < 6 or role not in ("guest", "manager"):
            flash("Enter valid details (password: 6+ characters).", "danger")
        elif role == "manager" and f.get("code") != MANAGER_CODE:
            flash("Wrong manager code.", "danger")
        else:
            try:
                db("INSERT INTO users(name,email,phone,password,role) VALUES(?,?,?,?,?)",
                   (name, email, f["phone"], generate_password_hash(f["password"]), role))
                flash("Registered. Please log in.", "success")
                return redirect(url_for("login", role=role))
            except sqlite3.IntegrityError:
                flash("Email already registered.", "danger")
    return render_template("manager_guest_registration.html")

@app.route("/login/<any(guest,manager):role>", methods=["GET", "POST"])
def login(role):
    if request.method == "POST":
        rows = db("SELECT * FROM users WHERE email=? AND role=?",
                  (request.form["email"].strip().lower(), role))
        if rows and check_password_hash(rows[0]["password"], request.form["password"]):
            session.clear()
            session.update(uid=rows[0]["id"], name=rows[0]["name"], role=role)
            return redirect(url_for("dashboard"))
        flash("Invalid email or password.", "danger")
    return render_template(f"{role}_login.html")

@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    flash("Logged out.", "info")
    return redirect(url_for("index"))

@app.route("/profile", methods=["GET", "POST"])
@login_required()
def profile():
    if request.method == "POST":
        name = request.form["name"].strip() or abort(400)
        db("UPDATE users SET name=?, phone=? WHERE id=?", (name, request.form["phone"], session["uid"]))
        session["name"] = name
        flash("Profile updated.", "success")
    return render_template("profile.html", u=db("SELECT * FROM users WHERE id=?", (session["uid"],))[0])

@app.route("/add_event", methods=["GET", "POST"])
@app.route("/add_event/<int:eid>", methods=["GET", "POST"])
@login_required("guest")
def add_event(eid=None):
    event = own_event(eid) if eid else {}
    if request.method == "POST":
        data = [request.form[k].strip() or abort(400) for k in ("title", "type", "date", "venue")]
        data.append(num("people", int, 1))
        if eid:
            db("UPDATE events SET title=?,type=?,date=?,venue=?,people=?,status='Pending',final_cost=NULL WHERE id=?", (*data, eid))
        else:
            db("INSERT INTO events(title,type,date,venue,people,guest_id) VALUES(?,?,?,?,?,?)", (*data, session["uid"]))
        flash("Event saved.", "success")
        return redirect(url_for("view_event"))
    return render_template("add_event.html", e=event)

@app.post("/event/<int:eid>/<any(delete,approve,reject):action>")
@login_required("guest")
def event_action(eid, action):
    event = own_event(eid)
    if action == "delete":
        db("DELETE FROM events WHERE id=?", (eid,))
        flash("Event deleted.", "info")
    elif event["status"] == "Quoted" and num("final_cost") == event["final_cost"]:
        db("UPDATE events SET status=? WHERE id=?", ("Approved" if action == "approve" else "Rejected", eid))
        flash("Your decision was saved.", "success")
    else:
        flash("The quote has changed. Please review it again.", "warning")
    return redirect(url_for("view_event"))

@app.route("/add_budget", methods=["GET", "POST"])
@login_required("guest")
def add_budget():
    if request.method == "POST":
        eid = num("event_id", int, 1)
        own_event(eid)
        db("UPDATE events SET budget=? WHERE id=?", (num("budget"), eid))
        flash("Budget saved.", "success")
        return redirect(url_for("view_budget"))
    return render_template("add_budget.html", events=my_events())

@app.route("/costs", methods=["GET", "POST"])
@login_required("manager")
def costs():
    if request.method == "POST":
        f, action = request.form, request.form["action"]
        rid = f.get("id", type=int)
        if action == "price_save":
            data = (f["item"].strip() or abort(400), num("price"))
            try:
                if rid:
                    db("UPDATE prices SET item=?,price=? WHERE id=?", (*data, rid))
                else:
                    db("INSERT INTO prices(item,price) VALUES(?,?)", data)
            except sqlite3.IntegrityError:
                flash("That item already exists.", "danger")
        elif action == "price_delete":
            db("DELETE FROM prices WHERE id=?", (rid,))
        elif action == "cost_save":
            eid, item, qty = num("event_id", int, 1), f["item"].strip() or abort(400), num("qty", int, 1)
            listed = db("SELECT price FROM prices WHERE item=?", (item,))
            if f["price"]:
                price = num("price")
            elif listed:
                price = listed[0]["price"]
            else:
                abort(400)
            if not db("SELECT 1 FROM events WHERE id=?", (eid,)):
                abort(400)
            if rid:
                old = db("SELECT event_id FROM costs WHERE id=?", (rid,)) or abort(404)
                db("UPDATE events SET status='Pending',final_cost=NULL WHERE id=?", (old[0][0],))
                db("UPDATE costs SET event_id=?,item=?,price=?,qty=? WHERE id=?", (eid, item, price, qty, rid))
            else:
                db("INSERT INTO costs(event_id,item,price,qty) VALUES(?,?,?,?)", (eid, item, price, qty))
            db("UPDATE events SET status='Pending',final_cost=NULL WHERE id=?", (eid,))
        elif action == "cost_delete":
            db("UPDATE events SET status='Pending',final_cost=NULL WHERE id=(SELECT event_id FROM costs WHERE id=?)", (rid,))
            db("DELETE FROM costs WHERE id=?", (rid,))
        elif action == "quote":
            db(f"UPDATE events AS e SET final_cost={TOTAL}, status='Quoted' WHERE id=? AND {TOTAL}>0", (rid,))
        return redirect(url_for("costs"))
    price = db("SELECT * FROM prices WHERE id=?", (request.args.get("price", 0),))
    cost = db("SELECT * FROM costs WHERE id=?", (request.args.get("cost", 0),))
    return render_template("cost_management.html", events=my_events(),
        prices=db("SELECT * FROM prices ORDER BY item"),
        costs=db("SELECT c.*, e.title FROM costs c JOIN events e ON e.id=c.event_id ORDER BY e.title"),
        p=price[0] if price else {}, c=cost[0] if cost else {})

def listing(template):
    q, status = request.args.get("q", ""), request.args.get("status", "")
    page = max(request.args.get("page", 1, type=int), 1)
    where, args = scope()
    where += " AND e.title LIKE ?"
    args.append(f"%{q}%")
    if status:
        where += " AND e.status=?"
        args.append(status)
    count = db(f"SELECT COUNT(*) FROM events e WHERE {where}", args)[0][0]
    rows = db(f"{EVENTS} WHERE {where} ORDER BY e.date LIMIT 5 OFFSET ?", (*args, (page - 1) * 5))
    return render_template(template, rows=rows, q=q, status=status, page=page, pages=max((count + 4) // 5, 1))

@app.route("/view_event")
@login_required()
def view_event():
    return listing("view_event.html")

@app.route("/view_budget")
@login_required()
def view_budget():
    return listing("view_budget.html")

@app.route("/chatbot", methods=["GET", "POST"])
@login_required()
def chatbot():
    questions = {"events": "List events and status", "budget": "Budget vs cost",
                 "upcoming": "Upcoming events", "prices": "Price list"}
    choice, answers = request.form.get("question"), []
    if choice == "prices":
        answers = [f"{p['item']}: ₹{p['price']:,.0f}" for p in db("SELECT * FROM prices")]
    elif choice in questions:
        for e in my_events():
            if choice == "events":
                answers.append(f"{e['title']}: {e['status']}")
            elif choice == "budget":
                answers.append(f"{e['title']}: budget ₹{e['budget']:,.0f}, cost ₹{e['total']:,.0f}")
            elif e["date"] >= db("SELECT date('now','localtime')")[0][0]:
                answers.append(f"{e['title']} on {e['date']} at {e['venue']}")
    return render_template("chatbot.html", questions=questions, choice=choice, answers=answers)

@app.route("/dashboard")
@login_required()
def dashboard():
    events = my_events()
    status, types = {}, {}
    for e in events:
        status[e["status"]] = status.get(e["status"], 0) + 1
        types[e["type"]] = types.get(e["type"], 0) + 1
    return render_template("dashboard.html", status=status, types=types,
        names=[e["title"] for e in events], budgets=[e["budget"] for e in events],
        totals=[e["total"] for e in events])

if __name__ == "__main__":
    init_db()
    app.run(debug=False)