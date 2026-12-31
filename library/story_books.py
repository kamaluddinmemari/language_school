"""کتاب داستان هر سطح نوجوان برای «وضعیت دانش‌آموز» (طبق جدول آموزشگاه).

عنوان از همین جدول و موجودی از کتاب هم‌نام در کتابخانه خوانده می‌شود. پسوند سطحِ داخل عنوان
کتابخانه (مثل «Tales of terror----teen13») ملاک نیست.
"""
import re

# (سطح، عنوان، الگوی تطبیق روی عنوانِ بدون فاصله و علامت)
TEEN_STORY_BOOKS = [
    ('teen1', 'A little trouble in California', r'california'),
    ('teen2', 'Gone', r'^(story|کتابداستان|داستان)?gone'),
    ('teen3', 'Quick Change', r'quickchange'),
    ('teen4', 'Summer Sound', r'summersound'),
    ('teen5', 'Vinnies Vacation', r'(vinn|vienn|vini)\w*vac'),
    ('teen6', 'A little trouble in Dublin', r'(dublin|doblin)'),
    ('teen7', 'As others see us', r'asothers?seeus'),
    ('teen8', 'Ask Alice', r'askalice'),
    ('teen9', 'Killer Bees', r'(killer|kiler|kilker)bees'),
    ('teen10', 'A little trouble in Amsterdam', r'(amsterdam|msterdam|qmester)'),
    ('teen11', 'Parties and presents', r'part(y|ies)(and|abd)?pr[ae]'),
    ('teen12', 'London', r'london'),
    ('teen13', 'Running wild', r'runningwild'),
    ('teen14', 'Tales of terror', r'(tales?|talse)ofterror'),
    ('teen15', 'A little trouble in Yorkshire Dales', r'(york|dales)'),
]

_LEVEL_TAG = re.compile(r'(team|teen|تیم)\s*[-_#]*\s*[0-9۰-۹٠-٩]+')


def story_level_of(title):
    """سطح کتاب داستان از روی نام خود کتاب؛ اگر در جدول نباشد None."""
    name = _LEVEL_TAG.sub('', str(title or '').casefold())
    compact = ''.join(char for char in name if char.isalnum())
    for level, _, pattern in TEEN_STORY_BOOKS:
        if re.search(pattern, compact):
            return level
    return None


def apply_teen_stories(books, catalog_books, is_story):
    """books = {سطح: [عنوان]}؛ داستان‌های نوجوان را با جدول جایگزین می‌کند و {عنوان: موجودی} برمی‌گرداند.

    موجودیِ عنوانی که در کتابخانه پیدا نشود None است.
    """
    stocks = {}
    story_titles = set()
    for book in catalog_books:
        level = story_level_of(book.title) if book.category in ('story', 'other', 'teen') else None
        if level:
            stocks[level] = stocks.get(level, 0) + book.current_stock
        if level or is_story(book):
            story_titles.add(book.title)
    for level, titles in books.items():
        if level.startswith('teen'):
            books[level] = [title for title in titles if title not in story_titles]
    for level, title, _ in TEEN_STORY_BOOKS:
        books.setdefault(level, []).append(title)
    return {title: stocks.get(level) for level, title, _ in TEEN_STORY_BOOKS}
