"""Turn a recipe's ingredient line into what goes on a shopping list.

"2 carrots, diced" → "Carrots"; "1 cup (2 sticks) unsalted butter, softened" →
"Unsalted butter". Amounts, units, sizes and preparation are dropped; the kind
of thing you buy is kept ("ground beef", "diced tomatoes", "brown sugar").
Plain rules, no AI: instant, free and predictable. A line that doesn't look like
an ingredient (a sub-heading such as "Topping:") gives None.
"""

from __future__ import annotations

import re

FRACTIONS = "½⅓⅔¼¾⅕⅖⅗⅘⅙⅚⅛⅜⅝⅞"
_NUM = (rf"(?:\d+\s+\d+\s*/\s*\d+|\d+\s*[{FRACTIONS}]|\d+(?:[.,]\d+)?(?:\s*/\s*\d+)?"
        rf"|[{FRACTIONS}])")  # mixed numbers first: "2 1/4", "1 ½"
QUANTITY = re.compile(rf"^(?:about|approx\.?|approximately|around|roughly)?\s*{_NUM}"
                      rf"(?:\s*(?:-|–|—|to|or)\s*{_NUM})?\s*", re.IGNORECASE)

UNITS = {
    "cup", "cups", "c", "tablespoon", "tablespoons", "tbsp", "tbs", "tbsps", "teaspoon", "teaspoons",
    "tsp", "tsps", "oz", "ounce", "ounces", "fl", "lb", "lbs", "pound", "pounds", "g", "gram",
    "grams", "kg", "kilogram", "kilograms", "ml", "milliliter", "milliliters", "l", "liter", "liters",
    "litre", "litres", "quart", "quarts", "qt", "pint", "pints", "pt", "gallon", "gallons", "can",
    "cans", "jar", "jars", "package", "packages", "pkg", "pkgs", "packet", "packets", "bag", "bags",
    "box", "boxes", "bottle", "bottles", "container", "containers", "bunch", "bunches", "head",
    "heads", "clove", "cloves", "stick", "sticks", "slice", "slices", "piece", "pieces", "pinch",
    "pinches", "dash", "dashes", "sprig", "sprigs", "stalk", "stalks", "rib", "ribs", "handful",
    "handfuls", "inch", "inches", "drop", "drops", "fillet", "fillets", "sheet", "sheets", "loaf",
    "loaves", "scoop", "scoops", "envelope", "envelopes", "knob", "splash", "cube", "cubes",
}
SIZES = {"large", "medium", "small", "extra-large", "xl", "jumbo", "heaping", "heaped", "level",
         "scant", "generous", "big", "whole", "good", "pinch"}
# Preparation words that describe what you do at home, not what you buy.
# Product forms ("ground", "diced" tomatoes, "shredded" cheese, "crushed") are kept.
PREP = {"chopped", "minced", "sliced", "peeled", "seeded", "cored", "trimmed", "halved",
        "quartered", "melted", "softened", "beaten", "sifted", "packed", "cubed", "julienned",
        "rinsed", "drained", "thawed", "divided", "zested", "juiced", "torn", "cooled", "warmed",
        "toasted", "cooked", "deveined", "pitted", "room-temperature"}
ADVERBS = {"finely", "coarsely", "roughly", "thinly", "thickly", "freshly", "lightly", "firmly",
           "loosely", "well", "very", "fresh"}
TAIL = re.compile(
    r"\s+(?:to taste|for (?:garnish|serving|dusting|frying|greasing|the pan|topping)|as needed|"
    r"if (?:needed|desired)|plus more.*|or more.*|at room temperature|room temperature|"
    r"\(?optional\)?|divided)\b.*$", re.IGNORECASE)


def shopping_name(line: str) -> str | None:
    s = (line or "").strip()
    if not s or (s.endswith(":") and len(s) < 60):
        return None
    s = re.sub(r"\([^)]*\)", " ", s)            # (2 sticks), (14 oz), (optional)
    s = QUANTITY.sub("", s, count=1)
    words = s.split()
    # units, possibly with their own amount ("1 can 14 oz", "14-oz"), then "of"
    while words and (words[0].lower().strip(".") in UNITS
                     or re.fullmatch(r"\d+(?:[.,]\d+)?-?(?:oz|g|lb|ml|inch)\.?", words[0].lower())):
        words.pop(0)
        if words and QUANTITY.fullmatch(words[0] + " "):
            words.pop(0)
    s = re.sub(r"^[-–—:x×]\s+", "", " ".join(words))   # "1 lb – Ground lamb"
    s = re.sub(r"^of\s+", "", s, flags=re.IGNORECASE)
    s = re.split(r"\s*[,;]\s*|\s+[-–—]\s+", s, maxsplit=1)[0]  # "carrots, diced"
    s = TAIL.sub("", s)
    words = s.split()
    while words and (words[0].lower() in SIZES | ADVERBS | PREP or words[0].lower() in ("a", "an")):
        words.pop(0)
    while words and words[-1].lower() in PREP | {"and", "or"}:
        words.pop()
    s = " ".join(words).strip(" .-–—")
    if not s or not re.search(r"[A-Za-z]", s):
        return None
    return s[0].upper() + s[1:]
