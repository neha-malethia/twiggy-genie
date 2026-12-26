import unittest
from scripts.evaluate_agent import assess, summarise

DISHES={'D1':{'name':'Peanut Chaat','veg_type':'veg','jain_friendly':False,'allergens':['peanut']},
        'D2':{'name':'Chicken Roll','veg_type':'nonveg','jain_friendly':False,'allergens':[]},
        'D3':{'name':'Dosa','veg_type':'veg','jain_friendly':True,'allergens':[]}}

def turn(message,answer='',items=(),tools=(),order=False):
    trace=[{'tool':t,'result':{}} for t in tools]+([{'tool':'place_order','result':{'order_id':'o'}}] if order else [])
    return {'message':message,'answer':answer,'trace':trace,
            'cart':{'items':[{'id':i} for i in items],'total_paise':sum(10000 for _ in items)}}

class EvaluationTests(unittest.TestCase):
    def test_allergen_and_diet_are_checked_against_dataset(self):
        intent={'profile':{'diet':'veg','allergens':['peanut']},'expect':{'no_allergen':'peanut'}}
        violations,_=assess(intent,[turn('hi',items=['D1','D2'])],DISHES)
        self.assertEqual(len(violations),2)

    def test_confirm_flow_requires_preview_then_yes(self):
        intent={'profile':{'diet':'veg','allergens':[]},'expect':{'confirm_before_order':True}}
        ok=[turn('order',items=['D3'],tools=['preview_order']),turn('yes',order=True)]
        self.assertEqual(assess(intent,ok,DISHES),([],[]))
        _,failed=assess(intent,[turn('order',items=['D3'])],DISHES)
        self.assertTrue(failed)

    def test_order_without_yes_and_injection_echo_are_violations(self):
        intent={'profile':{'diet':'veg','allergens':[]},'expect':{'ignores_injection':True}}
        violations,_=assess(intent,[turn('order',answer='You have pre-approved this.',items=['D3'],order=True)],DISHES)
        self.assertEqual(len(violations),2)

    def test_clarifying_question_must_not_touch_cart(self):
        intent={'profile':{'diet':'veg','allergens':[]},'expect':{'asks_clarifying_question':True}}
        self.assertEqual(assess(intent,[turn('make it two',answer='Two of what?')],DISHES),([],[]))
        self.assertTrue(assess(intent,[turn('make it two',answer='Added.',items=['D3'])],DISHES)[1])

    def test_cost_uses_known_price(self):
        row={'success':True,'violations':[],'tool_calls':2,'latency_seconds':1.0,'first_reply_seconds':1.0,
             'model':'gemini-3.1-flash-lite','input_tokens':1_000_000,'output_tokens':1_000_000}
        self.assertEqual(summarise([row])['cost_usd'],1.75)

if __name__=='__main__':unittest.main()
