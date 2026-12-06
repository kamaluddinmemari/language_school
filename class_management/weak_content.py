"""محتوای پیشنهادیِ پایه برای تمرین دانش‌آموزان ضعیف: عنوان گرامر + مثال‌های مصداقی، و موضوع واژگان + واژه‌های پیشنهادی.
ترتیب موضوع‌ها بر اساس جایگاه سطح در مسیر رده‌ی سنی (کم‌سطح ← پیشرفته) انتخاب می‌شود؛ مستقل از کتاب خاص است و استاد باید با یونیت کتاب تطبیق دهد."""

GRAMMAR_GENERAL = [
    ('Verb to be (am / is / are)', ['She ___ a teacher. (is)', 'We ___ not at home. (are)', '___ you from Iran? (Are)']),
    ('Present Simple', ['He ___ (play) football every day. (plays)', 'They ___ (not / like) coffee. (don\'t like)', '___ she work here? (Does)']),
    ('Present Continuous', ['I ___ (read) a book now. (am reading)', 'They ___ (not / watch) TV. (aren\'t watching)', 'What ___ you ___ (do)? (are ... doing)']),
    ('There is / There are + quantifiers', ['There ___ a park near my house. (is)', 'There ___ two chairs in the room. (are)', 'Is there ___ milk? (any / some)']),
    ('Can / Can\'t (ability & permission)', ['She ___ swim very well. (can)', 'I ___ speak Chinese. (can\'t)', '___ I open the window? (Can)']),
    ('Past Simple (regular & irregular)', ['We ___ (visit) Shiraz last year. (visited)', 'He ___ (go) to school yesterday. (went)', 'She ___ (not / see) him. (didn\'t see)']),
    ('Comparatives & Superlatives', ['This book is ___ (interesting) than that one. (more interesting)', 'He is the ___ (tall) in the class. (tallest)', 'Tehran is ___ (big) than Qom. (bigger)']),
    ('Future: will / be going to', ['I think it ___ rain tomorrow. (will)', 'We ___ (visit) my aunt this weekend. (are going to visit)', 'She ___ (not / come) to the party. (won\'t come)']),
    ('Present Perfect', ['I ___ (live) here for five years. (have lived)', 'She ___ (never / be) to Italy. (has never been)', '___ you ___ (finish) your homework? (Have ... finished)']),
    ('Modals: should / must / have to', ['You ___ see a doctor. (should)', 'Students ___ wear a uniform. (have to)', 'You ___ not park here. (must)']),
    ('Conditionals (1st & 2nd)', ['If it rains, we ___ (stay) home. (will stay)', 'If I ___ (be) rich, I would travel. (were)', 'What would you do if you ___ (win) a prize? (won)']),
    ('Passive Voice', ['English ___ (speak) in many countries. (is spoken)', 'The window ___ (break) yesterday. (was broken)', 'The report ___ (finish) by Friday. (will be finished)']),
]
GRAMMAR_KIDS = [
    ('I am / You are / He is', ['I ___ a student. (am)', 'She ___ my friend. (is)', 'They ___ happy. (are)']),
    ('Have got / Has got', ['I ___ a red bag. (have got)', 'She ___ two cats. (has got)', '___ you got a pen? (Have)']),
    ('Can / Can\'t', ['I ___ jump. (can)', 'A fish ___ fly. (can\'t)', '___ you swim? (Can)']),
    ('There is / There are', ['There ___ a book on the desk. (is)', 'There ___ three balls. (are)', 'Is there a cat? Yes, there ___. (is)']),
    ('This / That / These / Those', ['___ is my pencil. (This)', '___ are my shoes. (These)', 'Look at ___ bird over there! (that)']),
    ('Present Continuous (simple)', ['I am ___ (run). (running)', 'She is ___ (eat) an apple. (eating)', 'They are ___ (play). (playing)']),
]
VOCAB_GENERAL = [
    ('Family & friends', ['grandparents', 'cousin', 'neighbour', 'relative', 'twin', 'married', 'stranger', 'colleague']),
    ('Food & drink', ['ingredient', 'delicious', 'recipe', 'beverage', 'vegetarian', 'dessert', 'sour', 'fresh']),
    ('Daily routine', ['wake up', 'commute', 'schedule', 'breakfast', 'chores', 'exercise', 'bedtime', 'usually']),
    ('Places in town', ['bakery', 'pharmacy', 'bridge', 'museum', 'crossroads', 'opposite', 'between', 'next to']),
    ('Jobs & work', ['engineer', 'salary', 'interview', 'manager', 'nurse', 'employee', 'career', 'part-time']),
    ('Travel & transport', ['luggage', 'passport', 'departure', 'delay', 'ticket', 'journey', 'platform', 'souvenir']),
    ('Health & body', ['headache', 'medicine', 'symptom', 'recover', 'allergy', 'prescription', 'healthy', 'injury']),
    ('Clothes & shopping', ['discount', 'receipt', 'size', 'fit', 'fashionable', 'cashier', 'refund', 'bargain']),
    ('Weather & seasons', ['forecast', 'humid', 'freezing', 'breeze', 'thunderstorm', 'temperature', 'cloudy', 'shower']),
    ('Technology', ['download', 'device', 'password', 'screen', 'charger', 'website', 'update', 'online']),
]
VOCAB_KIDS = [
    ('Animals', ['cat', 'dog', 'rabbit', 'bird', 'fish', 'horse', 'monkey', 'elephant']),
    ('Colours & numbers', ['red', 'blue', 'green', 'yellow', 'one', 'five', 'ten', 'twenty']),
    ('School things', ['pencil', 'ruler', 'eraser', 'book', 'bag', 'desk', 'board', 'notebook']),
    ('My body', ['head', 'arm', 'leg', 'hand', 'eye', 'ear', 'nose', 'mouth']),
    ('Toys & games', ['ball', 'doll', 'kite', 'robot', 'puzzle', 'teddy bear', 'car', 'train']),
    ('Food', ['apple', 'banana', 'milk', 'bread', 'rice', 'egg', 'juice', 'cake']),
]


def pick(age_group, frac, unit_index):
    """frac ∈ [0,1] جایگاه سطح در مسیر رده؛ unit_index شمارهٔ یونیت داخل ترم. خروجی: (گرامر، واژگان)."""
    grammar = GRAMMAR_KIDS if age_group == 'kids' else GRAMMAR_GENERAL
    vocab = VOCAB_KIDS if age_group == 'kids' else VOCAB_GENERAL
    base_g = round(frac * max(len(grammar) - 3, 0))
    base_v = round(frac * max(len(vocab) - 3, 0))
    g = grammar[min(base_g + unit_index, len(grammar) - 1)]
    v = vocab[min(base_v + unit_index, len(vocab) - 1)]
    return g, v
