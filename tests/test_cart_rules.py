"""Rules that must hold on every path into the cart, and how refusals are worded."""
import os
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from support import kitchen
from app.commerce import Commerce, CommerceError


class QuantityCapTests(unittest.TestCase):
    def setUp(self):
        self.store = kitchen(('rice', 10, {}), ('dal', 5, {}))
        self.token = self.store.create_user('veg', [], 'Pune', 100000)

    def test_no_path_can_raise_a_line_above_100(self):
        store, token = self.store, self.token
        store.add_to_cart(token, 'rice', 60)
        store.add_to_cart(token, 'dal', 90)
        code = store.create_group_link(token)['code']
        paths = {
            'add': lambda: store.add_to_cart(token, 'rice', 41),
            'set': lambda: store.set_cart_quantity(token, 'rice', 101),
            'group': lambda: store.group_add(code, 'Riya', 'rice', 41),
            'swap': lambda: store.swap_for_savings(token, 'rice', 'dal', 60),
            'plan': lambda: store.add_planned_meal(token, [i['id'] for i in store.meal_studio(token, None, None, 20)['plan']['items']], None, None, 20),
        }
        before = store.view_cart(token)
        for name, path in paths.items():
            with self.subTest(name), self.assertRaisesRegex(CommerceError, 'at most 100 of one dish'):
                path()
            self.assertEqual(store.view_cart(token), before, name)  # refused as a whole, including the swap and the guest's name
        self.assertEqual(store.set_cart_quantity(token, 'rice', 100)['items'][1]['quantity'], 100)


class IneligibleCartTests(unittest.TestCase):
    def setUp(self):
        self.store = kitchen(('rice', 100, {}), ('satay', 100, {'allergens': ['peanut']}), ('chicken', 100, {'diet': 'nonveg'}))
        with self.store.db:
            self.store.db.execute("INSERT INTO restaurants VALUES('m','Mumbai Meals','Mumbai','Indian',4,10,1)")
        self.token = self.store.create_user('nonveg', [], 'Pune', 5000)
        for dish in ('rice', 'satay', 'chicken'):
            self.store.add_to_cart(self.token, dish, 2)

    def preview_error(self):
        with self.assertRaises(CommerceError) as caught:
            self.store.preview_order(self.token)
        return str(caught.exception)

    def test_preview_names_each_dish_and_reason(self):
        self.store.update_profile(self.token, 'veg', ['peanut'], 'Pune', 500, 'Home')
        self.assertEqual(self.preview_error(), "Chicken doesn't fit the vegetarian diet. Satay contains an allergen you avoid (peanut). "
                                               'Remove them to continue.')
        for dish in ('chicken', 'satay'):
            self.store.set_cart_quantity(self.token, dish, 1)  # lowering and removing always work
            self.store.set_cart_quantity(self.token, dish, 0)
        self.assertEqual([i['id'] for i in self.store.preview_order(self.token)['items']], ['rice'])

    def test_other_city_and_closed_restaurant(self):
        for dish in ('satay', 'chicken'):
            self.store.set_cart_quantity(self.token, dish, 0)
        self.store.update_profile(self.token, 'veg', [], 'Mumbai', 500, 'Home')
        self.assertEqual(self.preview_error(), "Rice isn't available in Mumbai. Remove it to continue.")
        self.assertEqual(len(self.store.view_cart(self.token)['items']), 1)  # nothing is deleted silently
        self.store.update_profile(self.token, 'veg', [], 'Pune', 500, 'Home')
        with self.store.db:
            self.store.db.execute('UPDATE restaurants SET is_open=0')
        self.assertEqual(self.preview_error(), "Rice isn't available because Thali House is closed. Remove it to continue.")
        self.store.set_cart_quantity(self.token, 'rice', 0)


class StorageTests(unittest.TestCase):
    def test_every_public_method_holds_the_lock(self):
        """A method added later must not be able to skip the lock by omission."""
        store = kitchen()
        entered = threading.Event()
        names = [n for n in dir(Commerce) if not n.startswith('_') and callable(getattr(Commerce, n))]
        self.assertGreater(len(names), 20)
        with store._lock:
            for name in names:
                method = getattr(Commerce, name)
                if hasattr(method, 'manages_own_lock'):
                    continue
                entered.clear()

                def attempt(method=method):
                    try:
                        method(store)  # without arguments this raises TypeError, but only once it has the lock
                    except TypeError:
                        pass
                    entered.set()
                threading.Thread(target=attempt, daemon=True).start()
                self.assertFalse(entered.wait(.02), f'{name} ran without the lock')

    def test_password_hashing_does_not_hold_the_lock(self):
        store = kitchen()
        free = []

        def slow_hash(*_):
            thread = threading.Thread(target=lambda: free.append(store._lock.acquire(timeout=1)))
            thread.start()
            thread.join()
            return False
        with patch('app.commerce.verify_password', slow_hash), self.assertRaises(CommerceError):
            store.login('a@example.com', 'x')
        self.assertEqual(free, [True])

    def test_lookups_use_indexes(self):
        store = kitchen()
        for query in ("SELECT * FROM dishes WHERE restaurant_id='r'", 'DELETE FROM confirmations WHERE user_id=1',
                      'SELECT id FROM orders WHERE user_id=1 ORDER BY created DESC LIMIT 20'):
            plan = ' '.join(row['detail'] for row in store.db.execute('EXPLAIN QUERY PLAN ' + query))
            self.assertIn('USING', plan)
            self.assertNotIn('TEMP B-TREE', plan)

    def test_spent_and_expired_confirmations_are_deleted(self):
        store = kitchen(('rice', 100, {}))
        a, b = store.create_user('veg', [], 'Pune', 500), store.create_user('veg', [], 'Pune', 500)

        def count():
            return store.db.execute('SELECT COUNT(*) FROM confirmations').fetchone()[0]
        for token in (a, b):
            store.add_to_cart(token, 'rice', 1)
        with patch('app.commerce.time.time', return_value=time.time() - 301):
            store.preview_order(a)
        preview = store.preview_order(b)
        self.assertEqual(count(), 1)  # a's preview had expired
        store.place_order(b, preview['confirmation_id'])
        self.assertEqual(count(), 0)

    def test_database_from_the_previous_version_still_works(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, 'old.db')
            store = Commerce(path)
            with store.db:
                store.db.execute('ALTER TABLE confirmations ADD COLUMN used INTEGER NOT NULL DEFAULT 0')
                store.db.execute("INSERT INTO confirmations VALUES('spent',1,'x',9e9,1)")
                store.db.execute('ALTER TABLE order_limits DROP COLUMN unchecked')
                store.db.execute("INSERT INTO restaurants VALUES('r','Kitchen','Pune','Indian',4,10,1)")
                store.db.execute("INSERT INTO dishes VALUES('rice','r','Rice','veg','[]',10000,10)")
            store.db.close()
            store = Commerce(path)
            self.addCleanup(store.db.close)
            self.assertEqual(store.db.execute('SELECT COUNT(*) FROM confirmations').fetchone()[0], 0)
            token = store.create_user('veg', [], 'Pune', 500)
            self.assertEqual(store.apply_request(token, 'under 400, sesame allergy'), ['sesame'])
            self.assertEqual(store.apply_request(token, 'hello'), ['sesame'])
            store.add_to_cart(token, 'rice', 1)
            self.assertEqual(store.place_order(token, store.preview_order(token)['confirmation_id'])['status'], 'PLACED')


if __name__ == '__main__':
    unittest.main()
