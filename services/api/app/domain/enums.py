"""Domain enumerations shared across models and API schemas."""

from __future__ import annotations

from enum import StrEnum


class VegType(StrEnum):
    """Dish dietary classification from the Twiggy Genie catalog."""

    VEG = "veg"
    NONVEG = "nonveg"
    EGG = "egg"


class DietaryPreference(StrEnum):
    """Supported user dietary preferences."""

    VEG = "veg"
    JAIN = "jain"
    EGGETARIAN = "eggetarian"
    NONVEG = "nonveg"


class Allergen(StrEnum):
    """Canonical allergen categories present in the Twiggy Genie dataset."""

    DAIRY = "dairy"
    EGG = "egg"
    GLUTEN = "gluten"
    PEANUT = "peanut"
    SHELLFISH = "shellfish"
    SOY = "soy"
    TREE_NUT = "tree_nut"


class OrderStatus(StrEnum):
    """Lifecycle states for a placed customer order."""

    PLACED = "PLACED"
    ACCEPTED = "ACCEPTED"
    PREPARING = "PREPARING"
    OUT_FOR_DELIVERY = "OUT_FOR_DELIVERY"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"


class DeliveryTrackingStatus(StrEnum):
    """Delivery tracking states exposed for fulfillment updates."""

    PENDING = "PENDING"
    PREPARING = "PREPARING"
    PICKED_UP = "PICKED_UP"
    OUT_FOR_DELIVERY = "OUT_FOR_DELIVERY"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"
