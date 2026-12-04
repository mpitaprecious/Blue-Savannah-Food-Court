import copy
import json
import csv
import os
import uuid
import io
import sqlite3
import zipfile
from functools import wraps
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from flask import Flask, render_template, request, session, redirect, url_for, flash, Response, abort
from fpdf import FPDF
import time
import hmac
import secrets
from werkzeug.security import generate_password_hash, check_password_hash
from itsdangerous import URLSafeSerializer, BadSignature

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CAT = timezone(timedelta(hours=2))


def load_secret_key():
    env_key = os.environ.get("SECRET_KEY")
    if env_key:
        return env_key
    path = os.path.join(BASE_DIR, "secret.key")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    key = secrets.token_hex(32)
    with open(path, "w", encoding="utf-8") as f:
        f.write(key)
    return key


app = Flask(__name__)
app.secret_key = load_secret_key()
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD")  # first-time password only
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024  # MAX UPLOAD 8MB

WHATSAPP_NUMBER = "265880000000"  # your real number, international format
ADMIN_FILE = os.path.join(BASE_DIR, "admin.json")
BOOKINGS_FILE = os.path.join(BASE_DIR, "bookings.csv")
ORDERS_FILE = os.path.join(BASE_DIR, "orders.csv")
MESSAGES_FILE = os.path.join(BASE_DIR, "messages.csv")
LOGIN_FILE = os.path.join(BASE_DIR, "login_attempts.json")
MAX_ATTEMPTS = 5
LOCK_MINUTES = 10

MENU_FILE = os.path.join(BASE_DIR, "menu.json")
UPLOAD_DIR = os.path.join(BASE_DIR, "static", "uploads")
ALLOWED_EXT = {"png", "jpn", "jpeg", "webp"}
os.makedirs(UPLOAD_DIR, exist_ok=True)

# ---------- DATA ----------

# Paste your own MENU block here (with your "image" file names)
DEFAULT_MENU = [
    {"category": "Burgers & Rolls", "dishes": [
        {"name": "Burger with Chips", "desc": "Juicy burger served with chips", "price": 5500, "image": "project2.png"},
        {"name": "Takataka Roll", "desc": "Rolled and filled, a local favourite", "price": 3500,
         "image": "project1.png"},
    ]},
    {"category": "Chicken & Chips", "dishes": [
        {"name": "Chicken & Chips", "desc": "Freshly prepared chicken paired with potato chips", "price": 6500,
         "image": "project3.png"},
    ]},
    {"category": "Pizza", "dishes": [
        {"name": "Pizza", "desc": "Hot pizza options", "price": 9000, "image": "project2.png"},
    ]},
    {"category": "Local & Traditional Dishes", "dishes": [
        {"name": "Nsima", "desc": "Traditional Malawian meal", "price": 4000},
        {"name": "Chambo Fish", "desc": "Traditional Malawian meal with chambo", "price": 7000},
    ]},
    {"category": "Specialty / Main Meals", "dishes": [
        {"name": "Colazone Meals", "desc": "Our signature main meals", "price": 16000, "image": "project5.png"},
        {"name": "Grilled Meats", "desc": "Flame-grilled to order", "price": 8000},
        {"name": "Breakf    ast", "desc": "Various breakfast options", "price": 4500, "image": "project6.png"},
    ]},
]


# Give every dish a unique id (used by the order form)
def save_menu(menu):
    with open(MENU_FILE, "w", encoding="utf-8") as f:
        json.dump(menu, f, indent=2, ensure_ascii=False)


def load_menu():
    if not os.path.exists(MENU_FILE):
        menu = copy.deepcopy(DEFAULT_MENU)
        for group in menu:
            for dish in group["dishes"]:
                dish["id"] = uuid.uuid4().hex[:8]
                if dish.get("image") and "/" not in dish["image"]:
                    dish["image"] = "images/" + dish["image"]
        save_menu(menu)
        return menu
    with open(MENU_FILE, encoding="utf-8") as f:
        return json.load(f)


def save_image(file):
    if not file or not file.filename or "." not in file.filename:
        return None
    ext = file.filename.rsplit(".", 1)[-1].lower()
    if ext not in ALLOWED_EXT:
        return None
    filename = uuid.uuid4().hex[:10] + "." + ext
    file.save(os.path.join(UPLOAD_DIR, filename))
    return "uploads/" + filename


def parse_price(text):
    text = text.replace(",", "").strip()
    return int(text) if text.isdigit() and int(text) > 0 else None


def admin_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not session.get("admin"):
            return redirect(url_for("admin"))
        return f(*args, **kwargs)

    return wrapper


SETTINGS_FILE = os.path.join(BASE_DIR, "settings.json")

DEFAULT_SETTINGS = {
    "about": "Blue Savannah Food Court brings Malawian and Indian flavours together under one roof.",
    "hours": "Monday to Sunday, 8:00 AM to 9:00 PM",
    "open_time": "08:00",
    "close_time": "21:00",
    "location": "Mangochi Town",
    "featured": ["Taka Taka Roll", "Wings & Chips", "Pizza", "Burgers", "Colazone"],
    "payment_info": "Airtel Money: 0999 000 000 (Account name)\nTNM Mpamba: 0888 000 000 (Account name)",

}

CONTACTS_FILE = os.path.join(BASE_DIR, "contacts.json")

CONTACT_TYPES = {
    "phone": "Phone",
    "whatsapp": "WhatsApp",
    "email": "Email",
    "link": "Website / Social media",
    "other": "Address / Other",
}

DEFAULT_CONTACTS = [
    {"type": "phone", "label": "Phone", "value": "+265 000 000 000"},
    {"type": "email", "label": "Email", "value": "info@bluesavannahfoodcourt.com"},
    {"type": "other", "label": "Address", "value": "Your address here"},
]

ORDER_FIELDS = ["id", "created", "name", "phone", "service", "address", "items", "total", "status", "lines", "payment", "paid"]
SERVICES = ["Pickup", "Eat in", "Delivery"]
BOOKING_FIELDS = ["id", "created", "name", "phone", "date", "time", "guests", "notes", "status"]
MESSAGE_FIELDS = ["id", "created", "name", "email", "message", "status"]
DB_FILE = os.path.join(BASE_DIR, "foodcourt.db")
MIGRATION_FLAG = os.path.join(BASE_DIR, "csv_migrated.flag")
TABLES = {"orders": ORDER_FIELDS, "bookings": BOOKING_FIELDS, "messages": MESSAGE_FIELDS}

SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
    id TEXT PRIMARY KEY, created TEXT, name TEXT, phone TEXT, service TEXT, address TEXT,
    items TEXT, total INTEGER DEFAULT 0, status TEXT DEFAULT 'new', lines TEXT,
    payment TEXT, paid TEXT
);
CREATE TABLE IF NOT EXISTS bookings (
    id TEXT PRIMARY KEY, created TEXT, name TEXT, phone TEXT, date TEXT, time TEXT,
    guests TEXT, notes TEXT, status TEXT DEFAULT 'new'
);
CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY, created TEXT, name TEXT, email TEXT, message TEXT,
    status TEXT DEFAULT 'new'
);
"""

RATE_FILE = os.path.join(BASE_DIR, "rate_limits.json")
RATE_LIMITS = {"order": (30, 3600), "booking": (15, 3600), "contact": (10, 3600)}  # (max, seconds)
ORDER_FIELDS = ["id", "created", "name", "phone", "service", "address", "items", "total", "status", "lines", "payment",
                "paid"]
PAYMENT_METHODS = ["Cash", "Mobile money"]


# ---------- HELPERS ----------

def read_csv(filename):
    if not os.path.exists(filename):
        return []
    with open(filename, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def db_run(sql, params=(), fetch=False):
    conn = sqlite3.connect(DB_FILE, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        cur = conn.execute(sql, params)
        data = [dict(r) for r in cur.fetchall()] if fetch else None
        conn.commit()
        return data
    finally:
        conn.close()


def check_table(table):
    if table not in TABLES:
        raise ValueError("unknown table")


def get_rows(table):
    check_table(table)
    return db_run(f"SELECT * FROM {table} ORDER BY rowid", fetch=True)


def get_row(table, row_id):
    check_table(table)
    rows = db_run(f"SELECT * FROM {table} WHERE id = ?", (row_id,), fetch=True)
    return rows[0] if rows else None


def insert_row(table, data):
    check_table(table)
    fields = TABLES[table]
    values = ["" if data.get(f) is None else data.get(f) for f in fields]
    marks = ", ".join("?" for _ in fields)
    db_run(f"INSERT INTO {table} ({', '.join(fields)}) VALUES ({marks})", values)


def update_row(table, row_id, **changes):
    check_table(table)
    fields = [f for f in changes if f in TABLES[table]]
    if not fields:
        return
    sets = ", ".join(f"{f} = ?" for f in fields)
    db_run(f"UPDATE {table} SET {sets} WHERE id = ?",
           [changes[f] for f in fields] + [row_id])


def delete_row(table, row_id):
    check_table(table)
    db_run(f"DELETE FROM {table} WHERE id = ?", (row_id,))


def init_db():
    conn = sqlite3.connect(DB_FILE)
    conn.executescript(SCHEMA)
    conn.commit()
    conn.close()


def migrate_csv_once():
    if os.path.exists(MIGRATION_FLAG):
        return
    for table, filename in (("orders", ORDERS_FILE),
                            ("bookings", BOOKINGS_FILE),
                            ("messages", MESSAGES_FILE)):
        for row in read_csv(filename):
            row = dict(row)
            row["id"] = row.get("id") or uuid.uuid4().hex[:8]
            row["status"] = row.get("status") or "new"
            if table == "orders":
                row["total"] = to_int(row.get("total"))
            if get_row(table, row["id"]) is None:
                insert_row(table, row)
    with open(MIGRATION_FLAG, "w", encoding="utf-8") as f:
        f.write("done")


def save_orders(rows):
    with open(ORDERS_FILE, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=ORDER_FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def order_progress(order):
    service = order.get("service") or "Pickup"
    keys = ["new", "preparing", "ready"]
    if service == "Delivery":
        keys.append("on_the_way")
    keys.append("served")

    labels = {
        "new": "Order received",
        "preparing": "Being prepared",
        "ready": "Ready",
        "on_the_way": "Out for delivery",
        "served": "Delivered" if service == "Delivery" else "Completed",
    }

    status = order.get("status") or "new"
    current = keys.index(status) if status in keys else 0

    steps = []
    for i, key in enumerate(keys):
        state = "done" if i < current else "current" if i == current else "todo"
        steps.append({"key": key, "label": labels[key], "state": state})
    return steps


app.jinja_env.globals["order_progress"] = order_progress


@app.context_processor
def inject_globals():
    return {"whatsapp": business_whatsapp(), "shop": shop_status()}


def save_contacts(contacts):
    with open(CONTACTS_FILE, "w", encoding="utf-8") as f:
        json.dump(contacts, f, indent=2, ensure_ascii=False)


def load_contacts():
    if not os.path.exists(CONTACTS_FILE):
        contacts = copy.deepcopy(DEFAULT_CONTACTS)
        for c in contacts:
            c["id"] = uuid.uuid4().hex[:8]
        save_contacts(contacts)
        return contacts
    with open(CONTACTS_FILE, encoding="utf-8") as f:
        return json.load(f)


def whatsapp_digits(value):
    digits = "".join(ch for ch in value if ch.isdigit())
    if digits.startswith("0"):
        digits = "265" + digits[1:]  # Malawi country code
    return digits


def contact_link(c):
    value = c["value"].strip()
    kind = c["type"]
    if kind == "phone":
        return "tel:" + "".join(ch for ch in value if ch.isdigit() or ch == "+")
    if kind == "whatsapp":
        return "https://wa.me/" + whatsapp_digits(value)
    if kind == "email":
        return "mailto:" + value
    if kind == "link":
        return value if value.startswith(("http://", "https://")) else "https://" + value
    return None


app.jinja_env.globals["contact_link"] = contact_link


def get_password_hash():
    if os.path.exists(ADMIN_FILE):
        with open(ADMIN_FILE, encoding="utf-8") as f:
            return json.load(f).get("password_hash")
    return None


def check_admin_password(password):
    stored = get_password_hash()
    if stored:
        return check_password_hash(stored, password)
    if not ADMIN_PASSWORD:
        return False
    return hmac.compare_digest(password.encode(), ADMIN_PASSWORD.encode())


def set_admin_password(new_password):
    with open(ADMIN_FILE, "w", encoding="utf-8") as f:
        json.dump({"password_hash": generate_password_hash(new_password)}, f)


def load_attempts():
    if os.path.exists(LOGIN_FILE):
        try:
            with open(LOGIN_FILE, encoding="utf-8") as f:
                return json.load(f)
        except ValueError:
            return {}
    return {}


def save_attempts(data):
    with open(LOGIN_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f)


def locked_minutes(ip):
    until = load_attempts().get(ip, {}).get("locked_until", 0)
    remaining = until - time.time()
    return int(remaining // 60) + 1 if remaining > 0 else 0


def record_failure(ip):
    now = time.time()
    window = LOCK_MINUTES * 60
    data = {k: v for k, v in load_attempts().items() if now - v["first"] <= window}

    entry = data.get(ip, {"count": 0, "first": now})
    entry["count"] += 1
    if entry["count"] >= MAX_ATTEMPTS:
        entry["locked_until"] = now + window

    data[ip] = entry
    save_attempts(data)
    return entry["count"]


def clear_failures(ip):
    data = load_attempts()
    if ip in data:
        del data[ip]
        save_attempts(data)


def save_settings(settings):
    with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
        json.dump(settings, f, indent=2, ensure_ascii=False)


def load_settings():
    settings = copy.deepcopy(DEFAULT_SETTINGS)
    if os.path.exists(SETTINGS_FILE):
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            settings.update(json.load(f))
    return settings


def admin_required_json(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not session.get("admin"):
            return {"error": "login"}, 401
        return f(*args, **kwargs)

    return wrapper


def save_rows(filename, fields, rows):
    with open(filename, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def load_rows(filename, fields):
    rows = read_csv(filename)
    changed = False
    for r in rows:
        if not r.get("id"):
            r["id"] = uuid.uuid4().hex[:8]
            changed = True
        if not r.get("status"):
            r["status"] = "new"
            changed = True
    if changed:
        save_rows(filename, fields, rows)
    return rows


def update_rows(filename, fields, row_id, action, status_map):
    rows = load_rows(filename, fields)
    if action == "delete":
        rows = [r for r in rows if r["id"] != row_id]
    elif action in status_map:
        for r in rows:
            if r["id"] == row_id:
                r["status"] = status_map[action]
    save_rows(filename, fields, rows)


def wa_link(phone, text):
    digits = whatsapp_digits(phone or "")
    return f"https://wa.me/{digits}?text={quote(text)}" if digits else None


app.jinja_env.globals["wa_link"] = wa_link

serializer = URLSafeSerializer(app.secret_key, salt="form-token")
app.jinja_env.globals["form_token"] = lambda: serializer.dumps(int(time.time()))


def client_ip():
    forwarded = request.headers.get("X-Forwarded-For", "")
    if forwarded:
        return forwarded.split(",")[-1].strip()  # last entry is added by the host's own proxy
    return request.remote_addr or "unknown"


def looks_like_spam():
    if request.form.get("company_site"):  # the hidden trap box
        return True
    try:
        opened = serializer.loads(request.form.get("form_token", ""))
    except BadSignature:
        return True
    return time.time() - opened < 3  # submitted too fast


def rate_limited(kind):
    now = time.time()
    max_hits, window = RATE_LIMITS[kind]
    key = f"{kind}:{client_ip()}"

    data = {}
    if os.path.exists(RATE_FILE):
        try:
            with open(RATE_FILE, encoding="utf-8") as f:
                data = json.load(f)
        except ValueError:
            data = {}

    data = {k: [t for t in v if now - t < 3600] for k, v in data.items()}
    data = {k: v for k, v in data.items() if v}

    hits = [t for t in data.get(key, []) if now - t < window]
    if len(hits) >= max_hits:
        return True

    hits.append(now)
    data[key] = hits
    with open(RATE_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f)
    return False


def spam_problem(kind):
    if looks_like_spam():
        return "We couldn't send that. Please reload the page and try again."
    if rate_limited(kind):
        return "Too many submissions from your connection. Please try again later."
    return None


def to_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def order_items(order):
    """List of (dish name, quantity) for one order."""
    try:
        lines = json.loads(order.get("lines") or "[]")
    except ValueError:
        lines = []
    if lines:
        return [(l["name"], to_int(l.get("qty"))) for l in lines]

    # older orders only have text like "2 x Pizza; 1 x Burger"
    result = []
    for part in (order.get("items") or "").split("; "):
        if " x " in part:
            qty, name = part.split(" x ", 1)
            if qty.isdigit():
                result.append((name, int(qty)))
    return result


def sales_summary(orders, day):
    todays = [o for o in orders if (o.get("created") or "").startswith(day)]

    counts = {}
    for o in todays:
        for name, qty in order_items(o):
            counts[name] = counts.get(name, 0) + qty

    by_service = {}
    for o in todays:
        service = o.get("service") or "Pickup"
        by_service[service] = by_service.get(service, 0) + 1

    return {
        "count": len(todays),
        "total": sum(to_int(o.get("total")) for o in todays),
        "top": sorted(counts.items(), key=lambda x: x[1], reverse=True)[:5],
        "by_service": by_service,
        "paid_total": sum(to_int(o.get("total")) for o in todays if o.get("paid") == "yes"),
    }


def daily_totals(orders, days=7):
    now = datetime.now(CAT)
    rows = []
    for i in range(days):
        day = (now - timedelta(days=i)).strftime("%Y-%m-%d")
        day_orders = [o for o in orders if (o.get("created") or "").startswith(day)]
        rows.append({
            "day": day,
            "count": len(day_orders),
            "total": sum(to_int(o.get("total")) for o in day_orders),
        })
    return rows


def business_whatsapp():
    for c in load_contacts():
        if c["type"] == "whatsapp" and whatsapp_digits(c["value"]):
            return whatsapp_digits(c["value"])
    return WHATSAPP_NUMBER


def parse_time(text):
    try:
        hour, minute = text.split(":")
        return int(hour) * 60 + int(minute)
    except (ValueError, AttributeError):
        return None


def format_time(text):
    minutes = parse_time(text)
    if minutes is None:
        return text
    hour, minute = divmod(minutes, 60)
    suffix = "AM" if hour < 12 else "PM"
    return f"{hour % 12 or 12}:{minute:02d} {suffix}"


def shop_status():
    settings = load_settings()
    opens = parse_time(settings.get("open_time"))
    closes = parse_time(settings.get("close_time"))
    if opens is None or closes is None:
        return {"known": False, "open": True}

    now = datetime.now(CAT)
    current = now.hour * 60 + now.minute
    if opens <= closes:
        is_open = opens <= current < closes
    else:  # closes after midnight
        is_open = current >= opens or current < closes

    return {
        "known": True,
        "open": is_open,
        "opens_text": format_time(settings["open_time"]),
        "closes_text": format_time(settings["close_time"]),
    }


# ---------- PUBLIC PAGES ----------

@app.route("/")
def home():
    featured = load_settings()["featured"]
    return render_template("home.html", featured=featured)


@app.route("/details")
def details():
    return render_template("details.html", menu=load_menu(), info=load_settings())


@app.route("/booking", methods=["GET", "POST"])
def booking():
    message = None
    error = None

    if request.method == "POST":
        problem = spam_problem("booking")
        if problem:
            return render_template("booking.html", message=None, error=problem)

        name = request.form.get("name", "").strip()[:80]
        phone = request.form.get("phone", "").strip()[:30]
        date = request.form.get("date", "")
        time = request.form.get("time", "")
        guests = request.form.get("guests", "")
        notes = request.form.get("notes", "").strip()[:300]

        if not name or not phone or not date or not time or not guests:
            error = "Please fill in all required fields."
        elif not guests.isdigit() or not (1 <= int(guests) <= 30):
            error = "Number of guests must be between 1 and 30."
        else:
            insert_row("bookings", {
                "id": uuid.uuid4().hex[:8],
                "created": datetime.now(CAT).strftime("%Y-%m-%d %H:%M"),
                "name": name,
                "phone": phone,
                "date": date,
                "time": time,
                "guests": guests,
                "notes": notes,
                "status": "new",
            })
            message = (f"Thank you {name}! We received your booking request for {guests} "
                       f"on {date} at {time}. We will confirm it with you soon.")

    return render_template("booking.html", message=message, error=error)


@app.route("/order", methods=["GET", "POST"])
def order():
    message = None
    error = None
    order_id = None
    wa_order_link = None
    pay_info = None
    menu = load_menu()

    if request.method == "POST":
        problem = spam_problem("order")
        if problem:
            return render_template("order.html", menu=menu, message=None, error=problem, order_id=None)

        name = request.form.get("name", "").strip()[:80]
        phone = request.form.get("phone", "").strip()[:30]
        service = request.form.get("service", "Pickup")
        address = request.form.get("address", "").strip()[:120]
        if service not in SERVICES:
            service = "Pickup"
        payment = request.form.get("payment", "Cash")
        if payment not in PAYMENT_METHODS:
            payment = "Cash"

        chosen = []
        lines = []
        total = 0
        for group in menu:
            for dish in group["dishes"]:
                if not dish.get("available", True):
                    continue
                qty_text = request.form.get(f"qty_{dish['id']}", "0")
                qty = int(qty_text) if qty_text.isdigit() else 0
                if 0 < qty <= 20:
                    chosen.append(f"{qty} x {dish['name']}")
                    lines.append({"name": dish["name"], "qty": qty, "price": dish["price"]})
                    total += qty * dish["price"]

        if not name or not phone:
            error = "Please enter your name and phone number."
        elif service == "Delivery" and not address:
            error = "Please enter your delivery address."
        elif not chosen:
            error = "Please select at least one item."
        else:
            order_id = uuid.uuid4().hex[:8]
            insert_row("orders", {
                "id": order_id,
                "created": datetime.now(CAT).strftime("%Y-%m-%d %H:%M"),
                "name": name,
                "phone": phone,
                "service": service,
                "address": address if service == "Delivery" else "",
                "items": "; ".join(chosen),
                "total": total,
                "status": "new",
                "lines": json.dumps(lines),
                "payment": payment,
                "paid": "",
            })
            message = f"Thank you {name}! Order received. Total: MK {total:,}. Your order code is {order_id}."

            summary_text = (
                    f"New order {order_id}\n"
                    f"Name: {name}\n"
                    f"Phone: {phone}\n"
                    f"Service: {service}\n"
                    f"Payment: {payment}\n"
                    + (f"Address: {address}\n" if service == "Delivery" else "")
                    + "\n".join(chosen)
                    + f"\nTotal: MK {total:,}"
            )
            wa_order_link = f"https://wa.me/{business_whatsapp()}?text={quote(summary_text)}"
            pay_info = load_settings().get("payment_info", "") if payment == "Mobile money" else None

    return render_template("order.html", menu=menu, message=message, error=error,
                           order_id=order_id, wa_order_link=wa_order_link, pay_info=pay_info)


@app.route("/track", methods=["GET", "POST"])
def track():
    if request.method == "POST":
        code = request.form.get("code", "").strip().lower()
        if code:
            return redirect(url_for("track_order", order_id=code))
    return render_template("track.html", order=None, error=None)


@app.route("/contact", methods=["GET", "POST"])
def contact():
    message = None
    error = None

    if request.method == "POST":
        problem = spam_problem("contact")
        if problem:
            return render_template("contact.html", contacts=load_contacts(), message=None, error=problem)

        name = request.form.get("name", "").strip()[:80]
        email = request.form.get("email", "").strip()[:120]
        text = request.form.get("text", "").strip()[:1000]

        if not name or not text:
            error = "Please enter your name and message."
        else:
            insert_row("messages", {
                "id": uuid.uuid4().hex[:8],
                "created": datetime.now(CAT).strftime("%Y-%m-%d %H:%M"),
                "name": name,
                "email": email,
                "message": text,
                "status": "new",
            })
            message = f"Thank you {name}! We received your message."

    return render_template("contact.html", contacts=load_contacts(), message=message, error=error)


# ---------- ADMIN ----------
@app.route("/admin", methods=["GET", "POST"])
def admin():
    ip = client_ip()

    if request.method == "POST":
        wait = locked_minutes(ip)
        if wait:
            return render_template(
                "admin_login.html",
                error=f"Too many wrong attempts. Try again in about {wait} minute(s).",
            )

        if check_admin_password(request.form.get("password", "")):
            session["admin"] = True
            clear_failures(ip)
        else:
            left = MAX_ATTEMPTS - record_failure(ip)
            if left > 0:
                error = f"Wrong password. {left} attempt(s) left."
            else:
                error = f"Too many wrong attempts. Locked for {LOCK_MINUTES} minutes."
            return render_template("admin_login.html", error=error)

    if not session.get("admin"):
        return render_template("admin_login.html", error=None)

    orders = get_rows("orders")
    bookings = get_rows("bookings")
    messages = get_rows("messages")
    summary = sales_summary(orders, datetime.now(CAT).strftime("%Y-%m-%d"))
    week = daily_totals(orders)

    return render_template(
        "admin.html",
        orders=[o for o in orders if o.get("status") != "served"],
        served=[o for o in orders if o.get("status") == "served"],
        bookings=[b for b in bookings if b["status"] != "archived"],
        bookings_archived=[b for b in bookings if b["status"] == "archived"],
        messages=[m for m in messages if m["status"] != "archived"],
        messages_archived=[m for m in messages if m["status"] == "archived"],
        summary=summary,
        week=week,
    )


@app.route("/admin/order/<order_id>/<action>", methods=["POST"])
def order_action(order_id, action):
    if not session.get("admin"):
        return redirect(url_for("admin"))

    order = get_row("orders", order_id)
    if order is None:
        return redirect(url_for("admin"))

    if action == "delete":
        delete_row("orders", order_id)
    elif action == "serve":
        update_row("orders", order_id, status="served")
    elif action == "restore":
        update_row("orders", order_id, status="new")
    elif action == "paid":
        update_row("orders", order_id, paid="" if order.get("paid") == "yes" else "yes")
    elif action == "status":
        new_status = request.form.get("status", "")
        if new_status in [s["key"] for s in order_progress(order)]:
            update_row("orders", order_id, status=new_status)
    return redirect(url_for("admin"))


@app.route("/admin/booking/<row_id>/<action>", methods=["POST"])
@admin_required
def booking_action(row_id, action):
    statuses = {"confirm": "confirmed", "archive": "archived", "restore": "new"}
    if action == "delete":
        delete_row("bookings", row_id)
    elif action in statuses:
        update_row("bookings", row_id, status=statuses[action])
    return redirect(url_for("admin"))


@app.route("/admin/message/<row_id>/<action>", methods=["POST"])
@admin_required
def message_action(row_id, action):
    statuses = {"read": "read", "archive": "archived", "restore": "new"}
    if action == "delete":
        delete_row("messages", row_id)
    elif action in statuses:
        update_row("messages", row_id, status=statuses[action])
    return redirect(url_for("admin"))


@app.route("/admin/orders/count")
@admin_required_json
def admin_orders_count():
    return {"count": len([o for o in get_rows("orders") if o.get("status") != "served"])}


@app.route("/admin/logout")
def admin_logout():
    session.pop("admin", None)
    return redirect(url_for("home"))


@app.route("/admin/menu")
@admin_required
def admin_menu():
    return render_template("admin_menu.html", menu=load_menu())


@app.route("/admin/menu/add", methods=["POST"])
@admin_required
def admin_menu_add():
    category = request.form.get("category", "").strip()
    name = request.form.get("name", "").strip()
    desc = request.form.get("desc", "").strip()
    price = parse_price(request.form.get("price", ""))

    if not category or not name or price is None:
        flash("Category, name and a valid price are required.")
        return redirect(url_for("admin_menu"))

    upload = request.files.get("image")
    image = save_image(upload)
    if upload and upload.filename and not image:
        flash("Picture must be PNG, JPG or WEBP. Dish added without a picture.")

    menu = load_menu()
    group = next((g for g in menu if g["category"].lower() == category.lower()), None)
    if group is None:
        group = {"category": category, "dishes": []}
        menu.append(group)

    dish = {"id": uuid.uuid4().hex[:8], "name": name, "desc": desc, "price": price}
    if image:
        dish["image"] = image
    group["dishes"].append(dish)
    save_menu(menu)
    flash(f"{name} added.")
    return redirect(url_for("admin_menu"))


@app.route("/admin/menu/<dish_id>/update", methods=["POST"])
@admin_required
def admin_menu_update(dish_id):
    menu = load_menu()
    name = request.form.get("name", "").strip()
    price = parse_price(request.form.get("price", ""))

    for group in menu:
        for dish in group["dishes"]:
            if dish["id"] == dish_id:
                if not name or price is None:
                    flash("Name and a valid price are required.")
                    return redirect(url_for("admin_menu"))
                dish["name"] = name
                dish["desc"] = request.form.get("desc", "").strip()
                dish["price"] = price

                upload = request.files.get("image")
                if upload and upload.filename:
                    image = save_image(upload)
                    if image:
                        dish["image"] = image
                    else:
                        flash("Picture must be PNG, JPG or WEBP. Kept the old picture.")

                save_menu(menu)
                flash(f"{name} updated.")
                return redirect(url_for("admin_menu"))

    return redirect(url_for("admin_menu"))


@app.route("/admin/menu/<dish_id>/delete", methods=["POST"])
@admin_required
def admin_menu_delete(dish_id):
    menu = load_menu()
    for group in menu:
        group["dishes"] = [d for d in group["dishes"] if d["id"] != dish_id]
    menu = [g for g in menu if g["dishes"]]  # drop empty categories
    save_menu(menu)
    flash("Dish deleted.")
    return redirect(url_for("admin_menu"))


@app.route("/admin/contacts")
@admin_required
def admin_contacts():
    return render_template("admin_contacts.html", contacts=load_contacts(), types=CONTACT_TYPES)


@app.route("/admin/contacts/add", methods=["POST"])
@admin_required
def admin_contacts_add():
    ctype = request.form.get("type", "other")
    label = request.form.get("label", "").strip()
    value = request.form.get("value", "").strip()

    if ctype not in CONTACT_TYPES or not label or not value:
        flash("Type, label and value are required.")
        return redirect(url_for("admin_contacts"))

    contacts = load_contacts()
    contacts.append({"id": uuid.uuid4().hex[:8], "type": ctype, "label": label, "value": value})
    save_contacts(contacts)
    flash(f"{label} added.")
    return redirect(url_for("admin_contacts"))


@app.route("/admin/contacts/<contact_id>/update", methods=["POST"])
@admin_required
def admin_contacts_update(contact_id):
    ctype = request.form.get("type", "other")
    label = request.form.get("label", "").strip()
    value = request.form.get("value", "").strip()

    if ctype not in CONTACT_TYPES or not label or not value:
        flash("Type, label and value are required.")
        return redirect(url_for("admin_contacts"))

    contacts = load_contacts()
    for c in contacts:
        if c["id"] == contact_id:
            c["type"], c["label"], c["value"] = ctype, label, value
            save_contacts(contacts)
            flash(f"{label} updated.")
            break
    return redirect(url_for("admin_contacts"))


@app.route("/admin/contacts/<contact_id>/delete", methods=["POST"])
@admin_required
def admin_contacts_delete(contact_id):
    contacts = [c for c in load_contacts() if c["id"] != contact_id]
    save_contacts(contacts)
    flash("Contact deleted.")
    return redirect(url_for("admin_contacts"))


def get_order(order_id):
    return get_row("orders", order_id)


@app.route("/track/<order_id>")
def track_order(order_id):
    order = get_row("orders", order_id.lower())
    if order is None:
        return render_template("track.html", order=None, error="We could not find that order code."), 404
    return render_template("track.html", order=order, error=None)


def receipt_lines(order):
    try:
        lines = json.loads(order.get("lines") or "[]")
    except ValueError:
        lines = []
    if lines:
        return lines
    # older orders were saved without prices
    return [{"name": part, "qty": None, "price": None}
            for part in (order.get("items") or "").split("; ") if part]


@app.route("/admin/order/<order_id>/receipt")
@admin_required
def order_receipt(order_id):
    order = get_order(order_id)
    if order is None:
        abort(404)
    return render_template("receipt.html", order=order, lines=receipt_lines(order))


@app.route("/admin/order/<order_id>/receipt.pdf")
@admin_required
def order_receipt_pdf(order_id):
    order = get_order(order_id)
    if order is None:
        abort(404)
    lines = receipt_lines(order)

    def clean(text):
        return str(text).encode("latin-1", "replace").decode("latin-1")

    def row(text):
        pdf.multi_cell(0, 6, clean(text), new_x="LMARGIN", new_y="NEXT")

    pdf = FPDF(format="A5")
    pdf.add_page()

    logo_path = os.path.join(BASE_DIR, "static", "images", "logo.jpg")
    if os.path.exists(logo_path):
        pdf.image(logo_path, x=56, y=8, w=36)
        pdf.set_y(48)

    pdf.set_font("Helvetica", "B", 16)
    pdf.cell(0, 8, "Blue Savannah Food Court", align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 11)
    pdf.cell(0, 6, "RECEIPT", align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)

    pdf.set_font("Helvetica", "", 10)
    row(f"Order code: {order['id']}")
    row(f"Date: {order.get('created', '')}")
    row(f"Customer: {order['name']}")
    row(f"Phone: {order['phone']}")
    row(f"Service: {order['service']}")
    if order.get("address"):
        row(f"Address: {order['address']}")
    pdf.ln(4)

    pdf.set_font("Helvetica", "B", 10)
    for width, title in ((62, "Item"), (14, "Qty"), (26, "Price"), (26, "Total")):
        pdf.cell(width, 7, title, border=1)
    pdf.ln()

    pdf.set_font("Helvetica", "", 10)
    for line in lines:
        qty, price = line.get("qty"), line.get("price")
        pdf.cell(62, 7, clean(line["name"])[:34], border=1)
        pdf.cell(14, 7, str(qty) if qty else "", border=1)
        pdf.cell(26, 7, f"{price:,}" if price else "", border=1)
        pdf.cell(26, 7, f"{price * qty:,}" if price and qty else "", border=1)
        pdf.ln()

    total = int(order.get("total") or 0)
    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(90, 9, "TOTAL", align="R")
    pdf.cell(38, 9, f"MK {total:,}", align="R")
    pdf.ln(14)

    pdf.set_font("Helvetica", "I", 9)
    pdf.cell(0, 5, "Thank you for choosing Blue Savannah Food Court", align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 5, "Made to make it for you", align="C", new_x="LMARGIN", new_y="NEXT")

    return Response(
        bytes(pdf.output()),
        mimetype="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=receipt-{order['id']}.pdf"},
    )


@app.route("/admin/password", methods=["GET", "POST"])
@admin_required
def admin_password():
    message = None
    error = None

    if request.method == "POST":
        current = request.form.get("current", "")
        new_password = request.form.get("new", "")
        confirm = request.form.get("confirm", "")

        if not check_admin_password(current):
            error = "Current password is wrong."
        elif len(new_password) < 8:
            error = "New password must be at least 8 characters."
        elif new_password != confirm:
            error = "New passwords do not match."
        elif new_password == current:
            error = "New password must be different from the current one."
        else:
            set_admin_password(new_password)
            message = "Password changed successfully."

    return render_template("admin_password.html", message=message, error=error)


@app.route("/admin/settings", methods=["GET", "POST"])
@admin_required
def admin_settings():
    message = None
    settings = load_settings()

    if request.method == "POST":
        settings["about"] = request.form.get("about", "").strip()
        settings["hours"] = request.form.get("hours", "").strip()
        settings["open_time"] = request.form.get("open_time", "").strip()
        settings["close_time"] = request.form.get("close_time", "").strip()
        settings["location"] = request.form.get("location", "").strip()
        featured_text = request.form.get("featured", "")
        settings["featured"] = [line.strip() for line in featured_text.splitlines() if line.strip()]
        settings["payment_info"] = request.form.get("payment_info", "").strip()
        save_settings(settings)
        message = "Details saved."

    return render_template("admin_settings.html", settings=settings, message=message)


def db_snapshot_bytes():
    tmp_path = os.path.join(BASE_DIR, "snapshot_tmp.db")
    src = sqlite3.connect(DB_FILE)
    dst = sqlite3.connect(tmp_path)
    src.backup(dst)
    dst.close()
    src.close()
    with open(tmp_path, "rb") as f:
        data = f.read()
    os.remove(tmp_path)
    return data


def rows_to_csv(table):
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=TABLES[table])
    writer.writeheader()
    writer.writerows(get_rows(table))
    return out.getvalue()


@app.route("/admin/backup")
@admin_required
def admin_backup():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("foodcourt.db", db_snapshot_bytes())
        for table in TABLES:
            zf.writestr(f"{table}.csv", rows_to_csv(table))

        for path in (MENU_FILE, CONTACTS_FILE, SETTINGS_FILE):
            if os.path.exists(path):
                zf.write(path, os.path.basename(path))

        if os.path.isdir(UPLOAD_DIR):
            for name in os.listdir(UPLOAD_DIR):
                full = os.path.join(UPLOAD_DIR, name)
                if os.path.isfile(full):
                    zf.write(full, os.path.join("uploads", name))

    stamp = datetime.now(CAT).strftime("%Y-%m-%d_%H%M")
    return Response(
        buffer.getvalue(),
        mimetype="application/zip",
        headers={"Content-Disposition": f"attachment; filename=blue-savannah-backup-{stamp}.zip"},
    )


@app.route("/admin/menu/<dish_id>/toggle", methods=["POST"])
@admin_required
def admin_menu_toggle(dish_id):
    menu = load_menu()
    for group in menu:
        for dish in group["dishes"]:
            if dish["id"] == dish_id:
                dish["available"] = not dish.get("available", True)
                save_menu(menu)
                state = "available" if dish["available"] else "sold out"
                flash(f"{dish['name']} marked {state}.")
                return redirect(url_for("admin_menu"))
    return redirect(url_for("admin_menu"))


init_db()
migrate_csv_once()

if __name__ == "__main__":
    app.run(debug=True)
