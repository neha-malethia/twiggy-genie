"""Recognise explicit order limits in a chat message, independently of the language model.

Two rules decide the unclear cases. An unclear allergy statement excludes the ingredient, because
missing one is unsafe. An unclear number sets no spending cap, because a wrong cap blocks the order.
"""
import re
from decimal import Decimal

ALIASES = {
    'peanut': 'peanut peanuts groundnut groundnuts moongfali mungfali moongphali mungphali',
    'tree_nut': 'tree_nut tree_nuts treenut treenuts almond almonds cashew cashews walnut walnuts pistachio pistachios '
                'hazelnut hazelnuts kaju badam akhrot pista',
    'dairy': 'dairy milk lactose doodh dudh',
    'egg': 'egg eggs anda ande',
    'gluten': 'gluten wheat',
    'soy': 'soy soya soybean soybeans',
    'shellfish': 'shellfish prawn prawns shrimp shrimps crab crabs lobster lobsters',
}
LABELS = {word: label for label, words in ALIASES.items() for word in words.split()}
NUT_WORDS = {'nut', 'nuts'}
MAX_CAP_PAISE = 10**12

# --- Spending caps ---
CURRENCY_BEFORE = r'(?:₹|\brs\.?|\binr)\s*'
CURRENCY_AFTER = r'\s*(?:/-|(?:rupees?|rupaye|rupay|rupaiye|rs|inr|bucks)\b\.?)'
AMOUNT = (rf'(?P<before>{CURRENCY_BEFORE})?(?<![\d.,])(?P<number>\d[\d,]*(?:\.\d{{1,2}})?)(?!\d|\.\d)'
          rf'(?P<thousand>\s?k\b)?(?P<after>{CURRENCY_AFTER})?')
NOT_MONEY = (r'(?!(?:\s*(?:-|–|to)\s*\d+)?\s*(?:%|(?:m|mins?|minutes?|hours?|hrs?|h|secs?|seconds?|kms?|kilomet\w+|met(?:er|re)s?|'
             r'k?cals?|calories|g|gms?|grams?|ml|people|persons?|guests?|items?|pieces?|pcs|plates?|servings?|portions?|'
             r'dish(?:es)?|orders?|percent)\b))')
CAP_BEFORE = re.compile(
    r"\b(?P<word>(?<!not )(?<!no )(?:under|below|less than|within|cheaper than)|up ?to|at most|(?:no|not|nothing) (?:more|over|above)(?: than)?|"
    r"(?:don't|dont|do not|not) (?:go over|go above|exceed|cross|spend more than)|max(?:imum)?|budget|limit)"
    r'(?:\s+(?:is|of|to|around|about|approx|under|max)){0,3}\s*[:=~]?\s*' + AMOUNT + NOT_MONEY)
CAP_AFTER = re.compile(
    AMOUNT + r'\s*(?:(?:max(?:imum)?|or less|or under|tak|ke andar|ke under|ke neeche|ke niche|se kam)\b(?!\s+(?:nahi|nahin|nhi|mat|na)\b)'
    r'|se (?:zyada|zyaada|jyada|upar|uper)\s+(?:ka\s+|ki\s+)?(?:nahi|nahin|nhi|mat|na)\b)')
ONLY = re.compile(AMOUNT + r'\s*only\b')
CANCELLED_LIMIT = re.compile(r'\b(?:no|cancel|remove|ignore|forget|drop|clear|reset)\s+(?:the|my|that|this)?\s*(?:budget|limit)\b[^,.;]*')
DELIVERY_TIME = re.compile(r'\b(?:arriv\w*|deliver\w*|reach\w*|ready|eta|here)(?:\s+(?:in|me|it))?\s*$')
# Below this a bare number is a count, a time or a distance; "₹20" or "budget 20" still counts as money.
SMALLEST_BARE_AMOUNT = 50
LARGEST_COUNT = 100
COUNT_WORDS = {'max', 'maximum', 'at most', 'up to', 'upto', 'no more than', 'not more than'}

SMALL_NUMBERS = {word: n for n, word in enumerate('one two three four five six seven eight nine ten'.split(), 1)}
COUNT = r'(\d{1,2}|' + '|'.join(SMALL_NUMBERS) + r')'
PER_PERSON = re.compile(r'\s*(?:each|apiece|pp|per (?:person|head|guest)|a (?:head|person))\b')
PER_DISH = re.compile(r'\s*(?:per|a) (?:dish|plate|item|piece)\b')
AMOUNT_PER_PERSON = re.compile(AMOUNT + rf'(?={PER_PERSON.pattern})')
PEOPLE = (re.compile(rf'\b{COUNT} (?:people|persons?|guests|of us)\b'),
          re.compile(rf'\bfor {COUNT}\b(?!\s*(?:min|hour|hr|day|km|rs|rupee|dish|plate|item))'))


def _normalise(message):
    return message.casefold().replace('’', "'")


def _head_count(text):
    for pattern in PEOPLE:
        if match := pattern.search(text):
            return SMALL_NUMBERS.get(match[1]) or int(match[1])
    return None


def _spending_cap(text):
    text = CANCELLED_LIMIT.sub(' ', text)
    caps = []
    for pattern in (CAP_BEFORE, CAP_AFTER, ONLY, AMOUNT_PER_PERSON):
        for match in pattern.finditer(text):
            word = match.groupdict().get('word')
            amount = Decimal(match['number'].replace(',', '')) * (1000 if match['thousand'] else 1)
            rest = text[match.end():]
            has_currency = bool(match['before'] or match['after'])
            if not has_currency:
                if pattern is ONLY or (amount < SMALLEST_BARE_AMOUNT and word not in ('budget', 'limit')):
                    continue
                if word in COUNT_WORDS and amount <= LARGEST_COUNT and re.match(r'\s+[a-z]+s\b', rest):
                    continue  # "max 60 rotis"
                if DELIVERY_TIME.search(text[:match.start()]):
                    continue  # "delivered within 60"
            if PER_DISH.match(rest):
                continue
            if PER_PERSON.match(rest):
                people = _head_count(text)
                if not people:
                    continue
                amount *= people
            caps.append(min(int(amount * 100), MAX_CAP_PAISE))
    return min(caps, default=None)


# --- Diet ---
NON_VEG = r'non[ -]?veg(?:etarian)?\b'
VEG = r'veg(?:etarian)?\b'
AVOIDS_NON_VEG = re.compile(rf"\b(?:no|not|without|avoid|never|don't|dont|do not)\s+(?:(?:eat|want|have|any)\s+)*{NON_VEG}")
REJECTED_DIET = re.compile(
    r"(?:\b(?:not|no|never|was|used to be|no longer|except|anything but|isn't|aren't|don't|dont|doesn't|needn't)\s+"
    r'(?:(?:a|an|any|the|be|being|to|have|need|want|for|necessarily|strictly|purely|pure|only|really|just|even|longer)\s+)*'
    rf'|\bnon[ -]?)(?:{VEG}|jain\b)|\b(?:{VEG}|jain)\s+(?:food\s+|khana\s+)?(?:nahi|nahin|nhi|mat)\b')


def _diet(text):
    text = REJECTED_DIET.sub(' ', AVOIDS_NON_VEG.sub(' vegetarian ', text))
    if re.search(r'\bjain\b', text):
        return 'jain'
    return 'veg' if re.search(rf'\b{VEG}', text) else None


# --- Allergens ---
# "Seafood" is understood in chat only. As a profile label it would promise to exclude fish, which the dataset does not mark.
CHAT_LABELS = {**LABELS, 'seafood': 'shellfish'}
# Understood only in an allergy statement: "allergic to paneer" is about dairy, while "no paneer" is a matter of taste.
MADE_FROM = {
    'dairy': 'cheese paneer butter ghee curd dahi yogurt yoghurt cream khoya khoa mawa',
    'gluten': 'maida atta bread',
    'soy': 'tofu',
}
ALLERGY_LABELS = {**CHAT_LABELS, **{word: label for label, words in MADE_FROM.items() for word in words.split()}}


def _any_of(words):
    return r'\b(?:' + '|'.join(sorted((word.replace('_', '[ _-]?') for word in words), key=len, reverse=True)) + r')\b'


INGREDIENT = _any_of([*CHAT_LABELS, *NUT_WORDS])
ALLERGY_INGREDIENT = _any_of([*ALLERGY_LABELS, *NUT_WORDS])
JOIN = r'(?:\s*,\s*(?:(?:and|or|but also)\s+)?|\s+(?:and|or|nor|aur|ya|plus|but also|as well as)\s+|\s*[&/]\s*)'
INGREDIENTS = rf'{INGREDIENT}(?:{JOIN}(?:no\s+)?{INGREDIENT})*'
NEGATED = r"(?:not|never|no longer|n't|don't|dont|do not)"
HINDI_NO = r'(?:nahi|nahin|nhi|mat|na)\b'
FINE_INGREDIENTS = INGREDIENTS.replace(INGREDIENT, ALLERGY_INGREDIENT)
FINE_TO_EAT = re.compile('|'.join((
    rf"{NEGATED}\s+(?:really\s+|actually\s+|even\s+)?allergic to\s+(?:any\s+)?{FINE_INGREDIENTS}",
    rf"\b(?:no need|(?:don't|dont|do not|needn't|not)(?: need| have)?)(?: to)? (?:avoid|exclude|skip)\s+(?:the\s+|any\s+)?{FINE_INGREDIENTS}",
    # Singular only: "no peanut allergy" denies one, while "no peanuts allergy" is a hurried request.
    rf"\b(?:no|without|(?:don't|dont|do not|not) have)\s+(?:an?\s+|any\s+)?(?!\S+s\s){ALLERGY_INGREDIENT}\s+allerg(?:y|ies)\b",
    rf'{FINE_INGREDIENTS}\s+se\s+(?:koi\s+)?(?:allergy|allergic|problem|dikkat)\s+{HINDI_NO}',
)))
EXCLUDED = tuple(map(re.compile, (
    # "no onion, garlic or egg" still names egg.
    rf"\b(?:no|without|avoid(?:ing)?|exclud(?:e|ing)|skip|minus|bina|(?:anything|everything) (?:but|except)|"
    rf"(?:don't|dont|do not|never|can't|cant|cannot|can not) (?:eat|have|want|like|take|drink|do|add|put|use))\s+"
    rf'(?:(?:any|the|all|for)\s+)*(?:(?:[a-z]+\s*,\s*)*[a-z]+\s+(?:or|nor)\s+)??({INGREDIENTS})',
    rf'({INGREDIENTS})[\s-]+(?:allerg(?:y|ies|ic)|intoleran(?:t|ce)|free)\b',
    rf'({INGREDIENTS})\s+(?:ke bina|(?:(?:wala|wali|wale|bhi|bilkul)\s+)?{HINDI_NO})',
)))

# Statements of an allergy to any food, known to the dataset or not.
WORD = r"\b(?!(?:no|not|but|without|avoid|only|never|except|and|or|nor|aur|ya|se|allerg\w*)\b)[a-z]+\b"
FOOD = rf'{WORD}(?:\s+{WORD})?'
FOODS = rf'{FOOD}(?:{JOIN}{FOOD}){{0,15}}'  # bounded, so a hostile message cannot make matching slow
AND_OR = r'\s+(?:and|or|aur|ya)\s+|\s*&\s*'
ALLERGIC_TO = r'(?:allergic|allerg(?:y|ies)|intoleran(?:t|ce)|allergic reactions?)\s+(?:to|from)'
# "not allergic to anything but sesame" states an allergy, so it is reworded before denials are removed.
ONLY_ALLERGY = re.compile(rf"(?:{NEGATED}\s+allergic to any(?:thing| foods?)\s+(?:but|except|other than|besides|apart from)"
                          r'|\bno\s+(?:(?:known|food|other)\s+)*allergies\s+(?:except|other than|besides|apart from))(?:\s+(?:for|to))?\b')
ALLERGY_DENIED = re.compile('|'.join((
    rf'{NEGATED}\s+(?:really\s+|actually\s+|even\s+)?(?:allergic|intolerant) to\s+{FOODS}(?!\s+allerg)',
    rf"\b(?:no|without|(?:don't|dont|do not|not) have)\s+(?:an?\s+|any\s+)?(?!\S+s\s){WORD}\s+allerg(?:y|ies)\b(?!\s+to)",
    rf'{FOODS}\s+se\s+(?:koi\s+)?allerg\w+\s+{HINDI_NO}',
)))
FOODS_AFTER = re.compile(
    rf"\b(?:{ALLERGIC_TO}|allerg(?:y|ies|ens?)\s*(?::|are\b|include\b))\s*(.*?)(?=[.;:!?\n<>()]|\b(?:so|please|pls|get|find|order|want|need|give|show|"
    r"suggest|recommend|add|i|im|not|no|but(?! also)|however|though|which|because|since|as|under|below|within|for|with|without|in|on|at|my|me|"
    r"is|are|was|hai|hain|hu|hun|hoon|allerg\w*)\b|$)")
FOODS_BEFORE = tuple(map(re.compile, (
    rf'({FOOD}(?:\s*,\s*{FOOD}){{0,15}}(?:\s*,)?(?:{AND_OR}){FOOD}|{FOODS}(?=[\s-]+allergies)|{FOOD})'
    r'[\s-]+(?:allerg(?:y|ies|ic)|intoleran(?:t|ce))\b(?!\s*(?:to\b|:|are\b|include\b|reaction))',
    rf'({FOODS})\s+se\s+(?:\w+\s+)?allerg\w+',
    rf"\b(?:no|without|avoid)\s+({FOODS}?)(?:\s*,\s*|\s+(?=due|because|since|as|i'm|i am|im))(?:please\s*,?\s*)?"
    r"(?:(?:due to|because of|because|since|as|i'm|i am|im|my|an|have|severe|severely|very)\s+)*allerg(?:y|ies|ic)\b(?!\s+to)",
)))
# "I can't eat X" is often about something else ("too much", "late", "spicy"), so only known allergens count there.
CANNOT_EAT = re.compile(r"\b(?:can't|cant|cannot|can not|mustn't|must not|not allowed to|unable to) (?:eat|have|take|consume|tolerate|digest)\s+"
                        rf'(?:any\s+)?({FOODS})')
UNLABELLED_ALLERGEN = re.compile(
    r'\b(?:sesame|til|mustard|sarson|fish|machli|mushrooms?|garlic|onions?|tomato(?:es)?|corn|maize|coconut|kiwi|bananas?|mango(?:es)?|'
    r'avocado|strawberr(?:y|ies)|pineapple|citrus|lemons?|celery|chickpeas?|chana|besan|lentils?|beans|peas|oats|squid|oysters?|'
    r'potato(?:es)?|brinjal|eggplant)\b')
CELIAC = re.compile(r'\bco?eliacs?\b')
NOT_CELIAC = re.compile(rf'(?:{NEGATED}|\bno)\s+(?:(?:a|have|got|be)\s+)*co?eliacs?\b')
NOT_PART_OF_A_FOOD = set(
    "hello hi hey namaste ok okay yes thanks i im m s a an the and or have has had having got get with due to of from any all some certain other many several known food foods product "
    'products item items thing things stuff kind kinds type severe severely serious seriously mild bad very highly extremely deathly really '
    'super also quite slightly am is are be being been my your his her our their he she we they who person people son daughter wife husband '
    'mom dad mother father kid child friend mujhe mujhko mere meri mera ko hai anything nothing something everything none it that this these '
    'those them you strictly eating both like too well as such because since no not if when for by life threatening cat cats dog dogs dust pollen '
    'latex work skin seasonal please pls there here what does do can could would should will menu list info safe about ask check'.split())
DISH_WORDS = set('biryani biryanis dosa dosas idli thali thalis curry noodles roll rolls pizza burger meal meals lunch dinner breakfast snack '
                 'snacks dessert desserts order something spicy veg vegetarian jain'.split())
LONGEST_FOOD_NAME = 30


def _wording(text):
    """The message with denied allergies removed, so what remains can be read as statements."""
    text = re.sub(r'\bpeanut butter\b', 'peanut', text)  # not dairy
    text = ONLY_ALLERGY.sub('allergic to', text)
    text = CELIAC.sub('allergic to gluten.', NOT_CELIAC.sub(' ', text))
    return ALLERGY_DENIED.sub(' ', FINE_TO_EAT.sub(' ', text))


def _food_words(phrase):
    return [word for word in re.findall(r'[a-z]+', phrase) if word not in NOT_PART_OF_A_FOOD]


def _allergy_statements(text):
    """The lists of foods in allergy statements."""
    return [match[1] for pattern in (FOODS_AFTER, *FOODS_BEFORE) for match in pattern.finditer(text)
            # "hello, I have allergies": with nothing next to the word, what precedes the comma is not a list of foods.
            if pattern is FOODS_AFTER or _food_words(re.split(JOIN, match[1])[-1])]


def _excluded(text):
    text = _wording(text)
    words = [word for pattern in EXCLUDED for match in pattern.finditer(text) for word in re.findall(INGREDIENT, match[1])]
    stated = _allergy_statements(text) + CANNOT_EAT.findall(text)
    return words + [word for foods in stated for word in re.findall(ALLERGY_INGREDIENT, foods)]


def unchecked_allergies(message):
    """Foods the user says they are allergic to that the dataset has no label for, as short lowercase names."""
    text = _wording(_normalise(message))
    found = [food for foods in CANNOT_EAT.findall(text) for food in UNLABELLED_ALLERGEN.findall(foods)]
    for foods in _allergy_statements(text):
        for position, phrase in enumerate(re.split(JOIN, foods)):
            words = _food_words(phrase)
            if DISH_WORDS & set(words):
                if position:
                    break  # "allergic to sesame, chicken biryani for two": the list has ended and the order begins
                words = [word for word in words if word not in DISH_WORDS]
            if 'seafood' in words:
                words = ['fish']  # its shellfish half is excluded; fish has no label
            elif 'coconut' in words:
                words = ['coconut']  # "coconut milk" also names a known label, but coconut has none
            elif re.search(ALLERGY_INGREDIENT, phrase):
                continue
            if words:
                found.append(' '.join(words[:2])[:LONGEST_FOOD_NAME].strip())
    return list(dict.fromkeys(found))


def allergy_notice(foods):
    """Tell the user plainly which stated allergies nothing here can check."""
    if not foods:
        return ''
    names = ', '.join(foods[:-1]) + ' or ' + foods[-1] if len(foods) > 1 else foods[0]
    return (f"Twiggy's allergy information doesn't cover {names}, so I can't check for {'them' if len(foods) > 1 else 'it'}. "
            'Please confirm with the restaurant before ordering.')


def _canonical(words, labels):
    result = set()
    for word in words:
        key = re.sub(r'[\s-]+', '_', word.strip().casefold())
        if key in NUT_WORDS:
            result.update(('tree_nut', 'peanut'))
        elif key in labels:
            result.add(labels[key])
        elif key:
            raise ValueError('Unrecognised allergy. Supported labels: ' + ', '.join(ALIASES))
    return sorted(result)


def allergens(values):
    """Map profile allergy names to dataset labels. An unknown name is an error, never silently dropped."""
    return _canonical(values, LABELS)


def limits(message):
    """Return (cap in paise or None, diet or None, excluded allergen labels) stated in the message."""
    text = _normalise(message)
    return _spending_cap(text), _diet(text), _canonical(_excluded(text), ALLERGY_LABELS)


def is_reset(message):
    """True for an exact request to clear the temporary limits, such as "reset order limits"."""
    text = message.strip().casefold().rstrip('.!')
    return bool(re.fullmatch(r'(?:please )?(?:reset|clear)(?: (?:the|my|all))* (?:order )?(?:limits?|filters?)', text))
