"""Concurrency guarantees. These need real row locks, so they run on Postgres only
(set TEST_DATABASE_URL); on SQLite they are skipped."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy.orm import sessionmaker

from app.core.unit_of_work import UnitOfWork
from app.exceptions.base import AppException
from app.models.customer import Customer
from app.models.product import Product
from app.schemas.order import OrderCreate, OrderItemCreate
from app.services.order_service import OrderService

pytestmark = pytest.mark.skipif(
    "sqlite" in str(__import__("os").environ.get("TEST_DATABASE_URL", "sqlite")),
    reason="needs Postgres row locking (set TEST_DATABASE_URL)",
)


@pytest.fixture
def session_factory(db_engine):
    return sessionmaker(autocommit=False, autoflush=False, bind=db_engine)


def _seed(session_factory, stocks):
    with session_factory() as s:
        customer = Customer(name="C", email="c@example.com", phone="1")
        products = [
            Product(name=f"P{i}", sku=f"SKU-{i}", price=10, stock_quantity=q)
            for i, q in enumerate(stocks)
        ]
        s.add(customer)
        s.add_all(products)
        s.commit()
        return customer.id, [p.id for p in products]


def _service(session_factory):
    return OrderService(UnitOfWork(session=session_factory()))


def _run_parallel(n, fn):
    barrier = Barrier(n)

    def task(i):
        barrier.wait()  # release all threads at the same moment
        return fn(i)

    with ThreadPoolExecutor(max_workers=n) as pool:
        return list(pool.map(task, range(n)))


def _stock(session_factory, product_id):
    with session_factory() as s:
        return s.get(Product, product_id).stock_quantity


def test_overselling_is_impossible(session_factory):
    customer_id, (pid,) = _seed(session_factory, [10])

    def place(_):
        svc = _service(session_factory)
        try:
            svc.create_order(
                OrderCreate(customer_id=customer_id, items=[OrderItemCreate(product_id=pid, quantity=1)])
            )
            return "ok"
        except AppException as exc:
            return exc.status_code
        finally:
            svc.uow.session.close()

    results = _run_parallel(25, place)
    assert results.count("ok") == 10
    assert results.count(422) == 15  # InsufficientStockError
    assert _stock(session_factory, pid) == 0


def test_double_cancel_restores_stock_once(session_factory):
    customer_id, (pid,) = _seed(session_factory, [10])
    svc = _service(session_factory)
    order = svc.create_order(
        OrderCreate(customer_id=customer_id, items=[OrderItemCreate(product_id=pid, quantity=4)])
    )
    svc.uow.session.close()  # release its read transaction so teardown can drop tables
    assert _stock(session_factory, pid) == 6

    def cancel(_):
        s = _service(session_factory)
        try:
            s.cancel_order(order.id)
            return "ok"
        except AppException as exc:
            return exc.status_code
        finally:
            s.uow.session.close()

    results = _run_parallel(8, cancel)
    assert results.count("ok") == 1
    assert results.count(409) == 7
    assert _stock(session_factory, pid) == 10  # restored exactly once, not 6 + 4*8


def test_opposite_product_order_does_not_deadlock(session_factory):
    customer_id, (a, b) = _seed(session_factory, [1000, 1000])

    def place(i):
        items = [OrderItemCreate(product_id=a, quantity=1), OrderItemCreate(product_id=b, quantity=1)]
        if i % 2:
            items.reverse()  # half the requests list the products in the opposite order
        svc = _service(session_factory)
        try:
            svc.create_order(OrderCreate(customer_id=customer_id, items=items))
            return "ok"
        finally:
            svc.uow.session.close()

    # A deadlock would make Postgres abort one transaction and raise here.
    assert _run_parallel(20, place) == ["ok"] * 20
    assert _stock(session_factory, a) == 980
    assert _stock(session_factory, b) == 980
