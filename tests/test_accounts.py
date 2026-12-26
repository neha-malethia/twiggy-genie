import json
import unittest

from support import kitchen
from app.commerce import CommerceError

PASSWORD = 'correct-horse-battery'


class AccountTests(unittest.TestCase):
    def setUp(self):
        self.store = kitchen(('rice', 100, {}))
        self.token = self.store.signup('Test@Example.com', PASSWORD, '1 Example Road', 'veg', ['peanut'], 'Pune', 300)

    def update(self, city='Pune', address='1 Example Road', diet='veg'):
        return self.store.update_profile(self.token, diet, [], city, 300, address)

    def test_login_rotates_token_and_rejects_wrong_password(self):
        for email, password in (('test@example.com', 'wrong'), ('nobody@example.com', PASSWORD)):
            with self.assertRaisesRegex(CommerceError, 'Invalid credentials'):
                self.store.login(email, password)
        token = self.store.login('test@example.com', PASSWORD)
        with self.assertRaises(CommerceError):
            self.store.user(self.token)
        self.assertEqual(self.store.get_profile(token)['email'], 'test@example.com')

    def test_duplicate_signup_leaves_no_trace_and_stays_vague(self):
        with self.assertRaisesRegex(CommerceError, '^Unable to create account$'):
            self.store.signup('test@example.com', 'another-long-password', 'Somewhere', 'veg', [], 'Pune', 300)
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM users').fetchone()[0], 1)

    def test_password_is_not_stored(self):
        self.assertNotIn(PASSWORD, str([tuple(row) for row in self.store.db.execute('SELECT * FROM accounts')]))

    def test_only_served_cities_are_accepted_and_take_the_catalogue_spelling(self):
        self.assertEqual(self.update(city=' pUNE ')['city'], 'Pune')
        with self.assertRaisesRegex(CommerceError, 'does not deliver in Goa. Choose one of: Pune'):
            self.update(city='Goa')
        with self.assertRaisesRegex(CommerceError, 'does not deliver in Goa'):
            self.store.signup('b@example.com', PASSWORD, 'x', 'veg', [], 'Goa', 300)
        self.store.create_user('veg', [], 'Goa', 300)  # evaluation profiles are taken as given

    def test_profile_change_voids_the_preview(self):
        self.store.add_to_cart(self.token, 'rice', 1)
        preview = self.store.preview_order(self.token)
        self.update(diet='jain')
        with self.assertRaisesRegex(CommerceError, 'expired confirmation'):
            self.store.place_order(self.token, preview['confirmation_id'])

    def test_editing_the_profile_address_keeps_one_saved_address_current(self):
        def current():
            return [(a['label'], a['address']) for a in self.store.list_addresses(self.token) if a['current']]
        self.store.save_address(self.token, 'Work', 'Tech Park')
        self.update(address='Tech  Park, Tower B')
        self.assertEqual(current(), [('Work', 'Tech Park, Tower B')])  # the edited entry, not a new one
        self.update(address='1 Example Road')
        self.assertEqual(current(), [('Home', '1 Example Road')])  # already saved: just selected
        self.assertEqual(len(self.store.list_addresses(self.token)), 2)

    def test_stored_profile_uses_dataset_allergen_labels(self):
        self.store.update_profile(self.token, 'veg', ['Tree Nuts', 'mungfali'], 'Pune', 300, 'x')
        self.assertEqual(json.loads(self.store.user(self.token)['allergens']), ['peanut', 'tree_nut'])


if __name__ == '__main__':
    unittest.main()
