"""Read-only meal planning over the same eligible menus used by checkout."""
from itertools import combinations


def base_name(dish):
    """The dish without its variant: "Dosa (Large)" and "Dosa (Regular)" are the same dish."""
    return dish['name'].partition(' (')[0].casefold()


def cheaper_swap(old, menu, cart_total):
    """The cheapest dish on the menu that costs less than this cart line, or None."""
    alternatives = [dish for dish in menu if dish['price_paise'] < old['price_paise']]
    if not alternatives:
        return None
    new = min(alternatives, key=lambda dish: (dish['price_paise'], dish['name']))
    saving = (old['price_paise'] - new['price_paise']) * old['quantity']
    return {'old_id': old['id'], 'new_id': new['id'], 'old': old['name'], 'new': new['name'],
            'quantity': old['quantity'], 'saving': saving, 'total': cart_total - saving}


def best_cards(options):
    """One card per winning dish; a dish that wins twice gets both labels."""
    rankings = [('Best match', lambda x: (-x['orders'], -x['rating'], x['eta'], x['price_paise'])),
                ('Lowest price', lambda x: (x['price_paise'], x['eta'])),
                ('Fastest delivery', lambda x: (x['eta'], x['price_paise']))]
    cards = {}
    for label, key in rankings if options else ():
        winner = min(options, key=key)
        cards.setdefault(winner['id'], {**winner, 'labels': []})['labels'].append(label)
    return list(cards.values())


def build_studio(cart, history, kitchens, budget, people):
    """kitchens is a list of (restaurant, travel minutes, eligible dishes); budget is in rupees or None."""
    limit = budget * 100 if budget else cart['budget_paise']
    if cart['order_limit_paise'] is not None:
        limit = min(limit, cart['order_limit_paise'])
    remaining = limit - cart['total_paise']
    times_ordered = {item['id']: item['times_ordered'] for item in history}
    options, swaps = [], []
    best_plan, best_rank = None, None
    for restaurant, travel, menu in kitchens:
        affordable = [{**{key: dish[key] for key in ('id', 'name', 'price_paise', 'diet', 'spice_level')},
                       'restaurant': restaurant['name'], 'cuisine': restaurant['cuisine'], 'rating': restaurant['rating'],
                       'eta': dish['prep_minutes'] + travel, 'orders': times_ordered.get(dish['id'], 0)}
                      for dish in menu if dish['price_paise'] <= remaining]
        options += affordable
        for pair in combinations(affordable, 2):
            total = (pair[0]['price_paise'] + pair[1]['price_paise']) * people
            rank = (restaurant['cuisine'] == 'Desserts', -restaurant['rating'], total)
            if total <= remaining and (best_rank is None or rank < best_rank) and base_name(pair[0]) != base_name(pair[1]):
                best_plan, best_rank = {'items': list(pair), 'total': total, 'people': people, 'rating': restaurant['rating']}, rank
        swaps += filter(None, (cheaper_swap(item, menu, cart['total_paise']) for item in cart['items']))
    return {'cards': best_cards(options), 'plan': best_plan, 'swaps': sorted(swaps, key=lambda swap: -swap['saving']),
            'history': history, 'cart': cart, 'limit': limit}
