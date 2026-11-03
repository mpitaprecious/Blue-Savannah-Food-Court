import copy
import json
import csv
import os
import uuid
from functools import wraps
from datetime import datetime
from unittest.mock import DEFAULT

from flask import Flask, render_template, request, session, redirect, url_for, flash

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev-only-key")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD")
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024 # MAX UPLOAD 8MB

WHATSAPP_NUMBER = "265999676213"   # your real number, international format
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
BOOKINGS_FILE =os.path.join(BASE_DIR, "bookings.csv")
ORDERS_FILE =os.path.join(BASE_DIR, "orders.csv")
MESSAGES_FILE =os.path.join(BASE_DIR,  "messages.csv")

MENU_FILE = os.path.join(BASE_DIR, "menu.json")
UPLOAD_DIR = os.path.join(BASE_DIR, "static", "uploads")
ALLOWED_EXT = {"png", "jpn", "jpeg", "webp"}
os.makedirs(UPLOAD_DIR, exist_ok=True)


# ---------- DATA ----------

# Paste your own MENU block here (with your "image" file names)
DEFAULT_MENU = [
    {"category": "Burgers & Rolls", "dishes": [
        {"name": "Burger with Chips", "desc": "Juicy burger served with chips", "price": 5500, "image": "project2.png" },
        {"name": "Takataka Roll", "desc": "Rolled and filled, a local favourite", "price": 3500,  "image": "project1.png"},
    ]},
    {"category": "Chicken & Chips", "dishes": [
        {"name": "Chicken & Chips", "desc": "Freshly prepared chicken paired with potato chips", "price": 6500,  "image": "project3.png"},
    ]},
    {"category": "Pizza", "dishes": [
        {"name": "Pizza", "desc": "Hot pizza options", "price": 9000,  "image": "project2.png"},
    ]},
    {"category": "Local & Traditional Dishes", "dishes": [
        {"name": "Nsima", "desc": "Traditional Malawian meal", "price": 4000},
        {"name": "Chambo Fish", "desc": "Traditional Malawian meal with chambo", "price": 7000},
    ]},
    {"category": "Specialty / Main Meals", "dishes": [
        {"name": "Colazone Meals", "desc": "Our signature main meals", "price": 16000,  "image": "project5.png"},
        {"name": "Grilled Meats", "desc": "Flame-grilled to order", "price": 8000},
        {"name": "Breakf    ast", "desc": "Various breakfast options", "price": 4500,  "image": "project6.png"},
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


INFO = {
    "hours": "Monday to Sunday, 8:00 AM to 9:00 PM",
    "location": "Mangochi Town",
    "about": "Blue Savannah Food Court brings Malawian and Indian flavours together under one roof.",
}

CONTACT = {
    "phone": "+265 000 000 000",
    "email": "info@bluesavannahfoodcourt.com",
    "address": "Your address here",
}

ORDER_FIELDS = ["id", "created", "name", "phone", "service", "address", "items", "total", "status"]
SERVICES = ["Pickup", "Eat in", "Delivery"]


# ---------- HELPERS ----------

def read_csv(filename):
    if not os.path.exists(filename):
        return []
    with open(filename, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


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
    return {"whatsapp": WHATSAPP_NUMBER}


# ---------- PUBLIC PAGES ----------

@app.route("/")
def home():
    featured = ["Taka Taka Roll", "Wings & Chips", "Pizza", "Burgers", "Cola Zone"]
    return render_template("home.html", featured=featured)


@app.route("/details")
def details():
    return render_template("details.html", menu=load_menu(), info=INFO)


@app.route("/booking", methods=["GET", "POST"])
def booking():
    message = None
    error = None

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        phone = request.form.get("phone", "").strip()
        date = request.form.get("date", "")
        time = request.form.get("time", "")
        guests = request.form.get("guests", "")
        notes = request.form.get("notes", "").strip()

        if not name or not phone or not date or not time or not guests:
            error = "Please fill in all required fields."
        elif not guests.isdigit() or not (1 <= int(guests) <= 30):
            error = "Number of guests must be between 1 and 30."
        else:
            file_exists = os.path.exists(BOOKINGS_FILE)
            with open(BOOKINGS_FILE, "a", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                if not file_exists:
                    writer.writerow(["name", "phone", "date", "time", "guests", "notes"])
                writer.writerow([name, phone, date, time, guests, notes])
            message = f"Thank you {name}! Your table for {guests} on {date} at {time} is booked."

    return render_template("booking.html", message=message, error=error)


@app.route("/order", methods=["GET", "POST"])
def order():
    message = None
    error = None
    order_id = None
    menu = load_menu()

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        phone = request.form.get("phone", "").strip()
        service = request.form.get("service", "Pickup")
        address = request.form.get("address", "").strip()
        if service not in SERVICES:
            service = "Pickup"

        chosen = []
        total = 0
        for group in menu:
            for dish in group["dishes"]:
                qty_text = request.form.get(f"qty_{dish['id']}", "0")
                qty = int(qty_text) if qty_text.isdigit() else 0
                if 0 < qty <= 20:
                    chosen.append(f"{qty} x {dish['name']}")
                    total += qty * dish["price"]

        if not name or not phone:
            error = "Please enter your name and phone number."
        elif service == "Delivery" and not address:
            error = "Please enter your delivery address."
        elif not chosen:
            error = "Please select at least one item."
        else:
            order_id = uuid.uuid4().hex[:8]
            rows = read_csv(ORDERS_FILE)
            rows.append({
                "id": order_id,
                "created": datetime.now().strftime("%Y-%m-%d %H:%M"),
                "name": name,
                "phone": phone,
                "service": service,
                "address": address if service == "Delivery" else "",
                "items": "; ".join(chosen),
                "total": total,
                "status": "new",
            })
            save_orders(rows)
            message = f"Thank you {name}! Order received. Total: MK {total:,}. Your order code is {order_id}."

    return render_template("order.html", menu=menu, message=message, error=error, order_id=order_id)


@app.route("/track", methods=["GET", "POST"])
def track():
    if request.method == "POST":
        code = request.form.get("code", "").strip().lower()
        if code:
            return redirect(url_for("track_order", order_id=code))
    return render_template("track.html", order=None, error=None)


@app.route("/track/<order_id>")
def track_order(order_id):
    order = next((o for o in read_csv(ORDERS_FILE) if o["id"] == order_id.lower()), None)
    if order is None:
        return render_template("track.html", order=None, error="We could not find that order code."), 404
    return render_template("track.html", order=order, error=None)


@app.route("/contact", methods=["GET", "POST"])
def contact():
    message = None
    error = None

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip()
        text = request.form.get("text", "").strip()

        if not name or not text:
            error = "Please enter your name and message."
        else:
            file_exists = os.path.exists(MESSAGES_FILE)
            with open(MESSAGES_FILE, "a", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                if not file_exists:
                    writer.writerow(["name", "email", "message"])
                writer.writerow([name, email, text])
            message = f"Thank you {name}! We received your message."

    return render_template("contact.html", info=CONTACT, message=message, error=error)


# ---------- ADMIN ----------

@app.route("/admin", methods=["GET", "POST"])
def admin():
    if request.method == "POST":
        if ADMIN_PASSWORD and request.form.get("password") == ADMIN_PASSWORD:
            session["admin"] = True
        else:
            return render_template("admin_login.html", error="Wrong password.")

    if not session.get("admin"):
        return render_template("admin_login.html", error=None)

    orders = read_csv(ORDERS_FILE)
    return render_template(
        "admin.html",
        bookings=read_csv(BOOKINGS_FILE),
        orders=[o for o in orders if o.get("status") != "served"],
        served=[o for o in orders if o.get("status") == "served"],
        messages=read_csv(MESSAGES_FILE),
    )


@app.route("/admin/order/<order_id>/<action>", methods=["POST"])
def order_action(order_id, action):
    if not session.get("admin"):
        return redirect(url_for("admin"))

    rows = read_csv(ORDERS_FILE)
    if action == "delete":
        rows = [r for r in rows if r["id"] != order_id]
    else:
        for r in rows:
            if r["id"] == order_id:
                if action == "serve":
                    r["status"] = "served"
                elif action == "restore":
                    r["status"] = "new"
                elif action == "status":
                    new_status = request.form.get("status", "")
                    if new_status in [s["key"] for s in order_progress(r)]:
                        r["status"] = new_status
    save_orders(rows)
    return redirect(url_for("admin"))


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
    menu = [g for g in menu if g["dishes"]]   # drop empty categories
    save_menu(menu)
    flash("Dish deleted.")
    return redirect(url_for("admin_menu"))



if __name__ == "__main__":
    app.run(debug=True)
