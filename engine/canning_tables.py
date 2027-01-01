"""Processing-time tables for home canning, each kept with the food its caption names.

A canning recipe and its table can be on different pages, and a page can hold tables for several foods. USDA Guide 6 has
the pickled beets recipe on p15 and its table on p16, while p15 carries the three-bean salad's shorter times, so a model
given p15 gave those for beets (#698). Some pages also print garbled copies of a table over the recipe's text.

For a question that names a food, `page` gives a page without its tables, with the ones whose caption names that food
written out first, one line per row, with whole altitude ranges. A table is used only if every heading and time in it can
be read; anything else is left out, not guessed. For a plain food, a page of pickled recipes is only named: its short
water-bath times depend on the vinegar. Questions that name no food get every page as it is.
"""
import re

_GAP = '\ufffd'   # what the PDF text has for a space in these tables; one character, so columns keep their place

FOODS = set('''apple apricot asparagus bean beef beet berry blackberry blueberry broccoli cabbage carrot cauliflower celery
cherry chicken chile chili clam corn crab cranberry cucumber duck fig fish garlic gherkin grape green jicama kale ketchup
lamb meat mushroom okra onion oyster pea peach pear pepper pickle pineapple plum pork potato poultry pumpkin rabbit
raspberry relish rhubarb rutabaga salmon salsa sauerkraut soup spinach sprout squash stock strawberry succotash tomatillo
tomato tuna turkey turnip vegetable veggie venison zucchini broth jalapeno'''.split()) - {'green'}
# words that make it another product, with its own table: asked for, they must be in the caption
_KIND = set('''lima kidney dry dried black pinto navy garbanzo sweet white hot bell jalapeno yellow cream ground smoked dill
bread butter relish salad slaw chutney salsa sauce juice ketchup soup stock broth jam jelly puree sugar sodium'''.split())
_SNAP = {'snap', 'italian', 'string', 'wax', 'green'}   # one table covers these beans
_FILLER = {'pickled', 'unpickled', 'dilled', 'dilly', 'fresh', 'and', 'or', 'a', 'the'}   # say nothing about which food it is
_PICKLED = re.compile(r'\b(?:pickl\w*|dill\w*|vinegar|brined?|marinat\w*|relish\w*|ferment\w*|sauerkraut|kraut|slaw|'
                      r'chutney|piccalilli|gherkins?|cucumbers?)\b', re.I)
_CUCUMBER = re.compile(r'(?:cucumber|gherkin)s?', re.I)   # pickled unless the question says plain
_PLAIN = re.compile(r'\b(?:plain|fresh)\b', re.I)
# Words of a question that say nothing about which food it is. Any other word might name a variety or an ingredient that
# a table does not cover ("Asian" pears), so no table matches a question that has one its caption lacks.
_COMMON = set('''a about above acid add added adding after again ago all allowed almost already also altitude always am an and
another any anyone anything are around as ask at away bag bad ball basket bath batch be because been before being below best
better between big black boil boiled boiling both botulism bottle bring bushel but buy by can canned canner canning cannot
celsius cold container cook cooked cooking cool correct could couple cup cut danger dangerous day degree dial did didn different
directly do doe does doesn doing don done down each easy eat either elevation else enough even ever every extra fahrenheit
family fast feet few fill filled find fine finish first five follow following food foot for four freeze freezer from ft full
gallon garden gauge get getting give go going good got grandma guide had half halve halved half-pint handle hard harvest has
have having headspace heat help her here high him his home homegrown grown hour how i if in ingredient inside instead instruction
into is isn it item jar jarred just keep kept kill kind kitchen know large last later lb least left lemon lid like liquid liter
little load long longer lot low lug make making many mason may maybe me mean method might mine minimum minute mix mixed mixture
more most much must my name need needed never new next no non normal not now number of off often oh ok okay old on once one only
open or other ounce our out outside over own oz pack packed page pantry peck peel peeled per person picked piece pint place plain
please pound powder pressure pressurize prepare prepared preserve preserved preserving process processed processing processor
product proper properly psi put quart quick quickly raw ready really recipe recommend recommended regular require required right
ring risk rolling safe safely safety salt same save say sea seal sealed season second see seem set shelf should show simple
simply since six size slice sliced small so some someone something soon spice stable start step steam sterilize sterilized still
stop store stored storing stove sure table take ten tell temperature tender than thank thanks that the their them then there
these they thing think this those three through time to together too top toward trying try two under until up us use used using
usual vinegar want was wash washed water way we weight weighted well were what when where whether which while who whole why will
winter with without work would wrong year yes yet you your goe seven eight nine diced chopped cube cubed chunk ripe dilled pickling
pickle pickled brine brined unpickled fermented ferment marinated marinate bacteria spore poison poisoning level meter mile
fridge refrigerate later today tomorrow tonight week month morning friend mom dad grandmother mother neighbor husband wife ve re
ll s t d m won wouldn shouldn couldn aren wasn haven hot written exactly tested original standard unchanged amount'''.split())
_VERB = re.compile(r'\b(?:can|canning|canner for|preserv(?:e|ing)|pickl(?:e|ed|ing)|jar(?:ring)?|(?:what|how) about)\s+(?=[a-z])', re.I)
_STOP = {'in', 'at', 'on', 'for', 'with', 'without', 'from', 'to', 'if', 'when', 'and', 'or', 'by', 'using', 'after', 'is'}
# A change to a tested recipe: its ingredients, their amounts, the jars or how it is processed. Its times are for the recipe
# as written, so a changed one matches no table. Words the caption itself has ("No Sugar Added") are not a change.
_CHANGE = re.compile(
    r"\b(?:instead|substitut\w*|replac\w*|swap\w*|half(?![- ]pints?)|less|fewer|reduc\w*|extra|double\w*|tripl\w*|"
    r"cut(?:ting)?\s+(?:back|down)|weaker|dilut\w*|homemade\s+vinegar|different|bigger|larger|smaller|(?:half[- ])?gallons?|"
    r"oven|microwave\w*|dishwasher|steam\s+canner|instant\s+pot|slow\s+cooker|open[- ]kettle|invert\w*|upside[- ]down)\b", re.I)
# Leaving an ingredient out: for a pickled food, a change; for "green beans without vinegar", what makes them plain.
_DROP = re.compile(r"\b(?:no|without|skip\w*|omit\w*|leav(?:e|ing)\s+out)\s+(?:the\s+|any\s+)?(?:vinegar|sugar|salt|"
                   r"lemon(?:\s+juice)?|citric\s+acid|acid|brine|spices?|garlic|dill)\b", re.I)
_JARS = re.compile(r'\b(half[- ]pint|pint|quart)s?\b', re.I)
# An amount of an ingredient said another way ("low-vinegar", "1/2 the vinegar", "more water"), a jar of another size
# ("two-quart"), or something added to the recipe: each is a change too. Not every phrasing can be listed; these are the
# shapes they take. "Low-acid" is a kind of food, and water in "water bath" is not an ingredient.
_INGREDIENT = (r"(?:vinegar|sugar|salt|water(?![- ](?:bath|canner|canning))|lemon(?:\s+juice)?|citric\s+acid|brine|"
               r"spices?|garlic|dill|honey|sweetener|syrup|oil)\b")
_AMOUNT = re.compile(
    r"\b(?:low(?:er)?|less|more|reduced?|light(?:er)?|extra|additional|half|quarter|third|double|triple|little|weaker|"
    r"stronger)[- ](?:(?:the|of|a|an|some|much|amount|bit|little|cups?|tablespoons?|teaspoons?|tbsp|tsp)\s+){0,3}"
    + _INGREDIENT + r"|(?:\b\d+/\d+|[½¼⅓¾])\s*(?:(?:the|of|a|cups?)\s+){0,2}" + _INGREDIENT
    + r"|\b(?:vinegar|sugar|salt|sodium)[- ](?:free|less)\b", re.I)
_SIZE = re.compile(r"\b(?:[2-9]|\d\d+|two|three|four|five|six)-(?:quart|pint|liter|litre)s?\b|\b\d+\s*(?:qt|l)\b", re.I)
_ADDED = re.compile(r"\badd(?:ed|ing)?\s+(?:(?:some|any|extra|more|additional|a\s+little|a\s+few)\s+)?([a-z]+)", re.I)
# Changing how it is processed
_PROCESS = re.compile(r"\b(?:oven|microwave\w*|dishwasher|steam\s+canner|instant\s+pot|slow\s+cooker|crock[- ]?pot|"
                      r"multi[- ]?cooker|air\s+fryer|open[- ]kettle|invert\w*|upside[- ]down)\b", re.I)
# What leaving out an ingredient means for plain food: vinegar, brine or salt is what plain vegetables go without, but
# acidified foods are canned with their acid
_ACIDIFIED = {'salsa', 'tomato', 'tomatillo', 'fig', 'ketchup', 'sauce', 'relish', 'chutney'}


# The canner's own size ("a 16-quart canner", "my 23 quart pressure canner") is neither a jar nor a change: only a size
# directly before the canner, with at most the kind of canner between. A sized appliance ("6-quart Instant Pot") is still
# a change of method, and a jar before the canner ("2-quart jars in my canner") is still a jar.
_CAPACITY = re.compile(r"\b(?:\d+|two|three|four|five|six)[- ]?(?:quarts?|qts?|liters?|litres?)\s+"
                       r"(?:(?:pressure|water[- ]bath|boiling[- ]water|canning)\s+)?(?:canners?|stockpots?)\b", re.I)


def changes_recipe(question):
    """True when a question changes an ingredient's amount, the jars, or how the food is processed."""
    question = _CAPACITY.sub(' ', question)
    return bool(_AMOUNT.search(question) or _SIZE.search(question) or _PROCESS.search(question))


def without_changes(question):
    """The question without what changes_recipe() found in it: what is left names what the change is to."""
    for r in (_CAPACITY, _AMOUNT, _SIZE, _PROCESS):
        question = r.sub(' ', question)
    return question
_WITHOUT = re.compile(r"\b(?:without|not|no|non|un)[\s-]*(?:any\s+|using\s+|adding\s+)?(?:pickl\w*|vinegar|brine)\b", re.I)

_CAPTION = re.compile(r'recommended process(?:ing)? times? for (?P<food>.+?) in an?\b(?P<rest>.*)', re.I)
_METHOD = re.compile(r'\b(boiling-water|dial-gauge|weighted-gauge)(?: pressure)? canner\b', re.I)
_OVER = re.compile(r'(?:process(?:ing)? times?|canner pressure \(psi\)) at altitudes? of', re.I)
_CELL = re.compile(r'\S+(?: \S+)*')
_LOW = re.compile(r'(?:\d[\d,]*–|above)$', re.I)
_HIGH = re.compile(r'\d[\d,]* ft$', re.I)
_JAR = r'(?:half-pints?|pints?|quarts?|\d+-ounce)'


def _plain_spaces(text):
    return (text or '').replace(_GAP, ' ').replace('\xa0', ' ')


def _one(w):
    if w in ('radishes', 'peaches', 'tomatoes', 'potatoes', 'squashes', 'relishes'):
        return w[:-2]
    if w.endswith('ies') and len(w) > 4:
        return w[:-3] + 'y'
    return w[:-1] if w.endswith('s') and not w.endswith(('ss', 'us')) and len(w) > 3 else w


def _words(s):
    return [_one(w) for w in re.findall(r'[a-z]+', s.lower().replace('ñ', 'n'))]


def prepared(question):
    """True when the question says the food is pickled, False when it says it is not, None when it says neither."""
    rest = _WITHOUT.sub(' ', question)
    if any(not _CUCUMBER.fullmatch(m.group()) for m in _PICKLED.finditer(rest)):
        return True
    if rest != question or _PLAIN.search(rest):
        return False
    return True if _CUCUMBER.search(rest) else None


def _unknown(words):
    return {w for w in words if len(w) > 1} - FOODS - _KIND - _SNAP - _FILLER - _COMMON


def new_words(question):
    """The words of a question that might name something: a food, or another subject."""
    words = set(_words(question))
    return words & FOODS | _unknown(words)


def _unlisted(question):
    """What a question asks to can when FOODS does not have it ("parsnips"), or ''."""
    q = question.lower()
    for m in _VERB.finditer(q):
        run = []
        for w in re.findall(r'[a-z]+', q[m.end():]):
            if _unknown({_one(w)}):
                run.append(w)
            elif run or w in _STOP:
                break
        if run:
            return ' '.join(run)
    return ''


class Ask:
    """What a canning question is about: the food it names, and whether it is pickled.

    `earlier` is the question it follows, when that one names the food; `was` is whether that food was pickled, for a
    question that does not say."""

    def __init__(self, question, earlier='', was=None):
        question, earlier = (s.replace('ñ', 'n').replace('Ñ', 'N') for s in (question, earlier))
        text = f'{earlier} {question}'.strip()
        self.words = set(_words(text))
        self.foods = self.words & FOODS
        self.unknown = _unknown(self.words)
        said = [p for p in (prepared(question), was, prepared(earlier)) if p is not None]   # the latest that says
        self.plain = not (said and said[0])
        names, before = [], []
        for w in re.findall(r'[a-z]+', text.lower()):
            one = _one(w)
            if one in FOODS:
                name = ' '.join(before + [w])
                if name not in names:
                    names.append(name)
                before = []
            else:
                before = before + [w] if w in _KIND | _SNAP or _unknown({one}) else []
        names = [n for n in names if _one(n) != 'pickle']
        if not self.foods:
            names = [_unlisted(earlier) or _unlisted(question)]
        self.named = bool(self.foods or names[0])
        self.label = ('' if self.plain else 'pickled ') + ' and '.join(names) if names else 'pickles'
        sized = _CAPACITY.sub(' ', text)
        drops = [m.group() for m in _DROP.finditer(text)]
        if self.plain and not self.words & _ACIDIFIED:
            drops = [d for d in drops if not re.search(r'vinegar|brine|salt', d, re.I)]   # "green beans without vinegar"
        elif self.plain:
            drops = [d for d in drops if not re.search(r'salt', d, re.I)]
        added = [m.group() for m in _ADDED.finditer(text)
                 if _one(m[1].lower()) in FOODS | {'water'} or _unknown({_one(m[1].lower())})]
        self.changes = list(dict.fromkeys([m.group() for m in (*_CHANGE.finditer(text), *_AMOUNT.finditer(text),
                                                               *_SIZE.finditer(sized))] + drops + added))
        self.jars = {j.lower().replace(' ', '-') for j in _JARS.findall(_SIZE.sub(' ', sized))}
        self.changes = [c for c in self.changes if not any(c != d and c.lower() in d.lower() for d in self.changes)]

    @property
    def described(self):
        """The label, saying when the question changes the recipe, or which listed jars it asks about."""
        if self.changes:
            return f'{self.label} as changed in the question'
        return f"{self.label} in {' or '.join(sorted(self.jars))} jars" if self.jars else self.label

    def related(self, caption):
        """The same food, prepared the same way (pickled or not); maybe not the same product. A food no list names
        (piccalilli) is the same when the caption has every word of it."""
        words = set(_words(caption))
        same = words & self.foods or not self.foods and self.unknown and self.unknown <= words
        return bool(same) and bool(_PICKLED.search(caption)) != self.plain

    def matches(self, caption):
        """True when the caption names what was asked for, all of it, and nothing else."""
        if not self.related(caption):
            return False
        names = set(_words(caption)) - _FILLER
        if any(set(_words(c)) - set(_words(caption)) for c in self.changes):
            return False   # the tested recipe, changed
        if (self.unknown | self.foods - {'pickle'}) - set(_words(caption)):
            return False   # a variety, or part of a mixture, that this table does not name
        snap = 'bean' in self.foods and bool(self.words & _SNAP)
        if snap and self.plain and not names & _SNAP:
            return False   # green beans, and a table for shelled or dried ones
        return names <= self.words | (_SNAP if snap else set()) and self.words & _KIND <= names


def asked(question, earlier='', was=None):
    """The Ask for a canning question, or None when it names no food."""
    ask = Ask(question or '', earlier, was)
    return ask if ask.named else None


def _cells(line):
    return [(m.start(), m.group()) for m in _CELL.finditer(line)]


def _headings(top, bottom):
    """(a pressure table?, where the jar column begins, the last column's start, altitude ranges)
    from the two heading lines, or None unless every heading is whole."""
    a, b = _cells(top), _cells(bottom)
    timed = len(a) > 2 and a[2][1].lower() == 'process'   # a pressure table: one time, and a pressure per altitude
    n = 3 if timed else 2
    if ([c.lower() for _, c in a[:n]] != ['style', 'jar', 'process'][:n]
            or [c.lower() for _, c in b[:n]] != ['of pack', 'size', 'time'][:n]):
        return None
    lows, highs = [c for _, c in a[n:]], [c for _, c in b[n:]]
    if not lows or len(lows) != len(highs) or not all(map(_LOW.match, lows)) or not all(map(_HIGH.match, highs)):
        return None
    ranges = [f'{lo} {hi}' if lo.lower() == 'above' else lo + hi for lo, hi in zip(lows, highs)]
    return timed, (a[0][0] + a[1][0]) // 2, a[-1][0], ranges


def _rows(lines, head):
    """[(style, jar, [numbers])], or None when a line does not fit the headings. The table ends at two blank lines, or at
    one with other text after it."""
    timed, jar_x, last_x, ranges = head
    want = len(ranges) + timed
    rows, styles, blank = [], [], 0
    for line in lines:
        cells = [c for c in _cells(line) if c[0] <= last_x + 12]   # past it: the page's edge tab
        if not cells:
            blank += 1
            if rows and blank > 1:
                break
            continue
        ended, blank = bool(rows and blank), 0
        style = ' '.join(c for x, c in cells if x < jar_x).lower()
        rest = [c for x, c in cells if x >= jar_x]
        jar = rest.pop(0) if rest and re.fullmatch(rf'(?:or )?{_JAR}(?: or)?|or', rest[0], re.I) else ''
        nums = [re.fullmatch(r'(\d{1,3})(?: (?:min|lb))?', c, re.I) for c in rest]
        fits = (re.fullmatch(r'(?:hot|raw|and|hot and|and raw|hot and raw)?', style) and all(nums)
                and (len(nums) == want and jar or not nums and (rows or not jar)))
        if not fits:
            if ended:
                break
            if rest or jar:
                return None
            continue   # a photo's label between two rows
        styles.append(style)
        if nums:
            rows.append([len(styles) - 1, jar, [int(m.group(1)) for m in nums]])
        elif jar:
            rows[-1][1] += ' ' + jar
    if not rows:
        return None
    both = 'and' in ' '.join(styles).split()   # "Hot / and / Raw" down the side covers every row
    out = []
    for i, jar, nums in rows:
        style = 'hot and raw' if both else next((s for s in reversed(styles[:i + 1]) if s), '')
        jar = re.sub(r'\bor or\b', 'or', jar)
        levels = nums[1:] if timed else nums
        if not style or jar.endswith(' or') or levels != sorted(levels):   # never less time or pressure higher up
            return None
        out.append((style.capitalize().replace('raw', 'Raw'), jar, nums))
    return out


def read(text):
    """The tables on a page that can be read whole: [{'food', 'method', 'lines'}]. A copy printed over other text, or
    without its own caption, is not one; two copies that disagree are both dropped."""
    lines = _plain_spaces(text).split('\n')
    found, bad = {}, set()
    for i, line in enumerate(lines):
        m = _CAPTION.match(line.strip())
        if not m:
            continue
        how = _METHOD.search(m['rest']) or (_METHOD.match(lines[i + 1].strip()) if i + 1 < len(lines) else None)
        j = next((j for j in range(i + 1, min(i + 7, len(lines) - 1)) if re.match(r'\s*style\b', lines[j], re.I)), None)
        head = _headings(lines[j], lines[j + 1]) if how and j else None
        rows = _rows(lines[j + 2:j + 22], head) if head else None
        if not rows:
            continue
        ranges, out = head[3], []
        for style, jar, nums in rows:
            if head[0]:
                out.append(f'{style} pack, {jar}: {nums[0]} min at ' + '; '.join(f'{r}: {n} lb' for r, n in zip(ranges, nums[1:])))
            else:
                out.append(f'{style} pack, {jar}: ' + '; '.join(f'{r}: {n} min' for r, n in zip(ranges, nums)))
        key = (re.sub(r'\s+', ' ', m['food']), how.group().lower())
        if found.setdefault(key, out) != out:
            bad.add(key)
    return [{'food': f, 'method': h, 'lines': out} for (f, h), out in found.items() if (f, h) not in bad]


def captions(text):
    """The food in every table caption on a page, whether or not its table can be read."""
    found = (_CAPTION.search(line) for line in _plain_spaces(text).split('\n'))
    return list(dict.fromkeys(re.sub(r'\s+', ' ', m['food']) for m in found if m))


_TABLE_CELL = re.compile(
    rf'(?:style|jar|process|time|of pack|size|above|hot|raw|and|or|hot and raw|(?:or )?{_JAR}(?: or)?|\d[\d,]*–|\d[\d,]* ft|'
    r'\d{1,3}\*?(?: {1,2}(?:min|lb))?|(?:boiling-water|dial-gauge|weighted-gauge)(?: pressure)? canner)', re.I)


def _is_row(line):
    """A heading or row of a table standing on its own: three or more cells, and nothing but table cells."""
    cells = [c for _, c in _cells(line)]
    return len(cells) > 2 and sum(bool(_TABLE_CELL.fullmatch(c)) for c in cells) >= max(3, len(cells) - 1)


def without_tables(text):
    """The page's other text, spacing kept, with every processing-time table taken out, garbled copies included."""
    raw, lines = (text or '').split('\n'), _plain_spaces(text).split('\n')
    table = {i for i, line in enumerate(lines) if _is_row(line)}
    for i, line in enumerate(lines):
        if not (_CAPTION.search(line) or _OVER.search(line)):
            continue
        blank, rows = 0, False
        for j in range(i, min(i + 25, len(lines))):
            blank = 0 if lines[j].strip() else blank + 1
            rows = rows or bool(re.search(r'\d\*? {1,2}min(?!ute)', lines[j]))
            if blank > 2 and rows:
                break
            table.add(j)
    out = []
    for i, line in enumerate(lines):
        if i not in table:
            out.append(raw[i])
            continue
        was = line
        line = re.sub(r'recommended process(?:ing)? times? for .*', '', line, flags=re.I)
        line = _OVER.sub('', line)
        # a row printed over a sentence: its numbers go, the sentence stays. "1 lb onions" is an ingredient, not a row.
        row = re.search(rf'(?<!\d)\d{{1,3}}\*? {{1,2}}min(?!ute)|(?:^|\s\s){_JAR}(?=\s\s)|\d lb\b(?=.*\d lb)', line, re.I)
        if row:
            line = line[:row.start()] + ' ' + re.sub(r'\d{1,3}\*?(?: {1,2}(?:min(?!ute)|lb(?!s)))?', ' ', line[row.start():])
        line = re.sub(r'\d,\d{3}(?:–| ft\b(?! above))', ' ', line)
        line = _CELL.sub(lambda m: '' if _TABLE_CELL.fullmatch(m.group()) else m.group(), line)
        if line.strip() or not was.strip():
            out.append(line.rstrip())
    return '\n'.join(out)


def _recipes(text):
    """The pickled recipes a page holds, from its captions and headings; [] when it also has a table for a plain food."""
    names = captions(text)
    if any(not _PICKLED.search(n) for n in names):
        return []
    for line in _plain_spaces(text).split('\n'):
        s = line.strip()
        if s.isupper() and len(s) < 70 and re.search(r'\bPICKLED\b', s):
            names.append(s.title())
    return list({n.lower().replace('-', ' '): n for n in reversed(names)}.values())[::-1]


def only_pickled(text):
    """True for a page whose recipes are all pickled."""
    return bool(_recipes(text))


def about_canning(text):
    """True for a page of canning directions: a question asked while it is open may not say "canning"."""
    return bool(captions(text) or re.search(r'\b(?:pressure|boiling[- ]water)[- ]cann(?:er|ing)', _plain_spaces(text), re.I))


def _jars_of(table):
    text = ' '.join(table['lines']).lower()
    return {j.replace(' ', '-') for j in _JARS.findall(text)}


def matching(ask, text):
    """The page's tables for the food asked about, in every jar size asked about."""
    return [t for t in read(text) if ask.matches(t['food']) and ask.jars <= _jars_of(t)]


def readable(text):
    """The foods whose tables on the page can be read."""
    return [t['food'] for t in read(text)]


def written(tables):
    return '\n\n'.join(f"Processing times for {t['food']}, {t['method']}:\n" + '\n'.join(t['lines']) for t in tables)


def page(ask, text):
    """A page's text for a question about ask's food; the same text when it has no canning table and no pickled recipe."""
    if ask.plain:
        names = _recipes(text)
        if names:
            return (f"This page has only pickled recipes ({', '.join(names)}). They are a different product from plain "
                    f"{ask.label}, and their steps and times do not apply to it, so they are left out here.")
    if not (captions(text) or _OVER.search(_plain_spaces(text))):
        return text
    own = written(matching(ask, text))
    rest = without_times(without_tables(text)).strip('\n')
    left_out = '(Processing-time tables for other foods on this page are left out.)'
    return '\n\n'.join(p for p in (own, rest, '' if own and all(map(ask.matches, captions(text))) else left_out) if p)


_SPAN = re.compile(r'[^.!?\n]+(?:\n(?!\s*\n)[^.!?\n]+)*[.!?]?')   # a sentence, which may wrap onto the next line
# A processing instruction: a sentence that says to process and names the jars or a food. General facts on the same
# pages ("the time needed to process acid foods varies from 5 to 85 minutes", "Wait 5 min before removing the jars")
# are kept.
_PROCESSING = re.compile(r'\b(?:process\w*|pressure[- ]can\w*|water[- ]bath[- ]can\w*)\b', re.I)
_WHAT = re.compile(rf'\b(?:jars?|{_JAR})\b', re.I)
_AMOUNT_OF_TIME = re.compile(
    r'\b\d+(?:\s*(?:to|-|–|or)\s*\d+)?\s*(?:minutes?|mins?|hours?|hrs?)\b'
    r'|\b\d+(?:\s*(?:to|-|–|or)\s*\d+)?\s*(?:psi|pounds?|lbs?\.?)(?=\s+(?:of\s+)?(?:pressure|psi)\b|\s*psi\b)'
    r'|\b\d+\s*psi\b', re.I)


# Text from outside the library's canning pages (a video's transcript, an article, a search excerpt) is not laid out as
# a guide is: the time can be abbreviated ("Proc. 25 min. at 10 lb.", "PROC. 25 MIN."), a decimal, hyphenated ("a
# 25-minute process"), wrapped across lines, or in a field of its own, before or after the instruction or with another
# field between. So it does not depend on the order: when any of the text says to process, every time and pressure in
# it is left out. A cooking sentence ("Simmer the soup 30 minutes") that does not say to process keeps its time, and
# other numbers (a date, "10 easy steps") stay.
_ABBREVIATED = r'\b(?:proc|mins?|hrs?|lbs?|approx|ft|pts?|qts?|oz|ca)\.'
_RAW_SPAN = re.compile(rf'(?:{_ABBREVIATED}(?=[ \t\n]*(?-i:[a-z0-9]))|(?<=\d)\.(?=\d)|[^.!?\n]|\n(?!\s*\n))+[.!?]?', re.I)
_RAW_PROCESSING = re.compile(r'\b(?:process\w*|proc\.|pressure[- ]can\w*|water[- ]bath\w*|canners?)', re.I)
_NUMBER = r'\d+(?:[.,]\d+)*(?:\s*(?:to|-|–|or)\s*\d+(?:[.,]\d+)*)?'
# a time or pressure: pounds of pressure, not of food ("14 pounds of cucumbers")
_RAW_AMOUNT = re.compile(
    rf'\b{_NUMBER}[\s-]*(?:minutes?|mins?|hours?|hrs?|psi|kpa)\b'
    rf'|(?<=\bat\s){_NUMBER}[\s-]*(?:pounds?|lbs?)\b'
    rf'|\b{_NUMBER}[\s-]*(?:pounds?|lbs?)(?=\.?\s+(?:of\s+)?(?:pressure|psi)\b)', re.I)
_COOKING = re.compile(r'\b(?:simmer\w*|boil(?!ing[- ]water)\w*|cook\w*|bak(?:e|es|ed|ing)|roast\w*|fry\w*|fried|saut\w*|'
                      r'(?:re)?(?:heat|soak)\w*|blanch\w*|serv(?:e|es|ed|ing)|marinat\w*)\b', re.I)
# A field that labels a time or a pressure ("Time: 25", "Gauge 10", "Wt. gauge 10 lb", "@ 10 lbs"): its number is left
# out even with no unit, and a cooking word in the same span does not keep it.
_RAW_FIELD = re.compile(
    rf'(\b(?:time|duration|pressure|press\.|gauges?|weight|wt\.|psi|kpa)\b\.?(?:\s*[:=])?\s*|@\s*)({_NUMBER})', re.I)
_AFTER_A_TIME = re.compile(rf'(\[left out\]\s+at\s+){_NUMBER}\b(?![.,]?\d|\s*(?:°|degrees?\b|feet\b|ft\b|m\b))', re.I)
# the parts of a span ("Simmer the brine 5 minutes, then let stand 10 minutes"): only a cooking part keeps its time
_CLAUSE = re.compile(r'(?:,(?=\d)|[^,;|/()\u2013\u2014]|(?<=\S)[\u2013\u2014](?=\S))+|.', re.S)


def without_times(text, raw=False):
    """Text without the times and pressures of its processing instructions ("Process pints 25 minutes at 10 pounds
    pressure"); cooking times ("simmer 5 minutes") and general facts stay. raw: text from outside the library's canning
    pages, which loses every time and pressure outside a cooking step when any of it says to process."""
    if raw:
        if not _RAW_PROCESSING.search(text or ''):
            return text

        def gone(s):
            s = _RAW_AMOUNT.sub('[left out]', _RAW_FIELD.sub(r'\1[left out]', s))
            return _AFTER_A_TIME.sub(r'\1[left out]', s)   # "[left out] at 10": the pressure, with no unit

        def cooking(s):
            # a cooking step's own time, alone in its part of the span
            return _COOKING.search(s) and len(_RAW_AMOUNT.findall(s)) <= 1

        def scrub(m):
            s = m.group()
            if not _COOKING.search(s) or _RAW_PROCESSING.search(s) or _RAW_FIELD.search(s):
                return gone(s)
            return _CLAUSE.sub(lambda c: c.group() if cooking(c.group()) else gone(c.group()), s)
        return _RAW_SPAN.sub(scrub, text)

    def scrub(m):
        s = m.group()
        named = _WHAT.search(s) or set(_words(s)) & FOODS
        return _AMOUNT_OF_TIME.sub('[left out]', s) if _PROCESSING.search(s) and named else s
    return _SPAN.sub(scrub, text or '')


def for_question(ask, text):
    """page(ask, text), with no processing time left in a page that page() leaves as it is."""
    out = page(ask, text)
    return without_times(out) if out is text else out
