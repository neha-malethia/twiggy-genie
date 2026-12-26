"""HTTP behaviour: validation, limits, error shapes, streaming and ownership."""
import json
import socket
import threading
import time
import unittest
from unittest.mock import patch

import httpx

from support import live_server, server

store = server.commerce
PROFILE = {'diet': 'veg', 'allergens': [], 'city': 'Pune', 'budget': 300}
SURROGATE = '"\\ud800"'


class ApiCase(unittest.TestCase):
    def setUp(self):
        server.limiter.entries.clear()
        self.http = httpx.Client(base_url=live_server(), trust_env=False, timeout=20)
        self.addCleanup(self.http.close)

    def as_user(self, token):
        return {'Authorization': 'Bearer ' + token}

    def sign_in(self):
        self.token = self.http.post('/api/demo').json()['token']
        self.http.headers.update(self.as_user(self.token))

    def raw(self, method, path, body):
        return self.http.request(method, path, content=body, headers={'Content-Type': 'application/json'})

    def tool(self, name, arguments):
        body = '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"%s","arguments":%s}}' % (name, arguments)
        return self.http.post('/mcp', content=body, headers={'Content-Type': 'application/json', 'Accept': 'application/json, text/event-stream'})


class MalformedInputTests(ApiCase):
    def test_bad_values_are_refused_as_json(self):
        self.sign_in()
        profile = '{"diet":"veg","city":"Pune","budget":1,%s}'
        requests = [
            ('POST', '/api/eval/token', profile % '"latitude":NaN,"longitude":1'),
            ('POST', '/api/eval/token', '{"diet":"veg","city":"Pune","budget":Infinity}'),
            ('POST', '/api/eval/token', '{"diet":"veg","city":%s,"budget":1}' % SURROGATE),
            ('POST', '/api/eval/token', profile % f'"allergens":[{SURROGATE}]'),
            ('POST', '/api/login', '{"email":"a@b.com","password":%s}' % SURROGATE),
            ('POST', '/api/login', '{"email":"\\ud800@b","password":"x"}'),
            ('POST', '/api/cart/items', '{"dish_id":%s,"quantity":1}' % SURROGATE),
            ('POST', '/api/cart/items', '{"dish_id":"D0001","quantity":1e400}'),
            ('POST', '/api/orders', '{"confirmation_id":%s}' % SURROGATE),
            ('POST', '/api/chat', '{"message":%s}' % SURROGATE),
            ('POST', '/api/chat/stream', '{"message":%s}' % SURROGATE),
            ('POST', '/api/addresses', '{"label":"x","address":%s}' % SURROGATE),
            ('POST', '/api/meal-studio/cart', '{"ids":["a",%s],"people":1}' % SURROGATE),
            ('POST', '/api/addresses/9223372036854775808/use', '{}'),
            ('DELETE', '/api/addresses/9223372036854775808', ''),
            ('GET', '/api/restaurants?min_rating=nan', ''),
            ('GET', '/api/meal-studio?budget=inf', ''),
            ('POST', '/api/eval/token', '[' * 100_000 + ']' * 100_000),
            ('POST', '/api/eval/token', '{"diet":'),
        ]
        for method, path, body in requests:
            with self.subTest(path=path, body=body[:60]):
                response = self.raw(method, path, body)
                self.assertIn(response.status_code, (400, 422))
                self.assertTrue(response.json()['detail'])

    def test_huge_numbers_that_are_valid_do_not_fail(self):
        self.sign_in()
        for path in (f'/api/restaurants?max_price_paise={10**40}&max_eta_minutes={10**40}', f'/api/meal-studio?budget={10**40}'):
            self.assertEqual(self.http.get(path).status_code, 200, path)

    def test_validation_errors_never_echo_the_input(self):
        response = self.http.post('/api/signup', json={**PROFILE, 'email': 'a@b.co', 'password': 'hunter2', 'address': 'x'})
        self.assertEqual(response.status_code, 422)
        self.assertNotIn('hunter2', response.text)
        self.assertEqual(response.json()['detail'], [{'loc': ['body', 'password'], 'msg': 'String should have at least 12 characters',
                                                      'type': 'string_too_short'}])

    def test_mcp_tool_masks_codec_errors_but_keeps_useful_ones(self):
        self.sign_in()
        broken = self.tool('track_order', '{"order_id":%s}' % SURROGATE).json()['result']
        self.assertTrue(broken['isError'])
        self.assertNotIn('codec', str(broken))
        missing = self.tool('track_order', '{"order_id":"nope"}').json()['result']
        self.assertEqual(missing['content'][0]['text'], 'Error executing tool track_order: Order not found')


class BodyLimitTests(ApiCase):
    def send_chunked(self, path, size, headers=''):
        """Send a chunked body, which declares no length. Returns (status line, bytes accepted before the reply)."""
        url = httpx.URL(live_server())
        with socket.create_connection((url.host, url.port), timeout=10) as sock:
            sock.sendall(f'POST {path} HTTP/1.1\r\nHost: {url.host}:{url.port}\r\nContent-Type: application/json\r\n'
                         f'Transfer-Encoding: chunked\r\n{headers}\r\n'.encode())
            chunk, sent = b'a' * 65536, 0
            try:
                while sent < size:
                    sock.sendall(b'%x\r\n%s\r\n' % (len(chunk), chunk))
                    sent += len(chunk)
                sock.sendall(b'0\r\n\r\n')
            except OSError:
                pass  # the server stopped reading, as it should
            return sock.recv(100).split(b'\r\n')[0], sent

    def test_chunked_bodies_are_counted(self):
        self.sign_in()
        for path, headers in (('/api/login', ''), ('/mcp', f'Authorization: Bearer {self.token}\r\nAccept: application/json, text/event-stream\r\n')):
            status, _ = self.send_chunked(path, 1_200_000, headers)
            self.assertIn(b' 413 ', status, path)

    def test_declared_length_and_exact_limit(self):
        response = self.raw('POST', '/api/login', b'a' * (server.MAX_BODY_BYTES + 1))
        self.assertEqual((response.status_code, response.json()), (413, {'error': 'Request too large', 'detail': 'Request too large'}))
        self.assertEqual(self.raw('POST', '/api/login', b'a' * server.MAX_BODY_BYTES).status_code, 422)


class ErrorShapeTests(ApiCase):
    def test_middleware_errors_have_detail_for_the_api_only(self):
        refused = self.http.post('/api/eval/token', json=PROFILE, headers={'Origin': 'https://evil.invalid'})
        self.assertEqual((refused.status_code, refused.json()), (403, {'error': 'Origin not allowed', 'detail': 'Origin not allowed'}))
        for _ in range(11):
            limited = self.http.post('/api/login', json={'email': 'a@b.co', 'password': 'x'})
        self.assertEqual((limited.status_code, limited.json()['detail'], limited.headers['retry-after']), (429, 'Too many requests', '60'))
        for headers, message in (({}, 'Bearer token required'), ({'Authorization': 'Bearer nope'}, 'Invalid bearer token')):
            response = self.http.post('/mcp', json={}, headers=headers)
            self.assertEqual((response.status_code, response.json(), response.headers['www-authenticate']), (401, {'error': message}, 'Bearer'))

    def test_unserved_city_is_refused_except_for_evaluation_profiles(self):
        account = {**PROFILE, 'city': 'Goa', 'email': 'goa@example.com', 'password': 'long-enough-password', 'address': 'x'}
        refused = self.http.post('/api/signup', json=account)
        self.assertEqual((refused.status_code, 'Choose one of: Bengaluru, Chennai' in refused.json()['detail']), (400, True))
        self.assertEqual(self.http.post('/api/eval/token', json={**PROFILE, 'city': 'Goa'}).status_code, 200)

    def test_security_headers_and_logout(self):
        self.sign_in()
        profile = self.http.get('/api/profile')
        self.assertEqual(profile.headers['x-content-type-options'], 'nosniff')
        self.assertIn("frame-ancestors 'none'", profile.headers['content-security-policy'])
        self.assertEqual(self.http.post('/api/logout').json(), {'ok': True})
        self.assertEqual(self.http.get('/api/profile').status_code, 401)


class OrderApiTests(ApiCase):
    def place(self):
        dish = store.search_restaurants(self.token)[0]['top_dishes'][0]
        self.http.post('/api/cart/items', json={'dish_id': dish['id'], 'quantity': 1})
        preview = self.http.post('/api/orders/preview').json()
        return self.http.post('/api/orders', json={'confirmation_id': preview['confirmation_id'], 'over_budget_confirmed': True}).json()['order_id']

    def test_orders_never_expose_the_internal_user_id(self):
        self.sign_in()
        order_id = self.place()
        responses = [self.http.get(f'/api/orders/{order_id}').json(), self.http.get('/api/orders').json()[0],
                     self.http.post(f'/api/orders/{order_id}/cancel').json()]
        for order in responses:
            self.assertEqual(set(order), {'id', 'items', 'total_paise', 'status', 'created', 'address'})

    def test_orders_and_events_belong_to_their_owner(self):
        self.sign_in()
        order_id = self.place()
        other = self.as_user(store.create_user('veg', [], 'Pune', 300))
        for method, path in (('GET', ''), ('POST', '/cancel'), ('GET', '/events')):
            self.assertEqual(self.http.request(method, f'/api/orders/{order_id}{path}', headers=other).status_code, 400)
        with store.db:
            store.db.execute('UPDATE orders SET created=? WHERE id=?', (time.time() - 100, order_id))
        events = self.http.get(f'/api/orders/{order_id}/events').text
        self.assertEqual(json.loads(events.removeprefix('data: ')), {'type': 'order_status', 'order_id': order_id, 'status': 'DELIVERED'})


class StreamTests(ApiCase):
    def events(self, run):
        with patch('app.agent.run', run):
            response = self.http.post('/api/chat/stream', json={'message': 'hi'})
        self.assertEqual(response.status_code, 200)
        return [json.loads(line.removeprefix('data: ')) for line in response.text.split('\n\n') if line]

    def test_event_contract(self):
        self.sign_in()
        sent = [{'type': 'waiting', 'seconds': 3}, {'type': 'delta', 'text': 'नमस्ते'},
                {'type': 'tool', 'tool': 'view_cart', 'arguments': {}, 'result': {'items': []}}]

        async def run(token, message, emit, prepare, preview):
            for event in sent:
                await emit(event)
            return {'answer': 'Hello', 'trace': [], 'cart': {'items': []}}
        self.assertEqual(self.events(run), [*sent, {'type': 'done', 'answer': 'Hello', 'trace': [], 'cart': {'items': []}}])

    def test_failure_is_an_event_without_internal_details(self):
        self.sign_in()

        async def run(*_, **__):
            raise ExceptionGroup('wrapped', [ValueError('sqlite path /srv/twiggy.db token=abc')])
        self.assertEqual(self.events(run), [{'type': 'error', 'message': 'Chat service is unavailable; please try again.'}])

    def test_authentication_comes_before_validation(self):
        self.assertEqual(self.http.post('/api/chat/stream', json={}).status_code, 401)


class StaticFileTests(ApiCase):
    def test_browsers_revalidate_the_web_app_after_an_update(self):
        with httpx.Client(base_url=live_server(), trust_env=False) as browser:
            for path in ('/', '/static/app.js', '/static/style.css'):
                first = browser.get(path)
                self.assertEqual((first.status_code, first.headers['cache-control']), (200, 'no-cache'), path)
            again = browser.get(path, headers={'If-None-Match': first.headers['etag']})
            self.assertEqual((again.status_code, again.headers['cache-control']), (304, 'no-cache'))


class EventLoopTests(ApiCase):
    def test_slow_domain_call_does_not_block_other_requests(self):
        """A tool call waiting for the store must leave the event loop free, and still know who is calling."""
        self.sign_in()
        with store._lock:
            started = time.monotonic()
            with httpx.Client(base_url=live_server(), trust_env=False, timeout=5) as other:
                waiting = threading.Thread(target=self.tool, args=('view_cart', '{}'))
                waiting.start()
                time.sleep(.1)
                self.assertEqual(other.get('/health').status_code, 200)
            self.assertLess(time.monotonic() - started, 1)
        waiting.join(5)
        self.assertFalse(waiting.is_alive())
        self.assertEqual(self.tool('view_cart', '{}').json()['result']['structuredContent']['items'], [])


if __name__ == '__main__':
    unittest.main()
