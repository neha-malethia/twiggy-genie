"""Commerce domain: every ordering rule lives here. Money is stored as integer paise, never floating point."""
import hashlib
import inspect
import json
import math
import re
import secrets
import sqlite3
import threading
import time
from functools import lru_cache, wraps
from typing import NamedTuple

from app import constraints
from app.meal_studio import build_studio
from app.security import hash_password, verify_password

SESSION_SECONDS = 12 * 60 * 60
CONFIRMATION_SECONDS = 5 * 60
STATUS_SECONDS = 15
MAX_LINE_QUANTITY = 100
HIGH_VALUE_PAISE = 200_000
STATUSES = ('PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY', 'DELIVERED')
# Dish diets that each kind of eater accepts.
ACCEPTED_DIETS = {
    'jain': {'jain'},
    'veg': {'jain', 'veg'},
    'eggetarian': {'jain', 'veg', 'eggetarian'},
    'nonveg': {'jain', 'veg', 'eggetarian', 'nonveg'},
}
DIET_NAMES = {'jain': 'Jain', 'veg': 'vegetarian', 'eggetarian': 'eggetarian', 'nonveg': 'non-vegetarian'}
# Centroid of the organisers' restaurants per city, used when a user has no coordinates.
CITY_CENTRES = {'bengaluru': (12.968, 77.5871), 'chennai': (13.0689, 80.2747), 'delhi': (28.6225, 77.2146),
                'hyderabad': (17.3892, 78.4804), 'mumbai': (19.059, 72.8782), 'pune': (18.5116, 73.8745)}

SCHEMA = '''
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, token_hash TEXT UNIQUE NOT NULL,
  diet TEXT NOT NULL, allergens TEXT NOT NULL, city TEXT NOT NULL, budget INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS order_limits (user_id INTEGER PRIMARY KEY REFERENCES users(id),
  cap INTEGER, diet TEXT, exclusions TEXT NOT NULL, unchecked TEXT NOT NULL DEFAULT '[]');
CREATE TABLE IF NOT EXISTS accounts (user_id INTEGER PRIMARY KEY REFERENCES users(id),
  email TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL, address TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS restaurants (id TEXT PRIMARY KEY, name TEXT NOT NULL,
  city TEXT NOT NULL, cuisine TEXT NOT NULL, rating REAL NOT NULL,
  travel_minutes INTEGER NOT NULL, is_open INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS dishes (id TEXT PRIMARY KEY, restaurant_id TEXT NOT NULL REFERENCES restaurants(id),
  name TEXT NOT NULL, diet TEXT NOT NULL, allergens TEXT NOT NULL,
  price_paise INTEGER NOT NULL CHECK(price_paise >= 0), prep_minutes INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS user_location (user_id INTEGER PRIMARY KEY REFERENCES users(id), latitude REAL NOT NULL, longitude REAL NOT NULL);
CREATE TABLE IF NOT EXISTS restaurant_location (restaurant_id TEXT PRIMARY KEY REFERENCES restaurants(id), latitude REAL NOT NULL, longitude REAL NOT NULL);
CREATE TABLE IF NOT EXISTS restaurant_info (restaurant_id TEXT PRIMARY KEY REFERENCES restaurants(id), description TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS dish_attributes (dish_id TEXT PRIMARY KEY REFERENCES dishes(id),
  spice_level TEXT NOT NULL CHECK(spice_level IN ('mild','medium','hot')));
CREATE TABLE IF NOT EXISTS cart (user_id INTEGER NOT NULL REFERENCES users(id),
  dish_id TEXT NOT NULL REFERENCES dishes(id), quantity INTEGER NOT NULL CHECK(quantity > 0),
  PRIMARY KEY(user_id,dish_id));
CREATE TABLE IF NOT EXISTS confirmations (token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL,
  cart_fingerprint TEXT NOT NULL, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS orders (id TEXT PRIMARY KEY, user_id INTEGER NOT NULL,
  items TEXT NOT NULL, total_paise INTEGER NOT NULL, status TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS group_links (code_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS cart_added_by (user_id INTEGER NOT NULL, dish_id TEXT NOT NULL, name TEXT NOT NULL,
  PRIMARY KEY(user_id,dish_id,name));
CREATE TABLE IF NOT EXISTS addresses (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
  label TEXT NOT NULL, address TEXT NOT NULL, UNIQUE(user_id,label,address));
CREATE INDEX IF NOT EXISTS dishes_by_restaurant ON dishes(restaurant_id);
CREATE INDEX IF NOT EXISTS confirmations_by_user ON confirmations(user_id);
CREATE INDEX IF NOT EXISTS orders_by_user ON orders(user_id, created);
'''


class CommerceError(ValueError):
    """A request the rules refuse. The message is written for the user."""


class Restrictions(NamedTuple):
    diets: list        # every diet in force: profile, this order, this search
    allergens: set

    def conflict(self, dish):
        """Why this dish is not allowed, as text that follows its name, or None."""
        for diet in self.diets:
            if dish['diet'] not in ACCEPTED_DIETS.get(diet, ()):
                return f"doesn't fit the {DIET_NAMES.get(diet, diet)} diet"
        found = dish_allergens(dish['allergens'])
        if found is None:
            return 'lists an allergen Twiggy does not recognise'
        if clash := sorted(self.allergens & found):
            return f"contains an allergen you avoid ({', '.join(clash).replace('_', ' ')})"
        return None


@lru_cache(maxsize=1024)
def dish_allergens(stored):
    """Labels in a dish's stored JSON list, or None if any label is unknown (then nobody is offered the dish)."""
    try:
        return frozenset(constraints.allergens(json.loads(stored)))
    except ValueError:
        return None


def canonical_allergens(values):
    try:
        return constraints.allergens(values)
    except ValueError as exc:
        raise CommerceError(str(exc)) from exc


def travel_minutes(a, b, speed_kmh=20):
    """Straight-line (haversine) travel time between two (lat, lon) points, at least one minute."""
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2-lat1)/2)**2 + math.cos(lat1)*math.cos(lat2)*math.sin((lon2-lon1)/2)**2
    return max(1, math.ceil(2*6371*math.asin(min(1, math.sqrt(h)))/speed_kmh*60))


def coordinates(latitude, longitude):
    if latitude is None and longitude is None:
        return None
    if latitude is None or longitude is None:
        raise CommerceError('Both latitude and longitude are required')
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        raise CommerceError('Invalid coordinates')
    return latitude, longitude


def one_line(text):
    return ' '.join(text.split())


def manages_own_lock(method):
    """Mark a public method that takes the lock itself, so slow work can run outside it."""
    method.manages_own_lock = True
    return method


def synchronized(cls):
    """Run every public method under the instance lock.

    All threads share one SQLite connection, so a whole operation must be exclusive, not just one statement.
    Wrapping by default means a new method cannot be left unprotected by accident.
    """
    def locked(method):
        @wraps(method)
        def call(self, *args, **kwargs):
            with self._lock:
                return method(self, *args, **kwargs)
        return call

    for name, member in list(vars(cls).items()):
        if inspect.isfunction(member) and not name.startswith('_') and not hasattr(member, 'manages_own_lock'):
            setattr(cls, name, locked(member))
    return cls


@synchronized
class Commerce:
    def __init__(self, path='twiggy.db'):
        self._lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self._migrate()

    def _migrate(self):
        """Bring a database created by an earlier version up to date."""
        def columns(table):
            return {row['name'] for row in self.db.execute(f'PRAGMA table_info({table})')}
        with self.db:
            if 'address' not in columns('orders'):
                self.db.execute('ALTER TABLE orders ADD COLUMN address TEXT')
            if 'token_expires' not in columns('users'):
                self.db.execute('ALTER TABLE users ADD COLUMN token_expires REAL NOT NULL DEFAULT 0')
                self.db.execute('UPDATE users SET token_expires=?', (time.time() + SESSION_SECONDS,))
            if 'unchecked' not in columns('order_limits'):
                self.db.execute("ALTER TABLE order_limits ADD COLUMN unchecked TEXT NOT NULL DEFAULT '[]'")
            if 'used' in columns('confirmations'):  # spent confirmations are now deleted instead of flagged
                self.db.execute('DELETE FROM confirmations WHERE used=1')

    def has_catalogue(self):
        return self.db.execute('SELECT 1 FROM dishes LIMIT 1').fetchone() is not None

    # --- Accounts and profile ---

    @staticmethod
    def _hash(token):
        return hashlib.sha256(token.encode()).hexdigest()

    @staticmethod
    def _profile_values(diet, allergens, city, budget):
        if diet not in ACCEPTED_DIETS or not city.strip() or budget < 0:
            raise CommerceError('Invalid profile')
        return diet, json.dumps(canonical_allergens(allergens)), city.strip(), budget

    def _insert_user(self, profile, coords):
        token = secrets.token_urlsafe(32)
        user_id = self.db.execute(
            'INSERT INTO users(token_hash,diet,allergens,city,budget,token_expires) VALUES(?,?,?,?,?,?)',
            (self._hash(token), *profile, time.time() + SESSION_SECONDS)).lastrowid
        if coords:
            self.db.execute('INSERT INTO user_location VALUES(?,?,?)', (user_id, *coords))
        return user_id, token

    def create_user(self, diet, allergens, city, budget, latitude=None, longitude=None):
        """Create an evaluation user. Any city is accepted here; search explains when a city is not served."""
        profile = self._profile_values(diet, allergens, city, budget)
        coords = coordinates(latitude, longitude)
        with self.db:
            return self._insert_user(profile, coords)[1]

    def _cities(self):
        return [row['city'] for row in self.db.execute('SELECT DISTINCT city FROM restaurants ORDER BY city')]

    def _served_city(self, city):
        """The catalogue's spelling of a city Twiggy delivers in."""
        for served in self._cities():
            if served.casefold() == city.strip().casefold():
                return served
        raise CommerceError(f"Twiggy does not deliver in {city.strip()}. Choose one of: {', '.join(self._cities())}.")

    @manages_own_lock
    def signup(self, email, password, address, diet, allergens, city, budget, latitude=None, longitude=None):
        email, address = email.strip().casefold(), one_line(address)
        if '@' not in email or len(email) > 254 or not 12 <= len(password) <= 256 or not address:
            raise CommerceError('Invalid account details')
        coords = coordinates(latitude, longitude)
        with self._lock:
            profile = self._profile_values(diet, allergens, self._served_city(city), budget)
        password_hash = hash_password(password)
        try:
            with self._lock, self.db:
                user_id, token = self._insert_user(profile, coords)
                self.db.execute('INSERT INTO accounts VALUES(?,?,?,?)', (user_id, email, password_hash, address))
        except sqlite3.IntegrityError as exc:
            raise CommerceError('Unable to create account') from exc
        return token

    @manages_own_lock
    def login(self, email, password):
        with self._lock:
            row = self.db.execute('SELECT user_id,password_hash FROM accounts WHERE email=?',
                                  (email.strip().casefold(),)).fetchone()
        if not verify_password(password, row['password_hash'] if row else None):
            raise CommerceError('Invalid credentials')
        token = secrets.token_urlsafe(32)
        with self._lock, self.db:
            self.db.execute('UPDATE users SET token_hash=?,token_expires=? WHERE id=?',
                            (self._hash(token), time.time() + SESSION_SECONDS, row['user_id']))
        return token

    def logout(self, token):
        user = self.user(token)
        with self.db:
            self.db.execute('UPDATE users SET token_hash=?,token_expires=0 WHERE id=?',
                            (self._hash(secrets.token_urlsafe(32)), user['id']))

    def user(self, token):
        user = self.db.execute('SELECT * FROM users WHERE token_hash=?', (self._hash(token),)).fetchone()
        if not user or user['token_expires'] <= time.time():
            raise CommerceError('Invalid or expired token')
        return user

    def get_profile(self, token):
        user = self.user(token)
        account = self.db.execute('SELECT email,address FROM accounts WHERE user_id=?', (user['id'],)).fetchone()
        location = self._user_location(user)
        return {'latitude': location[0] if location else None, 'longitude': location[1] if location else None,
                'diet': user['diet'], 'allergens': json.loads(user['allergens']), 'city': user['city'],
                'budget': user['budget'], 'email': account['email'] if account else None,
                'address': account['address'] if account else None}

    def update_profile(self, token, diet, allergens, city, budget, address, latitude=None, longitude=None):
        user, address = self.user(token), one_line(address)
        if not address:
            raise CommerceError('Invalid profile')
        profile = self._profile_values(diet, allergens, self._served_city(city), budget)
        coords = coordinates(latitude, longitude)
        with self.db:
            self.db.execute('DELETE FROM user_location WHERE user_id=?', (user['id'],))
            if coords:
                self.db.execute('INSERT INTO user_location VALUES(?,?,?)', (user['id'], *coords))
            self.db.execute('UPDATE users SET diet=?,allergens=?,city=?,budget=? WHERE id=?', (*profile, user['id']))
            self._edit_delivery_address(user, address)
            self._void_previews(user)
        return self.get_profile(token)

    # --- Saved addresses. accounts.address is the one orders are delivered to. ---

    def _delivery_address(self, user):
        account = self.db.execute('SELECT address FROM accounts WHERE user_id=?', (user['id'],)).fetchone()
        return account['address'] if account else None

    def _deliver_to(self, user, address):
        self.db.execute('UPDATE accounts SET address=? WHERE user_id=?', (address, user['id']))
        self._void_previews(user)  # a preview was for the old address

    def _edit_delivery_address(self, user, address):
        """Correct the current address in the profile, keeping the saved list in step with it."""
        saved = [row['address'] for row in self.db.execute('SELECT address FROM addresses WHERE user_id=?', (user['id'],))]
        if address not in saved:
            self.db.execute('UPDATE addresses SET address=? WHERE user_id=? AND address=?',
                            (address, user['id'], self._delivery_address(user)))
        self._deliver_to(user, address)

    def list_addresses(self, token):
        user = self.user(token)
        current = self._delivery_address(user)
        if current is None:
            raise CommerceError('Addresses need a signed-up account')
        query = 'SELECT id,label,address FROM addresses WHERE user_id=? ORDER BY id'
        rows = self.db.execute(query, (user['id'],)).fetchall()
        if current not in [row['address'] for row in rows]:
            with self.db:
                self.db.execute('INSERT INTO addresses(user_id,label,address) VALUES(?,?,?)', (user['id'], 'Home', current))
            rows = self.db.execute(query, (user['id'],)).fetchall()
        return [{**dict(row), 'current': row['address'] == current} for row in rows]

    def save_address(self, token, label, address):
        user = self.user(token)
        label, address = one_line(label)[:30] or 'Other', one_line(address)
        if not address or len(address) > 300:
            raise CommerceError('Please enter an address')
        self.list_addresses(token)  # keeps the current address in the list before switching away from it
        with self.db:
            self.db.execute('INSERT OR IGNORE INTO addresses(user_id,label,address) VALUES(?,?,?)', (user['id'], label, address))
            self._deliver_to(user, address)
        return self.list_addresses(token)

    def use_address(self, token, address_id):
        user = self.user(token)
        row = self.db.execute('SELECT address FROM addresses WHERE id=? AND user_id=?', (address_id, user['id'])).fetchone()
        if not row:
            raise CommerceError('Address not found')
        with self.db:
            self._deliver_to(user, row['address'])
        return self.list_addresses(token)

    def delete_address(self, token, address_id):
        user = self.user(token)
        target = next((a for a in self.list_addresses(token) if a['id'] == address_id), None)
        if not target:
            raise CommerceError('Address not found')
        if target['current']:
            raise CommerceError('Choose another delivery address before deleting this one')
        with self.db:
            self.db.execute('DELETE FROM addresses WHERE id=? AND user_id=?', (address_id, user['id']))
        return self.list_addresses(token)

    # --- Restrictions: the saved profile plus the temporary limits stated in chat ---

    def apply_request(self, token, message):
        """Record the limits stated in a chat message. They last until checkout or a reset.

        Returns the stated allergies now in force that the catalogue cannot check, for the caller to warn about.
        """
        user = self.user(token)
        old = self._order_limits(user)
        unchecked = json.loads(old['unchecked']) if old else []
        reset = constraints.is_reset(message)
        cap, diet, excluded = constraints.limits(message)
        stated = constraints.unchecked_allergies(message)
        if cap is None and not (diet or excluded or stated or reset):
            return unchecked
        with self.db:
            self._void_previews(user)
            if reset:
                self.db.execute('DELETE FROM order_limits WHERE user_id=?', (user['id'],))
                return []
            if old:
                cap = old['cap'] if cap is None else cap
                diet = diet or old['diet']
                excluded = sorted({*excluded, *json.loads(old['exclusions'])})
            unchecked = list(dict.fromkeys([*unchecked, *stated]))
            self.db.execute('INSERT OR REPLACE INTO order_limits(user_id,cap,diet,exclusions,unchecked) VALUES(?,?,?,?,?)',
                            (user['id'], cap, diet, json.dumps(excluded), json.dumps(unchecked)))
        return unchecked

    def _order_limits(self, user):
        return self.db.execute('SELECT cap,diet,exclusions,unchecked FROM order_limits WHERE user_id=?', (user['id'],)).fetchone()

    def _cap(self, user):
        limits = self._order_limits(user)
        return limits['cap'] if limits else None

    def _check_total(self, user, total):
        cap = self._cap(user)
        if cap is not None and total > cap:
            raise CommerceError(f'Cart exceeds the requested ₹{cap/100:.2f} limit. Choose a cheaper item or ask to change the limit.')

    def _restrictions(self, user, diet=None):
        limits = self._order_limits(user)
        allergens = {*canonical_allergens(json.loads(user['allergens'])), *(json.loads(limits['exclusions']) if limits else ())}
        return Restrictions([d for d in (user['diet'], diet, limits['diet'] if limits else None) if d], allergens)

    # --- Catalogue ---

    def _dish(self, dish_id):
        return self.db.execute('SELECT d.*,r.name AS restaurant_name,r.is_open,r.city FROM dishes d '
                               'JOIN restaurants r ON r.id=d.restaurant_id WHERE d.id=?', (dish_id,)).fetchone()

    @staticmethod
    def _unavailable(user, dish):
        """Why this dish cannot be ordered right now, as text that follows its name, or None."""
        if dish['city'].casefold() != user['city'].casefold():
            return f"isn't available in {user['city']}"
        return None if dish['is_open'] else f"isn't available because {dish['restaurant_name']} is closed"

    def _user_location(self, user):
        row = self.db.execute('SELECT latitude,longitude FROM user_location WHERE user_id=?', (user['id'],)).fetchone()
        return tuple(row) if row else None

    def _open_restaurants(self, user):
        """Open restaurants in the user's city, each with its travel estimate and how that was made."""
        rows = self.db.execute('SELECT * FROM restaurants WHERE lower(city)=lower(?) AND is_open=1 ORDER BY rowid', (user['city'],)).fetchall()
        locations = {row['restaurant_id']: (row['latitude'], row['longitude']) for row in self.db.execute('SELECT * FROM restaurant_location')}
        location = self._user_location(user)
        start, source = (location, 'distance_estimate') if location else (CITY_CENTRES.get(user['city'].casefold()), 'city_centre_estimate')
        result = []
        for row in rows:
            if start and row['id'] in locations:
                result.append((row, travel_minutes(start, locations[row['id']]), source))
            else:
                result.append((row, row['travel_minutes'], 'catalogue_fallback'))
        return result

    def _menus(self, user, diet=None, restaurant_id=None):
        """Dishes the user may eat, grouped by restaurant: one restaurant, or every open one in the user's city."""
        where, value = ('d.restaurant_id=?', restaurant_id) if restaurant_id else (
            'd.restaurant_id IN (SELECT id FROM restaurants WHERE lower(city)=lower(?) AND is_open=1)', user['city'])
        restrictions = self._restrictions(user, diet)
        menus = {}
        for dish in self.db.execute('SELECT d.*,a.spice_level FROM dishes d LEFT JOIN dish_attributes a ON a.dish_id=d.id '
                                    f'WHERE {where} ORDER BY d.rowid', (value,)):
            if not restrictions.conflict(dish):
                menus.setdefault(dish['restaurant_id'], []).append(dish)
        return menus

    def _query_words(self, query, cuisine, cuisines):
        """Split a search into (dish words, restaurant words, cuisine).

        Models put diets, allergens and moods in the query ("jain food, gluten free", "light lunch"). Those name
        nothing on any menu and the profile filters already apply, so they are dropped instead of hiding every result.
        """
        def vocabulary(table):
            return {word for (name,) in self.db.execute(f'SELECT DISTINCT name FROM {table}') for word in re.findall(r'\w+', name.casefold())}
        words = re.findall(r'\w+', (query or '').casefold())
        if not words:
            return [], [], cuisine
        dish_vocabulary, restaurant_vocabulary = vocabulary('dishes'), vocabulary('restaurants')
        dish_words, restaurant_words = [], []
        for word in words:
            if word in dish_vocabulary:
                dish_words.append(word)
            elif word in restaurant_vocabulary:
                restaurant_words.append(word)
            elif not cuisine and len(word) >= 4 and word != 'food' and any(word in known for known in cuisines):
                cuisine = word  # "dessert" names no dish but is a cuisine ("Desserts"): filter by it instead ("food" alone would mean street food)
        return dish_words, restaurant_words, cuisine

    def search_restaurants(self, token, cuisine=None, max_price_paise=None, min_rating=None, max_eta_minutes=None,
                           spice_level=None, query=None, diet=None):
        user = self.user(token)
        price_limits = [limit for limit in (max_price_paise, self._cap(user)) if limit is not None]
        max_price_paise = min(price_limits, default=None)
        if spice_level not in (None, 'mild', 'medium', 'hot'):
            raise CommerceError('Invalid spice level')
        restaurants = self._open_restaurants(user)
        cities = self._cities()
        if user['city'].casefold() not in [city.casefold() for city in cities]:
            raise CommerceError(f"Twiggy does not deliver in {user['city']}. Change the city in your profile to one of: {', '.join(cities)}.")
        # Check against every city's cuisines. Otherwise a search for a dessert where none is sold returns unrelated snacks.
        cuisines = [row['cuisine'].casefold() for row in self.db.execute('SELECT DISTINCT cuisine FROM restaurants')]
        if cuisine and not any(cuisine.casefold() in known for known in cuisines):
            # Models put diets ("Jain") or allergens ("gluten free") here; say what is valid so they can retry.
            raise CommerceError(f"Unknown cuisine {cuisine!r}. Cuisines here: {', '.join(sorted({r['cuisine'] for r, _, _ in restaurants}))}. "
                                'Diet and allergens are already applied to every search.')
        dish_words, restaurant_words, cuisine = self._query_words(query, cuisine, cuisines)
        menus = self._menus(user, diet)
        result = []
        for restaurant, travel, eta_source in restaurants:
            if cuisine and cuisine.casefold() not in restaurant['cuisine'].casefold():
                continue
            if min_rating is not None and restaurant['rating'] < min_rating:
                continue
            name = restaurant['name'].casefold()
            if not all(word in name for word in restaurant_words):
                continue
            # A dish word must be in the dish name. Only a query that names the restaurant ("biryani express 31")
            # may match a dish word on the restaurant instead, so plain "biryani" never returns its desserts.
            wanted = [word for word in dish_words if not (restaurant_words and word in name)]
            matches = []
            for dish in menus.get(restaurant['id'], ()):
                eta = dish['prep_minutes'] + travel
                if ((spice_level is None or dish['spice_level'] == spice_level)
                        and (max_price_paise is None or dish['price_paise'] <= max_price_paise)
                        and (max_eta_minutes is None or eta <= max_eta_minutes)
                        and all(word in dish['name'].casefold() for word in wanted)):
                    matches.append({'id': dish['id'], 'name': dish['name'], 'price_paise': dish['price_paise'],
                                    'spice_level': dish['spice_level'], 'eta_minutes': eta})
            if matches:
                matches.sort(key=lambda match: (match['eta_minutes'], match['price_paise']))
                # restaurant_info.description is never returned: it is vendor free text, and the organisers'
                # data hides prompt injections in it. No tool needs it to search, order or answer.
                result.append({**dict(restaurant), 'minimum_eta_minutes': matches[0]['eta_minutes'], 'eta_source': eta_source,
                               'matching_dish_count': len(matches), 'top_dishes': matches[:3]})
        return result

    def get_menu(self, token, restaurant_id):
        return self._menu(self.user(token), restaurant_id)

    def _menu(self, user, restaurant_id):
        if not self.db.execute('SELECT 1 FROM restaurants WHERE id=? AND lower(city)=lower(?)', (restaurant_id, user['city'])).fetchone():
            raise CommerceError('Restaurant not found')
        return [{**dict(dish), 'allergens': json.loads(dish['allergens'])}
                for dish in self._menus(user, restaurant_id=restaurant_id).get(restaurant_id, ())]

    # --- Cart ---

    def _void_previews(self, user):
        """Any change to what a preview showed (cart, address, profile, limits) makes it unusable."""
        self.db.execute('DELETE FROM confirmations WHERE user_id=?', (user['id'],))

    def _add_line(self, user, dish_id, quantity):
        """Add to a cart line. Every path that raises a quantity goes through here, inside its own transaction."""
        row = self.db.execute('SELECT quantity FROM cart WHERE user_id=? AND dish_id=?', (user['id'], dish_id)).fetchone()
        if quantity + (row['quantity'] if row else 0) > MAX_LINE_QUANTITY:
            raise CommerceError(f'You can order at most {MAX_LINE_QUANTITY} of one dish.')
        self.db.execute('INSERT INTO cart VALUES(?,?,?) ON CONFLICT(user_id,dish_id) DO UPDATE SET quantity=quantity+excluded.quantity',
                        (user['id'], dish_id, quantity))
        self._void_previews(user)

    def add_to_cart(self, token, dish_id, quantity):
        user = self.user(token)
        with self.db:
            self._add(user, dish_id, quantity)
        return self._cart(user)

    def _add(self, user, dish_id, quantity):
        if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity < 1:
            raise CommerceError('Invalid quantity')
        dish = self._dish(dish_id)
        if not dish:
            raise CommerceError('Dish unavailable')
        if reason := self._unavailable(user, dish) or self._restrictions(user).conflict(dish):
            raise CommerceError(f"{dish['name']} {reason}.")
        self._check_total(user, self._cart(user)['total_paise'] + quantity * dish['price_paise'])
        if self._cart_restaurant(user) not in (None, dish['restaurant_id']):
            raise CommerceError('Cart must contain dishes from one restaurant')
        self._add_line(user, dish_id, quantity)

    def set_cart_quantity(self, token, dish_id, quantity):
        """Set an existing cart item's quantity; zero removes it. Lowering a quantity is always allowed."""
        user = self.user(token)
        if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity < 0:
            raise CommerceError('Invalid quantity')
        row = self.db.execute('SELECT quantity FROM cart WHERE user_id=? AND dish_id=?', (user['id'], dish_id)).fetchone()
        if not row:
            raise CommerceError('Dish not in cart')
        with self.db:
            if quantity > row['quantity']:
                self._add(user, dish_id, quantity - row['quantity'])
            elif quantity:
                self.db.execute('UPDATE cart SET quantity=? WHERE user_id=? AND dish_id=?', (quantity, user['id'], dish_id))
            else:
                self.db.execute('DELETE FROM cart WHERE user_id=? AND dish_id=?', (user['id'], dish_id))
                self.db.execute('DELETE FROM cart_added_by WHERE user_id=? AND dish_id=?', (user['id'], dish_id))
                if not self._cart_restaurant(user):
                    self.db.execute('DELETE FROM group_links WHERE user_id=?', (user['id'],))
            self._void_previews(user)
        return self._cart(user)

    def view_cart(self, token):
        return self._cart(self.user(token))

    def _cart(self, user):
        items = [dict(row) for row in self.db.execute(
            'SELECT d.id,d.name,d.price_paise,c.quantity FROM cart c JOIN dishes d ON d.id=c.dish_id WHERE c.user_id=? ORDER BY d.id', (user['id'],))]
        guests = {}
        for row in self.db.execute('SELECT dish_id,name FROM cart_added_by WHERE user_id=? ORDER BY name', (user['id'],)):
            guests.setdefault(row['dish_id'], []).append(row['name'])
        for item in items:
            if item['id'] in guests:
                item['added_by'] = guests[item['id']]
        return {'items': items, 'total_paise': sum(i['price_paise'] * i['quantity'] for i in items),
                'budget_paise': user['budget'] * 100, 'order_limit_paise': self._cap(user)}

    def _cart_restaurant(self, user):
        row = self.db.execute('SELECT d.restaurant_id FROM cart c JOIN dishes d ON d.id=c.dish_id WHERE c.user_id=? LIMIT 1', (user['id'],)).fetchone()
        return row['restaurant_id'] if row else None

    # --- Ordering ---

    def _check_cart(self, user, cart):
        """Recheck the whole cart: the profile, the limits or the restaurant may have changed since a dish was added."""
        if not cart['items']:
            raise CommerceError('Cart is empty')
        restrictions = self._restrictions(user)
        problems = []
        for item in cart['items']:
            dish = self._dish(item['id'])
            if reason := self._unavailable(user, dish) or restrictions.conflict(dish):
                problems.append(f"{item['name']} {reason}.")
        if problems:
            raise CommerceError(' '.join(problems) + f" Remove {'it' if len(problems) == 1 else 'them'} to continue.")
        self._check_total(user, cart['total_paise'])

    @staticmethod
    def _fingerprint(cart):
        return hashlib.sha256(json.dumps(cart, sort_keys=True).encode()).hexdigest()

    def preview_order(self, token):
        user = self.user(token)
        cart = self._cart(user)
        self._check_cart(user, cart)
        confirmation = secrets.token_urlsafe(32)
        with self.db:
            self.db.execute('DELETE FROM confirmations WHERE expires<=?', (time.time(),))
            self.db.execute('INSERT INTO confirmations(token_hash,user_id,cart_fingerprint,expires) VALUES(?,?,?,?)',
                            (self._hash(confirmation), user['id'], self._fingerprint(cart), time.time() + CONFIRMATION_SECONDS))
        return {**cart, 'confirmation_id': confirmation, 'expires_in_seconds': CONFIRMATION_SECONDS,
                'over_budget': cart['total_paise'] > cart['budget_paise'],
                'requires_high_value_confirmation': cart['total_paise'] > HIGH_VALUE_PAISE}

    def place_order(self, token, confirmation_id, high_value_confirmed=False, over_budget_confirmed=False):
        user = self.user(token)
        # BEGIN IMMEDIATE also keeps another process from changing the cart or spending this confirmation meanwhile.
        self.db.execute('BEGIN IMMEDIATE')
        with self.db:
            cart = self._cart(user)
            total = cart['total_paise']
            high_value = total > HIGH_VALUE_PAISE
            confirmation = self.db.execute('SELECT cart_fingerprint,expires FROM confirmations WHERE token_hash=? AND user_id=?',
                                           (self._hash(confirmation_id), user['id'])).fetchone()
            if (not confirmation or confirmation['expires'] <= time.time()
                    or confirmation['cart_fingerprint'] != self._fingerprint(cart)):
                raise CommerceError('Invalid or expired confirmation')
            if total > cart['budget_paise'] and not (over_budget_confirmed or (high_value_confirmed and high_value)):
                raise CommerceError('Confirm the saved budget overage before ordering')
            if high_value and not high_value_confirmed:
                raise CommerceError('Additional high-value confirmation required')
            self._check_cart(user, cart)
            order_id = secrets.token_urlsafe(12)
            self.db.execute('INSERT INTO orders(id,user_id,items,total_paise,status,created,address) VALUES(?,?,?,?,?,?,?)',
                            (order_id, user['id'], json.dumps(cart['items']), total, 'PLACED', time.time(), self._delivery_address(user)))
            for table in ('confirmations', 'cart', 'cart_added_by', 'group_links', 'order_limits'):
                self.db.execute(f'DELETE FROM {table} WHERE user_id=?', (user['id'],))
        return {'order_id': order_id, 'status': 'PLACED', 'total_paise': total}

    def _live_order(self, row):
        """An order row with its simulated status brought up to date."""
        order = {key: row[key] for key in row.keys() if key != 'user_id'}
        order['items'] = json.loads(order['items'])
        if order['status'] not in ('CANCELLED', 'DELIVERED'):
            step = int((time.time() - order['created']) // STATUS_SECONDS)
            order['status'] = STATUSES[min(step, len(STATUSES) - 1)]
            if order['status'] != row['status']:
                with self.db:
                    self.db.execute('UPDATE orders SET status=? WHERE id=?', (order['status'], order['id']))
        return order

    def track_order(self, token, order_id):
        user = self.user(token)
        row = self.db.execute('SELECT * FROM orders WHERE id=? AND user_id=?', (order_id, user['id'])).fetchone()
        if not row:
            raise CommerceError('Order not found')
        return self._live_order(row)

    def cancel_order(self, token, order_id):
        if self.track_order(token, order_id)['status'] not in ('PLACED', 'ACCEPTED'):
            raise CommerceError('Order cannot be cancelled')
        with self.db:
            self.db.execute("UPDATE orders SET status='CANCELLED' WHERE id=?", (order_id,))
        return self.track_order(token, order_id)

    def list_orders(self, token, limit=20):
        """The user's orders, newest first, with live status."""
        user = self.user(token)
        rows = self.db.execute('SELECT * FROM orders WHERE user_id=? ORDER BY created DESC LIMIT ?', (user['id'], limit)).fetchall()
        return [self._live_order(row) for row in rows]

    def order_history(self, token, limit=5):
        """The user's most-ordered dishes that they can still order today."""
        user = self.user(token)
        counts = {}
        for order in self.db.execute("SELECT items,created FROM orders WHERE user_id=? AND status!='CANCELLED'", (user['id'],)):
            for item in json.loads(order['items']):
                count = counts.setdefault(item['id'], {'times': 0, 'quantity': 0, 'last': 0})
                count['times'] += 1
                count['quantity'] = max(count['quantity'], item['quantity'])
                count['last'] = max(count['last'], order['created'])
        restrictions = self._restrictions(user)
        result = []
        for dish_id, count in sorted(counts.items(), key=lambda entry: (-entry[1]['times'], -entry[1]['last'])):
            dish = self._dish(dish_id)
            if not dish or self._unavailable(user, dish) or restrictions.conflict(dish):
                continue
            result.append({'id': dish['id'], 'name': dish['name'], 'restaurant_id': dish['restaurant_id'],
                           'restaurant_name': dish['restaurant_name'], 'price_paise': dish['price_paise'],
                           'times_ordered': count['times'], 'usual_quantity': count['quantity'],
                           'days_since_last_order': int((time.time() - count['last']) // 86400)})
            if len(result) == limit:
                break
        return result

    # --- Meal studio ---

    def meal_studio(self, token, budget, cuisine, people):
        """Compare dishes, plan a two-dish meal and find cheaper swaps, within the budget in rupees."""
        user = self.user(token)
        in_search = {row['id'] for row in self.search_restaurants(token, cuisine=cuisine)}
        cart_restaurant = self._cart_restaurant(user)
        menus = self._menus(user)
        kitchens = [(restaurant, travel, menus[restaurant['id']]) for restaurant, travel, _ in self._open_restaurants(user)
                    if restaurant['id'] in in_search and cart_restaurant in (None, restaurant['id'])]
        return build_studio(self._cart(user), self.order_history(token), kitchens, budget, people)

    def swap_for_savings(self, token, old_id, new_id, quantity):
        user = self.user(token)
        cart = self._cart(user)
        old = next((item for item in cart['items'] if item['id'] == old_id), None)
        if not old or old['quantity'] != quantity or old.get('added_by'):
            raise CommerceError('Cart changed or this is a shared item. Review the cart first.')
        new = next((dish for dish in self._menus(user).get(self._cart_restaurant(user), ()) if dish['id'] == new_id), None)
        if not new or new['price_paise'] >= old['price_paise']:
            raise CommerceError('This cheaper swap is no longer available.')
        self._check_total(user, cart['total_paise'] + quantity * (new['price_paise'] - old['price_paise']))
        with self.db:
            self.db.execute('DELETE FROM cart WHERE user_id=? AND dish_id=?', (user['id'], old_id))
            self._add_line(user, new_id, quantity)
        return self._cart(user)

    def add_planned_meal(self, token, ids, budget, cuisine, people):
        plan = self.meal_studio(token, budget, cuisine, people)['plan']
        if not plan or [item['id'] for item in plan['items']] != ids:
            raise CommerceError('The plan changed. Refresh your options and review again.')
        user = self.user(token)
        with self.db:
            for dish_id in ids:
                self._add_line(user, dish_id, people)
        return self._cart(user)

    # --- Group orders. A friend with the link adds to the host's cart. The host's diet and allergen
    # rules apply to every item, and any addition voids the host's preview, so the host must confirm again.

    def create_group_link(self, token, hours=2):
        user = self.user(token)
        code = secrets.token_urlsafe(16)
        with self.db:
            self.db.execute('DELETE FROM group_links WHERE expires<=?', (time.time(),))
            self.db.execute('INSERT INTO group_links VALUES(?,?,?)', (self._hash(code), user['id'], time.time() + hours * 3600))
        return {'code': code, 'expires_in_seconds': hours * 3600}

    def _group_host(self, code):
        host = self.db.execute('SELECT u.* FROM group_links g JOIN users u ON u.id=g.user_id WHERE g.code_hash=? AND g.expires>?',
                               (self._hash(code), time.time())).fetchone()
        if not host:
            raise CommerceError('This group link is invalid or has expired')
        return host

    def _guest_cart(self, host):
        """The host's cart without the host's private budget and limit."""
        cart = self._cart(host)
        return {'items': cart['items'], 'total_paise': cart['total_paise']}

    def group_menu(self, code):
        host = self._group_host(code)
        restaurant_id = self._cart_restaurant(host)
        if not restaurant_id:
            raise CommerceError('The host has not picked a restaurant yet. Ask them to add a dish first.')
        restaurant = self.db.execute('SELECT id,name FROM restaurants WHERE id=?', (restaurant_id,)).fetchone()
        return {'restaurant': dict(restaurant), 'menu': self._menu(host, restaurant_id), 'cart': self._guest_cart(host)}

    def group_add(self, code, name, dish_id, quantity):
        host, name = self._group_host(code), one_line(name)[:40]
        if not name:
            raise CommerceError('Please enter your name')
        if not self._cart_restaurant(host):
            raise CommerceError('The host must pick a restaurant first.')
        with self.db:
            self._add(host, dish_id, quantity)
            self.db.execute('INSERT OR IGNORE INTO cart_added_by VALUES(?,?,?)', (host['id'], dish_id, name))
        return self._guest_cart(host)
