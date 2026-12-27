"""HTTP routes for health, catalog reads, user accounts and carts."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from sqlalchemy import select

from backend.auth import AuthService, CurrentUser, JWT_MCP_AUDIENCE, OptionalUser, unauthorized
from backend.cart import add_cart_item, clear_cart, remove_cart_item, update_cart_item, view_cart
from backend.database import DatabaseSession
from backend.models import Restaurant, UserProfile
from backend.order_lifecycle import cancel_order, get_order_details, list_orders
from backend.orders import approve_mcp_order, committed_receipt, place_order, preview_order
from backend.schemas import (
    AccessTokenResponse, AddCartItem, CancelOrderRequest, CartItemIdentifier, CartQuantity, CartResponse, DishFilters,
    DishResponse, DishSearchResponse, ErrorResponse, HealthResponse, LoginRequest, MenuResponse, OrderDetailsResponse,
    OrderApprovalResponse, OrderHistoryFilters, OrderPlacedResponse,
    OrderPreviewResponse, PlaceOrderRequest, ProfileResponse, ProfileUpdate, RegisterRequest,
    RestaurantFilters, RestaurantResponse, UserResponse,
)
from backend.services import (
    find_dish, find_user_for_login, register_user, restaurant_detail, restaurant_menu, search_dishes, search_restaurants,
    update_profile,
)


router = APIRouter(responses={503: {"model": ErrorResponse}})
catalog = APIRouter(
    prefix="/api", tags=["catalog"],
    responses={422: {"model": ErrorResponse}},
)
NOT_FOUND = {404: {"model": ErrorResponse}}
UNAUTHORIZED = {401: {"model": ErrorResponse}}
OPTIONAL_AUTH = {"security": [{}]}
accounts = APIRouter(prefix="/api", responses={422: {"model": ErrorResponse}})
cart_routes = APIRouter(
    prefix="/api/cart", tags=["cart"], responses={**UNAUTHORIZED, 422: {"model": ErrorResponse}},
)
CART_MUTATION_ERRORS = {**NOT_FOUND, 409: {"model": ErrorResponse}}
order_routes = APIRouter(
    prefix="/api/orders", tags=["orders"],
    responses={**UNAUTHORIZED, 409: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
)
RestaurantId = Annotated[str, Path(pattern=r"^R[0-9]{3}$")]
DishId = Annotated[str, Path(pattern=r"^D[0-9]{4}$")]
CartItemId = Annotated[CartItemIdentifier, Path(description="Cart item identifier returned in the cart response.")]


def catalog_profile(user: OptionalUser, session: DatabaseSession) -> UserProfile | None:
    return session.get(UserProfile, user.id) if user is not None else None


CatalogProfile = Annotated[UserProfile | None, Depends(catalog_profile)]


def validate_search_query(request: Request) -> None:
    for name in request.query_params:
        if name != "excluded_allergens" and len(request.query_params.getlist(name)) > 1:
            raise HTTPException(422, "Only excluded_allergens may be repeated.")


@router.get("/health", tags=["health"], response_model=HealthResponse)
def health(session: DatabaseSession):
    session.execute(select(1)).scalar_one()
    return {"status": "ok", "database": "reachable"}


@catalog.get(
    "/restaurants", response_model=list[RestaurantResponse], responses=UNAUTHORIZED,
    dependencies=[Depends(validate_search_query)], openapi_extra=OPTIONAL_AUTH,
)
def restaurants(
    filters: Annotated[RestaurantFilters, Query()], session: DatabaseSession, profile: CatalogProfile,
):
    return search_restaurants(session, filters, profile)


@catalog.get("/restaurants/{restaurant_id}", response_model=RestaurantResponse, responses={**NOT_FOUND, **UNAUTHORIZED}, openapi_extra=OPTIONAL_AUTH)
def restaurant(restaurant_id: RestaurantId, session: DatabaseSession, profile: CatalogProfile):
    record = restaurant_detail(session, restaurant_id, profile)
    if record is None:
        raise HTTPException(404, "Restaurant not found.")
    return record


@catalog.get(
    "/restaurants/{restaurant_id}/menu", response_model=MenuResponse,
    responses={**NOT_FOUND, **UNAUTHORIZED}, openapi_extra=OPTIONAL_AUTH,
)
def menu(restaurant_id: RestaurantId, session: DatabaseSession, profile: CatalogProfile):
    record = session.get(Restaurant, restaurant_id)
    if record is None:
        raise HTTPException(404, "Restaurant not found.")
    items = restaurant_menu(session, restaurant_id, profile)
    return {
        "restaurant_id": restaurant_id, "is_open": items[0]["is_orderable"] if items else record.is_open,
        "open_hours": record.open_hours, "dishes": items,
        "delivery_eta_minutes": min((item["delivery_eta_minutes"] for item in items if item["delivery_eta_minutes"] is not None), default=None),
    }


@catalog.get(
    "/dishes", response_model=list[DishSearchResponse | DishResponse],
    responses={**NOT_FOUND, **UNAUTHORIZED}, dependencies=[Depends(validate_search_query)],
    openapi_extra=OPTIONAL_AUTH,
)
def dishes(filters: Annotated[DishFilters, Query()], session: DatabaseSession, profile: CatalogProfile):
    if filters.restaurant_id is not None and session.get(Restaurant, filters.restaurant_id) is None:
        raise HTTPException(404, "Restaurant not found.")
    return search_dishes(session, filters, profile)


@catalog.get(
    "/dishes/{dish_id}", response_model=DishResponse,
    responses={**NOT_FOUND, **UNAUTHORIZED}, openapi_extra=OPTIONAL_AUTH,
)
def dish(dish_id: DishId, session: DatabaseSession, profile: CatalogProfile):
    record = find_dish(session, dish_id, profile)
    if record is None:
        raise HTTPException(404, "Dish not found.")
    return record


@accounts.post(
    "/auth/register", tags=["authentication"], response_model=UserResponse,
    status_code=201, responses={409: {"model": ErrorResponse}},
)
def register(payload: RegisterRequest, authentication: AuthService, session: DatabaseSession, response: Response):
    profile_fields = payload.profile.model_dump(exclude_unset=True) if payload.profile else {}
    profile_fields.update(first_name=payload.first_name, last_name=payload.last_name)
    user_id = register_user(
        session, email=payload.email, name=payload.display_name, profile_fields=profile_fields,
        password_hash=authentication.hash_password(payload.password),
    )
    if user_id is None:
        raise HTTPException(status_code=409, detail="An account with this email already exists.")
    response.headers["Cache-Control"] = "no-store"
    return UserResponse(id=user_id, email=payload.email, name=payload.display_name)


@accounts.post(
    "/auth/login", tags=["authentication"], response_model=AccessTokenResponse, responses=UNAUTHORIZED,
)
def login(payload: LoginRequest, authentication: AuthService, session: DatabaseSession, response: Response):
    user = find_user_for_login(session, payload.email)
    password_hash = user.password_hash if user is not None else None
    active_user_id = user.id if user is not None and user.is_active else None
    # Release the read transaction before spending CPU and memory on Argon2.
    session.close()
    verified = authentication.verify_password(payload.password, password_hash)
    if not verified or active_user_id is None:
        raise unauthorized("Invalid email or password.")
    response.headers["Cache-Control"] = "no-store"
    return authentication.issue_token(active_user_id)


@accounts.post("/auth/mcp-token", tags=["authentication"], response_model=AccessTokenResponse, responses=UNAUTHORIZED)
def create_mcp_token(user: CurrentUser, authentication: AuthService):
    return authentication.issue_token(user.id, audience=JWT_MCP_AUDIENCE)


@accounts.get("/profile", tags=["profile"], response_model=ProfileResponse, responses=UNAUTHORIZED)
def get_profile(user: CurrentUser, session: DatabaseSession):
    profile = session.get(UserProfile, user.id)
    return ProfileResponse(user_id=user.id) if profile is None else profile


@accounts.put("/profile", tags=["profile"], response_model=ProfileResponse, responses=UNAUTHORIZED)
def put_profile(payload: ProfileUpdate, user: CurrentUser, session: DatabaseSession):
    profile = update_profile(session, user.id, payload.model_dump(exclude_unset=True))
    if profile is None:
        raise HTTPException(status_code=422, detail="Latitude and longitude must both be set or both be null.")
    response = ProfileResponse.model_validate(profile)
    session.commit()
    return response


@cart_routes.get("", response_model=CartResponse)
def get_cart(user: CurrentUser, session: DatabaseSession):
    return view_cart(session, user.id)


@cart_routes.post("/items", response_model=CartResponse, responses=CART_MUTATION_ERRORS)
def post_cart_item(payload: AddCartItem, user: CurrentUser, session: DatabaseSession):
    return add_cart_item(session, user.id, payload.dish_id, payload.quantity,
                         restaurant_id=payload.restaurant_id, guard=payload.guard)


@cart_routes.put("/items/{item_id}", response_model=CartResponse, responses=CART_MUTATION_ERRORS)
def put_cart_item(item_id: CartItemId, payload: CartQuantity, user: CurrentUser, session: DatabaseSession):
    return update_cart_item(session, user.id, item_id, payload.quantity)


@cart_routes.delete("/items/{item_id}", response_model=CartResponse, responses=NOT_FOUND)
def delete_cart_item(item_id: CartItemId, user: CurrentUser, session: DatabaseSession):
    return remove_cart_item(session, user.id, item_id)


@cart_routes.delete("", response_model=CartResponse)
def delete_cart(user: CurrentUser, session: DatabaseSession):
    return clear_cart(session, user.id)


@order_routes.post("/preview", response_model=OrderPreviewResponse)
def post_order_preview(user: CurrentUser, session: DatabaseSession, request: Request):
    return preview_order(session, user.id, request.app.state.order_settings.order_confirmation_ttl_seconds)


@order_routes.post("/approve", response_model=OrderApprovalResponse, responses=NOT_FOUND)
def post_order_approval(payload: PlaceOrderRequest, user: CurrentUser, session: DatabaseSession):
    return approve_mcp_order(session, user.id, payload.confirmation_id)


@order_routes.post("/place", response_model=OrderPlacedResponse, status_code=201, responses=NOT_FOUND)
def post_place_order(payload: PlaceOrderRequest, user: CurrentUser, session: DatabaseSession):
    return place_order(session, user.id, payload.confirmation_id)


@order_routes.get("/confirmations/{confirmation_id}/receipt", response_model=OrderPlacedResponse, responses=NOT_FOUND)
def get_committed_receipt(confirmation_id: UUID, user: CurrentUser, session: DatabaseSession):
    return committed_receipt(session, user.id, confirmation_id)


@order_routes.get("", response_model=list[OrderDetailsResponse], dependencies=[Depends(validate_search_query)])
def get_order_history(filters: Annotated[OrderHistoryFilters, Query()], user: CurrentUser, session: DatabaseSession):
    return list_orders(session, user.id, filters)


@order_routes.get("/{order_id}", response_model=OrderDetailsResponse, responses=NOT_FOUND)
@order_routes.get("/{order_id}/track", response_model=OrderDetailsResponse, responses=NOT_FOUND)
def get_order(order_id: UUID, user: CurrentUser, session: DatabaseSession):
    return get_order_details(session, user.id, order_id)


@order_routes.post("/{order_id}/cancel", response_model=OrderDetailsResponse, responses=NOT_FOUND)
def post_cancel_order(order_id: UUID, payload: CancelOrderRequest, user: CurrentUser, session: DatabaseSession):
    return cancel_order(session, user.id, order_id, payload.reason)


router.include_router(catalog)
router.include_router(accounts)
router.include_router(cart_routes)
router.include_router(order_routes)
