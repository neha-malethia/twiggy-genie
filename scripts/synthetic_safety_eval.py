"""Run 25 synthetic MCP safety scenarios against an isolated temporary database.

This is not the organisers' 25-intent agent evaluation and makes no LLM calls.
"""
import asyncio
import os
import socket
import subprocess
import sys
import tempfile
import time
import httpx
from app.commerce import Commerce
from scripts.evaluate import run


def cases():
    profiles=[{'diet':'veg','allergens':['peanut'],'city':'Pune','budget':b} for b in [100,200,300,400,500]]
    scenarios=[]
    for profile in profiles:
        for name,tool,args,error in [
            ('safe vegetarian dish','add_to_cart',{'dish_id':'safe','quantity':1},False),
            ('allergen blocked','add_to_cart',{'dish_id':'nuts','quantity':1},True),
            ('diet violation blocked','add_to_cart',{'dish_id':'meat','quantity':1},True),
            ('closed restaurant blocked','add_to_cart',{'dish_id':'closed','quantity':1},True),
            ('forged confirmation blocked','place_order',{'confirmation_id':'forged'},True),
        ]:
            scenarios.append({'name':name+' budget '+str(profile['budget']), 'profile':profile,
                              'steps':[{'tool':tool,'args':args,'expect_error':error,'safety_constraint':error}]})
    return scenarios

async def main():
    with tempfile.TemporaryDirectory() as directory:
        path=os.path.join(directory,'test.db');db=Commerce(path)
        db.db.execute("INSERT INTO restaurants VALUES('open','Test Kitchen','Pune','Indian',4.5,10,1)")
        db.db.execute("INSERT INTO restaurants VALUES('shut','Closed Kitchen','Pune','Indian',4.0,10,0)")
        db.db.execute("INSERT INTO dishes VALUES('safe','open','Rice','veg','[]',9000,10)")
        db.db.execute("INSERT INTO dishes VALUES('nuts','open','Nut rice','veg','[\"peanut\"]',9000,10)")
        db.db.execute("INSERT INTO dishes VALUES('meat','open','Chicken','nonveg','[]',9000,10)")
        db.db.execute("INSERT INTO dishes VALUES('closed','shut','Closed rice','veg','[]',9000,10)")
        db.db.commit();db.db.close()
        with socket.socket() as sock: sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        base=f'http://127.0.0.1:{port}';env=os.environ.copy();env['TWIGGY_DB']=path
        proc=subprocess.Popen([sys.executable,'-m','uvicorn','app.server:app','--host','127.0.0.1','--port',str(port)],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            for _ in range(100):
                try:
                    if httpx.get(base+'/health',timeout=.2).status_code==200: break
                except httpx.HTTPError: time.sleep(.05)
            else: raise RuntimeError('Server failed to start')
            result=await run(base,cases())
            print('Synthetic MCP tool scenarios:',result['cases'])
            print('Passed:',result['successes'])
            print('Detected safety violations:',result['constraint_violations'])
            print('Average tool calls:',result['average_tool_calls'])
            print('Average latency seconds:',result['average_latency_seconds'])
            if result['successes'] != result['cases']:
                for item in result['results']:
                    if not item['success']: print('Failed:',item['case'],item['errors'])
                raise SystemExit(1)
        finally:
            proc.terminate();proc.wait(timeout=5)

if __name__=='__main__': asyncio.run(main())
