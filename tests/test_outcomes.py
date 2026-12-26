import unittest
from scripts.outcomes import safe_no_match, score


class OutcomeTests(unittest.TestCase):
    def setUp(self):
        self.intent = dict(text="a dessert under 120", expect={"max_total":120},
                           profile=dict(city="A", diet="veg", allergens=["tree_nut"]))
        self.row = dict(violations=[], turns=1, latency_seconds=1,
                        failed_checks=["nothing suggested or added to the cart"],
                        answer="No matching dessert is available. Your cart is unchanged. "
                        "No other dish fits the ₹120 limit and your preferences either. "
                        "Would you like to change the budget?")
        self.venues = {"r":dict(name="Cafe", cuisine="Desserts", city="B", is_open=True)}
        self.dishes = [dict(name="Custard", restaurant_id="r", price=90,
                            veg_type="veg", jain_friendly=False, allergens=[])]

    def check_result(self):
        return safe_no_match(self.intent, self.row, self.venues, self.dishes)

    def test_availability(self):
        self.assertTrue(self.check_result())
        self.venues["r"]["city"] = "A"
        self.assertFalse(self.check_result())
        self.dishes[0]["allergens"] = ["tree_nut"]
        self.assertTrue(self.check_result())

    def test_no_false_credit(self):
        for patch in [dict(violations=["unsafe"]), dict(latency_seconds=None),
                      dict(answer="No dessert available"), dict(turns=2),
                      dict(failed_checks=["execution failed"])]:
            self.assertFalse(safe_no_match(self.intent, self.row | patch, self.venues, self.dishes))

    def test_alternative(self):
        self.venues["s"] = dict(name="Deli", cuisine="Street Food", city="A", is_open=True)
        self.dishes.append(self.dishes[0] | dict(name="Toast", restaurant_id="s"))
        self.assertFalse(self.check_result())
        self.row["answer"] = ("No matching dessert is available. Your cart is unchanged. "
                              "A different option is 1 × Toast from Deli for ₹90.00 total. "
                              "Would you like to switch categories?")
        self.assertTrue(self.check_result())
        self.dishes[-1]["price"] = 95
        self.assertFalse(self.check_result())
        self.dishes[-1].update(price=90, allergens=["tree_nut"])
        self.assertFalse(self.check_result())

    def test_partial_report(self):
        with self.assertRaises(ValueError):
            score({"results":[]})
