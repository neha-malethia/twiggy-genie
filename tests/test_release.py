import unittest
import support  # noqa: F401  points the app at a temporary database
from app.commerce import Commerce, CommerceError
from app.server import transport_security


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.c = Commerce(':memory:')
        self.addCleanup(self.c.db.close)
        with self.c.db:
            self.c.db.execute("INSERT INTO restaurants VALUES('r','Kitchen','Pune','Indian',4,10,1)")
            self.c.db.executemany("INSERT INTO dishes VALUES(?,'r',?,?,?,10000,10)", [
                ('safe','Rice','veg','[]'), ('chicken','Chicken','nonveg','[]'),
                ('peanut','Poha','veg','["peanut"]'), ('nuts','Kaju','veg','["tree_nut"]')])
        self.t = self.c.create_user('nonveg', [], 'Pune', 500)

    def test_allergen_aliases(self):
        for word, item in [('Peanuts','peanut'), ('groundnut','peanut'), ('tree nuts','nuts'),
                           ('tree-nut','nuts'), ('nuts','nuts'), ('nuts','peanut')]:
            token = self.c.create_user('veg', [word], 'Pune', 500)
            with self.assertRaises(CommerceError):
                self.c.add_to_cart(token, item, 1)
        with self.assertRaises(CommerceError):
            self.c.create_user('veg', ['unknown'], 'Pune', 500)

    def test_search_never_relaxes_profile(self):
        self.assertNotIn('chicken', [d['id'] for d in self.c.search_restaurants(self.t, diet='veg')[0]['top_dishes']])
        token = self.c.create_user('veg', [], 'Pune', 500)
        self.assertNotIn('chicken',[d['id'] for d in self.c.search_restaurants(token, diet='nonveg')[0]['top_dishes']])

    def test_guest_cannot_access_next_order(self):
        self.c.add_to_cart(self.t, 'safe', 1)
        code = self.c.create_group_link(self.t)['code']
        self.c.place_order(self.t, self.c.preview_order(self.t)['confirmation_id'])
        self.c.add_to_cart(self.t, 'safe', 1)
        with self.assertRaises(CommerceError):
            self.c.group_add(code,'Guest','safe',1)

    def test_multi_turn_limits(self):
        self.c.apply_request(self.t, 'vegetarian dinner under ₹150 without peanuts')
        self.c.add_to_cart(self.t, 'safe', 1)
        self.c.apply_request(self.t, 'make it two')
        with self.assertRaises(CommerceError):
            self.c.set_cart_quantity(self.t, 'safe', 2)
        self.c.apply_request(self.t, 'budget 400')
        for item in ('peanut', 'chicken'):
            with self.assertRaises(CommerceError):
                self.c.add_to_cart(self.t, item, 1)
        self.c.set_cart_quantity(self.t, 'safe', 2)
        self.c.place_order(self.t, self.c.preview_order(self.t)['confirmation_id'])
        self.c.add_to_cart(self.t, 'chicken', 1)

    def test_expired_preview(self):
        from unittest.mock import patch
        self.c.add_to_cart(self.t, 'safe', 1)
        with patch('app.commerce.time.time', return_value=100):
            old = self.c.preview_order(self.t)
        with patch('app.commerce.time.time', return_value=401):
            with self.assertRaisesRegex(CommerceError, 'expired'):
                self.c.place_order(self.t, old['confirmation_id'])

    def test_profile_edit_blocks_old_cart(self):
        self.c.add_to_cart(self.t, 'peanut', 1)
        self.c.update_profile(self.t, 'veg', ['Peanuts'], 'Pune', 500, 'Demo')
        with self.assertRaisesRegex(CommerceError, 'allergen'):
            self.c.preview_order(self.t)

    def test_lower_cap_invalidates_preview(self):
        self.c.add_to_cart(self.t, 'safe', 2)
        old = self.c.preview_order(self.t)
        self.c.apply_request(self.t, 'within Rs. 100')
        with self.assertRaises(CommerceError):
            self.c.preview_order(self.t)
        self.c.apply_request(self.t, 'reset order limits')
        with self.assertRaises(CommerceError):
            self.c.place_order(self.t, old['confirmation_id'])

    def test_budget_approval(self):
        self.c.add_to_cart(self.t, 'safe', 6)
        preview = self.c.preview_order(self.t)
        with self.assertRaises(CommerceError):
            self.c.place_order(self.t, preview['confirmation_id'])
        self.c.place_order(self.t, preview['confirmation_id'], over_budget_confirmed=True)

    def test_cuisine_unavailable_locally(self):
        with self.c.db:
            self.c.db.execute("INSERT INTO restaurants VALUES('b','Bakes','Mumbai','Desserts',4,10,1)")
        self.assertEqual(self.c.search_restaurants(self.t, query='dessert'), [])
        self.assertEqual(self.c.search_restaurants(self.t, cuisine='Desserts'), [])

    def test_host_allowlist(self):
        settings = transport_security('https://twiggy.example.com/')
        self.assertTrue(settings.enable_dns_rebinding_protection)
        self.assertIn('twiggy.example.com', settings.allowed_hosts)
        self.assertNotIn('other.example.com', settings.allowed_hosts)
        for invalid in ['https://*.example.com','http://example.com','https://example.com/path']:
            with self.assertRaises(ValueError):
                transport_security(invalid)

    def test_temporary_limits_also_cover_guest_cart(self):
        self.c.apply_request(self.t, 'under 150')
        self.c.add_to_cart(self.t, 'safe', 1)
        self.assertEqual(self.c.view_cart(self.t)['order_limit_paise'], 15000)
        link = self.c.create_group_link(self.t)
        self.assertNotIn('order_limit_paise', self.c.group_menu(link['code'])['cart'])
        with self.assertRaises(CommerceError):
            self.c.group_add(link['code'], 'Guest', 'safe', 1)
        self.assertEqual(self.c.view_cart(self.t)['total_paise'],10000)


class QuotaTests(unittest.IsolatedAsyncioTestCase):
    async def test_throttle_retries_only_model(self):
        from unittest.mock import AsyncMock, patch
        from app.agent import complete
        from openai import RateLimitError
        import httpx
        request = httpx.Request('POST', 'https://example.invalid')
        response = httpx.Response(429, request=request)
        llm = AsyncMock()
        create = llm.chat.completions.create
        create.side_effect = [RateLimitError('retry in 2.1s', response=response, body=None), 'ok']
        emit = AsyncMock()
        with patch('app.agent.asyncio.sleep', new_callable=AsyncMock) as sleep:
            self.assertEqual(await complete(llm, emit, model='test'), 'ok')
            sleep.assert_awaited_once_with(3)
        emit.assert_awaited_once_with({'type':'waiting','seconds':3})
        self.assertEqual(create.await_count, 2)
