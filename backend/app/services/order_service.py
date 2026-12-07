import logging

from app.core.constants import DEFAULT_PAGE_SIZE
from app.core.unit_of_work import UnitOfWork
from app.domain.inventory import InventoryDomain
from app.domain.ordering import OrderDomain
from app.domain.pricing import PricingDomain
from app.exceptions.customers import CustomerNotFoundError
from app.exceptions.orders import OrderNotFoundError
from app.exceptions.products import ProductNotFoundError
from app.models.order import Order, OrderStatus
from app.models.order_item import OrderItem
from app.schemas.order import OrderCreate

logger = logging.getLogger(__name__)


class OrderService:
    def __init__(self, uow: UnitOfWork):
        self.uow = uow

    def list_orders(self, page=1, limit=DEFAULT_PAGE_SIZE):
        return self.uow.orders.paginated_with_details(skip=(page - 1) * limit, limit=limit)

    def get_order(self, order_id: int) -> Order:
        order = self.uow.orders.get_with_details(order_id)
        if not order:
            raise OrderNotFoundError(order_id)
        return order

    def _get_order_locked(self, order_id: int) -> Order:
        """Load an order holding a row lock, so concurrent cancel/delete calls
        on the same order run one after another instead of both restoring stock."""
        order = self.uow.orders.get_for_update(order_id)
        if not order:
            raise OrderNotFoundError(order_id)
        return order

    def _restore_stock(self, order: Order) -> None:
        """Give an order's stock back, locking products in ascending id order."""
        for item in sorted(order.items, key=lambda i: i.product_id):
            product = self.uow.products.get_for_update(item.product_id)
            if product:
                InventoryDomain.restore_stock(product, item.quantity)

    def create_order(self, payload: OrderCreate) -> Order:
        OrderDomain.validate_item_limit(len(payload.items))
        customer = self.uow.customers.get(payload.customer_id)
        if not customer:
            raise CustomerNotFoundError(f"Customer {payload.customer_id} not found.")
        try:
            order = Order(customer_id=payload.customer_id,
                          status=OrderStatus.PENDING, total_amount=0)
            self.uow.orders.add(order)
            line_totals = []
            # Lock products in ascending id order. Two orders that contain the same
            # products in different request order would otherwise lock them in
            # opposite order and deadlock.
            for line in sorted(payload.items, key=lambda l: l.product_id):
                product = self.uow.products.get_for_update(line.product_id)
                if not product:
                    raise ProductNotFoundError(f"Product {line.product_id} not found.")
                InventoryDomain.validate_stock(product, line.quantity)
                InventoryDomain.deduct_stock(product, line.quantity)
                line_totals.append(PricingDomain.line_total(product, line.quantity))
                self.uow.orders.add_item(OrderItem(
                    order_id=order.id, product_id=product.id,
                    quantity=line.quantity, price_at_purchase=product.price,
                ))
            order.total_amount = PricingDomain.order_total(line_totals)
            order.status = OrderStatus.COMPLETED
            self.uow.commit()
        except Exception:
            self.uow.rollback()
            raise
        logger.info("order_created", extra={"order_id": order.id, "total": str(order.total_amount)})
        return self.uow.orders.get_with_details(order.id)

    def cancel_order(self, order_id: int) -> Order:
        try:
            order = self._get_order_locked(order_id)
            OrderDomain.assert_cancellable(order)
            self._restore_stock(order)
            order.status = OrderStatus.CANCELLED
            self.uow.commit()
        except Exception:
            self.uow.rollback()
            raise
        return self.uow.orders.get_with_details(order_id)

    def delete_order(self, order_id: int) -> None:
        try:
            order = self._get_order_locked(order_id)
            if order.status != OrderStatus.CANCELLED:
                self._restore_stock(order)
            self.uow.orders.delete(order)
            self.uow.commit()
        except Exception:
            self.uow.rollback()
            raise