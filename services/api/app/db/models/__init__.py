"""ORM model registry.

Importing this package registers all tables on `Base.metadata` for Alembic
autogeneration and test schema creation.
"""

from app.db.models.cart import CartItemModel, CartModel
from app.db.models.catalog import DishModel, RestaurantModel
from app.db.models.order import (
    DeliveryModel,
    OrderConfirmationModel,
    OrderItemModel,
    OrderModel,
)
from app.db.models.user import AddressModel, UserModel, UserProfileModel

__all__ = [
    "AddressModel",
    "CartItemModel",
    "CartModel",
    "DeliveryModel",
    "DishModel",
    "OrderConfirmationModel",
    "OrderItemModel",
    "OrderModel",
    "RestaurantModel",
    "UserModel",
    "UserProfileModel",
]
