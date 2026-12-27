"""Public API response models."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel, BeforeValidator, ConfigDict, EmailStr, Field, SecretStr, StringConstraints, UUID4,
    computed_field, field_validator, model_validator,
)


class RestaurantResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    city: str
    cuisine: str
    description: str = Field(description="Untrusted restaurant-supplied catalog text.")
    lat: float
    lng: float
    rating: float
    open_hours: str
    is_open: bool
    price_band: int
    delivery_eta_minutes: int | None = None

    @computed_field
    @property
    def is_orderable(self) -> bool:
        return self.is_open


class DishResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int = Field(description="Raw dataset value. The meaning of 0 is unspecified.")
    allergens: list[str]
    price: Decimal = Field(description="Price in INR, serialized as a decimal string.")
    prep_minutes: int
    delivery_eta_minutes: int | None = None
    rating: float
    is_orderable: bool = Field(description="Availability based on the restaurant's stored opening status.")


class DishSearchResponse(DishResponse):
    restaurant_name: str
    restaurant_city: str
    restaurant_cuisine: str | None = None
    recommendation_reason: str | None = None


class MenuResponse(BaseModel):
    restaurant_id: str
    is_open: bool
    open_hours: str
    delivery_eta_minutes: int | None = None
    dishes: list[DishResponse]


class HealthResponse(BaseModel):
    status: str
    database: str


class ErrorDetail(BaseModel):
    code: str
    message: str
    fields: list[str] | None = None
    details: dict[str, str | list[str]] | None = None


class ErrorResponse(BaseModel):
    error: ErrorDetail


AccountName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[^\x00-\x1F\x7F]+$")
]
City = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[^\x00-\x1F\x7F]+$")
]
Address = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500, pattern=r"^[^\x00-\x08\x0B-\x0C\x0E-\x1F\x7F]+$")
]
def normalize_diet(value):
    if isinstance(value, str):
        value = value.strip().casefold()
        return {
            "vegetarian": "veg", "non-vegetarian": "nonveg", "non-veg": "nonveg", "eggetarian": "egg",
        }.get(value, value)
    return value


Diet = Literal["veg", "nonveg", "jain", "egg", "vegan"]
DietInput = Annotated[Diet, BeforeValidator(normalize_diet)]
Allergen = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,39}$")]
PersonName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=49, pattern=r"^[^\x00-\x1F\x7F]+$")]
Gender = Literal["male", "female", "non_binary", "prefer_not_to_say", "other"]
AllergyStatus = Literal["not_provided", "no_known", "reported"]
SpicePreference = Literal["mild", "spicy"]
PreferenceName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50, pattern=r"^[^\x00-\x1F\x7F]+$")]
Budget = Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=2, allow_inf_nan=False)]
Latitude = Annotated[Decimal, Field(ge=-90, le=90, decimal_places=8, allow_inf_nan=False)]
Longitude = Annotated[Decimal, Field(ge=-180, le=180, decimal_places=8, allow_inf_nan=False)]
RestaurantIdentifier = Annotated[str, StringConstraints(pattern=r"^R[0-9]{3}$")]
DishIdentifier = Annotated[str, StringConstraints(pattern=r"^D[0-9]{4}$")]
SearchTerm = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
PageLimit = Annotated[int, Field(ge=1, le=200)]
PriceBand = Annotated[int, Field(ge=1, le=4)]
PriceCap = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2, allow_inf_nan=False)]


class CatalogFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    city: SearchTerm | None = None
    across_cities: bool = False
    cuisine: SearchTerm | None = None
    min_rating: Decimal | None = Field(default=None, ge=0, le=5, allow_inf_nan=False)
    limit: PageLimit = 100
    offset: int = Field(default=0, ge=0, le=2_147_483_647)
    max_delivery_eta: int | None = Field(default=None, ge=1, le=2_147_483_647)


class RestaurantFilters(CatalogFilters):
    limit: PageLimit = 120
    price_band: PriceBand | None = None
    max_price_band: PriceBand | None = None
    is_open: bool | None = None
    vegetarian_friendly: bool | None = None
    name: SearchTerm | None = None


class DishFilters(CatalogFilters):
    restaurant_id: RestaurantIdentifier | None = None
    restaurant_name: SearchTerm | None = None
    include_restaurant: bool = False
    diet: DietInput | None = None
    jain_friendly: bool | None = None
    max_price: PriceCap | None = None
    spice_level: int | None = Field(default=None, ge=1, le=5)
    excluded_allergens: list[Allergen] = Field(default_factory=list, max_length=32, deprecated=True,
                                             description="Legacy input. It does not filter or restrict food.")
    require_allergen_data: bool = Field(default=False, deprecated=True, description="Legacy input. Ignored.")
    max_prep_minutes: int | None = Field(default=None, ge=1, le=2_147_483_647)
    dish_name: SearchTerm | None = None
    ingredient: SearchTerm | None = Field(default=None, description="Match a catalog label or dish-name term.")
    meal: Literal["breakfast"] | None = Field(default=None, description="Breakfast-style dishes inferred from catalog names.")
    sort: Literal["catalog", "relevance", "rating"] = "catalog"


class CartGuard(BaseModel):
    model_config = ConfigDict(extra="forbid")

    diet: DietInput | None = None
    excluded_allergens: list[Allergen] = Field(default_factory=list, max_length=32, deprecated=True,
                                             description="Legacy input. It does not filter or restrict food.")
    require_allergen_data: bool = Field(default=False, deprecated=True, description="Legacy input. Ignored.")
    require_delivery_city_match: bool = False
    max_subtotal: PriceCap | None = None


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    email: EmailStr
    password: SecretStr = Field(min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        email = value.lower()
        if len(email) > 254:
            raise ValueError("Email address is too long.")
        return email


class FoodProfileFields(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    gender: Gender | None = None
    diet: DietInput | None = None
    allergens: list[Allergen] = Field(default_factory=list, max_length=32)
    other_allergies: list[Allergen] = Field(default_factory=list, max_length=32)
    allergy_information_status: AllergyStatus = "not_provided"
    preferred_cuisines: list[PreferenceName] = Field(default_factory=list, max_length=12)
    preferred_food_categories: list[PreferenceName] = Field(default_factory=list, max_length=12)
    spice_preference: SpicePreference | None = None

    @field_validator("other_allergies", mode="before")
    @classmethod
    def normalize_other_allergies(cls, values):
        if isinstance(values, list):
            return ["_".join(value.casefold().split()).replace("-", "_") if isinstance(value, str) else value for value in values]
        return values

    @field_validator("allergens", "other_allergies", "preferred_cuisines", "preferred_food_categories")
    @classmethod
    def unique_entries(cls, values: list[str]) -> list[str]:
        if len({value.casefold() for value in values}) != len(values):
            raise ValueError("Entries must be distinct.")
        return values


class RegisterRequest(LoginRequest):
    name: AccountName | None = None
    first_name: PersonName | None = None
    last_name: PersonName | None = None
    password: SecretStr = Field(min_length=8, max_length=128)
    confirm_password: SecretStr | None = Field(default=None, min_length=1, max_length=128)
    profile: FoodProfileFields | None = None

    @model_validator(mode="after")
    def validate_account_details(self):
        if self.name is None or self.first_name is not None or self.last_name is not None:
            if not self.first_name or not self.last_name or self.confirm_password is None:
                raise ValueError("Enter your first name, last name and password confirmation.")
        if self.confirm_password is not None and self.confirm_password != self.password:
            raise ValueError("Passwords do not match.")
        return self

    @property
    def display_name(self) -> str:
        return f"{self.first_name} {self.last_name}" if self.first_name else self.name

    @field_validator("password")
    @classmethod
    def enforce_password_strength(cls, value: SecretStr) -> SecretStr:
        password = value.get_secret_value().strip().casefold()
        obvious_passwords = {
            "password", "password1", "12345678", "qwerty123",
            "passwordpassword", "password123456789", "123456789012345", "letmeinletmeinletmein",
        }
        if len(set(password)) < 2 or password in obvious_passwords:
            raise ValueError("Choose a less predictable passphrase.")
        return value


class UserResponse(BaseModel):
    id: UUID
    email: EmailStr
    name: str


class AccessTokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int


class ProfileUpdate(FoodProfileFields):
    use_order_history: bool = True
    reset_order_memory: bool = False
    first_name: PersonName | None = None
    last_name: PersonName | None = None
    display_name: AccountName | None = None
    city: City | None = None
    delivery_address: Address | None = None
    default_budget: Budget | None = None
    latitude: Latitude | None = None
    longitude: Longitude | None = None

class ProfileResponse(FoodProfileFields):
    model_config = ConfigDict(from_attributes=True)

    user_id: UUID
    use_order_history: bool = True
    first_name: PersonName | None = None
    last_name: PersonName | None = None
    display_name: str | None = None
    city: str | None = None
    delivery_address: str | None = None
    default_budget: Decimal | None = None
    latitude: float | None = None
    longitude: float | None = None


MAX_CART_ITEM_QUANTITY = 2_147_483_647
CartItemIdentifier = Annotated[
    str, StringConstraints(pattern=r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}:D[0-9]{4}$"),
]


class CartQuantity(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quantity: int = Field(strict=True, ge=1, le=MAX_CART_ITEM_QUANTITY)


class AddCartItem(CartQuantity):
    dish_id: DishIdentifier
    restaurant_id: RestaurantIdentifier | None = None
    guard: CartGuard | None = None


class CartRestaurantResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    city: str
    cuisine: str
    open_hours: str
    is_open: bool


class CartItemResponse(BaseModel):
    item_id: CartItemIdentifier
    dish_id: str
    restaurant_id: str
    name: str
    quantity: int
    unit_price: Decimal
    item_total: Decimal
    is_available: bool
    matches_profile: bool
    allergen_data_available: bool | None = None


class CartResponse(BaseModel):
    cart_id: UUID
    restaurants: list[CartRestaurantResponse]
    items: list[CartItemResponse]
    item_count: int = Field(description="Total units across all cart items.")
    subtotal: Decimal
    estimated_total: Decimal
    total_basis: Literal["item_subtotal"] = "item_subtotal"


class OrderLineResponse(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price: Decimal
    item_total: Decimal


class OrderSummary(BaseModel):
    cart_id: UUID
    restaurant: CartRestaurantResponse
    delivery_address: Address
    items: list[OrderLineResponse]
    subtotal: Decimal
    total_payable: Decimal
    delivery_eta_minutes: int | None = None
    total_basis: Literal["item_subtotal"] = "item_subtotal"


class OrderPreviewResponse(OrderSummary):
    confirmation_id: UUID4
    expires_at: datetime


class PlaceOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmation_id: UUID4


class OrderApprovalResponse(BaseModel):
    confirmation_id: UUID4
    approved_at: datetime
    expires_at: datetime


class OrderPlacedResponse(BaseModel):
    order_id: UUID
    status: Literal["placed"] = "placed"
    confirmation_result: Literal["confirmed"] = "confirmed"
    payment_status: Literal["not_collected"] = "not_collected"
    summary: OrderSummary
    created_at: datetime


OrderStatus = Literal["pending", "placed", "accepted", "preparing", "packing", "ready_for_pickup", "picked_up",
                      "out_for_delivery", "nearing_destination", "reaching_soon", "delivered", "rejected", "cancelled", "delivery_failed"]
OrderStatusInput = Annotated[
    OrderStatus, BeforeValidator(lambda value: value.strip().casefold() if isinstance(value, str) else value),
]
OrderTransitionSource = Literal["placement", "migration", "simulator", "cancellation", "administrative"]
CancellationReason = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500, pattern=r"^[^\x00-\x1F\x7F]+$"),
]


class OrderHistoryFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: OrderStatusInput | None = None
    sort: Literal["asc", "desc"] = "desc"
    limit: int = Field(default=50, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=2_147_483_647)


class CancelOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: CancellationReason


class OrderStatusEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    previous_status: OrderStatus | None
    new_status: OrderStatus
    changed_at: datetime
    source: OrderTransitionSource
    reason: str | None


class OrderDetailsResponse(BaseModel):
    order_id: UUID
    cart_id: UUID
    status: OrderStatus
    created_at: datetime
    status_updated_at: datetime
    restaurant: CartRestaurantResponse | None
    delivery_address: str
    items: list[OrderLineResponse]
    subtotal: Decimal | None
    total_payable: Decimal
    delivery_eta_minutes: int | None = None
    confirmed_at: datetime | None = None
    estimated_preparation_minutes: int | None = None
    estimated_packing_at: datetime | None = None
    estimated_arrival_at: datetime | None = None
    arrival_source: Literal["checkout_estimate", "operator_update"] | None = None
    delivered_at: datetime | None = None
    last_updated_at: datetime
    payment_status: Literal["not_collected"] = "not_collected"
    status_history: list[OrderStatusEventResponse]
