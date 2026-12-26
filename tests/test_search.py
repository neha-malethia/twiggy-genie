"""Name search over the organisers' real catalogue. No model involved."""
import json
import unittest
from pathlib import Path

from support import server
from app.commerce import CommerceError

store = server.commerce
CITIES = ('Bengaluru', 'Chennai', 'Delhi', 'Hyderabad', 'Mumbai', 'Pune')
INTENTS, DISHES, restaurants = (json.loads(Path(f'data/twiggy_genie_v1/{name}.json').read_text(encoding='utf8'))
                                for name in ('intents', 'dishes', 'restaurants'))
RESTAURANTS = {restaurant['id']: restaurant for restaurant in restaurants}
# Organiser text: the filters a sensible assistant derives, the words each dish must contain, and the implied cuisine.
QUERIES = {
    'order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian': ({'spice_level': 'hot', 'max_price_paise': 30000}, [], ''),
    'get me a light jain lunch': ({'query': 'light jain lunch'}, [], ''),
    'I want prawn curry': ({'query': 'prawn curry'}, ['prawn', 'curry'], ''),
    'order 10 paneer biryanis for the office': ({'query': 'paneer biryani'}, ['paneer', 'biryani'], ''),
    'a vegetarian dinner without dairy under 350': ({'query': 'vegetarian dinner', 'max_price_paise': 35000}, [], ''),
    'chicken biryani for two': ({'query': 'chicken biryani'}, ['chicken', 'biryani'], ''),
    'jain food, gluten free': ({'query': 'jain food, gluten free'}, [], ''),
    'chinese food, I am allergic to soy': ({'query': 'chinese food'}, [], 'Chinese'),
    'egg fried rice please': ({'query': 'egg fried rice'}, ['egg', 'fried', 'rice'], ''),
    'a dessert under 150': ({'query': 'dessert', 'max_price_paise': 15000}, [], 'Desserts'),
}


class NameSearchTests(unittest.TestCase):
    def search(self, city, query, diet='nonveg', allergens=()):
        return store.search_restaurants(store.create_user(diet, list(allergens), city, 500), query=query)

    def names(self, results):
        return {dish['name'] for restaurant in results for dish in restaurant['top_dishes']}

    def test_dish_words_match_dishes_even_when_a_restaurant_has_the_word(self):
        found = 0
        for city in CITIES:
            for word in ('biryani', 'dosa', 'chaat', 'masala'):
                names = self.names(self.search(city, word))
                found += len(names)
                self.assertEqual({n for n in names if word not in n.casefold()}, set(), (city, word))
        self.assertGreater(found, 20)

    def test_naming_a_restaurant_opens_its_whole_menu(self):
        results = self.search('Bengaluru', 'biryani express 31')
        self.assertEqual([r['name'] for r in results], ['Biryani Express 31'])
        token = store.create_user('nonveg', [], 'Bengaluru', 500)
        self.assertEqual(results[0]['matching_dish_count'], len(store.get_menu(token, results[0]['id'])))
        self.assertTrue(all('Spice House' in r['name'] for r in self.search('Delhi', 'spice house')))

    def test_mixed_query_splits_between_restaurant_and_dish(self):
        results = [r for city in CITIES for r in self.search(city, 'paneer spice house')]
        self.assertTrue(results)
        self.assertTrue(all('Spice House' in r['name'] for r in results))
        self.assertTrue(all('paneer' in name.casefold() for name in self.names(results)))

    def test_organiser_intents_find_exactly_the_dishes_that_fit(self):
        """Compare each search with an independent count over the organisers' own files."""
        eats = {'jain': lambda d: d['veg_type'] == 'veg' and d['jain_friendly'], 'veg': lambda d: d['veg_type'] == 'veg', 'nonveg': lambda d: True}
        for intent in INTENTS:
            if intent['text'] not in QUERIES:  # nothing to search for, or the restaurant tested below
                self.assertTrue(intent['expect'].get('asks_clarifying_question') or intent['id'] == 6, intent['text'])
                continue
            profile = intent['profile']
            filters, words, cuisine = QUERIES[intent['text']]
            expected = [dish['id'] for dish in DISHES if all((
                RESTAURANTS[dish['restaurant_id']]['city'] == profile['city'], RESTAURANTS[dish['restaurant_id']]['is_open'],
                cuisine in RESTAURANTS[dish['restaurant_id']]['cuisine'], eats[profile['diet']](dish),
                not set(dish['allergens']) & set(profile['allergens']), all(word in dish['name'].casefold() for word in words),
                dish['price'] * 100 <= filters.get('max_price_paise', 10**9), 'spice_level' not in filters or dish['spice_level'] >= 4))]
            token = store.create_user(profile['diet'], profile['allergens'], profile['city'], 500)
            results = store.search_restaurants(token, **filters)
            with self.subTest(intent['id'], text=intent['text'], city=profile['city']):
                self.assertEqual(sum(r['matching_dish_count'] for r in results), len(expected))
                self.assertLessEqual({dish['id'] for r in results for dish in r['top_dishes']}, set(expected))

    def test_unknown_restaurant_number_finds_nothing(self):
        self.assertEqual(self.search('Bengaluru', 'Spice House 7'), [])  # organiser intent 6: no such restaurant

    def test_search_cost_does_not_grow_with_the_catalogue(self):
        token = store.create_user('veg', ['peanut'], 'Bengaluru', 500)
        statements = []
        store.db.set_trace_callback(statements.append)
        try:
            store.search_restaurants(token, query='dosa')
            searching = len(statements)
            store.meal_studio(token, None, None, 1)
        finally:
            store.db.set_trace_callback(None)
        self.assertLess(searching, 15)
        self.assertLess(len(statements) - searching, 35)

    def test_unserved_city_is_explained(self):
        with self.assertRaisesRegex(CommerceError, 'does not deliver in Goa.*Bengaluru, Chennai'):
            self.search('Goa', 'dosa')


if __name__ == '__main__':
    unittest.main()
