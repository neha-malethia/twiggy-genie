import json
import unittest
from app.commerce import Commerce, CommerceError

class CommerceTests(unittest.TestCase):
    def setUp(self):
        self.c=Commerce(':memory:')
        self.c.db.execute("INSERT INTO restaurants VALUES('r','Test Kitchen','Pune','Indian',4.5,10,1)")
        self.c.db.execute("INSERT INTO dishes VALUES('safe','r','Rice','veg','[]',10000,10)")
        self.c.db.execute("INSERT INTO dishes VALUES('nuts','r','Nut rice','veg',?,10000,10)",(json.dumps(['peanut']),))
        self.c.db.execute("INSERT INTO dishes VALUES('meat','r','Chicken','nonveg','[]',20000,10)")
        self.c.db.commit()
        self.a=self.c.create_user('veg',['peanut'],'Pune',300)
        self.b=self.c.create_user('nonveg',[],'Pune',500)

    def test_meal_budget_safety_and_swap(self):
        self.c.db.execute("INSERT INTO dishes VALUES('dal','r','Dal','veg','[]',5000,8)")
        plan = self.c.meal_studio(self.a, 300, None, 2)['plan']
        ids = [item['id'] for item in plan['items']]
        self.assertCountEqual(ids, ['dal', 'safe'])
        self.assertEqual(plan['total'], 30000)
        self.assertIsNone(self.c.meal_studio(self.a, 299, None, 2)['plan'])
        with self.assertRaises(CommerceError):
            self.c.add_planned_meal(self.a, ['dal','nuts'], 300, None, 2)
        self.assertEqual(self.c.view_cart(self.a)['items'], [])
        self.c.add_planned_meal(self.a, ids, 300, None, 2)
        preview = self.c.preview_order(self.a)
        swapped = self.c.swap_for_savings(self.a, 'safe', 'dal', 2)
        self.assertEqual(swapped['total_paise'], 20000)
        with self.assertRaises(CommerceError):
            self.c.place_order(self.a, preview['confirmation_id'])

    def test_safety_and_isolation(self):
        for dish in ['nuts','meat']:
            with self.assertRaises(CommerceError): self.c.add_to_cart(self.a,dish,1)
        self.c.add_to_cart(self.a,'safe',1)
        self.assertEqual(self.c.view_cart(self.b)['items'],[])

    def test_confirmation_bound_to_user_cart_and_single_use(self):
        self.c.add_to_cart(self.a,'safe',1)
        preview=self.c.preview_order(self.a)
        with self.assertRaises(CommerceError): self.c.place_order(self.b,preview['confirmation_id'])
        self.c.add_to_cart(self.a,'safe',1)
        with self.assertRaises(CommerceError): self.c.place_order(self.a,preview['confirmation_id'])
        preview=self.c.preview_order(self.a)
        order=self.c.place_order(self.a,preview['confirmation_id'])
        with self.assertRaises(CommerceError): self.c.place_order(self.a,preview['confirmation_id'])
        with self.assertRaises(CommerceError): self.c.track_order(self.b,order['order_id'])

    def test_restoring_cart_does_not_restore_old_confirmation(self):
        self.c.add_to_cart(self.a,'safe',1)
        confirmation=self.c.preview_order(self.a)['confirmation_id']
        self.c.set_cart_quantity(self.a,'safe',2)
        self.c.set_cart_quantity(self.a,'safe',1)
        with self.assertRaises(CommerceError): self.c.place_order(self.a,confirmation)

    def test_preview_rejects_restaurant_closed_after_cart_added(self):
        self.c.add_to_cart(self.a,'safe',1)
        self.c.db.execute("UPDATE restaurants SET is_open=0 WHERE id='r'");self.c.db.commit()
        with self.assertRaises(CommerceError): self.c.preview_order(self.a)

    def test_high_value_requires_extra_confirmation(self):
        self.c.add_to_cart(self.a,'safe',21)
        preview=self.c.preview_order(self.a)
        with self.assertRaises(CommerceError): self.c.place_order(self.a,preview['confirmation_id'])
        self.assertEqual(self.c.place_order(self.a,preview['confirmation_id'],True)['status'],'PLACED')

if __name__ == '__main__': unittest.main()
