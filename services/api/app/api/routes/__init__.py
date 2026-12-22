"""FastAPI route modules."""

from app.api.routes.addresses import router as addresses_router
from app.api.routes.auth import router as auth_router
from app.api.routes.cart import router as cart_router
from app.api.routes.orders import router as orders_router
from app.api.routes.profile import router as profile_router
from app.api.routes.restaurants import router as restaurants_router

__all__ = [
    "addresses_router",
    "auth_router",
    "cart_router",
    "orders_router",
    "profile_router",
    "restaurants_router",
]
