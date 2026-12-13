#!/usr/bin/env python3
"""Build hooks/web/icons.json from lucide-static (ISC) + a hand-made expense keyword map.

Output: {"v": version, "i": {name: inner-svg}, "h": {hand keyword: name}, "k": {keyword: name}, "c": [common names]}
"h" is the curated expense map (always wins). "k" is icon names > first part of name > lucide tags.
"g" maps icon -> category id, "kg" maps keyword -> category id where it differs from its icon.
Usage: build_icons.py <lucide-static package dir> <out.json> [<lucide repo icons dir with *.json>]
"""
import json
import os
import re
import sys

# icon -> keywords (English, a little Danish and UK, Danish/UK shop names). First icon wins on clashes.
HAND = {
    # Food and drink
    "utensils": "dinner lunch breakfast brunch restaurant restaurants meal meals food eat eating dining takeaway takeout supper mad frokost aftensmad morgenmad spisested noma bistro brasserie canteen kantine",
    "pizza": "pizza pizzeria dominos",
    "sandwich": "sandwich sandwiches sub deli smørrebrød toast",
    "hamburger": "burger burgers mcdonalds mcdonald's maccies bk kfc shake grill",
    "soup": "soup ramen pho noodles suppe",
    "salad": "salad salat healthy poke bowl",
    "fish": "fish sushi seafood fiskehandler fisk",
    "drumstick": "chicken wings",
    "beef": "steak meat butcher slagter bbq",
    "croissant": "croissant bakery pastry pastries bageri wienerbrød baker bread brød lagkagehuset lagkage",
    "cake": "cake birthday kage fødselsdag",
    "cookie": "cookie cookies biscuit biscuits snacks",
    "ice-cream-cone": "icecream ice-cream gelato is softice",
    "candy": "candy sweets slik chocolate chokolade",
    "popcorn": "popcorn",
    "egg": "eggs egg æg",
    "apple": "fruit fruits apple apples frugt",
    "carrot": "vegetables veggies veg grøntsager",
    "milk": "milk mælk dairy",
    "coffee": "coffee cafe café latte espresso cappuccino flat-white starbucks kaffe joe costa pret",
    "cup-soda": "soda cola coke pepsi drink drinks juice sodavand smoothie",
    "beer": "beer beers pint pints pub bar øl carlsberg tuborg brewery",
    "wine": "wine vin vinbar winery prosecco",
    "martini": "cocktail cocktails drinks gin",
    "glass-water": "water",
    "shopping-cart": "groceries grocery supermarket supermarked netto føtex rema irma lidl aldi bilka meny coop kvickly brugsen salling løvbjerg tesco sainsburys sainsbury's waitrose asda morrisons dagligvarer indkøb food-shop",
    "shopping-basket": "market marked torvehallerne farmers basket",
    "bike": "wolt foodora deliveroo bike bikes bicycle cykel donkey swapfiets cycling",
    # Transport and travel
    "plane": "flight flights plane planes airline airfare ryanair sas norwegian easyjet lufthansa klm ba airport fly flyrejse kastrup",
    "train-front": "train trains rail railway dsb tog sj eurostar trainline lner",
    "train-front-tunnel": "metro subway tube underground s-tog",
    "tram-front": "tram letbane",
    "bus": "bus buses coach flixbus movia",
    "car-taxi-front": "taxi taxis uber bolt cab lyft dantaxi",
    "car": "car cars rental hire sixt hertz europcar greenmobility bil service mot",
    "fuel": "fuel petrol gas-station diesel benzin tank shell circle-k q8 ok",
    "square-parking": "parking parkering easypark parkman",
    "plug-zap": "charging charge ev clever",
    "ship": "ferry ferries boat cruise færge",
    "sailboat": "sailing sejlads",
    "ticket": "ticket tickets billet billetter rejsekort travelcard oyster pass entry",
    "luggage": "luggage suitcase bagage baggage",
    "map": "trip travel tour tours sightseeing rejse",
    "tree-palm": "holiday holidays vacation beach ferie strand",
    "hotel": "hotel hotels airbnb hostel accommodation booking overnatning bnb",
    "tent": "camping tent campsite",
    "mountain-snow": "ski skiing snowboard alps",
    "mountain": "hiking hike",
    # Home
    "house": "house rent husleje mortgage lejlighed apartment flat housing bolig",
    "sofa": "sofa couch furniture møbler ikea",
    "bed": "bed beds mattress madras duvet dyne pillow pude jysk bedding",
    "armchair": "chair chairs armchair stol",
    "lamp": "lamp lamps lighting lampe",
    "lightbulb": "bulb bulbs pære",
    "bath": "bath bathroom bad",
    "shower-head": "shower",
    "refrigerator": "fridge refrigerator køleskab freezer",
    "washing-machine": "laundry washing washer vaskemaskine vaskeri dryer",
    "microwave": "microwave",
    "cooking-pot": "pot pots pan pans cookware kitchen køkken",
    "hammer": "diy tools tool hardware bauhaus silvan jem fix hammer",
    "wrench": "repair repairs plumber handyman mechanic reparation vvs",
    "paint-roller": "paint painting maling",
    "drill": "drill",
    "plug": "electricity electric power el strøm ørsted andel norlys",
    "flame": "heating gas varme fjernvarme hofor",
    "droplets": "water-bill vand",
    "wifi": "internet broadband wifi fiber router",
    "sprout": "plants plant garden gardening have planter",
    "flower-2": "flowers bouquet blomster florist",
    "sparkles": "cleaning cleaner cleaners rengøring hjemmehjælp",
    "trash-2": "bins rubbish garbage trash skrald",
    "key-round": "keys key locksmith deposit depositum",
    "spray-can": "detergent soap",
    # Pets
    "dog": "dog dogs puppy hund hunde kennel walker dogwalker chewie",
    "cat": "cat cats kitten kat katte litter nala snow",
    "paw-print": "pet pets petshop zooplus maxi-zoo dyr",
    "bone": "treats chew",
    "rabbit": "rabbit bunny kanin",
    "bird": "bird birds",
    # Kids
    "baby": "baby nappies diapers bleer pram",
    "toy-brick": "lego toys toy legetøj",
    "school": "school tuition kindergarten børnehave vuggestue daycare nursery sfo institution",
    "backpack": "backpack rucksack schoolbag",
    "puzzle": "puzzle puzzles",
    "party-popper": "party parties fest celebration",
    "tree-pine": "tree trees juletræ christmas-tree",
    "gift": "gift gifts present presents christmas jul julegave gave gaver xmas",
    # Health and care
    "pill": "pharmacy medicine meds pills apotek prescription chemist boots",
    "stethoscope": "doctor læge gp clinic vet dyrlæge checkup",
    "hospital": "hospital",
    "syringe": "vaccine vaccination jab",
    "glasses": "glasses optician specsavers synoptik briller contacts",
    "dumbbell": "gym fitness sats training workout pt fitnessworld",
    "heart-pulse": "health healthcare",
    "scissors": "haircut hairdresser barber frisør hair",
    "flower": "spa massage beauty wellness",
    "bandage": "plasters first-aid",
    "smile": "dentist tandlæge dental",
    # Entertainment
    "film": "cinema movie movies film biograf kino",
    "tv": "tv netflix hbo max disney viaplay streaming tv2 youtube",
    "music": "music spotify concert concerts koncert gig festival roskilde",
    "ferris-wheel": "tivoli funfair amusement bakken legoland",
    "gamepad-2": "games gaming playstation ps5 xbox nintendo switch steam spil",
    "book-open": "book books bog bøger kindle audible saxo",
    "newspaper": "newspaper newspapers magazine politiken berlingske avis",
    "palette": "museum art gallery kunst louisiana",
    "drama": "theatre theater opera ballet teater show",
    "camera": "camera photos photographer photo",
    "headphones": "headphones airpods earbuds",
    "trophy": "sports match tournament",
    "volleyball": "volleyball",
    "waves": "swimming pool swim svømmehal",
    "dice-5": "boardgames board-games",
    # Bills, money, admin
    "receipt": "bill bills invoice receipt regning faktura misc",
    "smartphone": "phone mobile iphone telia telenor yousee lebara cbb oister",
    "credit-card": "card fee fees subscription abonnement",
    "landmark": "bank tax taxes skat council",
    "shield-check": "insurance forsikring tryg topdanmark alm-brand if codan",
    "piggy-bank": "savings opsparing",
    "banknote": "cash atm kontanter",
    "file-text": "contract documents paperwork",
    "mail": "postage stamps post letter",
    "package": "parcel parcels delivery amazon postnord gls dao shipping pakke",
    "briefcase": "work office",
    "graduation-cap": "course courses university education tuition-fees",
    "church": "church wedding christening",
    "heart": "anniversary date valentines",
    # Clothing and stuff
    "shirt": "clothes clothing shirt shirts tshirt t-shirt h&m hm zara uniqlo cos tøj jacket jakke coat dress kjole",
    "footprints": "shoes shoe sneakers trainers boots sko",
    "watch": "watch watches ur",
    "gem": "jewellery jewelry ring rings necklace smykker",
    "umbrella": "umbrella paraply",
    "shopping-bag": "shopping store shop butik magasin illum",
    # Tech
    "laptop": "laptop computer macbook pc computer",
    "tablet": "ipad tablet",
    "monitor": "monitor screen",
    "printer": "printer printing ink",
    "battery-charging": "charger battery batteries",
    "cable": "cable cables adapter",
    "keyboard": "keyboard",
    "cloud": "icloud dropbox storage",
}


# Expense categories (ids match CATS in index.html). Curated icons first.
CATEGORY_ICONS = {
    "food": "utensils pizza sandwich hamburger soup salad fish drumstick beef croissant cake cookie ice-cream-cone candy popcorn egg coffee cup-soda beer wine martini glass-water",
    "groceries": "shopping-cart shopping-basket apple carrot milk",
    "transport": "bike train-front train-front-tunnel tram-front bus car-taxi-front car fuel square-parking plug-zap",
    "travel": "plane ship sailboat luggage map tree-palm hotel tent mountain-snow mountain",
    "home": "house sofa bed armchair lamp lightbulb bath shower-head refrigerator washing-machine microwave cooking-pot hammer wrench paint-roller drill sprout flower-2 sparkles trash-2 key-round spray-can",
    "bills": "plug flame droplets wifi receipt smartphone credit-card landmark shield-check piggy-bank banknote file-text mail briefcase cloud",
    "shopping": "shirt footprints watch gem umbrella shopping-bag laptop tablet monitor printer battery-charging cable keyboard headphones package",
    "fun": "ticket film tv music ferris-wheel gamepad-2 book-open newspaper palette drama camera trophy volleyball waves dice-5",
    "health": "pill stethoscope hospital syringe glasses dumbbell heart-pulse scissors flower bandage smile",
    "pets": "dog cat paw-print bone rabbit bird",
    "kids": "baby toy-brick school backpack puzzle graduation-cap",
    "gifts": "party-popper gift tree-pine church heart",
}
# Words whose category differs from their icon's ("Wolt" shows a bike but is food).
KEYWORD_CATEGORY = {
    "food": "wolt foodora deliveroo just-eat takeaway takeout",
    "transport": "rejsekort travelcard oyster",
    "pets": "dog dogs puppy hund hunde cat cats kitten kat katte chewie nala pet pets vet dyrlæge kennel",
    "kids": "school tuition kindergarten børnehave vuggestue daycare nursery sfo",
}
# Fallback for every other icon: Lucide's own categories (lucide repo icons/*.json).
LUCIDE_CATEGORY = {
    "food-beverage": "food", "animals": "pets", "home": "home", "transportation": "transport",
    "travel": "travel", "medical": "health", "finance": "bills", "shopping": "shopping",
    "gaming": "fun", "multimedia": "fun", "sports": "fun", "photography": "fun",
    "devices": "shopping", "tools": "home", "mail": "bills",
}

COMMON = list(dict.fromkeys(HAND))  # picker default grid order


def main(pkg, out, meta=None):
    icons = {}
    for f in sorted(os.listdir(os.path.join(pkg, "icons"))):
        if not f.endswith(".svg"):
            continue
        s = open(os.path.join(pkg, "icons", f)).read()
        m = re.search(r"<svg\b[^>]*>(.*)</svg>", s, re.S)
        if not m:
            sys.exit(f"cannot parse {f}")
        inner = m.group(1)
        icons[f[:-4]] = re.sub(r"\s*\n\s*", "", inner).replace(" />", "/>")
    tags = json.load(open(os.path.join(pkg, "tags.json")))

    bad = [n for n in HAND if n not in icons]
    if bad:
        sys.exit(f"unknown icons in HAND: {bad}")

    h = {}
    for name, words in HAND.items():
        for w in words.split():
            h.setdefault(w.lower(), name)
    k = {}
    for name in icons:                      # exact icon names
        k.setdefault(name, name)
    for name in sorted(icons, key=len):     # first part of name, shortest icon wins
        k.setdefault(name.split("-")[0], name)
    # tags: an icon that lists the tag earlier, then shorter name, wins
    cand = {}
    for name, tl in tags.items():
        if name not in icons:
            continue
        for pos, t in enumerate(tl):
            t = t.lower()
            if " " in t or len(t) < 3:
                continue
            cand.setdefault(t, []).append((pos, len(name), name))
    for t, lst in cand.items():
        k.setdefault(t, min(lst)[2])
    k = {w: n for w, n in k.items() if w not in h}

    g = {}
    for cat, names in CATEGORY_ICONS.items():
        for n in names.split():
            if n not in icons:
                sys.exit(f"unknown icon in CATEGORY_ICONS: {n}")
            g.setdefault(n, cat)
    missing = [n for n in HAND if n not in g]
    if missing:
        sys.exit(f"HAND icons without a category: {missing}")
    if meta:
        for f in sorted(os.listdir(meta)):
            n = f[:-5]
            if not f.endswith(".json") or n not in icons or n in g:
                continue
            for c in json.load(open(os.path.join(meta, f))).get("categories", []):
                if c in LUCIDE_CATEGORY:
                    g[n] = LUCIDE_CATEGORY[c]
                    break
    kg = {}
    for cat, words in KEYWORD_CATEGORY.items():
        for w in words.split():
            kg[w] = cat

    data = {"v": 2, "i": icons, "h": h, "k": k, "c": COMMON, "g": g, "kg": kg}
    with open(out, "w") as fh:
        json.dump(data, fh, separators=(",", ":"), ensure_ascii=False)
    print(f"{len(icons)} icons, {len(g)} categorised, {len(h)} curated + {len(k)} other keywords, {os.path.getsize(out)} bytes")


if __name__ == "__main__":
    main(*sys.argv[1:4])
