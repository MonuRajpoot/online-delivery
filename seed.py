"""Sample data for local development.

    python seed.py          # drop everything, recreate tables and load SAMPLE data
    (app.py also seeds automatically on first run when the database is empty)

All customers, orders, expenses, suppliers and pincodes below are SAMPLE /
FICTIONAL business data for demonstration only.
"""
import json
import os
import random
from datetime import datetime, timedelta
from decimal import Decimal

from extensions import db
from models import (Address, Coupon, CouponRedemption, DailySpecial, DeliveryAssignment, DeliveryZone, Expense,
                    FavouriteMeal, FavouriteMealItem, FoodCategory, FoodItem, InventoryItem, MealPackage,
                    MealPackageItem, Notification, Order, OrderItem, OrderStatusLog, Payment, PortionOption,
                    RecipeIngredient, Review, StockMovement, Subscription, SubscriptionMeal, SubscriptionPlan, User)
from utils import now_ist, slugify, today_ist

D = Decimal
BASE_DIR = os.path.abspath(os.path.dirname(__file__))
IMG_DIR = os.path.join(BASE_DIR, "static", "images", "food")

DEMO_ACCOUNTS = [
    # role, name, email, password, phone
    ("admin", "Demo Admin", "admin@tiffin.local", "Admin@123", "9810000001"),
    ("kitchen", "Demo Kitchen Staff", "kitchen@tiffin.local", "Kitchen@123", "9810000002"),
    ("customer", "Demo Customer", "customer@tiffin.local", "Customer@123", "9810000003"),
]
DEMO_EMAILS = {a[2] for a in DEMO_ACCOUNTS}

PALETTE = {
    "roti": ("#F9D48B", "#E8913A"), "dal": ("#FFE08A", "#F2A541"), "sabzi": ("#B8E0A0", "#4E9F5A"),
    "rice": ("#FFF3CF", "#EDBB4F"), "extras": ("#FFC6B8", "#E5806B"), "beverages": ("#CFE8FF", "#6FA8DC"),
    "package": ("#FFC48C", "#EF6A2C"), "special": ("#F8B195", "#C8553D"),
}


def food_svg(emoji, c1, c2):
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 300" role="img">
<defs>
<linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{c1}"/><stop offset="1" stop-color="{c2}"/></linearGradient>
<radialGradient id="p" cx=".5" cy=".45" r=".55"><stop offset="0" stop-color="#ffffff"/><stop offset=".8" stop-color="#fbf7f0"/><stop offset="1" stop-color="#ece3d6"/></radialGradient>
</defs>
<rect width="400" height="300" fill="url(#g)"/>
<circle cx="40" cy="30" r="80" fill="#fff" opacity=".10"/><circle cx="370" cy="270" r="100" fill="#fff" opacity=".10"/>
<circle cx="345" cy="45" r="10" fill="#fff" opacity=".35"/><circle cx="60" cy="250" r="7" fill="#fff" opacity=".35"/>
<ellipse cx="200" cy="168" rx="110" ry="104" fill="#000" opacity=".13"/>
<circle cx="200" cy="152" r="104" fill="url(#p)"/>
<circle cx="200" cy="152" r="84" fill="none" stroke="{c2}" stroke-opacity=".28" stroke-width="3"/>
<text x="200" y="186" font-size="98" text-anchor="middle" font-family="Segoe UI Emoji, Apple Color Emoji, Noto Color Emoji, sans-serif">{emoji}</text>
</svg>"""


def write_image(slug, emoji, palette_key):
    os.makedirs(IMG_DIR, exist_ok=True)
    c1, c2 = PALETTE[palette_key]
    with open(os.path.join(IMG_DIR, f"{slug}.svg"), "w", encoding="utf-8") as f:
        f.write(food_svg(emoji, c1, c2))
    return f"images/food/{slug}.svg"


CATEGORIES = [
    # slug, name, icon, description, show_in_builder
    ("roti", "Roti", "fa-bread-slice", "Fresh tawa rotis and parathas", True),
    ("dal", "Dal", "fa-bowl-food", "Slow-cooked homestyle dals", True),
    ("sabzi", "Sabzi", "fa-carrot", "Seasonal home-style vegetables", True),
    ("rice", "Rice", "fa-bowl-rice", "Steamed and flavoured rice", True),
    ("extras", "Extras", "fa-plus", "Salad, raita, papad and sweets", True),
    ("beverages", "Beverages", "fa-glass-water", "Chaas, lassi and coolers", True),
]

INVENTORY = [
    # name, unit, final stock, min level, price per unit, supplier
    ("Wheat flour (atta)", "kg", D("28"), D("10"), D("38"), "Sharma Flour Mill (sample)"),
    ("Basmati rice", "kg", D("22"), D("8"), D("78"), "Gurugram Grain Traders (sample)"),
    ("Toor dal", "kg", D("9"), D("4"), D("145"), "Gurugram Grain Traders (sample)"),
    ("Urad dal (whole)", "kg", D("5"), D("2"), D("135"), "Gurugram Grain Traders (sample)"),
    ("Besan", "kg", D("4"), D("1.5"), D("95"), "Gurugram Grain Traders (sample)"),
    ("Potatoes", "kg", D("16"), D("5"), D("28"), "Sector 14 Mandi (sample)"),
    ("Onion", "kg", D("12"), D("5"), D("35"), "Sector 14 Mandi (sample)"),
    ("Tomato", "kg", D("3.5"), D("4"), D("40"), "Sector 14 Mandi (sample)"),
    ("Mixed vegetables", "kg", D("8"), D("3"), D("55"), "Sector 14 Mandi (sample)"),
    ("Bhindi (okra)", "kg", D("4"), D("2"), D("60"), "Sector 14 Mandi (sample)"),
    ("Cauliflower", "kg", D("5"), D("2"), D("40"), "Sector 14 Mandi (sample)"),
    ("Paneer", "kg", D("1.4"), D("2"), D("380"), "Haryana Dairy Co. (sample)"),
    ("Curd", "kg", D("6"), D("3"), D("70"), "Haryana Dairy Co. (sample)"),
    ("Butter", "kg", D("2"), D("1"), D("520"), "Haryana Dairy Co. (sample)"),
    ("Cooking oil", "litre", D("11"), D("4"), D("150"), "Wholesale Oils (sample)"),
    ("Spices (mixed)", "kg", D("2.5"), D("1"), D("450"), "Khari Baoli Spices (sample)"),
    ("Sugar", "kg", D("6"), D("2"), D("45"), "Gurugram Grain Traders (sample)"),
    ("Milk", "litre", D("10"), D("5"), D("62"), "Haryana Dairy Co. (sample)"),
    ("Lemons", "piece", D("60"), D("20"), D("4"), "Sector 14 Mandi (sample)"),
    ("Cucumber & salad veg", "kg", D("5"), D("2"), D("40"), "Sector 14 Mandi (sample)"),
]

# category, name, price(Regular), portion_size, has_portions, prep, packaging, prep_cost, emoji, desc, recipe
ITEMS = [
    ("roti", "Plain Roti", 5, "1 phulka", False, 5, "0.5", "0.5", "🫓", "Soft whole-wheat phulka straight off the tawa.",
     {"Wheat flour (atta)": "0.035", "Cooking oil": "0.001"}),
    ("roti", "Butter Roti", 7, "1 roti", False, 5, "0.5", "0.5", "🫓", "Tawa roti brushed with fresh butter.",
     {"Wheat flour (atta)": "0.035", "Butter": "0.004"}),
    ("roti", "Missi Roti", 10, "1 roti", False, 8, "0.5", "1", "🫓", "Punjabi-style besan & atta roti with spices.",
     {"Wheat flour (atta)": "0.025", "Besan": "0.020", "Spices (mixed)": "0.002", "Cooking oil": "0.003"}),
    ("roti", "Paratha", 15, "1 large paratha", False, 10, "0.5", "1.5", "🫓", "Flaky layered lachha paratha.",
     {"Wheat flour (atta)": "0.060", "Cooking oil": "0.010"}),
    ("dal", "Yellow Dal", 20, "150 ml bowl", True, 10, "2", "2", "🍲", "Comforting moong-toor dal, lightly spiced.",
     {"Toor dal": "0.040", "Onion": "0.010", "Tomato": "0.010", "Cooking oil": "0.004", "Spices (mixed)": "0.002"}),
    ("dal", "Dal Tadka", 25, "150 ml bowl", True, 12, "2", "2", "🍲", "Toor dal finished with a smoky jeera-garlic tadka.",
     {"Toor dal": "0.045", "Onion": "0.012", "Tomato": "0.012", "Cooking oil": "0.006", "Spices (mixed)": "0.003"}),
    ("dal", "Dal Fry", 25, "150 ml bowl", True, 12, "2", "2", "🍲", "Thick dal fried with onions, tomatoes and masala.",
     {"Toor dal": "0.045", "Onion": "0.015", "Tomato": "0.015", "Cooking oil": "0.006", "Spices (mixed)": "0.003"}),
    ("dal", "Dal Makhani", 40, "150 ml bowl", True, 15, "2", "3", "🍲", "Slow-cooked whole urad dal with butter.",
     {"Urad dal (whole)": "0.045", "Butter": "0.010", "Tomato": "0.015", "Spices (mixed)": "0.003"}),
    ("sabzi", "Aloo Sabzi", 20, "150 g bowl", True, 10, "2", "2", "🥔", "Homestyle potato curry with jeera.",
     {"Potatoes": "0.120", "Onion": "0.010", "Tomato": "0.010", "Cooking oil": "0.006", "Spices (mixed)": "0.002"}),
    ("sabzi", "Mix Veg", 30, "150 g bowl", True, 12, "2", "2", "🥘", "Seasonal vegetables in a light masala.",
     {"Mixed vegetables": "0.130", "Onion": "0.010", "Tomato": "0.010", "Cooking oil": "0.007", "Spices (mixed)": "0.002"}),
    ("sabzi", "Bhindi Masala", 35, "150 g bowl", True, 15, "2", "2.5", "🌿", "Crisp okra tossed with onion masala.",
     {"Bhindi (okra)": "0.130", "Onion": "0.020", "Cooking oil": "0.010", "Spices (mixed)": "0.003"}),
    ("sabzi", "Seasonal Sabzi", 25, "150 g bowl", True, 12, "2", "2", "🥕", "Chef's pick of the freshest seasonal veg.",
     {"Mixed vegetables": "0.130", "Cooking oil": "0.006", "Spices (mixed)": "0.002"}),
    ("sabzi", "Aloo Gobi", 30, "150 g bowl", True, 12, "2", "2", "🥦", "Dry potato-cauliflower with turmeric & cumin.",
     {"Potatoes": "0.070", "Cauliflower": "0.080", "Cooking oil": "0.007", "Spices (mixed)": "0.002"}),
    ("sabzi", "Paneer Sabzi", 50, "150 g bowl", True, 15, "2", "3", "🧀", "Soft paneer cubes in tomato-onion gravy.",
     {"Paneer": "0.060", "Onion": "0.020", "Tomato": "0.025", "Cooking oil": "0.008", "Spices (mixed)": "0.003"}),
    ("rice", "Plain Rice", 20, "200 g bowl", True, 10, "2", "1.5", "🍚", "Fluffy steamed basmati rice.",
     {"Basmati rice": "0.080"}),
    ("rice", "Jeera Rice", 30, "200 g bowl", True, 12, "2", "2", "🍚", "Basmati tempered with cumin and ghee.",
     {"Basmati rice": "0.080", "Butter": "0.004", "Spices (mixed)": "0.001"}),
    ("rice", "Veg Pulao", 40, "200 g bowl", True, 15, "2", "2.5", "🍛", "Fragrant rice cooked with vegetables & whole spices.",
     {"Basmati rice": "0.080", "Mixed vegetables": "0.050", "Cooking oil": "0.006", "Spices (mixed)": "0.002"}),
    ("rice", "Lemon Rice", 35, "200 g bowl", True, 12, "2", "2", "🍋", "South-Indian style tangy lemon rice.",
     {"Basmati rice": "0.080", "Lemons": "0.5", "Cooking oil": "0.005", "Spices (mixed)": "0.001"}),
    ("extras", "Salad", 10, "Cup (80 g)", False, 3, "1", "0.5", "🥗", "Cucumber, onion, tomato & lemon.",
     {"Cucumber & salad veg": "0.080", "Lemons": "0.25"}),
    ("extras", "Raita", 15, "100 ml cup", False, 3, "1", "0.5", "🥣", "Chilled curd with cucumber & roasted jeera.",
     {"Curd": "0.090", "Cucumber & salad veg": "0.015"}),
    ("extras", "Papad", 5, "1 piece", False, 2, "0.5", "0.5", "🍘", "Roasted crispy papad.", {"Cooking oil": "0.001"}),
    ("extras", "Pickle", 3, "Sachet", False, 1, "0.5", "0", "🫙", "Tangy mango pickle.", {}),
    ("extras", "Extra Roti", 5, "1 phulka", False, 5, "0.5", "0.5", "🫓", "Add one more plain roti to your tiffin.",
     {"Wheat flour (atta)": "0.035"}),
    ("extras", "Sweet Dish", 20, "2 gulab jamun", False, 2, "1", "1", "🍮", "Soft gulab jamun in cardamom syrup.",
     {"Milk": "0.060", "Sugar": "0.030"}),
    ("beverages", "Masala Chaas", 15, "250 ml", False, 3, "1.5", "0.5", "🥛", "Spiced buttermilk with mint.",
     {"Curd": "0.080", "Spices (mixed)": "0.001"}),
    ("beverages", "Sweet Lassi", 25, "250 ml", False, 3, "1.5", "0.5", "🥤", "Thick Punjabi sweet lassi.",
     {"Curd": "0.150", "Sugar": "0.020"}),
    ("beverages", "Nimbu Pani", 15, "250 ml", False, 3, "1.5", "0.5", "🍋", "Fresh lime soda, sweet or salted.",
     {"Lemons": "1", "Sugar": "0.015"}),
]

PACKAGES = [
    ("Mini Meal", "Light & quick", "3 butter rotis with a bowl of mix veg. Perfect for a light lunch.", 49,
     [("Butter Roti", 3), ("Mix Veg", 1)]),
    ("Regular Meal", "Our best seller", "4 rotis, dal tadka, mix veg and steamed rice - a full homestyle thali.", 79,
     [("Plain Roti", 4), ("Dal Tadka", 1), ("Mix Veg", 1), ("Plain Rice", 1)]),
    ("Premium Meal", "Paneer & dal makhani", "Butter rotis, paneer sabzi, dal makhani, jeera rice and raita.", 119,
     [("Butter Roti", 4), ("Paneer Sabzi", 1), ("Dal Makhani", 1), ("Jeera Rice", 1), ("Raita", 1)]),
    ("Healthy Meal", "High-fibre, less oil", "Missi rotis, dal tadka, seasonal vegetables and fresh salad.", 89,
     [("Missi Roti", 4), ("Dal Tadka", 1), ("Seasonal Sabzi", 1), ("Salad", 1)]),
]

SPECIALS = [
    (0, "Rajma Chawal", "Punjabi rajma with steamed rice, salad & pickle.", 79, "🍛", 32),
    (1, "Chole Rice", "Spicy Amritsari chole with jeera rice & onion salad.", 79, "🍛", 31),
    (2, "Kadhi Chawal", "Besan kadhi with pakoras, steamed rice & papad.", 69, "🍲", 27),
    (3, "Paneer Special", "Paneer butter masala, 3 butter rotis, rice & raita.", 119, "🧀", 52),
    (4, "Chole Bhature", "2 fluffy bhature, chole, pickle & onion.", 89, "🫓", 34),
    (5, "Veg Pulao Combo", "Veg pulao with boondi raita, papad & salad.", 79, "🍛", 30),
    (6, "Special Thali", "Sunday thali: paneer, dal makhani, 2 sabzi, rice, 4 rotis & sweet.", 149, "🍱", 62),
]

PLANS = [
    ("7-Day Lunch Plan", "A week of fresh lunches. Great to try us out.", 7, 1, 549),
    ("15-Day Lunch Plan", "Half a month of homestyle lunches.", 15, 1, 1099),
    ("30-Day Lunch Plan", "A full month of lunches at our best per-meal price.", 30, 1, 2099),
    ("Lunch + Dinner Plan", "30 days of lunch AND dinner. Never worry about meals.", 30, 2, 3799),
]

ZONES = [
    ("Old Gurugram & Sectors 14-17", "122001,122007", 20, 199, 30),
    ("DLF Phases & Cyber City", "122002,122008,122009,122010", 25, 249, 40),
    ("Sohna Road & Golf Course Ext.", "122003,122011,122018", 30, 299, 45),
    ("New Gurugram (Sectors 80-95)", "122004,122006,122051", 35, 349, 50),
]

SAMPLE_CUSTOMERS = [
    ("Aarav Sharma", "aarav.sharma@example.com", "9876500001", "PG No. 12, Sector 15 Part 2", "122001"),
    ("Priya Verma", "priya.verma@example.com", "9876500002", "Tower B-1104, DLF Phase 3", "122002"),
    ("Rohit Yadav", "rohit.yadav@example.com", "9876500003", "House 221, Sector 17", "122007"),
    ("Sneha Gupta", "sneha.gupta@example.com", "9876500004", "Flat 7C, Sohna Road", "122018"),
    ("Kunal Mehta", "kunal.mehta@example.com", "9876500005", "Room 4, Cyber Hub Residency", "122008"),
    ("Ananya Singh", "ananya.singh@example.com", "9876500006", "Girls PG, Sector 14", "122001"),
    ("Vikram Chauhan", "vikram.chauhan@example.com", "9876500007", "C-55, South City 1", "122009"),
    ("Neha Kapoor", "neha.kapoor@example.com", "9876500008", "Apt 902, Sector 82", "122004"),
]


def reset_and_seed():
    db.drop_all()
    db.create_all()
    seed_all()


def seed_if_empty():
    if User.query.first() is None:
        seed_all()
        print(" * Database was empty - loaded sample data (see README for demo logins).")


def seed_catalogue(include_samples=True):
    """Menu, packages, specials, plans, delivery zones, ingredients and coupons - the real catalogue
    a new deployment needs. No users, orders or money. Inventory starts at 0; the caller sets stock."""
    today = today_ist()
    # ---------------------------------------------------------------- zones
    for name, pins, charge, free_above, mins in ZONES:
        db.session.add(DeliveryZone(name=name, pincodes=pins, delivery_charge=D(charge),
                                    free_delivery_above=D(free_above), estimated_minutes=mins))

    # ---------------------------------------------------------------- inventory
    inv = {}
    for name, unit, final, min_level, price, supplier in INVENTORY:
        it = InventoryItem(name=name, unit=unit, quantity=D("0"), min_level=min_level, purchase_price=price,
                           supplier=supplier)
        it._final = final
        db.session.add(it)
        inv[name] = it

    # ---------------------------------------------------------------- menu
    cats = {}
    for i, (slug, name, icon, desc, builder) in enumerate(CATEGORIES):
        c = FoodCategory(slug=slug, name=name, icon=icon, description=desc, sort_order=i, show_in_builder=builder)
        db.session.add(c)
        cats[slug] = c
    items = {}
    for i, (cat, name, price, psize, has_p, prep, pack, prepc, emoji, desc, recipe) in enumerate(ITEMS):
        slug = slugify(name)
        fi = FoodItem(category=cats[cat], name=name, slug=slug, description=desc, price=D(price),
                      portion_size=psize, is_veg=True, prep_time_minutes=prep, packaging_cost=D(pack),
                      prep_cost=D(prepc), has_portions=has_p, sort_order=i,
                      image=write_image(slug, emoji, cat))
        if has_p:
            small = (D(price) * D("0.75")).quantize(D("1"))
            large = (D(price) * D("1.4")).quantize(D("1"))
            fi.portions = [PortionOption(name="Small", price=small, quantity_factor=D("0.7"), sort_order=0),
                           PortionOption(name="Regular", price=D(price), quantity_factor=D("1"), sort_order=1),
                           PortionOption(name="Large", price=large, quantity_factor=D("1.5"), sort_order=2)]
        else:
            fi.portions = [PortionOption(name="Regular", price=D(price), quantity_factor=D("1"), sort_order=1)]
        for ing, qty in recipe.items():
            fi.recipe.append(RecipeIngredient(inventory_item=inv[ing], quantity=D(qty)))
        db.session.add(fi)
        items[name] = fi
    db.session.flush()

    packages = {}
    for i, (name, tagline, desc, price, comps) in enumerate(PACKAGES):
        slug = slugify(name)
        p = MealPackage(name=name, slug=slug, tagline=tagline, description=desc, price=D(price), sort_order=i,
                        image=write_image(f"pkg-{slug}", "🍱", "package"))
        for item_name, q in comps:
            p.items.append(MealPackageItem(food_item=items[item_name], quantity=q))
        db.session.add(p)
        packages[name] = p

    specials = []
    for dow, name, desc, price, emoji, cost in SPECIALS:
        slug = slugify(name)
        s = DailySpecial(name=name, description=desc, price=D(price), day_of_week=dow, prep_time_minutes=20,
                         variable_cost=D(cost), image=write_image(f"special-{slug}", emoji, "special"))
        db.session.add(s)
        specials.append(s)
    db.session.flush()

    plans = []
    for i, (name, desc, days, mpd, price) in enumerate(PLANS):
        pl = SubscriptionPlan(name=name, description=desc, duration_days=days, meals_per_day=mpd, price=D(price),
                              default_package=packages["Regular Meal"], sort_order=i)
        db.session.add(pl)
        plans.append(pl)

    # ---------------------------------------------------------------- coupons
    coupons = {
        "WELCOME50": Coupon(code="WELCOME50", description="₹50 off your first order (min ₹99)", discount_type="fixed",
                            value=D(50), min_order_value=D(99), new_customers_only=True, per_user_limit=1,
                            expires_at=today + timedelta(days=180)),
        "TIFFIN10": Coupon(code="TIFFIN10", description="10% off up to ₹40 on orders above ₹100",
                           discount_type="percent", value=D(10), max_discount=D(40), min_order_value=D(100),
                           per_user_limit=10, max_uses=1000, expires_at=today + timedelta(days=90)),
        "STUDENT15": Coupon(code="STUDENT15", description="15% off up to ₹30 for students (min ₹80)",
                            discount_type="percent", value=D(15), max_discount=D(30), min_order_value=D(80),
                            per_user_limit=20, expires_at=today + timedelta(days=120)),
        "SUB200": Coupon(code="SUB200", description="₹200 off any subscription above ₹1,000", discount_type="fixed",
                         value=D(200), min_order_value=D(1000), applies_to="subscriptions", per_user_limit=1,
                         expires_at=today + timedelta(days=60)),
    }
    if include_samples:
        coupons["DIWALI25"] = Coupon(code="DIWALI25", description="Expired festive offer (sample)",
                                     discount_type="percent", value=D(25), max_discount=D(75),
                                     min_order_value=D(150), valid_from=today - timedelta(days=70),
                                     expires_at=today - timedelta(days=50))
    for c in coupons.values():
        db.session.add(c)
    db.session.flush()
    return {"inv": inv, "cats": cats, "items": items, "packages": packages, "specials": specials,
            "plans": plans, "coupons": coupons}


def seed_all():
    rng = random.Random(42)
    now = now_ist()
    today = today_ist()

    # ---------------------------------------------------------------- users
    users = {}
    for role, name, email, pw, phone in DEMO_ACCOUNTS:
        u = User(name=name, email=email, phone=phone, role=role, is_demo=True,
                 created_at=now - timedelta(days=120))
        u.set_password(pw)
        db.session.add(u)
        users[role] = u
    customers = [users["customer"]]
    for i, (name, email, phone, line, pin) in enumerate(SAMPLE_CUSTOMERS):
        u = User(name=name, email=email, phone=phone, role="customer",
                 created_at=now - timedelta(days=rng.randint(15, 160)))
        u.set_password("Sample@123")
        u.addresses.append(Address(label="Home", recipient_name=name, phone=phone, line1=line, pincode=pin,
                                   is_default=True))
        db.session.add(u)
        customers.append(u)
    demo = users["customer"]
    demo.addresses.append(Address(label="PG", recipient_name="Demo Customer", phone="9810000003",
                                  line1="Room 302, Sunrise PG, Sector 15 Part 2", landmark="Near Huda Market",
                                  pincode="122001", is_default=True))
    demo.addresses.append(Address(label="Office", recipient_name="Demo Customer", phone="9810000003",
                                  line1="Floor 6, Tower C, DLF Cyber City", landmark="Gate 2",
                                  pincode="122002", is_default=False))
    db.session.flush()

    cat = seed_catalogue()
    inv, cats, items, packages, specials, plans, coupons = (cat[k] for k in (
        "inv", "cats", "items", "packages", "specials", "plans", "coupons"))

    # ---------------------------------------------------------------- orders (90 days, growing)
    from services import pricing
    item_names = list(items)
    orders = []
    for days_ago in range(89, -1, -1):
        day = today - timedelta(days=days_ago)
        base = 1 if days_ago > 60 else (2 if days_ago > 30 else 3)
        n = rng.randint(max(0, base - 1), base + 2)
        if days_ago == 0:
            n = 6
        for _ in range(n):
            eligible = [c for c in customers if c.created_at.date() <= day] or [demo]
            cust = rng.choice(eligible)
            if days_ago == 0:
                hour = rng.randint(max(10, min(now.hour - 2, 20)), max(10, min(now.hour, 21)))
                created = datetime(day.year, day.month, day.day, hour, rng.randint(0, 59))
                if created > now:
                    created = now - timedelta(minutes=rng.randint(5, 50))
            else:
                created = datetime(day.year, day.month, day.day, rng.choice([11, 12, 12, 13, 18, 19, 20, 20]),
                                   rng.randint(0, 59))
            roll = rng.random()
            lines = []
            if roll < 0.35:
                lines.append({"kind": "package", "package_id": rng.choice(list(packages.values())).id,
                              "quantity": 1})
            elif roll < 0.5:
                sp = specials[day.weekday()]
                lines.append({"kind": "special", "special_id": sp.id, "quantity": rng.choice([1, 1, 2])})
            else:
                lines.append({"kind": "item", "food_item_id": items[rng.choice(["Plain Roti", "Butter Roti",
                              "Missi Roti"])].id, "portion": "Regular", "quantity": rng.choice([3, 4, 4, 5, 6])})
                lines.append({"kind": "item", "food_item_id": items[rng.choice(["Yellow Dal", "Dal Tadka", "Dal Fry",
                              "Dal Makhani"])].id, "portion": rng.choice(["Regular", "Regular", "Large", "Small"]),
                              "quantity": 1})
                lines.append({"kind": "item", "food_item_id": items[rng.choice(["Aloo Sabzi", "Mix Veg",
                              "Bhindi Masala", "Aloo Gobi", "Paneer Sabzi", "Seasonal Sabzi"])].id,
                              "portion": "Regular", "quantity": 1})
                if rng.random() < 0.5:
                    lines.append({"kind": "item", "food_item_id": items[rng.choice(["Plain Rice", "Jeera Rice",
                                  "Veg Pulao", "Lemon Rice"])].id, "portion": "Regular", "quantity": 1})
                if rng.random() < 0.6:
                    lines.append({"kind": "item", "food_item_id": items[rng.choice(["Salad", "Raita", "Papad",
                                  "Sweet Dish", "Masala Chaas"])].id, "portion": "Regular", "quantity": 1})
            priced = [pricing.price_line(l, day) for l in lines]
            subtotal = sum((p["line_total"] for p in priced), D("0"))
            fulfil = "delivery" if rng.random() < 0.72 else "takeaway"
            addr = cust.default_address
            zone = DeliveryZone.for_pincode(addr.pincode) if (fulfil == "delivery" and addr) else None
            if fulfil == "delivery" and zone is None:
                fulfil = "takeaway"
            discount, coupon = D("0"), None
            if subtotal >= 100 and rng.random() < 0.2:
                coupon = coupons["TIFFIN10"]
                discount = pricing.compute_discount(coupon, subtotal)
            after = subtotal - discount
            charge = D("0")
            if zone is not None:
                charge = D("0") if after >= zone.free_delivery_above else zone.delivery_charge
            method = rng.choice(["cod", "cod", "upi_demo", "online_demo"])
            if days_ago == 0:
                status = ["placed", "placed", "accepted", "preparing", "ready", "placed"][len(
                    [o for o in orders if o.created_at.date() == today]) % 6]
            else:
                status = "cancelled" if rng.random() < 0.07 else "delivered"
            slot = "ASAP" if days_ago else ("ASAP")
            o = Order(user_id=cust.id, status=status, fulfilment_type=fulfil, customer_name=cust.name,
                      phone=cust.phone, address_line=addr.line1 if fulfil == "delivery" else None,
                      landmark=addr.landmark if fulfil == "delivery" else None,
                      pincode=addr.pincode if fulfil == "delivery" else None, zone_id=zone.id if zone else None,
                      scheduled_date=day, time_slot=slot, subtotal=subtotal, discount=discount,
                      delivery_charge=charge, total=after + charge, coupon_id=coupon.id if coupon else None,
                      coupon_code=coupon.code if coupon else None, payment_method=method,
                      created_at=created, updated_at=created,
                      notes=rng.choice([None, None, None, "Less spicy please", "Less oil", "No onion in salad"]))
            for p in priced:
                o.items.append(OrderItem(kind=p["kind"], food_item_id=p["food_item_id"], package_id=p["package_id"],
                                         special_id=p["special_id"], name=p["name"], category_name=p["category_name"],
                                         portion_name=p["portion"] if p["show_portion"] else None,
                                         quantity_factor=p["quantity_factor"], is_veg=p["is_veg"],
                                         unit_price=p["unit_price"], quantity=p["quantity"],
                                         line_total=p["line_total"], unit_cost=p["unit_cost"],
                                         prep_time=p["prep_time"], components=pricing.components_json(p)))
                obj = (items.get(p["name"]) if p["kind"] == "item" else None)
                if obj:
                    obj.times_ordered += p["quantity"]
            for p in priced:
                if p["kind"] == "package":
                    for pk in packages.values():
                        if pk.id == p["package_id"]:
                            pk.times_ordered += p["quantity"]
                if p["kind"] == "special":
                    for sp in specials:
                        if sp.id == p["special_id"]:
                            sp.times_ordered += p["quantity"]
            steps = ["placed", "accepted", "preparing", "ready", "out_for_delivery", "delivered"]
            if fulfil == "takeaway":
                steps.remove("out_for_delivery")
            t = created
            o.status_logs.append(OrderStatusLog(status="placed", note="Order placed (sample data)", created_at=t,
                                                changed_by_id=cust.id))
            if status == "cancelled":
                o.cancelled_at = created + timedelta(minutes=6)
                o.cancel_reason = rng.choice(["Customer changed plans", "Item ran out (sample)"])
                o.cancelled_by = "admin"
                o.status_logs.append(OrderStatusLog(status="cancelled", note=o.cancel_reason,
                                                    created_at=o.cancelled_at, changed_by_id=users["admin"].id))
            else:
                upto = steps.index(status)
                gaps = {"accepted": 3, "preparing": 6, "ready": 22, "out_for_delivery": 5, "delivered": 20}
                for st in steps[1:upto + 1]:
                    t = t + timedelta(minutes=gaps[st])
                    if t > now:
                        t = now
                    setattr(o, f"{st}_at", t)
                    o.status_logs.append(OrderStatusLog(status=st, created_at=t,
                                                        changed_by_id=users["kitchen"].id))
            # payments
            pay = Payment(method=method, amount=o.total, created_at=created, updated_at=created)
            if method == "cod":
                if status == "delivered":
                    pay.status = o.payment_status = "paid"
                    pay.updated_at = o.delivered_at
                    pay.note = "Cash collected (sample)"
                elif status == "cancelled":
                    pay.status = o.payment_status = "void"
                else:
                    pay.status = o.payment_status = "pending"
            else:
                pay.is_demo, pay.provider = True, "demo"
                pay.reference = f"DEMO-{created:%Y%m%d}-{rng.randint(1000, 9999)}"
                if status == "cancelled":
                    pay.status = o.payment_status = "void"
                else:
                    pay.status = o.payment_status = "demo_paid"
                    pay.note = "SIMULATED payment - no money was charged."
            o.payments.append(pay)
            if fulfil == "delivery" and status in ("out_for_delivery", "delivered"):
                o.delivery_assignment = DeliveryAssignment(
                    rider_name=rng.choice(["Ramesh (sample rider)", "Suresh (sample rider)"]),
                    rider_phone=rng.choice(["9811100001", "9811100002"]), status="delivered",
                    assigned_at=o.ready_at or created, picked_up_at=o.out_for_delivery_at,
                    delivered_at=o.delivered_at)
            db.session.add(o)
            orders.append(o)
            db.session.flush()
            o.order_number = f"DT{created:%y%m%d}-{o.id:04d}"
            if coupon and status != "cancelled":
                coupon.used_count += 1
                db.session.add(CouponRedemption(coupon_id=coupon.id, user_id=cust.id, order_id=o.id,
                                                amount=discount, created_at=created))

    # ---------------------------------------------------------------- inventory history
    from services import inventory as inv_svc
    accepted_orders = sorted([o for o in orders if o.accepted_at], key=lambda o: o.accepted_at)
    need = {}
    for o in accepted_orders:
        for k, v in inv_svc.consumption_for_order(o).items():
            need[k] = need.get(k, D("0")) + v
    purchase_day = now - timedelta(days=91)
    for it in inv.values():
        opening = (it._final + need.get(it.id, D("0"))).quantize(D("1"), rounding="ROUND_UP")
        half = (opening / 2).quantize(D("1"))
        for qty, when in ((opening - half, purchase_day), (half, now - timedelta(days=40))):
            if qty > 0:
                mv = inv_svc.purchase_stock(it, qty, it.purchase_price, supplier=it.supplier,
                                            note="Bulk purchase (sample)", user=users["admin"])
                mv.created_at = when
    for o in accepted_orders:
        for mv in inv_svc.consume_for_order(o, users["kitchen"]):
            mv.created_at = o.accepted_at
    # bring final balances exactly to the target with a stock-count adjustment
    for it in inv.values():
        diff = it._final - it.quantity
        if diff != 0:
            mv = inv_svc.record_movement(it, diff, "adjustment", note="Physical stock count (sample)",
                                         user=users["admin"])
            mv.created_at = now - timedelta(hours=3)

    # ---------------------------------------------------------------- expenses (sample)
    month_start = today.replace(day=1)
    prev_month = (month_start - timedelta(days=1)).replace(day=1)
    prev2 = (prev_month - timedelta(days=1)).replace(day=1)
    for m in (prev2, prev_month, month_start):
        for cat, amt, desc, offset in [
            ("rent", 15000, "Kitchen space rent - Sector 15 (sample)", 0),
            ("salary", 24000, "2 kitchen staff + helper (sample)", 0),
            ("electricity", 3200, "Electricity bill (sample)", 9),
            ("gas", 2800, "Commercial LPG cylinders (sample)", 5),
            ("delivery", 1800, "Rider fuel allowance (sample)", 12),
            ("marketing", 2000, "Flyers in PGs & Instagram promotion (sample)", 3),
            ("packaging", 1500, "Containers, bags & spoons (sample)", 2),
            ("misc", 700, "Cleaning supplies (sample)", 15),
        ]:
            d = m + timedelta(days=offset)
            if d <= today:
                db.session.add(Expense(category=cat, amount=D(amt), expense_date=d, description=desc,
                                       payment_mode="bank" if cat in ("rent", "salary") else "cash",
                                       created_by_id=users["admin"].id, created_at=datetime.combine(d, datetime.min.time())))

    # ---------------------------------------------------------------- subscriptions
    def make_sub(user, plan, start, meal_type, status, method, pay_status, created):
        addr = user.default_address
        sub = Subscription(user_id=user.id, plan_id=plan.id, plan_name=plan.name, meal_type=meal_type,
                           start_date=start, end_date=start + timedelta(days=plan.duration_days - 1),
                           address_id=addr.id, delivery_address=addr.one_line,
                           lunch_slot="13:00-14:00" if meal_type in ("lunch", "both") else None,
                           dinner_slot="20:00-21:00" if meal_type in ("dinner", "both") else None,
                           default_package_id=packages["Regular Meal"].id, status="active",
                           total_meals=plan.total_meals, price_paid=plan.price, payment_method=method,
                           payment_status=pay_status, created_at=created, updated_at=created)
        sub.plan = plan
        db.session.add(sub)
        db.session.flush()
        from services.subscriptions import generate_meals
        generate_meals(sub)
        for meal in sub.meals:
            if meal.meal_date < today:
                meal.status = "delivered"
        if status == "paused":
            from services.subscriptions import pause
            pause(sub)
        pay = Payment(subscription_id=sub.id, method=method, amount=plan.price, status=pay_status,
                      is_demo=method in ("upi_demo", "online_demo"),
                      provider="demo" if method in ("upi_demo", "online_demo") else "none",
                      note="SIMULATED payment - no money was charged." if pay_status == "demo_paid" else
                      "Cash collected (sample)", created_at=created, updated_at=created)
        db.session.add(pay)
        return sub

    make_sub(demo, plans[1], today - timedelta(days=4), "lunch", "active", "upi_demo", "demo_paid",
             now - timedelta(days=5))
    make_sub(customers[1], plans[2], today - timedelta(days=10), "lunch", "active", "cod", "paid",
             now - timedelta(days=11))
    make_sub(customers[3], plans[3], today - timedelta(days=6), "both", "active", "online_demo", "demo_paid",
             now - timedelta(days=7))
    make_sub(customers[4], plans[0], today - timedelta(days=3), "dinner", "paused", "cod", "paid",
             now - timedelta(days=4))

    # ---------------------------------------------------------------- favourites, reviews, notifications
    fav = FavouriteMeal(user_id=demo.id, name="My Daily Lunch", notes="Less oil")
    for name, q in [("Plain Roti", 4), ("Dal Tadka", 1), ("Mix Veg", 1), ("Salad", 1)]:
        fav.items.append(FavouriteMealItem(food_item_id=items[name].id, portion_name="Regular", quantity=q))
    db.session.add(fav)

    delivered = [o for o in orders if o.status == "delivered"]
    comments = [(5, "Tastes just like home. Rotis were soft even after delivery!"),
                (4, "Good quantity for the price. Dal could be a little thicker."),
                (5, "Love that I can build my own tiffin within ₹70."),
                (3, "Delivery was 10 minutes late but food was hot."),
                (5, "Paneer special on Thursday is a must-try."),
                (4, "Healthy meal is perfect for my diet.")]
    used = set()
    for rating, text in comments:
        o = rng.choice(delivered)
        if (o.user_id, o.id) in used:
            continue
        used.add((o.user_id, o.id))
        db.session.add(Review(user_id=o.user_id, order_id=o.id, rating=rating, comment=text + " (sample review)",
                              created_at=(o.delivered_at or o.created_at) + timedelta(hours=2)))

    db.session.add(Notification(user_id=demo.id, title="Welcome!",
                                message="Build a tiffin and use TIFFIN10 for 10% off orders above ₹100.",
                                link="/build-tiffin"))
    db.session.commit()


if __name__ == "__main__":
    import os
    os.environ["AUTO_SEED"] = "0"  # we reset explicitly below; avoid seeding twice
    from app import create_app
    app = create_app()
    with app.app_context():
        reset_and_seed()
        print("Database reset and sample data loaded.")
        print("Demo logins:")
        for role, name, email, pw, _ in DEMO_ACCOUNTS:
            print(f"  {role:9s} {email:24s} {pw}")
