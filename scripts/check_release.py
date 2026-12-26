"""Check one Twiggy instance using disposable profiles and a cancelled simulated order."""
import argparse
import asyncio
from urllib.parse import urlsplit

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


async def verify(base):
    url = urlsplit(base)
    check(url.scheme == 'https' or (url.scheme == 'http' and url.hostname in ('127.0.0.1','localhost','::1')),
          'Use HTTPS outside localhost')
    profile = dict(diet='nonveg', city='Bengaluru', budget=500, allergens=['peanuts'])
    async with httpx.AsyncClient(timeout=90) as http:
        for path in ('/', '/healthz', '/static/app.js', '/static/style.css'):
            (await http.get(base + path)).raise_for_status()
        check((await http.post(base + '/mcp')).status_code == 401, 'Missing authentication check')
        token = (await http.post(base + '/api/eval/token', json=profile)).raise_for_status().json()['token']
        other = (await http.post(base + '/api/demo')).raise_for_status().json()['token']
        check(token != other, 'Profiles did not receive separate tokens')
        auth = {'Authorization': 'Bearer ' + token}
        async with httpx.AsyncClient(headers=auth, timeout=30) as transport:
            async with streamable_http_client(base + '/mcp', http_client=transport) as (read, write, _):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    tools = {tool.name: tool for tool in (await session.list_tools()).tools}

                    async def call(name, **args):
                        check(tools[name].inputSchema and tools[name].outputSchema, 'Missing schema for ' + name)
                        result = await session.call_tool(name, args)
                        check(not result.isError and result.structuredContent is not None, 'Tool failed: ' + name)
                        return result.structuredContent

                    rows = (await call('search_restaurants', diet='veg', max_price_paise=30000))['result']
                    check(rows, 'No catalogue results')
                    restaurant = rows[0]
                    dish = restaurant['top_dishes'][0]
                    menu = (await call('get_menu', restaurant_id=restaurant['id']))['result']
                    entry = next(d for d in menu if d['id'] == dish['id'])
                    check(entry['diet'] in ('veg','jain') and 'peanut' not in entry['allergens'], 'Unsafe match')
                    await call('add_to_cart', dish_id=dish['id'], quantity=1)
                    cart = await call('view_cart')
                    check(cart['total_paise'] == dish['price_paise'] <= 30000, 'Wrong total')
                    visitor = {'Authorization':'Bearer ' + other}
                    check(not (await http.get(base + '/api/cart', headers=visitor)).raise_for_status().json()['items'],
                          'Cart isolation failed')
                    preview = await call('preview_order')
                    check(not preview['over_budget'] and not preview['requires_high_value_confirmation'], 'Unexpected overage')
                    confirmation = preview['confirmation_id']
                    placed = await call('place_order', confirmation_id=confirmation)
                    order_id = placed['order_id']
                    check((await call('track_order', order_id=order_id))['status'] in ('PLACED','ACCEPTED'), 'Tracking failed')
                    check((await call('cancel_order', order_id=order_id))['status'] == 'CANCELLED', 'Cancellation failed')
                    replay = await session.call_tool('place_order', {'confirmation_id':confirmation})
                    check(replay.isError, 'Single-use confirmation failed')
    print('PASS: frontend, readiness, authentication, isolation, all 8 required MCP tools and replay rejection')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-url', default='http://127.0.0.1:8000')
    asyncio.run(verify(parser.parse_args().base_url.rstrip('/')))
