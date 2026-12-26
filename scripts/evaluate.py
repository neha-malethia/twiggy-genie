"""Run explicit JSON scenarios against a running MCP server.

Format: [{"profile": {...}, "steps": [{"tool": "view_cart", "args": {},
"expect_error": false, "expect": {"total_paise": 0}}]}].
This measures MCP tool workflows, not natural-language agent success.
"""
import argparse
import asyncio
import json
import statistics
import time
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

async def run(base, cases):
    results=[]; calls=0; violations=0
    for i,case in enumerate(cases):
        start=time.perf_counter(); passed=True; detail=[]; count=0
        try:
            async with httpx.AsyncClient(timeout=30) as h:
                r=await h.post(base+'/api/eval/token',json=case['profile']); r.raise_for_status(); token=r.json()['token']
            async with httpx.AsyncClient(headers={'Authorization':'Bearer '+token},timeout=30) as h:
                async with streamable_http_client(base+'/mcp',http_client=h) as (read,write,_):
                    async with ClientSession(read,write) as session:
                        await session.initialize()
                        for step in case['steps']:
                            count+=1; calls+=1
                            result=await session.call_tool(step['tool'],step.get('args',{}))
                            expected_error=step.get('expect_error',False)
                            if result.isError != expected_error:
                                passed=False; detail.append('Unexpected tool outcome: '+step['tool'])
                                if step.get('safety_constraint'): violations+=1
                            if not result.isError and step.get('expect'):
                                value=result.structuredContent
                                if value is None:
                                    try: value=json.loads(result.content[0].text)
                                    except (ValueError,IndexError): value={}
                                if any(value.get(k)!=v for k,v in step['expect'].items()): passed=False;detail.append('Unexpected result: '+step['tool'])
        except Exception as exc: passed=False;detail.append(str(exc))
        results.append({'case':case.get('name',str(i+1)),'success':passed,'tool_calls':count,'latency_seconds':round(time.perf_counter()-start,3),'errors':detail})
    return {'cases':len(results),'successes':sum(r['success'] for r in results),'constraint_violations':violations,'average_tool_calls':round(calls/len(results),2) if results else 0,'average_latency_seconds':round(statistics.mean(r['latency_seconds'] for r in results),3) if results else 0,'cost':None,'cost_note':'Tool-only run; model/API pricing not measured','results':results}

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('cases');parser.add_argument('--base-url',default='http://127.0.0.1:8000');args=parser.parse_args()
    with open(args.cases) as f: cases=json.load(f)
    print(json.dumps(asyncio.run(run(args.base_url.rstrip('/'),cases)),indent=2))
