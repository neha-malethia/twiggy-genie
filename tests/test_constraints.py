"""What the chat parser must, and must not, read as an order limit."""
import time
import unittest

from app.constraints import LONGEST_FOOD_NAME, allergy_notice, is_reset, limits, unchecked_allergies

NUTS = ['peanut', 'tree_nut']

CAPS = {  # phrase: cap in rupees, or None when no cart limit may be set
    'under 300': 300, 'dosa under 300': 300, 'under Rs. 300.': 300, 'under 300/-': 300, 'under rs300': 300,
    'below ₹1,500': 1500, 'within ₹1,200.50': 1200.5, 'upto 500': 500, 'up to ₹500': 500, 'less than 250': 250,
    'no more than 250': 250, 'not more than 250': 250, "don't go over 250": 250, 'don’t go over 250': 250,
    'max 250': 250, '250 max': 250, 'maximum 250': 250, '₹300 only': 300, 'under ₹20': 20,
    'budget 400': 400, 'budget of rs 400': 400, 'my budget is 400': 400, 'budget around 400': 400, 'my limit is 300': 300,
    'under 1k': 1000, 'under 2.5k': 2500, 'under 1.5 k': 1500,
    '300 ke andar': 300, '300 ke neeche': 300, '300 tak': 300, '300 tak ka khana': 300, '300 se kam': 300,
    'Rs 300 se kam': 300, '300 rupees se kam': 300, '300 rupaye se kam': 300, '1,500 se kam': 1500,
    'maximum 3 dosas under 300': 300, 'under 30 minute delivery, under 300': 300,
    '2 people under 500 each': 1000, '500 per person for 2': 1000, 'under 500 per person for two': 1000,
    'budget 300 per head, 4 people': 1200, 'for 4 people under 800 total': 800, 'budget of 500 for 2 people': 500,
    'something spicy under 300 that arrives in 30 minutes': 300,
    # Not money, or not a limit on the whole cart.
    'maximum 3 dosas': None, 'at most 2 items': None, 'max 100 rotis': None, 'within 20': None, 'under 2 people': None,
    'under 600 calories': None, 'under 600 kcal': None, 'max 5 km': None, 'within 5 km': None, 'under 30 minutes': None,
    'under 60-90 mins': None, 'delivered within 60': None, 'up to 4 people': None, 'under 60 mins': None,
    'rating above 4 and under 4.5': None, 'under 500 each': None, 'under 500 per person': None, '2 dosas under 150 each': None,
    'not less than 250': None, 'over 300': None, '300 se kam nahi': None, '3 max': None, '30 min ke andar': None,
    '300 se zyada nahi': 300, '₹300 se zyada mat': 300, '300 se upar nahi chahiye': 300, 'nothing above 300': 300, 'nothing over ₹300': 300,
    '300 se zyada': None, 'nothing above 5 km': None,
    'cancel the budget of 300': None, 'no budget': None, 'order 2 dosas': None,
}

DIETS = {
    'vegetarian': 'veg', 'veg biryani': 'veg', 'pure veg': 'veg', 'I am vegetarian': 'veg', 'jain food': 'jain',
    'no non-veg please': 'veg', "I don't eat non veg": 'veg', 'not jain, just vegetarian': 'veg',
    'non veg': None, 'non-veg': None, 'nonvegetarian': None, 'not vegetarian': None, "I'm not vegetarian": None,
    'I’m not a vegetarian': None, "it doesn't have to be vegetarian": None, 'not jain': None,
    'I used to be vegetarian': None, 'I am no longer vegetarian': None, 'no veg please, chicken': None,
    'main vegetarian nahi hoon': None, 'veggie burger': None, 'chicken': None,
}

EXCLUSIONS = {
    'no soy, dairy or peanuts': ['dairy', 'peanut', 'soy'], 'without dairy': ['dairy'], 'dairy-free': ['dairy'],
    'gluten free please': ['gluten'], 'gluten and dairy free': ['dairy', 'gluten'], 'tree nut free': ['tree_nut'],
    'no nuts': NUTS, 'nut free': NUTS, 'no onion or egg': ['egg'], 'avoid eggs': ['egg'],
    'I have a peanut allergy': ['peanut'], 'peanut allergy': ['peanut'], 'nut allergy': NUTS,
    'I have a nut allergy': NUTS, 'dairy and soy allergies': ['dairy', 'soy'], 'lactose intolerant': ['dairy'],
    "I'm allergic to peanuts": ['peanut'], 'allergic to nuts and dairy': ['dairy', *NUTS],
    'allergic to sesame and peanuts': ['peanut'], 'allergic to soy, get me egg curry': ['soy'],
    'not only allergic to peanuts but also dairy': ['dairy', 'peanut'],
    'bina peanut ke': ['peanut'], 'peanut ke bina': ['peanut'], 'peanut nahi chahiye': ['peanut'],
    'mungfali nahi': ['peanut'], 'dudh se allergy hai': ['dairy'], 'main egg nahi khata': ['egg'],
    "I don't eat egg": ['egg'], "I don't eat eggs": ['egg'], 'i dont eat eggs': ['egg'], "I can't have dairy": ['dairy'],
    'no seafood': ['shellfish'], 'seafood allergy': ['shellfish'],
    'not allergic to dairy but allergic to eggs': ['egg'],
    'no peanuts, allergy': ['peanut'], 'no peanuts allergy': ['peanut'],
    # In an allergy statement a food made from an allergen counts; as a taste request it does not.
    'I am allergic to cheese': ['dairy'], 'paneer allergy': ['dairy'], 'allergic to curd, bread and tofu': ['dairy', 'gluten', 'soy'],
    'mujhe dahi se allergy hai': ['dairy'], 'intolerant to maida': ['gluten'], 'soy sauce allergy': ['soy'],
    'peanut, sesame and fish allergy': ['peanut'], 'allergies: eggs, sesame': ['egg'], 'no paneer': [], 'no cheese please': [],
    'not allergic to cheese': [], 'no butter chicken': [], 'allergic to peanut butter': ['peanut'],
    'anything but dairy': ['dairy'], 'everything except eggs': ['egg'], 'not allergic to anything but dairy': ['dairy'],
    'not allergic to sesame or peanuts': [], 'not allergic to peanuts no eggs': ['egg'],
    'I am coeliac': ['gluten'], 'I have celiac disease': ['gluten'], 'celiac, order a dosa': ['gluten'], 'not coeliac': [],
    "I don't have celiac disease": [], "I'm lactose intolerant": ['dairy'], 'lactose intolerance': ['dairy'],
    "I can't eat cheese or fish": ['dairy'],
    # Saying an ingredient is fine must not exclude it.
    'not allergic to peanuts': [], "I'm not allergic to peanuts": [], 'I am not allergic to nuts or milk': [],
    'no longer allergic to dairy': [], 'no need to avoid eggs': [], "you don't need to avoid eggs": [],
    'no problem with peanuts': [], 'no peanut allergy': [], "I don't have a nut allergy": [],
    'peanut se allergy nahi hai': [], 'egg fried rice please': [], 'no onion no garlic': [], 'extra peanuts': [],
}

UNCHECKED = {
    'I am allergic to sesame': ['sesame'], "I'm allergic to fish and mustard": ['fish', 'mustard'], 'sesame allergy': ['sesame'],
    'I have a severe mushroom allergy': ['mushroom'], 'fish and mustard allergy': ['fish', 'mustard'], 'allergies: sesame, peanuts': ['sesame'],
    'peanut, sesame and fish allergy': ['sesame', 'fish'], 'allergic to sesame seeds': ['sesame seeds'], 'allergic to kiwi, order a dosa': ['kiwi'],
    'my son is allergic to sesame': ['sesame'], 'allergic to sesame, chicken biryani for two': ['sesame'], "I'm sesame allergic": ['sesame'],
    'mujhe til se allergy hai': ['til'], 'intolerant to garlic': ['garlic'], 'allergic to seafood': ['fish'],
    'not allergic to peanuts, but allergic to sesame': ['sesame'], 'not allergic to peanuts and have a sesame allergy': ['sesame'],
    'not allergic to peanuts, sesame allergy though': ['sesame'], 'not allergic to anything except sesame': ['sesame'],
    'no allergies except sesame': ['sesame'], 'no sesame due to allergy': ['sesame'], "no sesame, I'm allergic": ['sesame'],
    'allergic to sesame because it makes me ill': ['sesame'],
    'allergic to sesame, seriously': ['sesame'], 'mujhe fish aur til se allergy hai': ['fish', 'til'], 'order chicken, any allergies?': [],
    'coconut milk allergy': ['coconut'], 'no fish please, allergic': ['fish'], 'are there allergy options': [],
    "I can't eat sesame": ['sesame'], 'i cant have mustard': ['mustard'], 'cannot eat fish or mushrooms': ['fish', 'mushrooms'],
    "can't eat too much": [], "can't have it late": [], "can't eat spicy": [], "can't have dinner before 8": [], "I can't eat now": [],
    "can't eat peanuts": [], 'no sesame please': [], 'I am coeliac': [],
    'not allergic to anything': [], 'allergic to nothing': [], 'no allergies': [], 'I have no known food allergies': [], 'any allergies?': [],
    'I have allergies': [], 'I am allergic': [], 'food allergy': [], 'not allergic to sesame': [], 'no sesame allergy': [],
    "I don't have a sesame allergy": [], 'til se allergy nahi hai': [], 'allergic to peanuts': [], 'allergic to nuts and dairy': [],
    'nut allergy': [], 'lactose intolerant': [], 'allergic to cheese': [], 'no sesame': [], 'sesame noodles please': [],
    'chicken biryani, peanut allergy': [], 'order a dosa and I have a peanut allergy': [], 'allergic to cats': [],
}


class ConstraintPhraseTests(unittest.TestCase):
    def check(self, table, position, convert=lambda value: value):
        for phrase, expected in table.items():
            for text in (phrase, phrase.upper(), 'hello, ' + phrase):
                with self.subTest(text):
                    self.assertEqual(limits(text)[position], convert(expected))

    def test_spending_caps(self):
        self.check(CAPS, 0, lambda rupees: None if rupees is None else round(rupees * 100))

    def test_diets(self):
        self.check(DIETS, 1)

    def test_exclusions(self):
        self.check(EXCLUSIONS, 2)

    def test_allergies_the_catalogue_cannot_check(self):
        for phrase, expected in UNCHECKED.items():
            for text in (phrase, phrase.upper(), 'hello, ' + phrase):
                with self.subTest(text):
                    self.assertEqual(unchecked_allergies(text), expected)

    def test_notice_names_foods_but_never_echoes_a_clause(self):
        self.assertEqual(allergy_notice([]), '')
        self.assertIn("doesn't cover kiwi, sesame or fish, so I can't check for them.", allergy_notice(['kiwi', 'sesame', 'fish']))
        long = 'allergic to ' + 'wild purple mountain berries growing near the old river bank ' * 20 + '<b>x</b>'
        for name in unchecked_allergies(long) + unchecked_allergies('allergic to ' + 'z' * 500):
            self.assertRegex(name, r'^[a-z ]+$')
            self.assertLessEqual(len(name), LONGEST_FOOD_NAME)
        self.assertEqual(len(unchecked_allergies(long)), 1)

    def test_long_hostile_messages_stay_fast(self):
        for part in ('allergic to a, ', 'not allergic to a and b ', 'no a, ', 'a and b ', 'a, b, ', 'se allergy ', 'no a due to ', 'x '):
            text = (part * 4000)[:4000]
            started = time.perf_counter()
            limits(text)
            unchecked_allergies(text)
            self.assertLess(time.perf_counter() - started, 1, part)

    def test_combined_request(self):
        self.assertEqual(limits('order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian'),
                         (30000, 'veg', ['peanut']))

    def test_reset_phrases(self):
        for text in ('reset order limits', 'Reset filters.', 'clear order limits', 'please clear my limits!', 'reset the limits'):
            self.assertTrue(is_reset(text), text)
        for text in ('reset', 'clear my cart', 'do not reset order limits', 'reset order limits under 300'):
            self.assertFalse(is_reset(text), text)


if __name__ == '__main__':
    unittest.main()
