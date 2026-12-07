from app.exceptions.base import AppException

class OrderNotFoundError(AppException):
    status_code = 404

    def __init__(self, order_id: int):
        super().__init__(message=f"Order with ID '{order_id}' was not found.")


class InvalidOrderStateError(AppException):
    status_code = 409

class OrderItemLimitError(AppException):
    status_code = 422
