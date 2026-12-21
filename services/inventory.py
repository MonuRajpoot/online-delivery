"""Ingredient inventory.

How ingredient usage is calculated
----------------------------------
* Every food item has a recipe: ``RecipeIngredient.quantity`` = amount of an
  ingredient used by ONE **Regular** portion (e.g. Plain Roti -> 0.040 kg flour).
* A portion scales usage by its ``quantity_factor`` (defaults: Small 0.7, Regular 1, Large 1.5;
  editable per item).
* Usage for an order line = recipe qty x portion factor x quantity ordered.
* Packages consume the recipes of their component items (Regular portions).
* Daily specials have no recipe in this prototype and are not deducted.
* Stock is deducted ONCE when an order is **accepted** (confirmed by the kitchen).
  If that order is later cancelled, exactly what was deducted is returned (movement type
  "return", at the same unit cost) - even if the recipe was edited in between.
* Stock can go negative - that signals a shortage and shows as an alert.
"""
from collections import defaultdict
from decimal import Decimal

from extensions import db
from models import FoodItem, InventoryItem, StockMovement
from utils import ValidationError, now_ist

TWO = Decimal("0.01")
Q3 = Decimal("0.001")


def record_movement(item, change, movement_type, unit_cost=None, total_cost=None, note=None, order=None,
                    user=None, supplier=None):
    change = Decimal(change).quantize(Q3)
    if change == 0:
        raise ValidationError("Quantity must not be zero.")
    item.quantity = (item.quantity + change).quantize(Q3)
    item.updated_at = now_ist()
    mv = StockMovement(inventory_item=item, movement_type=movement_type, change=change,
                       balance_after=item.quantity, unit_cost=unit_cost, total_cost=total_cost, note=note,
                       order_id=order.id if order is not None else None,
                       created_by_id=user.id if user is not None else None, supplier=supplier)
    db.session.add(mv)
    return mv


def purchase_stock(item, qty, unit_price, supplier=None, note=None, user=None):
    if qty <= 0:
        raise ValidationError("Purchased quantity must be greater than zero.")
    if unit_price < 0:
        raise ValidationError("Purchase price cannot be negative.")
    total = (qty * unit_price).quantize(TWO)
    item.purchase_price = unit_price
    if supplier:
        item.supplier = supplier
    return record_movement(item, qty, "purchase", unit_cost=unit_price, total_cost=total,
                           note=note or "Stock purchase", user=user, supplier=supplier or item.supplier)


def reduce_stock(item, qty, reason="wastage", note=None, user=None):
    if reason not in ("wastage", "adjustment", "consumption"):
        raise ValidationError("Invalid reason.")
    if qty <= 0:
        raise ValidationError("Quantity to reduce must be greater than zero.")
    if qty > item.quantity:
        raise ValidationError(f"Cannot reduce {qty} {item.unit}; only {item.quantity} {item.unit} in stock.")
    return record_movement(item, -qty, reason, unit_cost=item.purchase_price,
                           total_cost=(qty * item.purchase_price).quantize(TWO), note=note, user=user)


def set_counted_stock(item, counted, note=None, user=None):
    if counted < 0:
        raise ValidationError("Counted stock cannot be negative.")
    diff = counted - item.quantity
    if diff == 0:
        raise ValidationError("Stock already matches the counted quantity.")
    return record_movement(item, diff, "adjustment", note=note or "Physical stock count", user=user)


def consumption_for_order(order):
    """Return {inventory_item_id: Decimal qty} that an order uses."""
    need = defaultdict(lambda: Decimal("0"))
    for oi in order.items:
        if oi.kind == "item" and oi.food_item_id:
            fi = db.session.get(FoodItem, oi.food_item_id)
            if fi:
                for ri in fi.recipe:
                    need[ri.inventory_item_id] += ri.quantity * oi.quantity_factor * oi.quantity
        elif oi.kind == "package":
            for comp in oi.component_list:
                fi = db.session.get(FoodItem, comp.get("food_item_id"))
                if fi:
                    for ri in fi.recipe:
                        need[ri.inventory_item_id] += ri.quantity * Decimal(comp.get("quantity", 1)) * oi.quantity
    return {k: v.quantize(Q3) for k, v in need.items() if v > 0}


def consume_for_order(order, user=None):
    if order.inventory_deducted:
        return []
    moves = []
    for inv_id, qty in consumption_for_order(order).items():
        item = db.session.get(InventoryItem, inv_id)
        moves.append(record_movement(item, -qty, "consumption", unit_cost=item.purchase_price,
                                     total_cost=(qty * item.purchase_price).quantize(TWO),
                                     note=f"Order {order.order_number}", order=order, user=user))
    order.inventory_deducted = True
    return moves


def restore_for_order(order, user=None):
    """Return to stock exactly what this order's consumption movements took out.

    Using the recorded movements (not today's recipe) keeps stock correct when a recipe or portion
    factor was edited between acceptance and cancellation.
    """
    if not order.inventory_deducted:
        return []
    net = defaultdict(lambda: Decimal("0"))
    unit_cost = {}
    for mv in StockMovement.query.filter(StockMovement.order_id == order.id,
                                         StockMovement.movement_type.in_(("consumption", "return"))).all():
        net[mv.inventory_item_id] += mv.change
        if mv.movement_type == "consumption" and mv.unit_cost is not None:
            unit_cost[mv.inventory_item_id] = mv.unit_cost
    moves = []
    for inv_id, change in net.items():
        if change >= 0:
            continue
        qty = -change
        item = db.session.get(InventoryItem, inv_id)
        cost = unit_cost.get(inv_id)
        moves.append(record_movement(item, qty, "return", unit_cost=cost,
                                     total_cost=(qty * cost).quantize(TWO) if cost is not None else None,
                                     note=f"Order {order.order_number} cancelled", order=order, user=user))
    order.inventory_deducted = False
    return moves


def low_stock_items():
    return [i for i in InventoryItem.query.order_by(InventoryItem.name).all() if i.is_low]
