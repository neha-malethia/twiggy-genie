"""Start the single-worker app, seeding an empty database exactly once."""
import json
import logging
import os
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn
from dotenv import load_dotenv

from app.commerce import Commerce
from scripts.import_catalog import from_twiggy, import_catalog

LOOPBACK = {'127.0.0.1', 'localhost', '::1'}


def prepare(path):
    db = Commerce(path)
    try:
        counts = tuple(db.db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
                       for table in ('restaurants', 'dishes'))
        if counts == (0, 0):
            root = Path('data/twiggy_genie_v1')
            catalog = from_twiggy(*(json.loads((root / name).read_text(encoding='utf8'))
                                    for name in ('restaurants.json', 'dishes.json')))
            if tuple(map(len, catalog)) != (120, 3000):
                raise RuntimeError('Unexpected organiser dataset size')
            import_catalog(db, *catalog)
        elif counts != (120, 3000):
            raise RuntimeError('Unexpected catalogue size. Use a new TWIGGY_DB or verify the existing database.')
    finally:
        db.db.close()


def internal_mcp_url(configured, port):
    """Where Genie reaches /mcp. This process serves it, so a loopback address left over from another port is corrected."""
    if configured and urlsplit(configured).hostname not in LOOPBACK:
        return configured
    return f'http://127.0.0.1:{port}/mcp'


def main():
    # Do not override settings injected by the host or local secret store.
    load_dotenv('.env', override=False, interpolate=False)
    port = int(os.environ.get('PORT') or 8000)
    host = os.environ.get('HOST') or '127.0.0.1'
    os.environ['MCP_INTERNAL_URL'] = internal_mcp_url(os.getenv('MCP_INTERNAL_URL'), port)
    if host == '0.0.0.0' and not os.getenv('PUBLIC_ORIGIN'):
        raise SystemExit('Set PUBLIC_ORIGIN to the public HTTPS origin before binding all interfaces.')
    if not os.getenv('GEMINI_API_KEY'):
        logging.getLogger('twiggy').warning(
            'GEMINI_API_KEY is not set: Genie chat is off. The menu, cart, orders, MCP and exact cart commands still work.')
    prepare(os.getenv('TWIGGY_DB') or 'twiggy.db')
    uvicorn.run('app.server:app', host=host, port=port, workers=1, access_log=False)


if __name__ == '__main__':
    main()
