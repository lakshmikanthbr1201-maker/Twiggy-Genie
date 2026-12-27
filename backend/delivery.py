"""Profile-scoped PostgreSQL delivery estimates without routing or geocoding."""

from math import cos, radians

from sqlalchemy import BigInteger, case, cast, func, null

from backend.config import DeliverySettings
from backend.models import Dish, Restaurant, UserProfile


def dish_eta_minutes(profile: UserProfile | None):
    if profile is None or profile.latitude is None or profile.longitude is None:
        return cast(null(), BigInteger)

    settings = DeliverySettings()
    latitude = float(profile.latitude)
    restaurant_lat = func.radians(Restaurant.lat)
    latitude_delta = restaurant_lat - radians(latitude)
    longitude_delta = func.radians(Restaurant.lng) - radians(float(profile.longitude))
    chord = func.power(func.sin(latitude_delta / 2.0), 2) + (
        cos(radians(latitude)) * func.cos(restaurant_lat) * func.power(func.sin(longitude_delta / 2.0), 2)
    )
    distance_km = 2 * 6371.0088 * func.asin(func.sqrt(func.least(1.0, func.greatest(0.0, chord))))
    travel_minutes = distance_km * (60 * settings.delivery_route_multiplier / settings.delivery_speed_kmh)
    return case((Restaurant.is_open.is_(True), cast(func.ceil(Dish.prep_minutes + travel_minutes), BigInteger)))
