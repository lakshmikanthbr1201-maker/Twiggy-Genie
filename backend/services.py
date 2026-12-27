"""Catalog and account database operations."""

from decimal import Decimal
from uuid import UUID

from sqlalchemy import case, false, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, undefer

from backend.delivery import dish_eta_minutes
from backend.models import Dish, Order, OrderItem, Restaurant, User, UserProfile
from backend.schemas import CatalogFilters, DishFilters, Diet, RestaurantFilters


DIET_TYPES = {"veg": {"veg"}, "nonveg": {"nonveg"}, "egg": {"veg", "egg"}, "jain": {"veg"}, "vegan": set()}
CATALOG_ALLERGENS = {"dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"}
ALLERGEN_ALIASES = {
    "eggs": "egg", "milk": "dairy", "peanuts": "peanut", "groundnut": "peanut",
    "groundnuts": "peanut", "soya": "soy", "tree_nuts": "tree_nut",
}
EMPTY_ALLERGENS = {"none", "null", "not_provided", "no_allergies", "no_known_allergies"}
BREAKFAST_NAMES = r"\m(?:dosa|idli|uttapam|poha|upma|medu vada|appam|paratha|misal pav)\M"


def normalize_allergens(values) -> set[str]:
    return {ALLERGEN_ALIASES.get(value, value) for value in values if value and value not in EMPTY_ALLERGENS}


def profile_allergens(profile: UserProfile | None) -> set[str]:
    return normalize_allergens((*profile.allergens, *profile.other_allergies)) if profile is not None else set()


class CommerceError(Exception):
    def __init__(
        self, status: int, code: str, message: str, *, details: dict[str, str | list[str]] | None = None,
    ):
        super().__init__(message)
        self.status = status
        self.code = code
        self.details = details


def location_conditions(filters: CatalogFilters, profile: UserProfile | None):
    conditions = []
    city = filters.city if filters.city is not None else profile.city if profile and not filters.across_cities else None
    if city is not None:
        conditions.append(func.lower(Restaurant.city) == func.lower(city))
    if filters.cuisine is not None:
        conditions.append(func.lower(Restaurant.cuisine) == func.lower(filters.cuisine))
    return conditions


def dish_safety_conditions(
    profile: UserProfile | None, *, diet: Diet | None = None, jain_friendly: bool | None = None,
    excluded_allergens: tuple[str, ...] = (), use_diet_default: bool = False, require_allergen_data: bool = False,
    check_allergens: bool = True,
):
    conditions = []
    profile_diet = profile.diet if profile is not None else None
    if profile_diet == "vegan" or diet == "vegan":
        # No dish in the source carries a verified vegan label.
        return [false()]
    if profile_diet in {"veg", "egg", "jain"}:
        conditions.append(Dish.veg_type.in_(sorted(DIET_TYPES[profile_diet])))
    if diet is None and use_diet_default and profile_diet == "nonveg" and jain_friendly is not True:
        diet = "nonveg"
    if diet is not None:
        conditions.append(Dish.veg_type.in_(sorted(DIET_TYPES[diet])))
    if profile_diet == "jain" or diet == "jain":
        conditions.append(Dish.jain_friendly.is_(True))
    if jain_friendly is not None:
        conditions.append(Dish.jain_friendly.is_(jain_friendly))
    if not check_allergens:
        return conditions

    saved_allergens = profile_allergens(profile)
    excluded = normalize_allergens(excluded_allergens) | saved_allergens
    if excluded:
        canonical = {ALLERGEN_ALIASES.get(label, label) for label in excluded}
        if canonical - CATALOG_ALLERGENS:
            # The catalog cannot evaluate an allergy outside its known vocabulary.
            return [false()]
        labels = canonical | {alias for alias, label in ALLERGEN_ALIASES.items() if label in canonical}
        conditions.append(~Dish.allergens.overlap(sorted(labels)))
        if require_allergen_data or saved_allergens:
            conditions.append(func.cardinality(Dish.allergens) > 0)
    return conditions


def matching_menu_exists(*conditions):
    return select(1).where(Dish.restaurant_id == Restaurant.id, *conditions).correlate(Restaurant).exists()


def restaurant_eta(eta, conditions):
    return select(func.min(eta)).where(Dish.restaurant_id == Restaurant.id, *conditions).correlate(Restaurant).scalar_subquery()


def dish_name_condition(name: str):
    return func.lower(Dish.name).contains(name.casefold(), autoescape=True)


def restaurant_detail(session: Session, restaurant_id: str, profile: UserProfile | None):
    eta = restaurant_eta(dish_eta_minutes(profile), dish_safety_conditions(profile))
    query = select(*Restaurant.__table__.columns, eta.label("delivery_eta_minutes")).where(Restaurant.id == restaurant_id)
    return session.execute(query).mappings().one_or_none()


def search_restaurants(
    session: Session, filters: RestaurantFilters, profile: UserProfile | None, *, max_dish_price: Decimal | None = None,
    diet: Diet | None = None, excluded_allergens: tuple[str, ...] = (), require_allergen_data: bool = False,
    dish_name: str | None = None, spice_level: int | None = None, max_prep_minutes: int | None = None,
):
    query = select(*Restaurant.__table__.columns).where(*location_conditions(filters, profile))
    if filters.name is not None:
        query = query.where(func.lower(Restaurant.name) == func.lower(filters.name))
    if filters.min_rating is not None:
        query = query.where(Restaurant.rating >= filters.min_rating)
    if filters.price_band is not None:
        query = query.where(Restaurant.price_band == filters.price_band)
    if filters.max_price_band is not None:
        query = query.where(Restaurant.price_band <= filters.max_price_band)
    if filters.is_open is not None:
        query = query.where(Restaurant.is_open.is_(filters.is_open))

    budget = max_dish_price
    if budget is None and profile is not None:
        budget = profile.default_budget
    menu_conditions = [Dish.price <= budget] if budget is not None else []
    if dish_name is not None:
        menu_conditions.append(dish_name_condition(dish_name))
    if spice_level is not None:
        menu_conditions.append(Dish.spice_level == spice_level)
    if max_prep_minutes is not None:
        menu_conditions.append(Dish.prep_minutes <= max_prep_minutes)
    safety = dict(excluded_allergens=excluded_allergens, require_allergen_data=require_allergen_data)
    eligible = dish_safety_conditions(profile, diet=diet, use_diet_default=True, **safety) + menu_conditions
    if filters.vegetarian_friendly is not None:
        vegetarian_conditions = [
            *dish_safety_conditions(profile, diet="veg", **safety),
            *dish_safety_conditions(None, diet=diet), *menu_conditions,
        ]
        vegetarian = matching_menu_exists(*vegetarian_conditions)
        query = query.where(vegetarian if filters.vegetarian_friendly else ~vegetarian)
        if filters.vegetarian_friendly:
            eligible = vegetarian_conditions
    if filters.vegetarian_friendly is not True:
        if eligible:
            query = query.where(matching_menu_exists(*eligible))
    eta_profile = profile if not filters.across_cities or filters.max_delivery_eta is not None else None
    eta = restaurant_eta(dish_eta_minutes(eta_profile), eligible)
    if filters.max_delivery_eta is not None:
        query = query.where(eta <= filters.max_delivery_eta)
    query = query.add_columns(eta.label("delivery_eta_minutes"))
    return session.execute(query.order_by(Restaurant.id).offset(filters.offset).limit(filters.limit)).mappings().all()


def dish_catalog_query(eta):
    return select(*Dish.__table__.columns, Restaurant.is_open.label("is_orderable"), eta.label("delivery_eta_minutes")).join(
        Restaurant, Restaurant.id == Dish.restaurant_id,
    )


def search_dishes(
    session: Session, filters: DishFilters, profile: UserProfile | None, *, require_allergen_data: bool = False,
    similar_to: str | None = None, personalize: bool = False, history_owner: UUID | None = None,
):
    eta = dish_eta_minutes(profile if not filters.across_cities or filters.max_delivery_eta is not None else None)
    query = dish_catalog_query(eta).where(
        Restaurant.is_open.is_(True),
        *location_conditions(filters, profile),
        *dish_safety_conditions(
            profile, diet=filters.diet, jain_friendly=filters.jain_friendly,
            excluded_allergens=tuple(filters.excluded_allergens), use_diet_default=True,
            require_allergen_data=require_allergen_data or filters.require_allergen_data,
        ),
    )
    if filters.include_restaurant:
        query = query.add_columns(Restaurant.name.label("restaurant_name"), Restaurant.city.label("restaurant_city"),
                                  Restaurant.cuisine.label("restaurant_cuisine"))
    if filters.restaurant_id is not None:
        query = query.where(Dish.restaurant_id == filters.restaurant_id)
    if filters.restaurant_name is not None:
        query = query.where(func.lower(Restaurant.name) == func.lower(filters.restaurant_name))
    if filters.dish_name is not None:
        query = query.where(dish_name_condition(filters.dish_name))
    if filters.meal == "breakfast":
        query = query.where(func.lower(Dish.name).op("~")(BREAKFAST_NAMES))
    if similar_to is not None:
        reference_cuisines = select(Restaurant.cuisine).join(Dish).where(dish_name_condition(similar_to)).correlate(None)
        query = query.where(Restaurant.cuisine.in_(reference_cuisines), ~dish_name_condition(similar_to))
    if filters.max_delivery_eta is not None:
        query = query.where(eta <= filters.max_delivery_eta)
    if filters.min_rating is not None:
        query = query.where(Dish.rating >= filters.min_rating)
    price_cap = filters.max_price
    if price_cap is None and profile is not None:
        price_cap = profile.default_budget
    if price_cap is not None:
        query = query.where(Dish.price <= price_cap)
    if filters.spice_level is not None:
        query = query.where(Dish.spice_level == filters.spice_level)
    if filters.max_prep_minutes is not None:
        query = query.where(Dish.prep_minutes <= filters.max_prep_minutes)
    # Show one match per restaurant before showing more dishes from the same venue.
    ordering = [Dish.id] if filters.sort == "catalog" else [Dish.rating.desc(), Dish.id]
    if filters.sort == "relevance" and filters.dish_name:
        name = func.lower(Dish.name)
        term = filters.dish_name.casefold()
        ordering.insert(0, case((name == term, 0), (name.startswith(term, autoescape=True), 1), else_=2))
    if filters.across_cities and filters.sort != "rating":
        ordering = [func.row_number().over(partition_by=Restaurant.id, order_by=ordering), *ordering]
    if history_owner is not None:
        if profile is not None and not profile.use_order_history:
            return []
        history = select(
            OrderItem.dish_id, func.count().label("completed_orders"),
            func.mode().within_group(OrderItem.quantity).label("usual_quantity"),
            func.max(Order.created_at).label("last_ordered"),
        ).join(Order, Order.id == OrderItem.order_id).where(Order.user_id == history_owner, Order.status == "delivered")
        if profile is not None and profile.order_memory_since is not None:
            history = history.where(Order.created_at > profile.order_memory_since)
        history = history.group_by(OrderItem.dish_id).subquery()
        query = query.join(history, history.c.dish_id == Dish.id).add_columns(history.c.completed_orders, history.c.usual_quantity)
        ordering = [history.c.completed_orders.desc(), history.c.last_ordered.desc(), Dish.id]
    if personalize and profile is not None:
        matches = []
        if profile.preferred_cuisines:
            matches.append(func.lower(Restaurant.cuisine).in_([value.casefold() for value in profile.preferred_cuisines]))
        matches.extend(dish_name_condition(category) for category in profile.preferred_food_categories)
        if profile.spice_preference == "mild":
            matches.append(Dish.spice_level == 1)
        elif profile.spice_preference == "spicy":
            matches.append(Dish.spice_level >= 4)
        if matches:
            ordering.insert(0, sum(case((match, 1), else_=0) for match in matches).desc())
    return session.execute(query.order_by(*ordering).offset(filters.offset).limit(filters.limit)).mappings().all()


def restaurant_menu(session: Session, restaurant_id: str, profile: UserProfile | None):
    query = dish_catalog_query(dish_eta_minutes(profile)).where(Dish.restaurant_id == restaurant_id, *dish_safety_conditions(profile))
    return session.execute(query.order_by(Dish.id)).mappings().all()


def find_dish(session: Session, dish_id: str, profile: UserProfile | None):
    query = dish_catalog_query(dish_eta_minutes(profile)).where(Dish.id == dish_id, *dish_safety_conditions(profile))
    return session.execute(query).mappings().one_or_none()


def reconcile_allergy_status(updates: dict, profile: UserProfile | None = None) -> None:
    for field in ("allergens", "other_allergies"):
        if field in updates:
            updates[field] = list(dict.fromkeys(
                ALLERGEN_ALIASES.get(value, value) for value in updates[field] if value not in EMPTY_ALLERGENS
            ))
    allergens = set(updates.get("allergens", profile.allergens if profile is not None else []))
    allergens.update(updates.get("other_allergies", profile.other_allergies if profile is not None else []))
    if len(allergens) > 32:
        raise CommerceError(422, "invalid_request", "Use at most 32 distinct allergy exclusions.")
    if "allergy_information_status" in updates:
        if (updates["allergy_information_status"] == "reported") != bool(allergens):
            raise CommerceError(422, "invalid_request", "Choose an allergy status that matches the listed exclusions.")
    elif {"allergens", "other_allergies"} & updates.keys():
        updates["allergy_information_status"] = "reported" if allergens else "not_provided"


def register_user(session: Session, *, email: str, name: str, password_hash: str, profile_fields: dict) -> UUID | None:
    reconcile_allergy_status(profile_fields)
    statement = (
        insert(User).values(email=email, password_hash=password_hash)
        .on_conflict_do_nothing(index_elements=[func.lower(User.email)])
        .returning(User.id)
    )
    user_id = session.scalar(statement)
    if user_id is not None:
        session.add(UserProfile(user_id=user_id, display_name=name, **profile_fields))
        session.commit()
    return user_id


def find_user_for_login(session: Session, email: str) -> User | None:
    query = select(User).options(undefer(User.password_hash)).where(func.lower(User.email) == email)
    return session.scalar(query)


def update_profile(session: Session, user_id: UUID, updates: dict) -> UserProfile | None:
    profile = session.get(UserProfile, user_id, with_for_update=True)
    if profile is None:
        session.execute(insert(UserProfile).values(user_id=user_id).on_conflict_do_nothing())
        profile = session.get_one(UserProfile, user_id, with_for_update=True)

    latitude = updates.get("latitude", profile.latitude)
    longitude = updates.get("longitude", profile.longitude)
    if (latitude is None) != (longitude is None):
        return None

    reconcile_allergy_status(updates, profile)
    if updates.pop("reset_order_memory", False):
        profile.order_memory_since = session.scalar(select(func.clock_timestamp()))
    if "display_name" not in updates and {"first_name", "last_name"} & updates.keys():
        names = [updates.get("first_name", profile.first_name), updates.get("last_name", profile.last_name)]
        if any(names):
            updates["display_name"] = " ".join(name for name in names if name)

    for field, value in updates.items():
        setattr(profile, field, value)
    session.flush()
    return profile


def update_chat_allergies(session: Session, user_id: UUID, labels: set[str], *, confirmed: list[str] | None) -> None:
    """Apply a chat declaration under the same profile lock used by checkout."""
    profile = session.get(UserProfile, user_id, with_for_update=True)
    current = profile_allergens(profile)
    if not labels:
        if current and current != set(confirmed or []):
            raise CommerceError(409, "allergy_profile_changed", "Your saved allergies have changed. Review them before clearing them.")
        changes = {"allergens": [], "other_allergies": [], "allergy_information_status": "no_known"}
    else:
        other = normalize_allergens(profile.other_allergies if profile else [])
        changes = {"allergens": sorted((current | labels) - other), "other_allergies": sorted(other),
                   "allergy_information_status": "reported"}
    update_profile(session, user_id, changes)
