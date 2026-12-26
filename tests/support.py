"""Shared test setup. Import this before app.server: it points the app at a temporary database."""
import atexit
import json
import logging
import os
import socket
import tempfile
import threading
import time
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

_directory = tempfile.TemporaryDirectory()
atexit.register(_directory.cleanup)
DB_PATH = os.path.join(_directory.name, 'test.db')
os.environ['TWIGGY_DB'] = DB_PATH
os.environ.pop('PUBLIC_ORIGIN', None)
logging.disable(logging.ERROR)

import uvicorn  # noqa: E402

from app import agent, server  # noqa: E402
from app.commerce import Commerce  # noqa: E402
from scripts.import_catalog import import_catalog  # noqa: E402
from scripts.serve import prepare  # noqa: E402

prepare(DB_PATH)  # the organisers' catalogue, as in production
_live_url = None


def live_server():
    """Run the app in this process on a real port, once, so tests can patch the model while using real HTTP and MCP."""
    global _live_url
    if not _live_url:
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        running = uvicorn.Server(uvicorn.Config(server.app, host='127.0.0.1', port=port, log_level='critical'))
        threading.Thread(target=running.run, daemon=True).start()
        deadline = time.monotonic() + 10
        while not running.started:
            if time.monotonic() > deadline:
                raise RuntimeError('Server failed to start')
            time.sleep(.01)
        _live_url = f'http://127.0.0.1:{port}'
        os.environ['MCP_INTERNAL_URL'] = _live_url + '/mcp'
    return _live_url


def kitchen(*dishes, **restaurant):
    """An in-memory store with one Pune restaurant 'r'. A dish is (id, price in rupees, {overrides})."""
    store = Commerce(':memory:')
    import_catalog(store, [{'id': 'r', 'name': 'Thali House', 'city': 'Pune', 'cuisine': 'Indian', 'rating': 4.5,
                            'travel_minutes': 10, 'is_open': True, **restaurant}],
                   [{'id': dish_id, 'restaurant_id': 'r', 'name': dish_id.title(), 'diet': 'veg', 'allergens': [],
                     'price_paise': rupees * 100, 'prep_minutes': 10, **overrides} for dish_id, rupees, overrides in dishes])
    return store


def call(name, **arguments):
    """A model step that calls one tool."""
    return {'role': 'assistant', 'content': None,
            'tool_calls': [{'id': f'call-{name}', 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(arguments)}}]}


def say(text):
    return {'role': 'assistant', 'content': text}


class FakeModel:
    """Stands in for AsyncOpenAI. Each step is a message, an exception, or an async function returning a message."""

    def __init__(self, *steps):
        self.steps = list(steps)
        self.requests = []
        self.chat = SimpleNamespace(completions=self)

    def __call__(self, **_):
        return self

    async def create(self, stream=False, **request):
        self.requests.append({**request, 'messages': list(request['messages'])})
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        message = await step() if callable(step) else step
        if stream:
            return self._chunks(message)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(model_dump=lambda **_: dict(message)))])

    async def _chunks(self, message):
        calls = [SimpleNamespace(index=i, id=c['id'], function=SimpleNamespace(**c['function']), model_dump=lambda **_: {})
                 for i, c in enumerate(message.get('tool_calls', []))]
        yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=message['content'], tool_calls=calls))])


@contextmanager
def use_model(*steps):
    """Replace the model for a with block."""
    model = FakeModel(*steps)
    with patch.dict(os.environ, {'GEMINI_API_KEY': 'test-placeholder'}), patch.object(agent, 'AsyncOpenAI', model):
        yield model
