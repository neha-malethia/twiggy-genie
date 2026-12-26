import unittest
import support  # noqa: F401  points the app at a temporary database
from app.commerce import Commerce, CommerceError
from app.server import suggestions
from scripts.import_catalog import import_catalog


class GroupOrderTests(unittest.TestCase):
    def setUp(self):
        self.db=Commerce(':memory:')
        import_catalog(self.db,
            [{'id':'r','name':'Thali House','city':'Pune','cuisine':'Indian','rating':4.5,'travel_minutes':10,'is_open':True}],
            [{'id':'dal','restaurant_id':'r','name':'Dal','diet':'veg','allergens':[],'price_paise':15000,'prep_minutes':10},
             {'id':'satay','restaurant_id':'r','name':'Peanut Satay','diet':'veg','allergens':['peanut'],'price_paise':20000,'prep_minutes':10},
             {'id':'chicken','restaurant_id':'r','name':'Chicken Curry','diet':'nonveg','allergens':[],'price_paise':25000,'prep_minutes':10}])
        self.host=self.db.create_user('veg',['peanut'],'Pune',500)

    def test_friend_adds_to_host_cart_under_host_rules(self):
        with self.assertRaisesRegex(CommerceError,'not picked a restaurant'):
            self.db.group_menu(self.db.create_group_link(self.host)['code'])
        self.db.add_to_cart(self.host,'dal',1)
        code=self.db.create_group_link(self.host)['code']
        view=self.db.group_menu(code)
        self.assertEqual([d['id'] for d in view['menu']],['dal'])  # host's diet and allergy filter the menu
        cart=self.db.group_add(code,'  Riya ','dal',2)
        self.assertEqual(cart['items'][0]['quantity'],3)
        self.assertEqual(cart['items'][0]['added_by'],['Riya'])
        self.assertNotIn('budget_paise',cart)
        self.assertNotIn('budget_paise',view['cart'])
        for unsafe in ('satay','chicken'):
            with self.assertRaises(CommerceError): self.db.group_add(code,'Riya',unsafe,1)
        with self.assertRaises(CommerceError): self.db.group_add('wrong-code','Riya','dal',1)

    def test_friend_addition_voids_hosts_preview(self):
        self.db.add_to_cart(self.host,'dal',1)
        preview=self.db.preview_order(self.host)
        self.db.group_add(self.db.create_group_link(self.host)['code'],'Riya','dal',1)
        with self.assertRaises(CommerceError): self.db.place_order(self.host,preview['confirmation_id'])


class OrderHistoryTests(unittest.TestCase):
    def setUp(self):
        self.db=Commerce(':memory:')
        import_catalog(self.db,
            [{'id':'r','name':'Thali House','city':'Pune','cuisine':'Indian','rating':4.5,'travel_minutes':10,'is_open':True}],
            [{'id':'dal','restaurant_id':'r','name':'Dal','diet':'veg','allergens':[],'price_paise':15000,'prep_minutes':10},
             {'id':'kheer','restaurant_id':'r','name':'Kheer','diet':'veg','allergens':['dairy'],'price_paise':9000,'prep_minutes':10}])
        self.user=self.db.create_user('veg',[],'Pune',500)

    def order(self,*items):
        for dish,qty in items: self.db.add_to_cart(self.user,dish,qty)
        self.db.place_order(self.user,self.db.preview_order(self.user)['confirmation_id'])

    def test_usual_is_most_ordered_and_still_safe(self):
        self.assertEqual(self.db.order_history(self.user),[])
        self.order(('dal',2),('kheer',1)); self.order(('dal',1))
        usual=self.db.order_history(self.user)
        self.assertEqual([(u['id'],u['times_ordered'],u['usual_quantity']) for u in usual],[('dal',2,2),('kheer',1,1)])
        self.assertEqual(usual[0]['restaurant_name'],'Thali House')
        self.db.update_profile(self.user,'veg',['dairy'],'Pune',500,'Home')  # new allergy hides kheer
        self.assertEqual([u['id'] for u in self.db.order_history(self.user)],['dal'])

    def test_cancelled_orders_do_not_count(self):
        self.order(('kheer',1))
        order_id=self.db.db.execute('SELECT id FROM orders').fetchone()[0]
        self.db.cancel_order(self.user,order_id)
        self.assertEqual(self.db.order_history(self.user),[])


class AddressAndHistoryTests(unittest.TestCase):
    def setUp(self):
        self.db=Commerce(':memory:')
        import_catalog(self.db,
            [{'id':'r','name':'Thali House','city':'Pune','cuisine':'Indian','rating':4.5,'travel_minutes':10,'is_open':True}],
            [{'id':'dal','restaurant_id':'r','name':'Dal','diet':'veg','allergens':[],'price_paise':15000,'prep_minutes':10}])
        self.user=self.db.signup('a@example.com','long-enough-password','12 MG Road','veg',[],'Pune',500)

    def test_saved_addresses_and_orders_record_where_they_went(self):
        self.assertEqual([(a['label'],a['current']) for a in self.db.list_addresses(self.user)],[('Home',True)])
        work=self.db.save_address(self.user,'Work','  Tech Park,  Tower B ')[-1]
        self.assertEqual((work['label'],work['address'],work['current']),('Work','Tech Park, Tower B',True))
        self.db.add_to_cart(self.user,'dal',1)
        preview=self.db.preview_order(self.user)
        home=self.db.list_addresses(self.user)[0]['id']
        self.db.use_address(self.user,home)  # switching address voids the preview
        with self.assertRaises(CommerceError): self.db.place_order(self.user,preview['confirmation_id'])
        self.db.place_order(self.user,self.db.preview_order(self.user)['confirmation_id'])
        orders=self.db.list_orders(self.user)
        self.assertEqual((len(orders),orders[0]['address'],orders[0]['items'][0]['id']),(1,'12 MG Road','dal'))
        self.assertNotIn('user_id',orders[0])
        with self.assertRaisesRegex(CommerceError,'Choose another'): self.db.delete_address(self.user,home)
        self.assertEqual(len(self.db.delete_address(self.user,work['id'])),1)


class SuggestionTests(unittest.TestCase):
    def test_time_and_weather_shape_prompts(self):
        self.assertIn('breakfast',suggestions(8)['prompts'][0]['prompt'])
        self.assertIn('late-night',suggestions(1)['prompts'][0]['prompt'])
        self.assertIn('rain',suggestions(19,(24,63))['prompts'][1]['prompt'])
        self.assertIn('cool',suggestions(14,(36,0))['prompts'][1]['prompt'])
        self.assertEqual(suggestions(14,(25,0))['prompts'][1]['label'],'Spicy under ₹300')


if __name__=='__main__': unittest.main()
