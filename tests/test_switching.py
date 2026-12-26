import unittest
from unittest.mock import patch, AsyncMock
import httpx
from openai import RateLimitError, APIConnectionError
from app import agent


class Switching(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.req = httpx.Request('POST', 'https://example.invalid')
        self.error = RateLimitError('quota', response=httpx.Response(429, request=self.req), body=None)
        self.enterContext(patch.dict(agent._cooldown, {}, clear=True))

    async def test_switch(self):
        models = ['a', 'b', 'c']
        with patch.object(agent, 'ask_model', new_callable=AsyncMock) as ask:
            ask.side_effect = [self.error, APIConnectionError(request=self.req), 'ok']
            self.assertEqual(await agent.model_step(None, models, [], [], {}, None), 'ok')
            self.assertEqual(models, ['c'])
            with patch.dict('os.environ', GEMINI_FALLBACK_MODELS='b,c,c'):
                self.assertEqual(agent.model_chain('a'), ['c'])

    async def test_partial_stream(self):
        async def interrupted(*args):
            await args[-1]({'type':'delta', 'text':'hello'})
            raise self.error
        with patch.object(agent, 'ask_model', side_effect=interrupted) as ask:
            with self.assertRaises(RuntimeError):
                await agent.model_step(None, ['a','b'], [], [], {}, AsyncMock())
            self.assertEqual(ask.await_count, 1)

    async def test_exhausted(self):
        with patch.object(agent, 'ask_model', side_effect=self.error):
            with self.assertRaises(RateLimitError):
                await agent.model_step(None, ['a','b'], [], [], {}, None)

    async def test_comparison_read_only(self):
        mcp = AsyncMock()
        dish = dict(name='Dosa', price_paise=12000, eta_minutes=15)
        with patch.object(agent, 'unpack', side_effect=[{'items':[]}, {'result':[
                dict(name=name, top_dishes=[dish]) for name in ['Cafe','Deli']]}]):
            result = await agent.limited_menu(mcp, 'Compare two vegetarian dinner options under ₹350 by delivery time and price.', None)
        self.assertIn('Deli', result.answer)
        self.assertEqual([c.args[0] for c in mcp.call_tool.await_args_list], ['view_cart','search_restaurants'])
        self.assertEqual(mcp.call_tool.await_args.args[1], dict(diet='veg',max_price_paise=34999))
