import unittest
from app.agent import quantity_request


class QuantityOrders(unittest.TestCase):
    def test_simple_quantities(self):
        self.assertEqual(quantity_request('Order 6 chicken rolls'), ('chicken','roll',6))
        self.assertEqual(quantity_request('Paneer curry for three'), ('paneer','curry',3))

    def test_do_not_infer_permission(self):
        for message in ('recommend chicken rolls for two', '2 paneer rolls only',
                        '2 chicken rolls under 100', '2 egg rolls for four',
                        'no chicken biryani for two', '2 fish bowls without dairy'):
            self.assertIsNone(quantity_request(message))
