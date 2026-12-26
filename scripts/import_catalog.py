"""Import a validated canonical catalogue into SQLite without overwriting data.

Input is either --json containing {"restaurants": [...], "dishes": [...]},
--restaurants and --dishes CSV files, or --twiggy DIR holding the organisers'
restaurants.json and dishes.json (converted by from_twiggy below).
"""
import argparse
import csv
import json
from pathlib import Path
from app.commerce import CITY_CENTRES, Commerce, coordinates, travel_minutes

DIETS={'jain','veg','eggetarian','nonveg'}

def text(row,key):
    value=row.get(key)
    if not isinstance(value,str) or not value.strip(): raise ValueError(f'Missing {key}')
    return value.strip()

def integer(row,key,minimum=0):
    try:
        value=row[key]
        if isinstance(value,bool) or str(value).strip()!=str(int(value)): raise ValueError()
        value=int(value)
    except (KeyError,ValueError,TypeError): raise ValueError(f'Invalid integer {key}')
    if value < minimum: raise ValueError(f'Invalid {key}')
    return value

def normalize(restaurants,dishes):
    if not isinstance(restaurants,list) or not isinstance(dishes,list): raise ValueError('Expected restaurant and dish lists')
    rs=[];ds=[]; restaurant_ids=set();dish_ids=set()
    for row in restaurants:
        rid=text(row,'id')
        if rid in restaurant_ids: raise ValueError('Duplicate restaurant id')
        restaurant_ids.add(rid)
        try: rating=float(row['rating'])
        except (KeyError,TypeError,ValueError): raise ValueError('Invalid rating')
        if not 0 <= rating <= 5: raise ValueError('Invalid rating')
        raw=row.get('is_open')
        if raw in (True,1,'1','true','True'): is_open=1
        elif raw in (False,0,'0','false','False'): is_open=0
        else: raise ValueError('Invalid is_open')
        rs.append((rid,text(row,'name'),text(row,'city'),text(row,'cuisine'),rating,integer(row,'travel_minutes'),is_open))
    for row in dishes:
        did=text(row,'id');rid=text(row,'restaurant_id');diet=text(row,'diet').casefold()
        if did in dish_ids: raise ValueError('Duplicate dish id')
        if rid not in restaurant_ids: raise ValueError('Unknown restaurant id')
        if diet not in DIETS: raise ValueError('Invalid dish diet')
        dish_ids.add(did)
        allergens=row.get('allergens')
        if isinstance(allergens,str):
            try: allergens=json.loads(allergens)
            except json.JSONDecodeError: raise ValueError('Allergens must be a JSON array')
        if not isinstance(allergens,list) or any(not isinstance(x,str) or not x.strip() for x in allergens): raise ValueError('Invalid allergens')
        ds.append((did,rid,text(row,'name'),diet,json.dumps(sorted({x.strip().casefold() for x in allergens})),integer(row,'price_paise'),integer(row,'prep_minutes')))
    return rs,ds

def spice_label(score):
    """Organiser spice is 0-5: 0-1 mild, 2-3 medium, 4-5 hot."""
    if isinstance(score,bool) or not isinstance(score,int) or not 0 <= score <= 5: raise ValueError('Invalid spice score')
    return 'mild' if score <= 1 else 'medium' if score <= 3 else 'hot'

def from_twiggy(restaurants,dishes):
    """Map the organisers' v1 fields onto the canonical format. Ids are kept unchanged."""
    rs=[]
    for r in restaurants:
        centre=CITY_CENTRES.get(str(r.get('city','')).casefold())
        if centre is None: raise ValueError(f"Unknown city for {r.get('id')}")
        rs.append({'id':r['id'],'name':r['name'],'city':r['city'],'cuisine':r['cuisine'],'rating':r['rating'],
                   'is_open':r['is_open'],'latitude':r['lat'],'longitude':r['lng'],'description':r.get('description') or '',
                   # Fallback only; search uses the user's or city's coordinates when known.
                   'travel_minutes':travel_minutes(centre,(float(r['lat']),float(r['lng'])))})
    diets={('veg',True):'jain',('veg',False):'veg',('egg',False):'eggetarian',('nonveg',False):'nonveg'}
    ds=[]
    for d in dishes:
        diet=diets.get((d.get('veg_type'),d.get('jain_friendly')))
        if diet is None: raise ValueError(f"Unsupported diet for {d.get('id')}")
        price=d.get('price')
        if isinstance(price,bool) or not isinstance(price,int) or price < 0: raise ValueError(f"Invalid price for {d.get('id')}")
        ds.append({'id':d['id'],'restaurant_id':d['restaurant_id'],'name':d['name'],'diet':diet,'allergens':d.get('allergens'),
                   'price_paise':price*100,'prep_minutes':d['prep_minutes'],'spice_level':spice_label(d.get('spice_level'))})
    return rs,ds

def import_catalog(db,restaurants,dishes):
    rs,ds=normalize(restaurants,dishes)
    locations=[]
    for row in restaurants:
        lat=row.get('latitude');lon=row.get('longitude')
        if lat not in (None,'') or lon not in (None,''):
            try: coords=coordinates(float(lat),float(lon))
            except (ValueError,TypeError): raise ValueError('Invalid restaurant coordinates')
            locations.append((row['id'].strip(),*coords))
    descriptions=[(row['id'].strip(),row['description']) for row in restaurants if isinstance(row.get('description'),str) and row['description'].strip()]
    attributes=[]
    for row in dishes:
        spice=row.get('spice_level')
        if spice is not None and str(spice).strip():
            spice=str(spice).strip().casefold()
            if spice not in {'mild','medium','hot'}: raise ValueError('Invalid spice level')
            attributes.append((row['id'].strip(),spice))
    with db._lock, db.db:
        db.db.executemany('INSERT INTO restaurants VALUES(?,?,?,?,?,?,?)',rs)
        db.db.executemany('INSERT INTO restaurant_location VALUES(?,?,?)',locations)
        db.db.executemany('INSERT INTO restaurant_info VALUES(?,?)',descriptions)
        db.db.executemany('INSERT INTO dishes VALUES(?,?,?,?,?,?,?)',ds)
        db.db.executemany('INSERT INTO dish_attributes VALUES(?,?)',attributes)
    return {'restaurants':len(rs),'dishes':len(ds)}

def read_csv(path):
    with open(path,encoding='utf-8-sig',newline='') as f: return list(csv.DictReader(f))

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db',default='twiggy.db');parser.add_argument('--json',type=Path)
    parser.add_argument('--restaurants',type=Path);parser.add_argument('--dishes',type=Path)
    parser.add_argument('--twiggy',type=Path,help="folder with the organisers' restaurants.json and dishes.json")
    args=parser.parse_args()
    if args.twiggy and not (args.json or args.restaurants or args.dishes):
        restaurants,dishes=from_twiggy(*(json.loads((args.twiggy/f).read_text(encoding='utf-8')) for f in ('restaurants.json','dishes.json')))
    elif args.json and not args.restaurants and not args.dishes:
        data=json.loads(args.json.read_text(encoding='utf-8'));restaurants=data['restaurants'];dishes=data['dishes']
    elif args.restaurants and args.dishes and not args.json:
        restaurants=read_csv(args.restaurants);dishes=read_csv(args.dishes)
    else: parser.error('Use --json, or both --restaurants and --dishes')
    print(json.dumps(import_catalog(Commerce(args.db),restaurants,dishes)))
