"""Demo data for the live deployment.

    python -m scripts.seed                    # seed only if the database is empty
    python -m scripts.seed --reset --confirm  # wipe everything, then seed again

Orders are created through OrderService, so stock levels, totals and the
price-at-purchase snapshot go through the same rules as real traffic. The data is
deterministic: every run produces the same catalogue, customers and orders.
"""

import argparse
import random
import sys
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from app.core.constants import LOW_STOCK_THRESHOLD
from app.core.database import SessionLocal, engine
from app.core.unit_of_work import UnitOfWork
from app.models.customer import Customer
from app.models.order import Order
from app.models.product import Product
from app.schemas.order import OrderCreate, OrderItemCreate
from app.services.order_service import OrderService

# (name, sku, price in INR, stock to show on the dashboard after the order history)
PRODUCTS = [
    ("Wireless Mouse", "ELE-1001", 799, 120),
    ("Mechanical Keyboard", "ELE-1002", 3499, 45),
    ("27-inch 4K Monitor", "ELE-1003", 24999, 14),
    ("USB-C Hub 7-in-1", "ELE-1004", 1899, 60),
    ("Noise-Cancelling Headphones", "ELE-1005", 8999, 7),   # low stock
    ("Webcam 1080p", "ELE-1006", 2499, 33),
    ("Portable SSD 1TB", "ELE-1007", 7499, 5),               # low stock
    ("Laptop Stand (Aluminium)", "OFF-2001", 1599, 80),
    ("Ergonomic Office Chair", "OFF-2002", 12999, 11),
    ("Standing Desk Frame", "OFF-2003", 18999, 6),            # low stock
    ("Desk Lamp LED", "OFF-2004", 1199, 95),
    ("Whiteboard 4x3 ft", "OFF-2005", 2799, 18),
    ("A4 Paper Ream (500 sheets)", "STA-3001", 349, 400),
    ("Gel Pens (Pack of 10)", "STA-3002", 199, 260),
    ("Spiral Notebook A5", "STA-3003", 99, 520),
    ("Sticky Notes (Pack of 12)", "STA-3004", 249, 9),         # low stock
    ("Stapler Heavy Duty", "STA-3005", 449, 70),
    ("Label Printer", "ELE-1008", 5999, 0),                   # out of stock
    ("Ethernet Cable Cat6 (10 m)", "NET-4001", 499, 150),
    ("Wi-Fi 6 Router", "NET-4002", 4999, 22),
    ("Network Switch 8-port", "NET-4003", 2999, 3),           # low stock
    ("UPS 650VA", "NET-4004", 4299, 16),
    ("Power Strip 6-socket", "NET-4005", 899, 110),
    ("HDMI Cable 2 m", "NET-4006", 299, 8),                   # low stock
]

CUSTOMERS = [
    ("Aarav Sharma", "aarav.sharma@example.com", "+91 98765 10001"),
    ("Priya Nair", "priya.nair@example.com", "+91 98765 10002"),
    ("Rohan Gupta", "rohan.gupta@example.com", "+91 98765 10003"),
    ("Ananya Iyer", "ananya.iyer@example.com", "+91 98765 10004"),
    ("Kabir Khan", "kabir.khan@example.com", "+91 98765 10005"),
    ("Diya Patel", "diya.patel@example.com", "+91 98765 10006"),
    ("Vihaan Reddy", "vihaan.reddy@example.com", "+91 98765 10007"),
    ("Ishita Rao", "ishita.rao@example.com", "+91 98765 10008"),
    ("Neha Kulkarni", "neha.kulkarni@example.com", "+91 98765 10009"),
    ("Arjun Mehta", "arjun.mehta@example.com", "+91 98765 10010"),
    ("Sneha Pillai", "sneha.pillai@example.com", "+91 98765 10011"),
    ("Karthik Subramanian", "karthik.s@example.com", "+91 98765 10012"),
]

ORDER_COUNT = 34
CANCELLED_ORDER_COUNT = 4
HISTORY_DAYS = 30


def reset_database() -> None:
    with engine.begin() as conn:
        if engine.dialect.name == "postgresql":
            conn.execute(
                text("TRUNCATE order_items, orders, customers, products RESTART IDENTITY CASCADE")
            )
        else:
            for table in ("order_items", "orders", "customers", "products"):
                conn.execute(text(f"DELETE FROM {table}"))


def plan_orders(rng: random.Random):
    """Decide the order history up front so starting stock can be derived from it."""
    # Keep deliberately low/out-of-stock products out of the history, so the
    # dashboard shows the stock levels written in PRODUCTS.
    sellable = [
        i for i, p in enumerate(PRODUCTS) if p[3] > LOW_STOCK_THRESHOLD
    ]
    plans = []
    for n in range(ORDER_COUNT):
        lines = {}
        for product_idx in rng.sample(sellable, k=rng.randint(1, 4)):
            lines[product_idx] = rng.randint(1, 5)
        plans.append(
            {
                "customer_idx": rng.randrange(len(CUSTOMERS)),
                "lines": lines,
                "cancelled": n % (ORDER_COUNT // CANCELLED_ORDER_COUNT) == 3,
                "days_ago": rng.randint(0, HISTORY_DAYS - 1),
            }
        )
    return plans


def seed() -> None:
    rng = random.Random(42)
    plans = plan_orders(rng)

    # Cancelled orders give their stock back, so only the others reduce stock.
    sold = {i: 0 for i in range(len(PRODUCTS))}
    for plan in plans:
        if not plan["cancelled"]:
            for product_idx, qty in plan["lines"].items():
                sold[product_idx] += qty

    session = SessionLocal()
    try:
        # Start from (final stock + units sold) so the history is consistent.
        # Cancelled orders need headroom while they are open, hence the buffer.
        products = []
        for i, (name, sku, price, final_stock) in enumerate(PRODUCTS):
            product = Product(
                name=name, sku=sku, price=price, stock_quantity=final_stock + sold[i] + 25
            )
            products.append(product)
        customers = [Customer(name=n, email=e, phone=p) for n, e, p in CUSTOMERS]
        session.add_all(products + customers)
        session.commit()
        product_ids = [p.id for p in products]
        customer_ids = [c.id for c in customers]

        created_at: dict[int, datetime] = {}
        now = datetime.now(timezone.utc)
        for plan in plans:
            svc = OrderService(UnitOfWork(session=session))
            order = svc.create_order(
                OrderCreate(
                    customer_id=customer_ids[plan["customer_idx"]],
                    items=[
                        OrderItemCreate(product_id=product_ids[i], quantity=q)
                        for i, q in plan["lines"].items()
                    ],
                )
            )
            if plan["cancelled"]:
                svc.cancel_order(order.id)
            created_at[order.id] = now - timedelta(
                days=plan["days_ago"], hours=rng.randint(0, 23), minutes=rng.randint(0, 59)
            )

        # Spread orders over the last 30 days instead of all being "just now".
        for order_id, ts in created_at.items():
            session.get(Order, order_id).created_at = ts

        # Remove the headroom buffer so stock matches PRODUCTS exactly.
        for i, product in enumerate(products):
            session.refresh(product)
            product.stock_quantity = PRODUCTS[i][3]
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--reset", action="store_true", help="delete all existing data first")
    parser.add_argument("--confirm", action="store_true", help="required together with --reset")
    args = parser.parse_args()

    if args.reset and not args.confirm:
        print("--reset deletes ALL data; add --confirm if you mean it.", file=sys.stderr)
        return 2

    if args.reset:
        reset_database()
    else:
        with SessionLocal() as session:
            if session.query(Product).count() > 0:
                print("Database already has data; nothing to do (use --reset --confirm to rebuild).")
                return 0

    seed()
    with SessionLocal() as session:
        low = session.query(Product).filter(Product.stock_quantity <= LOW_STOCK_THRESHOLD).count()
        print(
            f"Seeded {session.query(Product).count()} products ({low} low stock), "
            f"{session.query(Customer).count()} customers, {session.query(Order).count()} orders."
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
