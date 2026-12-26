"""HTTP and MCP entry point."""
import asyncio
import contextvars
import datetime
import json
import logging
import os
import secrets
import time
from contextlib import asynccontextmanager
from functools import wraps
from typing import Annotated, Literal
from urllib.parse import urlsplit

import httpx
import openai
from fastapi import Depends, FastAPI, Header, HTTPException, Path, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, Field, model_validator

from app import agent
from app.commerce import CITY_CENTRES, Commerce, CommerceError
from app.security import RateLimiter

MAX_BODY_BYTES = 1024 * 1024
RATE_LIMITS = {'/api/demo': 10, '/api/login': 10, '/api/signup': 10, '/api/eval/token': 60,
               '/api/chat': 30, '/api/chat/stream': 30, '/api/group/': 30}  # requests per minute per client
SECURITY_HEADERS = {
    'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer', 'X-Frame-Options': 'DENY',
    'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self'; object-src 'none'; "
                               "base-uri 'none'; frame-ancestors 'none'"}

commerce = Commerce(os.getenv('TWIGGY_DB') or 'twiggy.db')
request_token = contextvars.ContextVar('request_token', default=None)


def transport_security(origin):
    hosts = ['127.0.0.1:*', 'localhost:*', '[::1]:*']
    origins = ['http://' + host for host in hosts]
    if origin:
        url = urlsplit(origin.rstrip('/'))
        if (url.scheme not in ('https', 'http') or not url.hostname or url.username is not None
                or url.path or url.query or url.fragment or '*' in url.netloc
                or (url.scheme == 'http' and url.hostname not in ('localhost', '127.0.0.1', '::1'))):
            raise ValueError('PUBLIC_ORIGIN must be a single HTTPS origin')
        hosts.append(url.netloc)
        origins.append(origin.rstrip('/'))
    return TransportSecuritySettings(enable_dns_rebinding_protection=True,
                                     allowed_hosts=hosts, allowed_origins=origins)


# --- MCP server ---

mcp = FastMCP('Twiggy', transport_security=transport_security(os.getenv('PUBLIC_ORIGIN')), stateless_http=True,
              json_response=True, streamable_http_path='/mcp')


def tool(function):
    """Register an MCP tool that runs in a worker thread, so SQLite never blocks the event loop.

    The thread gets a copy of the request's context, which is how request_token reaches the function.
    """
    @wraps(function)
    async def in_thread(**arguments):
        try:
            return await run_in_threadpool(function, **arguments)
        except (UnicodeError, OverflowError) as exc:
            raise ValueError('That value contains characters or numbers Twiggy cannot process.') from exc
    mcp.tool()(in_thread)
    return function


# Typed MCP outputs. Returning model instances gives clients an outputSchema and structuredContent,
# and drops any database column not declared here (for example the internal user id on orders).
Diet = Literal['jain','veg','eggetarian','nonveg']
Spice = Literal['mild','medium','hot']
OrderStatus = Literal['PLACED','ACCEPTED','PREPARING','OUT_FOR_DELIVERY','DELIVERED','CANCELLED']


class Restaurant(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    rating: float
    is_open: bool
    minimum_eta_minutes: int = Field(description='Fastest matching dish: prep time plus travel time.')
    eta_source: Literal['distance_estimate','city_centre_estimate','catalogue_fallback']
    matching_dish_count: int
    top_dishes: list['DishMatch'] = Field(description='Up to 3 matching safe dishes, fastest first. Ids work with add_to_cart.')


class DishMatch(BaseModel):
    id: str
    name: str
    price_paise: int
    spice_level: Spice | None
    eta_minutes: int


class Dish(BaseModel):
    id: str
    restaurant_id: str
    name: str
    diet: Diet
    allergens: list[str]
    price_paise: int
    prep_minutes: int
    spice_level: Spice | None


class CartItem(BaseModel):
    id: str
    name: str
    price_paise: int
    quantity: int
    added_by: list[str] | None = Field(default=None, description='Friends who added this dish through a group-order link.')


class UsualDish(BaseModel):
    id: str
    name: str
    restaurant_id: str
    restaurant_name: str
    price_paise: int
    times_ordered: int
    usual_quantity: int
    days_since_last_order: int


class Cart(BaseModel):
    items: list[CartItem]
    total_paise: int
    budget_paise: int
    order_limit_paise: int | None = Field(default=None, description="Hard cap for this cart, if specified in chat.")


class OrderPreview(Cart):
    confirmation_id: str = Field(description='Pass to place_order after the user explicitly approves. Single use.')
    expires_in_seconds: int
    over_budget: bool
    requires_high_value_confirmation: bool = Field(description='Total is above Rs 2,000: ask the user a second time.')


class PlacedOrder(BaseModel):
    order_id: str
    status: OrderStatus
    total_paise: int


class Order(BaseModel):
    id: str
    items: list[CartItem]
    total_paise: int
    status: OrderStatus
    created: float = Field(description='Unix time the order was placed.')
    address: str | None = Field(default=None, description='Delivery address recorded when the order was placed.')


Quantity = Annotated[int, Field(ge=1, le=100)]


@tool
def search_restaurants(cuisine: str | None = None,
                       max_price_paise: Annotated[int | None, Field(ge=0)] = None,
                       min_rating: Annotated[float | None, Field(ge=0, le=5)] = None,
                       max_eta_minutes: Annotated[int | None, Field(ge=1)] = None,
                       spice_level: Spice | None = None,
                       query: Annotated[str | None, Field(max_length=100, description='Words to find in a dish or restaurant name, e.g. "biryani" or "spice house".')] = None,
                       diet: Diet | None = None) -> list[Restaurant]:
    """Find open restaurants in the user's city with dishes that are safe for the user's diet and allergens
    and match every filter, each with its top matching dishes. Prices are in paise; max_price_paise is per dish.
    No results: drop or loosen one filter (e.g. a shorter query) and search again."""
    return [Restaurant.model_validate(x) for x in commerce.search_restaurants(request_token.get(), cuisine, max_price_paise, min_rating, max_eta_minutes, spice_level, query, diet)]


@tool
def get_order_history() -> list[UsualDish]:
    """The user's most-ordered dishes from past orders (most frequent first), limited to dishes
    that still fit their diet and allergens and whose restaurant is open in their city. Use for
    "my usual", "same as last time", or to suggest a usual when the request is vague."""
    return [UsualDish.model_validate(x) for x in commerce.order_history(request_token.get())]


@tool
def get_menu(restaurant_id: str) -> list[Dish]:
    """Get the dishes at a restaurant that are compatible with the user's diet and allergens. Prices are in paise."""
    return [Dish.model_validate(x) for x in commerce.get_menu(request_token.get(), restaurant_id)]


@tool
def add_to_cart(dish_id: str, quantity: Quantity = 1) -> Cart:
    """Add a safe dish to the cart; the quantity is added to any existing quantity.
    A cart holds dishes from one restaurant only. Refused if the dish breaks the user's diet or allergens."""
    return Cart.model_validate(commerce.add_to_cart(request_token.get(), dish_id, quantity))


@tool
def set_cart_quantity(dish_id: str, quantity: Annotated[int, Field(ge=0, le=100)]) -> Cart:
    """Set the quantity of a dish already in the cart. Zero removes it (use this to swap a dish)."""
    return Cart.model_validate(commerce.set_cart_quantity(request_token.get(), dish_id, quantity))


@tool
def view_cart() -> Cart:
    """Show the current cart, its total and the user's budget, in paise."""
    return Cart.model_validate(commerce.view_cart(request_token.get()))


@tool
def preview_order() -> OrderPreview:
    """Recheck the cart and issue a single-use confirmation id valid for 5 minutes.
    Show the preview to the user and wait for an explicit yes before place_order."""
    return OrderPreview.model_validate(commerce.preview_order(request_token.get()))


@tool
def place_order(confirmation_id: str, high_value_confirmed: bool = False, over_budget_confirmed: bool = False) -> PlacedOrder:
    """Place the previewed order. Fails without a valid, unexpired confirmation id for the unchanged cart.
    If over_budget is true, show the overage and obtain approval before setting over_budget_confirmed=true.
    Orders above Rs 2,000 also need high_value_confirmed=true after asking the user a second time."""
    return PlacedOrder.model_validate(commerce.place_order(request_token.get(), confirmation_id, high_value_confirmed, over_budget_confirmed))


@tool
def track_order(order_id: str) -> Order:
    """Track one of the user's orders: PLACED, ACCEPTED, PREPARING, OUT_FOR_DELIVERY, DELIVERED or CANCELLED."""
    return Order.model_validate(commerce.track_order(request_token.get(), order_id))


@tool
def cancel_order(order_id: str) -> Order:
    """Cancel one of the user's orders. Only possible while it is PLACED or ACCEPTED."""
    return Order.model_validate(commerce.cancel_order(request_token.get(), order_id))


mcp_app = mcp.streamable_http_app()


@asynccontextmanager
async def lifespan(app):
    async with mcp.session_manager.run():
        yield


# --- HTTP application and middleware. The last one added runs first. ---

app = FastAPI(lifespan=lifespan)
limiter = RateLimiter()


def refuse(request, status, message, headers=None):
    """A middleware error. The REST API also gets `detail`, the key FastAPI uses for its own errors."""
    body = {'error': message}
    if request.url.path.startswith('/api/'):
        body['detail'] = message
    return JSONResponse(body, status_code=status, headers=headers)


class BodyLimit:
    """Refuse a body over MAX_BODY_BYTES, counting the bytes received because a chunked body declares no length."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or scope['method'] not in {'POST', 'PUT', 'PATCH', 'DELETE'}:
            return await self.app(scope, receive, send)
        request = Request(scope)
        declared = request.headers.get('content-length', '0')
        if not declared.isdecimal():
            return await refuse(request, 400, 'Invalid content length')(scope, receive, send)
        body = bytearray()
        more = int(declared) <= MAX_BODY_BYTES
        while more:
            message = await receive()
            if message['type'] == 'http.disconnect':
                return
            body += message.get('body', b'')
            more = message.get('more_body', False) and len(body) <= MAX_BODY_BYTES
        if max(int(declared), len(body)) > MAX_BODY_BYTES:
            return await refuse(request, 413, 'Request too large', {'Connection': 'close'})(scope, receive, send)
        unread = [{'type': 'http.request', 'body': bytes(body), 'more_body': False}]

        async def replay():
            return unread.pop() if unread else await receive()
        await self.app(scope, replay, send)


app.add_middleware(BodyLimit)


@app.middleware('http')
async def authenticate_mcp(request, call_next):
    if request.url.path.rstrip('/') != '/mcp':
        return await call_next(request)
    header = request.headers.get('authorization', '')
    token = header[7:].strip()
    challenge = {'WWW-Authenticate': 'Bearer'}
    if not header.startswith('Bearer ') or not token:
        return refuse(request, 401, 'Bearer token required', challenge)
    try:
        await run_in_threadpool(commerce.user, token)
    except CommerceError:
        return refuse(request, 401, 'Invalid bearer token', challenge)
    marker = request_token.set(token)
    try:
        return await call_next(request)
    finally:
        request_token.reset(marker)


def within_rate_limit(request):
    path = '/api/group/' if request.url.path.startswith('/api/group/') else request.url.path
    client = request.client.host if request.client else 'unknown'
    return path not in RATE_LIMITS or limiter.allow((client, path), RATE_LIMITS[path])


@app.middleware('http')
async def request_protection(request, call_next):
    if request.method in {'POST', 'PUT', 'PATCH'}:
        origin = request.headers.get('origin')
        allowed_origin = (os.getenv('PUBLIC_ORIGIN') or str(request.base_url)).rstrip('/')
        if origin and origin.rstrip('/') != allowed_origin:
            return refuse(request, 403, 'Origin not allowed')
        if not within_rate_limit(request):
            return refuse(request, 429, 'Too many requests', {'Retry-After': '60'})
    response = await call_next(request)
    response.headers.update(SECURITY_HEADERS)
    return response


@app.exception_handler(RequestValidationError)
async def invalid_request(request, exc):
    """Say what is wrong without echoing the input, which may be a password or a value JSON cannot represent."""
    return JSONResponse({'detail': [{key: error[key] for key in ('loc', 'msg', 'type')} for error in exc.errors()]}, status_code=422)


@app.exception_handler(CommerceError)
async def refused_by_rules(request, exc):
    return JSONResponse({'detail': str(exc)}, status_code=400)


# --- Request models ---

def is_encodable(value):
    """False if any text holds half of a surrogate pair, which JSON can express but nothing can store."""
    if isinstance(value, str):
        return not any('\ud800' <= char <= '\udfff' for char in value)
    if isinstance(value, dict):
        return all(is_encodable(item) for item in value.values())
    return not isinstance(value, list) or all(is_encodable(item) for item in value)


class RequestBody(BaseModel):
    @model_validator(mode='before')
    @classmethod
    def reject_broken_text(cls, data):
        if not is_encodable(data):
            raise ValueError('Text contains invalid characters')
        return data


class Profile(RequestBody):
    diet: Diet
    allergens: list[str] = Field(default_factory=list, max_length=50)
    city: str = Field(min_length=1, max_length=100)
    budget: int = Field(ge=0, le=1000000)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)


class AccountProfile(Profile):
    address: str = Field(min_length=1, max_length=500)


class Signup(AccountProfile):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=12, max_length=256)


class Login(RequestBody):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)


class CartChange(RequestBody):
    dish_id: str = Field(min_length=1, max_length=200)
    quantity: int = Field(ge=0, le=100)


class PlaceOrder(RequestBody):
    confirmation_id: str = Field(min_length=1, max_length=300)
    high_value_confirmed: bool = False
    over_budget_confirmed: bool = False


class SavingsSwap(RequestBody):
    old_id: str
    new_id: str
    quantity: int = Field(gt=0)


class MealSelection(RequestBody):
    ids: list[str] = Field(min_length=2, max_length=2)
    budget: int | None = Field(default=None, gt=0)
    cuisine: str | None = None
    people: int = Field(ge=1, le=20)


class ChatRequest(RequestBody):
    message: str = Field(min_length=1, max_length=4000)
    preview: str | None = Field(default=None, max_length=64, description='Reference of the approval prompt on screen, or "none".')


class NewAddress(RequestBody):
    label: str = Field(default='Other', max_length=30)
    address: str = Field(min_length=1, max_length=300)


class GroupItem(RequestBody):
    name: str = Field(min_length=1, max_length=40)
    dish_id: str = Field(min_length=1, max_length=200)
    quantity: int = Field(default=1, ge=1, le=20)


def bearer(authorization: Annotated[str, Header()] = ''):
    token = authorization[7:].strip()
    if not authorization.startswith('Bearer '):
        raise HTTPException(401, 'Bearer token required')
    try:
        commerce.user(token)
    except CommerceError as exc:
        raise HTTPException(401, 'Invalid bearer token') from exc
    return token


Token = Annotated[str, Depends(bearer)]
AddressId = Annotated[int, Path(ge=1, le=2**63 - 1)]  # SQLite integers are 64-bit

# Plain `def` endpoints run in FastAPI's thread pool, so SQLite and password hashing never block the event loop.


# --- Accounts ---

@app.post('/api/eval/token')
def eval_token(profile: Profile):
    return {'token': commerce.create_user(profile.diet, profile.allergens, profile.city, profile.budget, profile.latitude, profile.longitude)}


@app.post('/api/demo', status_code=201)
def demo():
    """A disposable account, so each reviewer has a separate cart and order history."""
    email = f'reviewer-{secrets.token_hex(12)}@example.invalid'
    return {'token': commerce.signup(email, secrets.token_urlsafe(32), 'Demo address, Bengaluru', 'veg', ['peanut'], 'Bengaluru', 500)}


@app.post('/api/signup', status_code=201)
def signup(body: Signup):
    return {'token': commerce.signup(body.email, body.password, body.address, body.diet, body.allergens, body.city,
                                     body.budget, body.latitude, body.longitude)}


@app.post('/api/login')
def login(body: Login):
    try:
        return {'token': commerce.login(body.email, body.password)}
    except CommerceError as exc:
        raise HTTPException(401, 'Invalid credentials') from exc


@app.post('/api/logout')
async def logout(token: Token):
    await run_in_threadpool(commerce.logout, token)
    agent.forget(token)
    return {'ok': True}


@app.get('/api/profile')
def get_profile(token: Token):
    return commerce.get_profile(token)


@app.put('/api/profile')
def update_profile(body: AccountProfile, token: Token):
    return commerce.update_profile(token, body.diet, body.allergens, body.city, body.budget, body.address, body.latitude, body.longitude)


@app.get('/api/addresses')
def addresses_list(token: Token):
    return commerce.list_addresses(token)


@app.post('/api/addresses')
def addresses_add(body: NewAddress, token: Token):
    return commerce.save_address(token, body.label, body.address)


@app.post('/api/addresses/{address_id}/use')
def addresses_use(address_id: AddressId, token: Token):
    return commerce.use_address(token, address_id)


@app.delete('/api/addresses/{address_id}')
def addresses_delete(address_id: AddressId, token: Token):
    return commerce.delete_address(token, address_id)


# --- Restaurants, cart and orders ---

@app.get('/api/restaurants')
def restaurants(token: Token, cuisine: str | None = None, max_price_paise: int | None = None,
                min_rating: Annotated[float | None, Query(allow_inf_nan=False)] = None, max_eta_minutes: int | None = None,
                spice_level: Spice | None = None, query: str | None = None, diet: Diet | None = None):
    return commerce.search_restaurants(token, cuisine, max_price_paise, min_rating, max_eta_minutes, spice_level, query, diet)


@app.get('/api/restaurants/{restaurant_id}/menu')
def menu(restaurant_id: str, token: Token):
    return commerce.get_menu(token, restaurant_id)


@app.get('/api/meal-studio')
def meal_studio(token: Token, budget: Annotated[int | None, Query(gt=0)] = None, cuisine: str | None = None,
                people: Annotated[int, Query(ge=1, le=20)] = 1):
    return commerce.meal_studio(token, budget, cuisine, people)


@app.post('/api/meal-studio/swap')
def apply_swap(body: SavingsSwap, token: Token):
    return commerce.swap_for_savings(token, body.old_id, body.new_id, body.quantity)


@app.post('/api/meal-studio/cart')
def add_meal(body: MealSelection, token: Token):
    return commerce.add_planned_meal(token, body.ids, body.budget, body.cuisine, body.people)


@app.get('/api/cart')
def cart(token: Token):
    return commerce.view_cart(token)


@app.post('/api/cart/items')
def cart_add(body: CartChange, token: Token):
    return commerce.add_to_cart(token, body.dish_id, body.quantity)


@app.put('/api/cart/items')
def cart_set(body: CartChange, token: Token):
    return commerce.set_cart_quantity(token, body.dish_id, body.quantity)


@app.post('/api/orders/preview')
def order_preview(token: Token):
    return commerce.preview_order(token)


@app.post('/api/orders')
def order_place(body: PlaceOrder, token: Token):
    return commerce.place_order(token, body.confirmation_id, body.high_value_confirmed, body.over_budget_confirmed)


@app.get('/api/orders')
def orders_list(token: Token):
    return commerce.list_orders(token)


@app.get('/api/orders/{order_id}')
def order_track(order_id: str, token: Token):
    return commerce.track_order(token, order_id)


@app.post('/api/orders/{order_id}/cancel')
def order_cancel(order_id: str, token: Token):
    return commerce.cancel_order(token, order_id)


def event_stream(events):
    """Send dicts as Server-Sent Events, without proxy buffering."""
    async def lines():
        async for event in events:
            yield 'data: ' + json.dumps(event, ensure_ascii=False) + '\n\n'
    return StreamingResponse(lines(), media_type='text/event-stream', headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})


@app.get('/api/orders/{order_id}/events')
async def order_events(order_id: str, token: Token):
    order = await run_in_threadpool(commerce.track_order, token, order_id)

    async def changes(order):
        sent = None
        while True:
            if order['status'] != sent:
                sent = order['status']
                yield {'type': 'order_status', 'order_id': order_id, 'status': sent}
            if sent in {'DELIVERED', 'CANCELLED'}:
                return
            await asyncio.sleep(3)
            try:
                order = await run_in_threadpool(commerce.track_order, token, order_id)
            except CommerceError:
                yield {'type': 'error', 'message': 'Order tracking unavailable'}
                return
    return event_stream(changes(order))


# --- Chat ---

def chat_error(exc):
    """A message for the user. Only the exception type is logged: the text may hold account data or a provider response."""
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    logging.getLogger('twiggy.chat').error('Chat failed (%s)', type(exc).__name__)
    if isinstance(exc, openai.RateLimitError):
        if 'per day' in str(exc).casefold() or 'perday' in str(exc).casefold():
            return "The AI model's daily quota is used up (429). It resets within 24 hours, or enable billing on the API key."
        return 'The AI model quota is used up for now (429). Please try again in a minute.'
    if isinstance(exc, openai.APIStatusError) and exc.status_code >= 500:
        return 'The AI model is overloaded right now. Please try again in a minute.'
    if isinstance(exc, openai.APIConnectionError):
        return 'The AI model could not be reached. Please try again.'
    if isinstance(exc, RuntimeError) and 'GEMINI_API_KEY' in str(exc):
        return 'Chat is not configured on this server (GEMINI_API_KEY is missing).'
    return 'Chat service is unavailable; please try again.'


async def take_turn(token, body, emit=None):
    async def record_limits():
        return await run_in_threadpool(commerce.apply_request, token, body.message)
    return await agent.run(token, body.message, emit=emit, prepare=record_limits, preview=body.preview)


async def until_disconnect(request):
    while (await request.receive())['type'] != 'http.disconnect':
        pass


@app.post('/api/chat')
async def chat(body: ChatRequest, token: Token, request: Request):
    turn = asyncio.create_task(take_turn(token, body))
    left = asyncio.create_task(until_disconnect(request))
    try:
        await asyncio.wait({turn, left}, return_when=asyncio.FIRST_COMPLETED)
        if not turn.done():  # stopping the turn also discards its preview, which the user never saw
            raise HTTPException(499, 'Client closed the connection')
        return turn.result()
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(503, chat_error(exc)) from exc
    finally:
        turn.cancel()
        left.cancel()


@app.post('/api/chat/stream')
async def chat_stream(body: ChatRequest, token: Token):
    async def events():
        queue = asyncio.Queue()

        async def work():
            try:
                await queue.put({'type': 'done', **await take_turn(token, body, emit=queue.put)})
            except Exception as exc:
                await queue.put({'type': 'error', 'message': chat_error(exc)})

        task = asyncio.create_task(work())
        delivered = False
        try:
            while not delivered:
                event = await queue.get()
                yield event
                delivered = event['type'] in {'done', 'error'}
        finally:
            if not delivered:  # the user left before seeing the reply: stop working, and let no unseen preview be approved
                task.cancel()
                agent.withdraw_preview(token)
    return event_stream(events())


# --- Group orders: the link's unguessable code is the credential ---

@app.post('/api/group')
def group_create(token: Token):
    return commerce.create_group_link(token)


@app.get('/api/group/{code}')
def group_view(code: str):
    return commerce.group_menu(code)


@app.post('/api/group/{code}/items')
def group_add(code: str, body: GroupItem):
    return commerce.group_add(code, body.name, body.dish_id, body.quantity)


# --- Quick-start suggestions ---

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
RAIN_CODES = {51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 99}
WEATHER_SECONDS = 30 * 60
weather_cache = {}  # city -> (expiry, weather)


def meal_prompt(hour):
    if 5 <= hour < 11:
        return {'icon': 'sun', 'label': 'Breakfast', 'prompt': 'a South Indian breakfast that arrives fast'}
    if 11 <= hour < 16:
        return {'icon': 'leaf', 'label': 'Light lunch', 'prompt': 'a light lunch under 250'}
    if 16 <= hour < 19:
        return {'icon': 'coffee', 'label': 'Evening snack', 'prompt': 'an evening snack under 200'}
    if 19 <= hour < 23:
        return {'icon': 'utensils', 'label': 'Dinner under ₹400', 'prompt': 'dinner under 400'}
    return {'icon': 'moon', 'label': 'Late-night bite', 'prompt': 'a late-night snack that arrives in 30 minutes'}


def weather_prompt(temperature, code):
    if code in RAIN_CODES:
        return {'icon': 'rain', 'label': 'Rainy-day comfort', 'prompt': 'something hot and spicy for the rain'}
    if temperature >= 32:
        return {'icon': 'snow', 'label': 'Beat the heat', 'prompt': 'something cool, like a dessert under 200'}
    if temperature <= 18:
        return {'icon': 'flame', 'label': 'Warm me up', 'prompt': 'a warm, comforting curry or soup'}
    return None


def suggestions(hour, weather=None):
    """Quick-start prompts for the local hour (IST) and, when known, the (temperature, code) weather."""
    context = ['morning' if 5 <= hour < 12 else 'afternoon' if 12 <= hour < 17 else 'evening' if 17 <= hour < 21 else 'night']
    prompts = [meal_prompt(hour)]
    if weather:
        context.append(f'{round(weather[0])}°C')
        if weather[1] in RAIN_CODES:
            context.append('rainy')
        prompts += filter(None, [weather_prompt(*weather)])
    prompts += [{'icon': 'flame', 'label': 'Spicy under ₹300', 'prompt': 'order something spicy under 300 that arrives in 30 minutes'},
                {'icon': 'bike', 'label': 'Track my order', 'prompt': 'where is my order?'}]
    return {'context': ', '.join(context), 'prompts': prompts}


async def city_weather(city):
    """Current weather at the city centre from Open-Meteo (no key; only the city's coordinates are sent)."""
    city = city.casefold()
    centre = CITY_CENTRES.get(city)
    if not centre:
        return None
    expires, weather = weather_cache.get(city, (0, None))
    if expires > time.time():
        return weather
    try:
        async with httpx.AsyncClient(timeout=3) as http:
            response = await http.get('https://api.open-meteo.com/v1/forecast', params={
                'latitude': centre[0], 'longitude': centre[1], 'current': 'temperature_2m,weather_code'})
        current = response.raise_for_status().json()['current']
        weather = (current['temperature_2m'], current['weather_code'])
    except Exception:
        weather = None  # a nice-to-have: fall back to the time of day
    weather_cache[city] = (time.time() + WEATHER_SECONDS, weather)
    return weather


@app.get('/api/suggestions')
async def get_suggestions(token: Token):
    city = (await run_in_threadpool(commerce.get_profile, token))['city']
    result = suggestions(datetime.datetime.now(IST).hour, await city_weather(city))
    if usual := await run_in_threadpool(commerce.order_history, token, limit=1):
        result['prompts'].insert(0, {'icon': 'repeat', 'label': 'Your usual: ' + usual[0]['name'], 'prompt': 'order my usual'})
    result['context'] = city + ' · ' + result['context']
    return result


# --- Health and static files ---

@app.get('/health')
async def health():
    return {'status': 'ok'}


@app.get('/healthz')
def readiness():
    if not commerce.has_catalogue():
        raise HTTPException(503, 'Catalogue missing')
    return {'status': 'ok'}


@app.get('/')
def index():
    return FileResponse('web/index.html', headers={'Cache-Control': 'no-cache'})


class RevalidatedFiles(StaticFiles):
    """Browsers must check for a newer file, so a page never mixes modules from two releases."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers['Cache-Control'] = 'no-cache'
        return response


app.mount('/static', RevalidatedFiles(directory='web'), name='static')
app.mount('/', mcp_app)
