"""SQLAlchemy models for Dynamic Tiffin Centre.

Money columns use ``Money`` (integer paise) and stock uses ``Quantity``
(integer thousandths) - see dbtypes.py. Order lines store immutable
snapshots of name / portion / price / cost so menu edits never rewrite history.
"""
import json
from datetime import timedelta
from decimal import Decimal

from flask_login import UserMixin
from sqlalchemy import CheckConstraint, Index, UniqueConstraint
from werkzeug.security import check_password_hash, generate_password_hash

from dbtypes import Money, Quantity
from extensions import db
from utils import SLOT_LABELS, now_ist, slot_start, today_ist

ZERO = Decimal("0.00")


class TimestampMixin:
    created_at = db.Column(db.DateTime, default=now_ist, nullable=False, index=True)
    updated_at = db.Column(db.DateTime, default=now_ist, onupdate=now_ist, nullable=False)


# =========================================================================== users
class User(UserMixin, TimestampMixin, db.Model):
    __tablename__ = "users"
    ROLES = ("customer", "admin", "kitchen")

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(160), unique=True, nullable=False, index=True)
    phone = db.Column(db.String(15))
    password_hash = db.Column(db.String(256), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="customer", index=True)
    active = db.Column(db.Boolean, nullable=False, default=True)
    is_demo = db.Column(db.Boolean, nullable=False, default=False)
    wallet_balance = db.Column(Money, nullable=False, default=ZERO)

    __table_args__ = (CheckConstraint("role IN ('customer','admin','kitchen')", name="ck_users_role"),)

    addresses = db.relationship("Address", back_populates="user", cascade="all, delete-orphan",
                                order_by="Address.id")
    orders = db.relationship("Order", back_populates="user", order_by="Order.created_at.desc()")
    subscriptions = db.relationship("Subscription", back_populates="user",
                                    order_by="Subscription.created_at.desc()")
    favourites = db.relationship("FavouriteMeal", back_populates="user", cascade="all, delete-orphan",
                                 order_by="FavouriteMeal.created_at.desc()")
    reviews = db.relationship("Review", back_populates="user", order_by="Review.created_at.desc()")
    wallet_transactions = db.relationship("WalletTransaction", back_populates="user",
                                          order_by="WalletTransaction.created_at.desc()")

    @property
    def is_active(self):  # Flask-Login hook
        return bool(self.active)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    @property
    def is_admin(self):
        return self.role == "admin"

    @property
    def is_kitchen(self):
        return self.role == "kitchen"

    @property
    def is_customer(self):
        return self.role == "customer"

    @property
    def default_address(self):
        for a in self.addresses:
            if a.is_default:
                return a
        return self.addresses[0] if self.addresses else None

    @property
    def first_name(self):
        return (self.name or "").split(" ")[0]


class Address(TimestampMixin, db.Model):
    __tablename__ = "addresses"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    label = db.Column(db.String(40), nullable=False, default="Home")
    recipient_name = db.Column(db.String(120), nullable=False)
    phone = db.Column(db.String(15), nullable=False)
    line1 = db.Column(db.String(255), nullable=False)
    landmark = db.Column(db.String(120))
    pincode = db.Column(db.String(6), nullable=False)
    city = db.Column(db.String(60), nullable=False, default="Gurugram")
    is_default = db.Column(db.Boolean, nullable=False, default=False)

    user = db.relationship("User", back_populates="addresses")

    @property
    def one_line(self):
        parts = [self.line1, self.landmark, self.city, self.pincode]
        return ", ".join(p for p in parts if p)


# =========================================================================== menu
class FoodCategory(TimestampMixin, db.Model):
    __tablename__ = "food_categories"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(60), unique=True, nullable=False)
    slug = db.Column(db.String(60), unique=True, nullable=False, index=True)
    description = db.Column(db.String(255))
    icon = db.Column(db.String(40), default="fa-utensils")
    sort_order = db.Column(db.Integer, nullable=False, default=0)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    show_in_builder = db.Column(db.Boolean, nullable=False, default=True)

    items = db.relationship("FoodItem", back_populates="category", order_by="FoodItem.sort_order")


class FoodItem(TimestampMixin, db.Model):
    __tablename__ = "food_items"
    id = db.Column(db.Integer, primary_key=True)
    category_id = db.Column(db.Integer, db.ForeignKey("food_categories.id"), nullable=False, index=True)
    name = db.Column(db.String(100), nullable=False)
    slug = db.Column(db.String(110), unique=True, nullable=False, index=True)
    description = db.Column(db.String(500))
    price = db.Column(Money, nullable=False)  # price of the Regular portion
    image = db.Column(db.String(255))
    portion_size = db.Column(db.String(60))  # e.g. "1 piece", "150 ml bowl"
    is_veg = db.Column(db.Boolean, nullable=False, default=True)
    is_available = db.Column(db.Boolean, nullable=False, default=True, index=True)
    available_from = db.Column(db.Date)
    available_until = db.Column(db.Date)
    prep_time_minutes = db.Column(db.Integer, nullable=False, default=15)
    packaging_cost = db.Column(Money, nullable=False, default=ZERO)
    prep_cost = db.Column(Money, nullable=False, default=ZERO)  # labour/gas estimate per unit
    has_portions = db.Column(db.Boolean, nullable=False, default=False)
    times_ordered = db.Column(db.Integer, nullable=False, default=0)
    sort_order = db.Column(db.Integer, nullable=False, default=0)

    __table_args__ = (
        CheckConstraint("price >= 0", name="ck_food_price"),
        CheckConstraint("prep_time_minutes >= 0", name="ck_food_prep"),
        CheckConstraint("packaging_cost >= 0 AND prep_cost >= 0", name="ck_food_costs"),
    )

    category = db.relationship("FoodCategory", back_populates="items")
    portions = db.relationship("PortionOption", back_populates="food_item", cascade="all, delete-orphan",
                               order_by="PortionOption.sort_order")
    recipe = db.relationship("RecipeIngredient", back_populates="food_item", cascade="all, delete-orphan")

    def is_orderable(self, day=None):
        day = day or today_ist()
        if not self.is_available or not self.category or not self.category.is_active:
            return False
        if self.available_from and day < self.available_from:
            return False
        if self.available_until and day > self.available_until:
            return False
        return True

    @property
    def active_portions(self):
        ps = [p for p in self.portions if p.is_active]
        return ps

    def get_portion(self, name):
        for p in self.portions:
            if p.name == name and p.is_active:
                return p
        return None

    @property
    def ingredient_cost(self):
        total = ZERO
        for ri in self.recipe:
            total += (ri.quantity * ri.inventory_item.purchase_price)
        return total.quantize(Decimal("0.01"))

    @property
    def variable_cost(self):
        return (self.ingredient_cost + self.packaging_cost + self.prep_cost).quantize(Decimal("0.01"))

    def variable_cost_for(self, factor=Decimal("1")):
        """Variable cost of one unit at a portion factor (ingredients scale, packaging doesn't)."""
        ing = (self.ingredient_cost * factor).quantize(Decimal("0.01"))
        prep = (self.prep_cost * factor).quantize(Decimal("0.01"))
        return ing + prep + self.packaging_cost

    @property
    def gross_margin(self):
        return self.price - self.variable_cost

    @property
    def margin_pct(self):
        if not self.price:
            return Decimal("0")
        return (self.gross_margin / self.price * 100).quantize(Decimal("0.1"))

    def to_dict(self, day=None):
        return {
            "id": self.id,
            "name": self.name,
            "slug": self.slug,
            "description": self.description or "",
            "price": str(self.price),
            "image": self.image,
            "category": self.category.name if self.category else "",
            "category_slug": self.category.slug if self.category else "",
            "portion_size": self.portion_size or "",
            "is_veg": self.is_veg,
            "available": self.is_orderable(day),
            "prep_time": self.prep_time_minutes,
            "popularity": self.times_ordered,
            "portions": [{"name": p.name, "price": str(p.price)} for p in self.active_portions],
        }


class PortionOption(db.Model):
    """Per-item portion with its own configurable price (Small / Regular / Large)."""
    __tablename__ = "portion_options"
    NAMES = ("Small", "Regular", "Large")
    id = db.Column(db.Integer, primary_key=True)
    food_item_id = db.Column(db.Integer, db.ForeignKey("food_items.id", ondelete="CASCADE"), nullable=False,
                             index=True)
    name = db.Column(db.String(20), nullable=False)
    price = db.Column(Money, nullable=False)
    quantity_factor = db.Column(Quantity, nullable=False, default=Decimal("1"))  # vs. Regular, for inventory
    sort_order = db.Column(db.Integer, nullable=False, default=0)
    is_active = db.Column(db.Boolean, nullable=False, default=True)

    __table_args__ = (
        UniqueConstraint("food_item_id", "name", name="uq_portion_item_name"),
        CheckConstraint("price >= 0", name="ck_portion_price"),
        CheckConstraint("quantity_factor > 0", name="ck_portion_factor"),
    )
    food_item = db.relationship("FoodItem", back_populates="portions")


@db.event.listens_for(FoodItem.price, "set")
def _sync_regular_portion(item, value, oldvalue, initiator):
    """FoodItem.price *is* the Regular price - keep the Regular portion row in step with it."""
    for p in item.portions:
        if p.name == "Regular":
            p.price = value


class DailySpecial(TimestampMixin, db.Model):
    __tablename__ = "daily_specials"
    DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    description = db.Column(db.String(500))
    price = db.Column(Money, nullable=False)
    image = db.Column(db.String(255))
    is_veg = db.Column(db.Boolean, nullable=False, default=True)
    day_of_week = db.Column(db.Integer)       # 0 = Monday (recurring weekly)
    special_date = db.Column(db.Date, index=True)  # one-off / future scheduled date (overrides weekday)
    is_available = db.Column(db.Boolean, nullable=False, default=True)
    prep_time_minutes = db.Column(db.Integer, nullable=False, default=20)
    variable_cost = db.Column(Money, nullable=False, default=ZERO)  # estimated cost per plate
    times_ordered = db.Column(db.Integer, nullable=False, default=0)

    __table_args__ = (
        CheckConstraint("price >= 0", name="ck_special_price"),
        CheckConstraint("day_of_week IS NULL OR (day_of_week >= 0 AND day_of_week <= 6)", name="ck_special_dow"),
        CheckConstraint("day_of_week IS NOT NULL OR special_date IS NOT NULL", name="ck_special_when"),
    )

    @property
    def schedule_label(self):
        if self.special_date:
            return self.special_date.strftime("%a, %d %b %Y")
        return f"Every {self.DAYS[self.day_of_week]}"

    def is_served_on(self, day):
        if not self.is_available:
            return False
        if self.special_date:
            return self.special_date == day
        return self.day_of_week == day.weekday()

    @classmethod
    def for_date(cls, day):
        """Specials served on a date: date-specific ones first, then the weekly one."""
        dated = cls.query.filter_by(special_date=day, is_available=True).all()
        weekly = cls.query.filter_by(day_of_week=day.weekday(), special_date=None, is_available=True).all()
        return dated + weekly


class MealPackage(TimestampMixin, db.Model):
    __tablename__ = "meal_packages"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False, unique=True)
    slug = db.Column(db.String(90), nullable=False, unique=True)
    tagline = db.Column(db.String(120))
    description = db.Column(db.String(500))
    price = db.Column(Money, nullable=False)
    image = db.Column(db.String(255))
    is_customizable = db.Column(db.Boolean, nullable=False, default=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    sort_order = db.Column(db.Integer, nullable=False, default=0)
    times_ordered = db.Column(db.Integer, nullable=False, default=0)

    __table_args__ = (CheckConstraint("price >= 0", name="ck_package_price"),)
    items = db.relationship("MealPackageItem", back_populates="package", cascade="all, delete-orphan")

    @property
    def component_value(self):
        return sum((i.food_item.price * i.quantity for i in self.items), ZERO)

    @property
    def savings(self):
        return max(self.component_value - self.price, ZERO)

    @property
    def variable_cost(self):
        return sum((i.food_item.variable_cost * i.quantity for i in self.items), ZERO)

    def is_orderable(self, day=None):
        return self.is_active and bool(self.items) and all(i.food_item.is_orderable(day) for i in self.items)

    @property
    def summary(self):
        return ", ".join(f"{i.quantity} × {i.food_item.name}" if i.quantity > 1 else i.food_item.name
                         for i in self.items)


class MealPackageItem(db.Model):
    __tablename__ = "meal_package_items"
    id = db.Column(db.Integer, primary_key=True)
    package_id = db.Column(db.Integer, db.ForeignKey("meal_packages.id", ondelete="CASCADE"), nullable=False,
                           index=True)
    food_item_id = db.Column(db.Integer, db.ForeignKey("food_items.id"), nullable=False)
    quantity = db.Column(db.Integer, nullable=False, default=1)
    __table_args__ = (
        UniqueConstraint("package_id", "food_item_id", name="uq_package_item"),
        CheckConstraint("quantity > 0", name="ck_package_item_qty"),
    )
    package = db.relationship("MealPackage", back_populates="items")
    food_item = db.relationship("FoodItem")


# =========================================================================== cart
class Cart(TimestampMixin, db.Model):
    __tablename__ = "carts"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True)
    fulfilment_type = db.Column(db.String(20), nullable=False, default="delivery")
    scheduled_date = db.Column(db.Date)
    time_slot = db.Column(db.String(20))
    notes = db.Column(db.String(500))
    coupon_code = db.Column(db.String(30))

    items = db.relationship("CartItem", back_populates="cart", cascade="all, delete-orphan",
                            order_by="CartItem.id")
    user = db.relationship("User")

    @property
    def item_count(self):
        return sum(i.quantity for i in self.items)


class CartItem(db.Model):
    __tablename__ = "cart_items"
    KINDS = ("item", "package", "special")
    id = db.Column(db.Integer, primary_key=True)
    cart_id = db.Column(db.Integer, db.ForeignKey("carts.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = db.Column(db.String(10), nullable=False, default="item")
    food_item_id = db.Column(db.Integer, db.ForeignKey("food_items.id", ondelete="CASCADE"))
    portion_name = db.Column(db.String(20))
    package_id = db.Column(db.Integer, db.ForeignKey("meal_packages.id", ondelete="CASCADE"))
    special_id = db.Column(db.Integer, db.ForeignKey("daily_specials.id", ondelete="CASCADE"))
    quantity = db.Column(db.Integer, nullable=False, default=1)
    added_at = db.Column(db.DateTime, default=now_ist, nullable=False)

    __table_args__ = (
        CheckConstraint("quantity > 0 AND quantity <= 50", name="ck_cart_qty"),
        CheckConstraint("kind IN ('item','package','special')", name="ck_cart_kind"),
    )
    cart = db.relationship("Cart", back_populates="items")
    food_item = db.relationship("FoodItem")
    package = db.relationship("MealPackage")
    special = db.relationship("DailySpecial")

    def as_line(self):
        return {"kind": self.kind, "food_item_id": self.food_item_id, "portion": self.portion_name,
                "package_id": self.package_id, "special_id": self.special_id, "quantity": self.quantity,
                "cart_item_id": self.id}


# =========================================================================== orders
class Order(TimestampMixin, db.Model):
    __tablename__ = "orders"
    STATUSES = ("placed", "accepted", "preparing", "ready", "out_for_delivery", "delivered", "cancelled")
    STATUS_LABELS = {
        "placed": "Order Placed", "accepted": "Order Accepted", "preparing": "Preparing",
        "ready": "Ready for Pickup", "out_for_delivery": "Out for Delivery", "delivered": "Delivered",
        "cancelled": "Cancelled",
    }
    PAYMENT_METHODS = {
        "cod": "Cash on Delivery", "upi_demo": "UPI (Demo)", "online_demo": "Online Payment (Demo)",
        "wallet": "Wallet credits", "subscription": "Subscription",
    }
    PAYMENT_STATUS_LABELS = {
        "pending": "Pay on delivery", "awaiting_payment": "Awaiting payment", "demo_paid": "Paid (simulated demo)",
        "paid": "Paid", "refunded": "Refunded to wallet", "failed": "Payment failed",
        "not_required": "Covered by subscription", "void": "Not charged",
    }

    id = db.Column(db.Integer, primary_key=True)
    order_number = db.Column(db.String(30), unique=True, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    status = db.Column(db.String(20), nullable=False, default="placed", index=True)
    fulfilment_type = db.Column(db.String(20), nullable=False, default="delivery")
    customer_name = db.Column(db.String(120), nullable=False)
    phone = db.Column(db.String(15), nullable=False)
    address_line = db.Column(db.String(255))
    landmark = db.Column(db.String(120))
    pincode = db.Column(db.String(6))
    zone_id = db.Column(db.Integer, db.ForeignKey("delivery_zones.id"))
    scheduled_date = db.Column(db.Date, nullable=False, index=True)
    time_slot = db.Column(db.String(20), nullable=False)
    notes = db.Column(db.String(500))
    subtotal = db.Column(Money, nullable=False, default=ZERO)
    discount = db.Column(Money, nullable=False, default=ZERO)
    delivery_charge = db.Column(Money, nullable=False, default=ZERO)
    total = db.Column(Money, nullable=False, default=ZERO)
    coupon_id = db.Column(db.Integer, db.ForeignKey("coupons.id"))
    coupon_code = db.Column(db.String(30))
    payment_method = db.Column(db.String(20), nullable=False, default="cod")
    payment_status = db.Column(db.String(20), nullable=False, default="pending", index=True)
    cancel_reason = db.Column(db.String(255))
    cancelled_by = db.Column(db.String(20))
    inventory_deducted = db.Column(db.Boolean, nullable=False, default=False)
    is_subscription = db.Column(db.Boolean, nullable=False, default=False)
    accepted_at = db.Column(db.DateTime)
    preparing_at = db.Column(db.DateTime)
    ready_at = db.Column(db.DateTime)
    out_for_delivery_at = db.Column(db.DateTime)
    delivered_at = db.Column(db.DateTime)
    cancelled_at = db.Column(db.DateTime)

    __table_args__ = (
        CheckConstraint("status IN ('placed','accepted','preparing','ready','out_for_delivery','delivered',"
                        "'cancelled')", name="ck_order_status"),
        CheckConstraint("fulfilment_type IN ('delivery','takeaway')", name="ck_order_fulfilment"),
        CheckConstraint("subtotal >= 0 AND discount >= 0 AND delivery_charge >= 0 AND total >= 0",
                        name="ck_order_amounts"),
        Index("ix_orders_status_created", "status", "created_at"),
    )

    user = db.relationship("User", back_populates="orders")
    items = db.relationship("OrderItem", back_populates="order", cascade="all, delete-orphan",
                            order_by="OrderItem.id")
    status_logs = db.relationship("OrderStatusLog", back_populates="order", cascade="all, delete-orphan",
                                  order_by="OrderStatusLog.created_at")
    payments = db.relationship("Payment", back_populates="order", order_by="Payment.created_at")
    delivery_assignment = db.relationship("DeliveryAssignment", back_populates="order", uselist=False,
                                          cascade="all, delete-orphan")
    zone = db.relationship("DeliveryZone")
    coupon = db.relationship("Coupon")

    @property
    def status_label(self):
        if self.status == "ready" and self.fulfilment_type == "delivery":
            return "Ready (awaiting rider)"
        if self.status == "delivered" and self.fulfilment_type == "takeaway":
            return "Picked Up"
        return self.STATUS_LABELS.get(self.status, self.status)

    @property
    def payment_method_label(self):
        return self.PAYMENT_METHODS.get(self.payment_method, self.payment_method)

    @property
    def payment_status_label(self):
        return self.PAYMENT_STATUS_LABELS.get(self.payment_status, self.payment_status)

    @property
    def slot_label(self):
        return SLOT_LABELS.get(self.time_slot, self.time_slot)

    @property
    def is_open(self):
        return self.status not in ("delivered", "cancelled")

    @property
    def customer_can_cancel(self):
        return self.status == "placed"

    @property
    def item_count(self):
        return sum(i.quantity for i in self.items)

    @property
    def required_by(self):
        start = slot_start(self.scheduled_date, self.time_slot)
        if start:
            return start
        prep = max([i.prep_time for i in self.items] + [15])
        return self.created_at + timedelta(minutes=prep + 20)

    def tracking_steps(self):
        if self.fulfilment_type == "takeaway":
            keys = [("placed", "Order Placed"), ("accepted", "Order Accepted"), ("preparing", "Preparing"),
                    ("ready", "Ready for Pickup"), ("delivered", "Picked Up")]
        else:
            keys = [("placed", "Order Placed"), ("accepted", "Order Accepted"), ("preparing", "Preparing"),
                    ("ready", "Ready for Pickup"), ("out_for_delivery", "Out for Delivery"),
                    ("delivered", "Delivered")]
        order_keys = [k for k, _ in keys]
        current = order_keys.index(self.status) if self.status in order_keys else -1
        times = {"placed": self.created_at, "accepted": self.accepted_at, "preparing": self.preparing_at,
                 "ready": self.ready_at, "out_for_delivery": self.out_for_delivery_at,
                 "delivered": self.delivered_at}
        return [{"key": k, "label": label, "done": i <= current, "current": i == current,
                 "time": times.get(k)} for i, (k, label) in enumerate(keys)]


class OrderItem(db.Model):
    __tablename__ = "order_items"
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = db.Column(db.String(10), nullable=False, default="item")
    food_item_id = db.Column(db.Integer, db.ForeignKey("food_items.id", ondelete="SET NULL"), index=True)
    package_id = db.Column(db.Integer, db.ForeignKey("meal_packages.id", ondelete="SET NULL"))
    special_id = db.Column(db.Integer, db.ForeignKey("daily_specials.id", ondelete="SET NULL"))
    # --- immutable snapshots ---
    name = db.Column(db.String(120), nullable=False)
    category_name = db.Column(db.String(60))
    portion_name = db.Column(db.String(20))
    quantity_factor = db.Column(Quantity, nullable=False, default=Decimal("1"))
    is_veg = db.Column(db.Boolean, nullable=False, default=True)
    unit_price = db.Column(Money, nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    line_total = db.Column(Money, nullable=False)
    unit_cost = db.Column(Money, nullable=False, default=ZERO)  # estimated variable cost at order time
    prep_time = db.Column(db.Integer, nullable=False, default=15)
    components = db.Column(db.Text)  # JSON for packages: [{"food_item_id":..,"name":..,"quantity":..}]

    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_order_item_qty"),
        CheckConstraint("unit_price >= 0 AND line_total >= 0", name="ck_order_item_amounts"),
    )
    order = db.relationship("Order", back_populates="items")
    food_item = db.relationship("FoodItem")

    @property
    def component_list(self):
        try:
            return json.loads(self.components) if self.components else []
        except ValueError:
            return []


class OrderStatusLog(db.Model):
    __tablename__ = "order_status_logs"
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, index=True)
    status = db.Column(db.String(20), nullable=False)
    note = db.Column(db.String(255))
    changed_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=now_ist, nullable=False)
    order = db.relationship("Order", back_populates="status_logs")
    changed_by = db.relationship("User")


class Payment(TimestampMixin, db.Model):
    __tablename__ = "payments"
    STATUSES = ("pending", "awaiting_payment", "demo_paid", "paid", "failed", "refunded", "void")
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    subscription_id = db.Column(db.Integer, db.ForeignKey("subscriptions.id", ondelete="CASCADE"), index=True)
    method = db.Column(db.String(20), nullable=False)
    amount = db.Column(Money, nullable=False)
    status = db.Column(db.String(20), nullable=False, default="pending")
    is_demo = db.Column(db.Boolean, nullable=False, default=False)
    provider = db.Column(db.String(30), nullable=False, default="none")
    reference = db.Column(db.String(64))
    note = db.Column(db.String(255))

    __table_args__ = (
        CheckConstraint("amount >= 0", name="ck_payment_amount"),
        CheckConstraint("order_id IS NOT NULL OR subscription_id IS NOT NULL", name="ck_payment_target"),
    )
    order = db.relationship("Order", back_populates="payments")
    subscription = db.relationship("Subscription", back_populates="payments")


# =========================================================================== subscriptions
class SubscriptionPlan(TimestampMixin, db.Model):
    __tablename__ = "subscription_plans"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False, unique=True)
    description = db.Column(db.String(500))
    duration_days = db.Column(db.Integer, nullable=False)
    meals_per_day = db.Column(db.Integer, nullable=False, default=1)
    price = db.Column(Money, nullable=False)
    default_package_id = db.Column(db.Integer, db.ForeignKey("meal_packages.id"))
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    sort_order = db.Column(db.Integer, nullable=False, default=0)

    __table_args__ = (
        CheckConstraint("duration_days > 0 AND duration_days <= 366", name="ck_plan_duration"),
        CheckConstraint("meals_per_day IN (1, 2)", name="ck_plan_meals"),
        CheckConstraint("price >= 0", name="ck_plan_price"),
    )
    default_package = db.relationship("MealPackage")

    @property
    def total_meals(self):
        return self.duration_days * self.meals_per_day

    @property
    def per_meal(self):
        return (self.price / self.total_meals).quantize(Decimal("0.01")) if self.total_meals else ZERO


class Subscription(TimestampMixin, db.Model):
    __tablename__ = "subscriptions"
    STATUSES = ("active", "paused", "completed", "cancelled")
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    plan_id = db.Column(db.Integer, db.ForeignKey("subscription_plans.id"), nullable=False)
    plan_name = db.Column(db.String(80), nullable=False)          # snapshot
    meal_type = db.Column(db.String(10), nullable=False)          # lunch | dinner | both
    start_date = db.Column(db.Date, nullable=False)
    end_date = db.Column(db.Date, nullable=False)
    address_id = db.Column(db.Integer, db.ForeignKey("addresses.id", ondelete="SET NULL"))
    delivery_address = db.Column(db.String(255))                 # snapshot
    lunch_slot = db.Column(db.String(20))
    dinner_slot = db.Column(db.String(20))
    default_package_id = db.Column(db.Integer, db.ForeignKey("meal_packages.id"))
    status = db.Column(db.String(20), nullable=False, default="active", index=True)
    total_meals = db.Column(db.Integer, nullable=False)
    price_paid = db.Column(Money, nullable=False)
    discount = db.Column(Money, nullable=False, default=ZERO)
    coupon_code = db.Column(db.String(30))
    payment_method = db.Column(db.String(20), nullable=False, default="cod")
    payment_status = db.Column(db.String(20), nullable=False, default="pending")
    paused_on = db.Column(db.Date)
    renewed_from_id = db.Column(db.Integer, db.ForeignKey("subscriptions.id"))

    __table_args__ = (
        CheckConstraint("meal_type IN ('lunch','dinner','both')", name="ck_sub_meal_type"),
        CheckConstraint("status IN ('active','paused','completed','cancelled')", name="ck_sub_status"),
        CheckConstraint("end_date >= start_date", name="ck_sub_dates"),
        CheckConstraint("price_paid >= 0", name="ck_sub_price"),
    )
    user = db.relationship("User", back_populates="subscriptions")
    plan = db.relationship("SubscriptionPlan")
    address = db.relationship("Address")
    default_package = db.relationship("MealPackage")
    meals = db.relationship("SubscriptionMeal", back_populates="subscription", cascade="all, delete-orphan",
                            order_by="[SubscriptionMeal.meal_date, SubscriptionMeal.meal_type]")
    payments = db.relationship("Payment", back_populates="subscription")

    @property
    def remaining_meals(self):
        today = today_ist()
        n = sum(1 for m in self.meals if m.status == "scheduled" and m.meal_date >= today)
        if self.status == "paused":
            n += sum(1 for m in self.meals if m.status == "paused")
        return n

    @property
    def consumed_meals(self):
        return sum(1 for m in self.meals if m.status in ("ordered", "delivered"))

    @property
    def skipped_meals(self):
        return sum(1 for m in self.meals if m.status == "skipped")

    @property
    def days_left(self):
        return max((self.end_date - today_ist()).days + 1, 0) if self.status in ("active", "paused") else 0

    @property
    def meal_type_label(self):
        return {"lunch": "Lunch", "dinner": "Dinner", "both": "Lunch + Dinner"}[self.meal_type]


class SubscriptionMeal(db.Model):
    __tablename__ = "subscription_meals"
    STATUSES = ("scheduled", "skipped", "paused", "ordered", "delivered", "cancelled", "missed")
    id = db.Column(db.Integer, primary_key=True)
    subscription_id = db.Column(db.Integer, db.ForeignKey("subscriptions.id", ondelete="CASCADE"),
                                nullable=False, index=True)
    meal_date = db.Column(db.Date, nullable=False, index=True)
    meal_type = db.Column(db.String(10), nullable=False)  # lunch | dinner
    status = db.Column(db.String(20), nullable=False, default="scheduled")
    package_id = db.Column(db.Integer, db.ForeignKey("meal_packages.id"))
    notes = db.Column(db.String(255))
    order_id = db.Column(db.Integer, db.ForeignKey("orders.id", ondelete="SET NULL"), unique=True)
    created_at = db.Column(db.DateTime, default=now_ist, nullable=False)

    __table_args__ = (
        UniqueConstraint("subscription_id", "meal_date", "meal_type", name="uq_sub_meal_date_type"),
        CheckConstraint("meal_type IN ('lunch','dinner')", name="ck_sub_meal_type2"),
    )
    subscription = db.relationship("Subscription", back_populates="meals")
    package = db.relationship("MealPackage")
    order = db.relationship("Order")


# =========================================================================== favourites
class FavouriteMeal(TimestampMixin, db.Model):
    __tablename__ = "favourite_meals"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name = db.Column(db.String(80), nullable=False)
    notes = db.Column(db.String(255))
    times_ordered = db.Column(db.Integer, nullable=False, default=0)
    __table_args__ = (UniqueConstraint("user_id", "name", name="uq_fav_user_name"),)
    user = db.relationship("User", back_populates="favourites")
    items = db.relationship("FavouriteMealItem", back_populates="favourite", cascade="all, delete-orphan")


class FavouriteMealItem(db.Model):
    __tablename__ = "favourite_meal_items"
    id = db.Column(db.Integer, primary_key=True)
    favourite_id = db.Column(db.Integer, db.ForeignKey("favourite_meals.id", ondelete="CASCADE"),
                             nullable=False, index=True)
    food_item_id = db.Column(db.Integer, db.ForeignKey("food_items.id", ondelete="CASCADE"), nullable=False)
    portion_name = db.Column(db.String(20), nullable=False, default="Regular")
    quantity = db.Column(db.Integer, nullable=False, default=1)
    __table_args__ = (CheckConstraint("quantity > 0 AND quantity <= 50", name="ck_fav_qty"),)
    favourite = db.relationship("FavouriteMeal", back_populates="items")
    food_item = db.relationship("FoodItem")


# =========================================================================== coupons
class Coupon(TimestampMixin, db.Model):
    __tablename__ = "coupons"
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(30), unique=True, nullable=False, index=True)
    description = db.Column(db.String(255))
    discount_type = db.Column(db.String(10), nullable=False)  # percent | fixed
    value = db.Column(Money, nullable=False)
    min_order_value = db.Column(Money, nullable=False, default=ZERO)
    max_discount = db.Column(Money)
    valid_from = db.Column(db.Date)
    expires_at = db.Column(db.Date)
    max_uses = db.Column(db.Integer)
    per_user_limit = db.Column(db.Integer, nullable=False, default=1)
    used_count = db.Column(db.Integer, nullable=False, default=0)
    new_customers_only = db.Column(db.Boolean, nullable=False, default=False)
    applies_to = db.Column(db.String(15), nullable=False, default="orders")  # orders | subscriptions | all
    is_active = db.Column(db.Boolean, nullable=False, default=True)

    __table_args__ = (
        CheckConstraint("discount_type IN ('percent','fixed')", name="ck_coupon_type"),
        CheckConstraint("value > 0", name="ck_coupon_value"),
        CheckConstraint("discount_type <> 'percent' OR value <= 10000", name="ck_coupon_pct"),  # <=100.00%
        CheckConstraint("applies_to IN ('orders','subscriptions','all')", name="ck_coupon_applies"),
        CheckConstraint("used_count >= 0", name="ck_coupon_used"),
    )

    @property
    def label(self):
        if self.discount_type == "percent":
            v = self.value.normalize()
            return f"{v:f}% off"
        from utils import fmt_inr
        return f"{fmt_inr(self.value)} off"


class CouponRedemption(db.Model):
    __tablename__ = "coupon_redemptions"
    id = db.Column(db.Integer, primary_key=True)
    coupon_id = db.Column(db.Integer, db.ForeignKey("coupons.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    order_id = db.Column(db.Integer, db.ForeignKey("orders.id", ondelete="CASCADE"))
    subscription_id = db.Column(db.Integer, db.ForeignKey("subscriptions.id", ondelete="CASCADE"))
    amount = db.Column(Money, nullable=False)
    created_at = db.Column(db.DateTime, default=now_ist, nullable=False)
    coupon = db.relationship("Coupon")


# =========================================================================== inventory
class InventoryItem(TimestampMixin, db.Model):
    __tablename__ = "inventory_items"
    UNITS = ("kg", "litre", "piece", "pack", "dozen")
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), unique=True, nullable=False)
    unit = db.Column(db.String(10), nullable=False, default="kg")
    quantity = db.Column(Quantity, nullable=False, default=Decimal("0"))  # may go negative = shortage
    min_level = db.Column(Quantity, nullable=False, default=Decimal("0"))
    purchase_price = db.Column(Money, nullable=False, default=ZERO)  # latest price per unit
    supplier = db.Column(db.String(120))

    __table_args__ = (
        CheckConstraint("min_level >= 0", name="ck_inv_min"),
        CheckConstraint("purchase_price >= 0", name="ck_inv_price"),
    )
    movements = db.relationship("StockMovement", back_populates="inventory_item",
                                order_by="StockMovement.created_at.desc()", cascade="all, delete-orphan")

    @property
    def is_low(self):
        return self.quantity <= self.min_level

    @property
    def stock_value(self):
        return (max(self.quantity, Decimal("0")) * self.purchase_price).quantize(Decimal("0.01"))


class RecipeIngredient(db.Model):
    """Quantity of an ingredient used by ONE Regular portion of a food item."""
    __tablename__ = "recipe_ingredients"
    id = db.Column(db.Integer, primary_key=True)
    food_item_id = db.Column(db.Integer, db.ForeignKey("food_items.id", ondelete="CASCADE"), nullable=False,
                             index=True)
    inventory_item_id = db.Column(db.Integer, db.ForeignKey("inventory_items.id", ondelete="CASCADE"),
                                  nullable=False, index=True)
    quantity = db.Column(Quantity, nullable=False)
    __table_args__ = (
        UniqueConstraint("food_item_id", "inventory_item_id", name="uq_recipe_pair"),
        CheckConstraint("quantity > 0", name="ck_recipe_qty"),
    )
    food_item = db.relationship("FoodItem", back_populates="recipe")
    inventory_item = db.relationship("InventoryItem")


class StockMovement(db.Model):
    __tablename__ = "stock_movements"
    TYPES = ("purchase", "consumption", "adjustment", "wastage", "return", "opening")
    id = db.Column(db.Integer, primary_key=True)
    inventory_item_id = db.Column(db.Integer, db.ForeignKey("inventory_items.id", ondelete="CASCADE"),
                                  nullable=False, index=True)
    movement_type = db.Column(db.String(20), nullable=False, index=True)
    change = db.Column(Quantity, nullable=False)        # signed
    balance_after = db.Column(Quantity, nullable=False)
    unit_cost = db.Column(Money)
    total_cost = db.Column(Money)
    supplier = db.Column(db.String(120))
    order_id = db.Column(db.Integer, db.ForeignKey("orders.id", ondelete="SET NULL"), index=True)
    note = db.Column(db.String(255))
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=now_ist, nullable=False, index=True)

    __table_args__ = (
        CheckConstraint("movement_type IN ('purchase','consumption','adjustment','wastage','return','opening')",
                        name="ck_movement_type"),
    )
    inventory_item = db.relationship("InventoryItem", back_populates="movements")
    created_by = db.relationship("User")
    order = db.relationship("Order")


class Expense(TimestampMixin, db.Model):
    __tablename__ = "expenses"
    CATEGORIES = ("rent", "salary", "electricity", "gas", "delivery", "marketing", "packaging", "misc")
    LABELS = {"rent": "Rent", "salary": "Staff salary", "electricity": "Electricity", "gas": "Gas / LPG",
              "delivery": "Delivery", "marketing": "Marketing", "packaging": "Packaging (bulk)",
              "misc": "Miscellaneous"}
    id = db.Column(db.Integer, primary_key=True)
    category = db.Column(db.String(20), nullable=False, index=True)
    amount = db.Column(Money, nullable=False)
    expense_date = db.Column(db.Date, nullable=False, index=True)
    description = db.Column(db.String(255))
    payment_mode = db.Column(db.String(20), nullable=False, default="cash")
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_expense_amount"),
        CheckConstraint("category IN ('rent','salary','electricity','gas','delivery','marketing','packaging',"
                        "'misc')", name="ck_expense_category"),
    )

    @property
    def category_label(self):
        return self.LABELS.get(self.category, self.category)


# =========================================================================== delivery
class DeliveryZone(TimestampMixin, db.Model):
    __tablename__ = "delivery_zones"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), unique=True, nullable=False)
    pincodes = db.Column(db.String(500), nullable=False)  # comma separated
    delivery_charge = db.Column(Money, nullable=False, default=ZERO)
    free_delivery_above = db.Column(Money)
    estimated_minutes = db.Column(db.Integer, nullable=False, default=40)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    __table_args__ = (CheckConstraint("delivery_charge >= 0", name="ck_zone_charge"),)

    @property
    def pincode_list(self):
        return [p.strip() for p in (self.pincodes or "").split(",") if p.strip()]

    def covers(self, pincode):
        return (pincode or "").strip() in self.pincode_list

    @classmethod
    def for_pincode(cls, pincode):
        for z in cls.query.filter_by(is_active=True).all():
            if z.covers(pincode):
                return z
        return None


class DeliveryAssignment(db.Model):
    __tablename__ = "delivery_assignments"
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, unique=True)
    rider_name = db.Column(db.String(80), nullable=False)
    rider_phone = db.Column(db.String(15), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="assigned")  # assigned | picked_up | delivered
    assigned_at = db.Column(db.DateTime, default=now_ist, nullable=False)
    picked_up_at = db.Column(db.DateTime)
    delivered_at = db.Column(db.DateTime)
    notes = db.Column(db.String(255))
    assigned_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    order = db.relationship("Order", back_populates="delivery_assignment")


# =========================================================================== feedback / notifications / wallet
class Review(db.Model):
    __tablename__ = "reviews"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    order_id = db.Column(db.Integer, db.ForeignKey("orders.id", ondelete="SET NULL"))
    rating = db.Column(db.Integer, nullable=False)
    comment = db.Column(db.String(1000))
    admin_reply = db.Column(db.String(1000))
    created_at = db.Column(db.DateTime, default=now_ist, nullable=False, index=True)
    __table_args__ = (
        CheckConstraint("rating >= 1 AND rating <= 5", name="ck_review_rating"),
        UniqueConstraint("user_id", "order_id", name="uq_review_user_order"),
    )
    user = db.relationship("User", back_populates="reviews")
    order = db.relationship("Order")


class Notification(db.Model):
    __tablename__ = "notifications"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), index=True)
    audience_role = db.Column(db.String(20), index=True)  # broadcast to a staff role when user_id is NULL
    title = db.Column(db.String(120), nullable=False)
    message = db.Column(db.String(500), nullable=False)
    link = db.Column(db.String(255))
    is_read = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, default=now_ist, nullable=False, index=True)


class WalletTransaction(db.Model):
    """Demo credits ledger (refunds of cancelled prepaid orders, admin goodwill credits)."""
    __tablename__ = "wallet_transactions"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    amount = db.Column(Money, nullable=False)  # signed
    balance_after = db.Column(Money, nullable=False)
    txn_type = db.Column(db.String(20), nullable=False)  # credit | debit | refund
    description = db.Column(db.String(255))
    order_id = db.Column(db.Integer, db.ForeignKey("orders.id", ondelete="SET NULL"))
    created_at = db.Column(db.DateTime, default=now_ist, nullable=False)
    user = db.relationship("User", back_populates="wallet_transactions")
