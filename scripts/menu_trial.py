"""Local benchmark only. --demo adds two fictional dessert counters in a temporary DB."""
import argparse, json, os, subprocess, sys, tempfile, time, socket
from pathlib import Path
import httpx
from scripts.evaluate_agent import evaluate, DATA
from scripts.import_catalog import from_twiggy, import_catalog
from app.commerce import Commerce


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--demo',action='store_true')
    parser.add_argument('--out',type=Path,required=True)
    args = parser.parse_args()
    restaurants,dishes,intents = [json.loads((DATA/f'{name}.json').read_text()) for name in ('restaurants','dishes','intents')]
    if args.demo:
        for city in ('Mumbai','Hyderabad'):
            ref = next(r for r in restaurants if r['city']==city)
            rid = 'DEMO-'+city
            restaurants.append(dict(id=rid,city=city,name='Demo Sweets '+city,cuisine='Desserts',rating=4,
                                    is_open=True,lat=ref['lat'],lng=ref['lng']))
            dishes.append(dict(id=rid+'-custard',restaurant_id=rid,name='Fruit Custard',price=119,
                               veg_type='veg',jain_friendly=False,allergens=['dairy'],spice_level=0,prep_minutes=8))
    with tempfile.TemporaryDirectory() as tmp:
        path = str(Path(tmp)/'trial.db')
        db = Commerce(path)
        import_catalog(db,*from_twiggy(restaurants,dishes))
        db.db.close()
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0))
            port = sock.getsockname()[1]
        base = f'http://127.0.0.1:{port}'
        env = dict(os.environ,TWIGGY_DB=path,MCP_INTERNAL_URL=base+'/mcp',GEMINI_API_KEY='',PUBLIC_ORIGIN='')
        proc = subprocess.Popen([sys.executable,'-m','uvicorn','app.server:app','--port',str(port),'--log-level','error'],env=env)
        try:
            for _ in range(80):
                try:
                    if httpx.get(base+'/').is_success: break
                except httpx.HTTPError: pass
                time.sleep(.1)
            else: raise RuntimeError('Startup failed')
            report = evaluate(base,intents,{d['id']:d for d in dishes})
            report['mode']='Local rules without Gemini'
            report['catalogue']='Synthetic demo with two extra dessert counters' if args.demo else 'Original organizer data'
            args.out.write_text(json.dumps(report,indent=2,ensure_ascii=False))
            print(report['catalogue'],report['task_success'],report['execution_errors'],report['constraint_violations'])
        finally:
            proc.terminate()
            proc.wait()


if __name__=='__main__':
    main()
