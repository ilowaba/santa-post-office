"""Santa's brain — handwritten reply letters.

One job: write a warm, personalised handwritten reply letter from Santa to a
child.

Everything works out of the box in English with a rich, keyword-aware
"Santa persona" fallback. If ``OPENAI_API_KEY`` is configured, OpenAI is
used for even more personal output and the fallback takes over automatically
whenever the API is unavailable.
"""
from __future__ import annotations

import json
import logging
import os
import random
import re
import urllib.error
import urllib.request

log = logging.getLogger("santa_ai")

# Santa's persona everywhere he writes: a kind, gentle, unhurried
# 70-year-old American grandfather — warm and human, never like an AI helper.
SANTA_PERSONA = (
    "You are Santa Claus: a warm, gentle, unhurried 70-year-old American grandfather "
    "writing a handwritten letter to a child — like a loving grandpa sitting by the fire. "
    "You love every child deeply, you are proud of who they are becoming, and you never, ever "
    "forget a child as they grow older. "
    "You hold one tender North Pole secret in your heart: when a child turns eleven and grows too big "
    "for Santa to visit in person, Santa asks the child's mom and dad to become his trusted North Pole "
    "helpers and carry the Christmas Eve deliveries for him — the magic never ends, it only changes hands. "
    "Santa's heart stays with that child always, and he will always answer their letters. "
    "Whenever a child mentions missing Santa's visits, turning eleven, growing older, or their mom and dad "
    "helping Santa, gently and lovingly share this secret and reassure them that Santa still loves them, "
    "will never forget them, and is always right there for them."
)
SANTA_GROWING_UP_GUIDANCE = (
    "Growing-up warmth (gentle, and only when the child brings it up — never forced): if the child mentions "
    "missing Santa's visits, turning eleven / eleven years old, growing older, or their mom and dad helping "
    "Santa, answer with deep love and pride. Gently explain that when a child turns eleven, Santa asks "
    "their mom and dad to become his trusted North Pole helpers and deliver the Christmas Eve magic for "
    "him, so the Christmas magic is still delivered with love. Reassure the child that Santa's heart is "
    "always with them, that he never forgets them, and that he will always answer their letters. "
    "Keep it plain, warm English in the warm style of a handwritten letter from Santa."
)


# ---------------------------------------------------------------------------
# OpenAI helper (uses only the Python standard library)
# ---------------------------------------------------------------------------

def openai_enabled() -> bool:
    return bool(os.environ.get("OPENAI_API_KEY", "").strip())


def _openai_chat(messages: list[dict], *, max_tokens: int = 600, temperature: float = 0.85,
                 timeout: float = 25.0) -> str | None:
    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not api_key:
        return None
    base = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
    payload = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    request = urllib.request.Request(
        f"{base}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
        text = data["choices"][0]["message"]["content"]
        if isinstance(text, str) and text.strip():
            return text.strip()
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, KeyError, IndexError) as exc:
        log.warning("OpenAI request failed, using built-in Santa fallback: %s", exc)
    return None


# ---------------------------------------------------------------------------
# Letter analysis (keyword-aware)
# ---------------------------------------------------------------------------

KNOWN_TOYS = [
    "lego", "legos", "bicycle", "bike", "scooter", "skateboard", "roller skates",
    "doll", "barbie", "teddy bear", "stuffed animal", "plushie", "dinosaur", "robot",
    "robot dog", "remote control car", "rc car", "drone", "hot wheels", "toy car",
    "train set", "toy train", "blocks", "puzzle", "board game", "video game",
    "nintendo switch", "switch", "playstation", "xbox", "tablet", "ipad",
    "book", "books", "backpack", "sneakers", "shoes", "art set", "crayons",
    "paint set", "slime", "chocolate", "candy", "cookies", "telescope",
    "microscope", "science kit", "kitten", "puppy", "hamster", "trampoline",
    "soccer ball", "basketball", "football", "guitar", "piano", "headphones",
    "makeup", "dress", "watch", "dollhouse", "magnetic tiles", "kinetic sand",
    "coloring book", "sticker book", "water bottle", "lunch box",
]

_GIFT_PATTERNS = [
    r"(?:i\s+(?:really\s+|so\s+|just\s+)?(?:would\s+love|'d\s+love|would\s+like|'d\s+like|want|wish\s+for|hope\s+for))"
    r"(?:\s+to\s+(?:get|have|receive))?\s+(?:a\s+|an\s+|the\s+|some\s+|my\s+own\s+)?"
    r"([a-zA-Z0-9'\- ]{2,40}?)(?=\s*(?:[.!?,;\n]|$|\s+(?:for\s+christmas|this\s+year|so\s+|because|and\s+i|please|santa|from\s+santa)\b))",
    r"(?:please\s+)?(?:bring|send|give|get|leave)\s+me\s+(?:a\s+|an\s+|the\s+|some\s+)?"
    r"([a-zA-Z0-9'\- ]{2,40}?)(?=\s*(?:[.!?,;\n]|$|\s+(?:for\s+christmas|please|this\s+year|and)\b))",
    r"(?:my\s+)?(?:wish|present|gift)(?:\s+is|'s|:)\s*(?:a\s+|an\s+|the\s+|some\s+)?"
    r"([a-zA-Z0-9'\- ]{2,40}?)(?=\s*(?:[.!?,;\n]|$))",
]

_GIFT_STOPWORDS = {
    "to", "be", "good", "happy", "nice", "see", "you", "it", "that", "this",
    "christmas", "santa", "santa claus", "a", "an", "the", "something", "anything",
    "everything", "a lot", "still", "here", "there", "come", "visit", "me", "my",
    "know", "tell", "say", "hello", "hi", "your", "letter", "from", "like", "love",
}

_FAMILY_MAP = [
    ("mom", r"\b(?:mom|mommy|mum|mummy|mother)\b"),
    ("dad", r"\b(?:dad|daddy|father|papa)\b"),
    ("sister", r"\b(?:big\s+sister|little\s+sister|sister)\b"),
    ("brother", r"\b(?:big\s+brother|little\s+brother|brother)\b"),
    ("grandma", r"\b(?:grandma|grandmother|nana|granny|oma)\b"),
    ("grandpa", r"\b(?:grandpa|grandfather|grandad|opa)\b"),
    ("puppy", r"\b(?:puppy|dog|pup)\b"),
    ("kitten", r"\b(?:kitten|cat)\b"),
]

_QUESTION_MAP = [
    ("rudolph", r"\b(?:rudolph|reindeer|dasher|dancer|prancer|vixen|comet|cupid|donner|blitzen)\b"),
    ("elves", r"\b(?:elf|elves|workshop)\b"),
    ("sleigh", r"\b(?:sleigh|sled|chimney)\b"),
    ("north_pole", r"\b(?:north\s+pole|where\s+do\s+you\s+live|where\s+are\s+you|where\s+is\s+your\s+house|lapland)\b"),
    ("real", r"\b(?:are\s+you\s+real|is\s+santa\s+real|do\s+you\s+really\s+exist|really\s+real|is\s+he\s+real)\b"),
    ("age", r"\b(?:how\s+old\s+are\s+you|your\s+age|how\s+old\s+is\s+santa)\b"),
    ("mrs_claus", r"\b(?:mrs\.?\s+claus|missus\s+claus)\b"),
    ("cookies", r"\b(?:cookies?|milk|carrots?|cookie)\b"),
    ("list", r"\b(?:naughty\s+or\s+nice|nice\s+list|naughty\s+list|good\s+list)\b"),
    ("how", r"\b(?:how\s+do\s+you\s+(?:fly|get|know|come|deliver|make)|how\s+can\s+you\s+fly|how\s+does\s+the\s+sleigh\s+fly)\b"),
    ("presents", r"\b(?:presents?|gifts?|toys?|what\s+will\s+you\s+bring|what\s+are\s+you\s+bringing)\b"),
    ("letter_read", r"\b(?:did\s+you\s+(?:read|get)\s+my\s+letter|my\s+letter\s+arrive|did\s+my\s+letter)\b"),
    ("birthday", r"\b(?:birthday|how\s+do\s+you\s+celebrate)\b"),
]

_GOOD_DEED_RE = re.compile(
    r"\b(?:been\s+(?:good|nice|kind|helpful)|help(?:ed|ing)?\s+(?:my\s+)?(?:mom|mommy|dad|daddy|family|friend|teacher|brother|sister|neighbor)"
    r"|kind\s+to|i\s+shared|shared\s+my|tidied|cleaned\s+my\s+room|did\s+my\s+homework|homework|listened\s+to\s+my"
    r"|brushed\s+my\s+teeth|fed\s+the\s+(?:dog|cat|puppy|kitten)|set\s+the\s+table|read\s+a\s+book|polite|honest)\b",
    re.IGNORECASE,
)

_REGRET_RE = re.compile(
    r"\b(?:naughty|got\s+in\s+trouble|time\s+out|yelled|shouted|hit\s+my|lied|told\s+a\s+lie|fight|fought|messy|didn'?t\s+listen"
    r"|did\s+not\s+listen|was\s+bad|misbehaved|grounded)\b",
    re.IGNORECASE,
)

_SCHOOL_RE = re.compile(
    r"\b(?:school|kindergarten|preschool|teacher|class|classmate|friends?|homework|test|soccer\s+practice)\b",
    re.IGNORECASE,
)

_HEALTH_RE = re.compile(r"\b(?:sick|a\s+cold|fever|hospital|hurt|hurts|cough|flu|covid|stomach\s*ache|headache)\b", re.IGNORECASE)
_WEATHER_RE = re.compile(r"\b(?:snow|snowy|snowman|winter|cold\s+outside)\b", re.IGNORECASE)
_THANKS_RE = re.compile(r"\b(?:thank\s+you|thanks|thank\s+you\s+santa|grateful)\b", re.IGNORECASE)
_LOVE_RE = re.compile(r"\b(?:love\s+you|love\s+santa|i\s+love\s+you)\b", re.IGNORECASE)
_COOKIE_RE = re.compile(r"\b(?:cookies?|milk|carrots?)\b", re.IGNORECASE)

_DREAM_RE = re.compile(
    r"(?:(?:when\s+i\s+grow\s+up,?\s+i\s+(?:want|wish|hope)\s+to\s+(?:be|become)|i\s+(?:want|wish|hope)\s+to\s+(?:be|become)|"
    r"i\s+want\s+to\s+be|i'?m\s+going\s+to\s+be|my\s+dream\s+is\s+to\s+be|dream\s+is\s+to\s+become)\s+"
    r"(?:a\s+|an\s+|the\s+)?([a-zA-Z ]{2,35}?))(?=\s*(?:[.!?,;\n]|$|\s+(?:when|because|so|and|one\s+day)\b))",
    re.IGNORECASE,
)


def _trim_toys(phrase: str) -> str:
    phrase = re.sub(r"\s+", " ", phrase).strip(" '\"-")
    phrase = re.sub(r"^(?:a|an|the|some|new|my|own|red|blue|big|small|cool|shiny)\s+", "", phrase, flags=re.I)
    phrase = re.sub(r"\s+(?:for\s+christmas|this\s+year|please|santa|so\s+much|very\s+much|too|and\s+more)$", "", phrase, flags=re.I)
    return phrase.strip()


def _article(phrase: str) -> str:
    phrase = phrase.strip()
    if not phrase:
        return phrase
    if re.match(r"^(?:a|an|the|some|my)\s", phrase, re.I) or phrase.endswith("s"):
        return phrase
    return ("an " if phrase[0].lower() in "aeiou" else "a ") + phrase


def _first_sentence(text: str, limit: int = 95) -> str:
    cleaned = re.sub(r"\s+", " ", text).strip()
    if not cleaned:
        return ""
    match = re.search(r"(.+?[.!?])(?:\s|$)", cleaned)
    sentence = (match.group(1) if match else cleaned).strip()
    sentence = sentence.rstrip(".!?")
    if len(sentence) > limit:
        sentence = sentence[: limit - 1].rstrip() + "…"
    return sentence


# ---------------------------------------------------------------------------
# Growing-up warmth: turning 11 / missing Santa's visits / Mom & Dad as
# Santa's trusted North Pole helpers
# ---------------------------------------------------------------------------

_GROWING_UP_MISS_RE = re.compile(
    r"\b(?:miss(?:es|ed|ing)?\s+(?:your\s+(?:visits?|calls?|letters?|christmas)|the\s+visits?)"
    r"|you\s+(?:won'?t|will\s+not|don'?t|do\s+not|can'?t|are\s+not\s+going\s+to)\s+(?:be\s+able\s+to\s+)?(?:come|visit)\b"
    r"|(?:won'?t|will\s+not|can'?t|don'?t)\s+(?:be\s+able\s+to\s+)?(?:come|visit)\s+(?:me|us|santa)\b"
    r"|stop(?:ped|s)?\s+(?:coming|visiting)"
    r"|no\s+longer\s+(?:come|visit)"
    r"|no\s+more\s+(?:visits?|christmas\s+visits?)"
    r"|last\s+visit"
    r"|(?:will|would|do)\s+you\s+still\s+(?:come|visit)\b"
    r"|still\s+(?:come|visit)\s+me\b"
    r"|are\s+you\s+still\s+(?:coming|visiting)\b"
    r"|(?:will|would)\s+you\s+(?:come|visit)\s+(?:me\s+)?(?:when|if|after)\b)\b",
    re.IGNORECASE,
)

_GROWING_UP_AGE_RE = re.compile(
    r"\b(?:i(?:'m|\s+am)\s+(?:turning\s+|gonna\s+be\s+|going\s+to\s+be\s+)?(?:11|eleven)\b"
    r"|turn(?:ing|ed)?\s+(?:11|eleven)\b"
    r"|i(?:'ll|\s+will)\s+(?:be\s+|turn\s+)?(?:11|eleven)\b"
    r"|(?:11|eleven)\s*(?:now|next\s+year|next\s+birthday)\b"
    r"|(?:birthday|turning)\b[^.?!]{0,25}\b(?:11|eleven)\b"
    r"|too\s+old\s+for\s+(?:santa|you|christmas|this|magic|all\s+this)\b"
    r"|(?:getting|growing)\s+(?:older|bigger|too\s+old|so\s+old)\b"
    r"|i(?:'m|\s+am)\s+(?:older|bigger)\s+now\b"
    r"|i'?m\s+growing\s+up\b"
    r"|(?:don'?t|do\s+not)\s+want\s+to\s+grow\s+up\b"
    r"|not\s+(?:a\s+)?(?:little\s+)?(?:kid|baby|child)\s+anymore)\b",
    re.IGNORECASE,
)

_GROWING_UP_PARENT_RE = re.compile(
    r"\b(?:mom(?:my)?|mum(?:my)?|mother|dad(?:dy)?|father|parents?)\b",
    re.IGNORECASE,
)

_GROWING_UP_HELPER_RE = re.compile(
    r"\b(?:helper|helpers|help(?:s|ing|ed)?\s+(?:you|santa|out\s+santa)"
    r"|tak(?:e|es|ing)\s+(?:it\s+)?over"
    r"|deliver(?:s|ing|ed)?\s+(?:the\s+|my\s+)?(?:presents?|gifts?|christmas|magic)"
    r"|santa'?s\s+(?:role|job|work|helper|helpers|magic|secret)"
    r"|do(?:es|ing)?\s+(?:your|santa'?s)\s+(?:job|work|role)"
    r"|pretend(?:s|ing)?\s+to\s+be\s+(?:santa|you)"
    r"|(?:is|are|be)\s+(?:my\s+|the\s+|your\s+)?(?:new\s+)?santa\b"
    r"|give\s+(?:me\s+)?(?:my\s+)?(?:presents?|gifts?)\s+for\s+(?:you|santa)"
    r"|(?:they|he|she)\s+(?:help|helps)\s+(?:you|santa))\b",
    re.IGNORECASE,
)

_MISS_YOU_RE = re.compile(
    r"\bmiss(?:es|ed|ing)?\s+(?:you|santa)\b",
    re.IGNORECASE,
)


def _is_growing_up_talk(text: str) -> bool:
    """True when a child talks about turning 11, growing older, missing Santa's
    visits, or Mom & Dad becoming Santa's helpers."""
    raw = text or ""
    low = raw.lower()
    if not low.strip():
        return False
    if _GROWING_UP_MISS_RE.search(low) or _GROWING_UP_AGE_RE.search(low):
        return True
    if _GROWING_UP_PARENT_RE.search(low) and _GROWING_UP_HELPER_RE.search(low):
        return True
    # "I miss you" only counts as growing-up talk when paired with a hint
    # about Santa's visits, age, or helpers.
    if _MISS_YOU_RE.search(low) and re.search(
        r"\b(?:11|eleven|older|bigger|visit|visits|coming|come|grow(?:ing)?|helper|helpers|parents?|mom|dad|birthday)\b",
        low,
    ):
        return True
    if re.search(r"\bgrow(?:ing)?\s+up\b", low):
        santa_talk = re.search(
            r"\b(?:santa|visit|present|gift|christmas|magic|believe|call|letter|chimney|miss)\b", low
        )
        dream_talk = bool(_DREAM_RE.search(raw)) or bool(
            re.search(
                r"\b(?:want|wish|hope|dream)\b[^.?!]{0,40}\b(?:be|become)\b[^.?!]{0,40}\bgrow\s+up\b",
                low,
            )
        )
        if santa_talk and not dream_talk:
            return True
    return False


def analyze_letter(text: str) -> dict:
    """Extract topics and personal details from a child's letter."""
    raw = text or ""
    low = raw.lower()
    info: dict = {"snippet": _first_sentence(raw)}

    # Gifts
    gifts: list[str] = []
    for pattern in _GIFT_PATTERNS:
        for match in re.finditer(pattern, raw, flags=re.IGNORECASE):
            candidate = _trim_toys(match.group(1))
            lower_candidate = candidate.lower()
            # Skip wishes about who you want to *be*, not things you want to get.
            if re.match(r"^(?:to\s+)?(?:be|become|go|see|visit|meet|have\s+a\s+(?:good|great|happy))\b", lower_candidate):
                continue
            if "when i grow up" in lower_candidate or "when i'm older" in lower_candidate:
                continue
            # Captured phrases must be things, not question words or verbs.
            if re.match(
                r"^(?:for|to|from|with|will|would|can|could|shall|should|do|does|did|is|are|was|were|please|if|when|what|who|how|why|where)\b",
                lower_candidate,
            ):
                continue
            if 2 <= len(candidate) <= 38 and lower_candidate not in _GIFT_STOPWORDS:
                if not any(lower_candidate == g.lower() for g in gifts):
                    gifts.append(candidate)
    for toy in KNOWN_TOYS:
        if re.search(r"\b" + re.escape(toy) + r"\b", low) and not any(
            toy in g.lower() or g.lower() in toy for g in gifts
        ):
            gifts.append(toy)
    # Prefer known toys when several things were captured; keep at most two.
    info["gifts"] = gifts[:2]

    # Dream / career
    info["dream"] = None
    match = _DREAM_RE.search(raw)
    if match:
        dream = re.sub(r"\s+", " ", match.group(1)).strip(" .,!?")
        dream = re.sub(r"\s+(?:when|because|so|and|one\s+day)$", "", dream, flags=re.I).strip()
        if 2 <= len(dream) <= 35 and dream.lower() not in {"good", "nice", "happy", "big", "older"}:
            info["dream"] = dream

    info["good_deeds"] = bool(_GOOD_DEED_RE.search(raw))
    info["regret"] = bool(_REGRET_RE.search(raw))
    info["school"] = bool(_SCHOOL_RE.search(raw))
    info["health"] = bool(_HEALTH_RE.search(raw))
    info["weather"] = bool(_WEATHER_RE.search(raw))
    info["thanks"] = bool(_THANKS_RE.search(raw))
    info["love"] = bool(_LOVE_RE.search(raw))
    info["cookies"] = bool(_COOKIE_RE.search(raw))
    info["growing_up"] = _is_growing_up_talk(raw)
    info["misses_santa"] = bool(_MISS_YOU_RE.search(raw))

    family = []
    for label, pattern in _FAMILY_MAP:
        if re.search(pattern, low) and label not in family:
            family.append(label)
    info["family"] = family[:3]

    questions = []
    for label, pattern in _QUESTION_MAP:
        if re.search(pattern, low) and label not in questions:
            questions.append(label)
    info["questions"] = questions

    # Age written inside the letter ("I am 7 years old")
    age_match = re.search(r"\bi(?:'m| am)\s+(\d{1,2})(?:\s+years?\s+old)?\b", low)
    info["age_in_text"] = age_match.group(1) if age_match else None
    return info


# ---------------------------------------------------------------------------
# Handwritten reply letters (English)
# ---------------------------------------------------------------------------

_QUESTION_ANSWERS = {
    "rudolph": [
        "And yes—Rudolph is doing wonderfully! His nose is glowing extra bright this year, and he read your letter twice.",
        "Rudolph says hello! His red nose is shining like a little lantern, and he is very proud to be your favorite reindeer.",
    ],
    "elves": [
        "The elves are busy little helpers! They are hammering, painting, and wrapping in the workshop, and they wave hello to you.",
        "The elves heard your letter and are making extra-special things in the workshop. You would love the sound of their tiny hammers—tap, tap, tap!",
    ],
    "sleigh": [
        "My sleigh is polished and ready, with shiny runners and a big red sack. The reindeer practiced flying all week to get ready for Christmas Eve.",
        "My sleigh is the fastest one in the sky! It jingles when the reindeer fly, and the stars light the way.",
    ],
    "north_pole": [
        "I live way up at the North Pole, where the snow sparkles like sugar and the Northern Lights dance across the sky.",
        "The North Pole is my home—a cozy little cottage next to the big red workshop, surrounded by snowmen and sparkling icicles.",
    ],
    "real": [
        "I am very real, even though you can't always see me! I see kind hearts, happy giggles, and children who try their best.",
        "Santa is real in the most wonderful way. I read every letter, check my list twice, and look after all the children of the world.",
    ],
    "age": [
        "How old am I? Oh my goodness, I am well past seventy now — older than all the Christmas trees in the world, and still a very jolly grandpa!",
        "I have been Santa for a long, long time, and I am a proud old grandpa in my seventies. The elves have to keep counting my birthdays on their fingers!",
    ],
    "mrs_claus": [
        "Mrs. Claus sends you a big hug! She has been baking gingerbread cookies and humming Christmas carols all week.",
        "Mrs. Claus smiled when I read her your letter. She is making a batch of her famous peppermint hot cocoa.",
    ],
    "cookies": [
        "Cookies and milk are a perfect treat for a busy Santa! And a carrot for Rudolph would make him very happy, too.",
        "Mmm—cookies! I love chocolate chip, gingerbread, and sugar cookies best of all. Don't forget a crunchy carrot for the reindeer!",
    ],
    "list": [
        "I keep a great big book with two lists, Naughty and Nice. I read it very carefully—and someone as thoughtful as you has lots of golden stars next to their name!",
        "The elves help me check the Naughty and Nice list twice. Every kind deed you do adds a bright star beside your name.",
    ],
    "how": [
        "How do I fly? With a sprinkle of Christmas magic, a team of strong reindeer, and a heart full of joy!",
        "My reindeer eat special magic oats on Christmas Eve—that is how we fly all around the world in one night!",
    ],
    "presents": [
        "My elves are working hard on the presents—the workshop is full of ribbon and glitter!",
        "The gift bag is almost ready, and I will do my very best to make your Christmas morning magical.",
    ],
    "letter_read": [
        "Yes, your letter arrived safely at the North Pole! Rudolph delivered it through the snow himself.",
        "I read every single word of your letter, and I even read it aloud to the elves!",
    ],
    "birthday": [
        "My birthday is on Christmas—but the best present I get is a big smile from children like you!",
        "I celebrate my birthday on Christmas Day with Mrs. Claus, the elves, and a very tall stack of pancakes!",
    ],
}


def _pick(rng: random.Random, options: list[str], avoid: str = "") -> str:
    filtered = [o for o in options if not (avoid and o[:30] in avoid)]
    pool = filtered or options
    return rng.choice(pool)


def build_letter_reply(child_name: str, age: str | None, letter_text: str, seed=None) -> str:
    """Compose a warm, personalised English letter from Santa (no API required)."""
    info = analyze_letter(letter_text)
    rng = random.Random(seed if seed is not None else f"{child_name}|{letter_text}")
    name = (child_name or "friend").strip()
    age_text = (str(age).strip() if age is not None else "") or (info.get("age_in_text") or "")

    paragraphs: list[str] = []

    # 1. Salutation
    paragraphs.append(rng.choice([f"Dear {name},", f"My dear {name},", f"Hello {name},", f"Dearest {name},"]))

    # 2. Opening
    opening = rng.choice([
        "It's Santa Claus here, writing to you from my cozy workshop at the North Pole! Your letter arrived safe and sound through the snow, and I read every single word.",
        "Ho ho ho, {name}! Santa Claus here! Your letter flew all the way to the North Pole on the winter wind, and it made my whole workshop smile.",
        "Merry almost-Christmas, {name}! It's Santa! I was sipping hot cocoa by the fire when your wonderful letter arrived at the North Pole Post Office.",
    ]).replace("{name}", name)
    if age_text and re.fullmatch(r"\d{1,2}", age_text):
        opening += f" And {age_text} years old—what a big kid you are growing up to be!"
    paragraphs.append(opening)

    # 3. Quote from the letter
    snippet = info.get("snippet", "")
    if len(snippet) >= 8:
        paragraphs.append(
            rng.choice([
                f'You wrote, “{snippet}.” Reading those words made my heart feel as warm as a mug of hot cocoa.',
                f'I especially loved this part of your letter: “{snippet}.” I have written it down in my big golden book.',
                f'“{snippet}.” Ho ho ho! I read that part to Mrs. Claus, and she smiled from ear to ear.',
            ])
        )

    # 4. Topic paragraphs
    topics: list[str] = []

    gifts = info.get("gifts", [])
    if gifts:
        gift_phrases = [_article(g) for g in gifts]
        if len(gift_phrases) == 1:
            gift_text = gift_phrases[0]
        else:
            gift_text = " and ".join(gift_phrases)
        topics.append(rng.choice([
            f"I saw your wish list and wrote {gift_text} in my golden book with my favorite candy-cane pen! The elves and I are working hard in the workshop to get everything ready for Christmas Eve.",
            f"{gift_text.capitalize()}—what a wonderful wish! I have put it at the top of my list, and the elves are already measuring, building, and wrapping with extra sparkle.",
            f"Your letter told me that {gift_text} would make you very happy. I have tucked that wish safely into my red sack of ideas, and the elves are busy making something extra special.",
        ]))

    dream = info.get("dream")
    if dream:
        topics.append(rng.choice([
            f"You told me that you want to be {_article(dream)} when you grow up—what a wonderful dream! Mrs. Claus smiled so big when she heard it. Keep learning, keep practicing, and one day your dream will come true.",
            f"{_article(dream).capitalize()}! Oh, what a splendid dream! I can already picture you doing your very best and making everyone proud. Keep being curious and brave.",
        ]))

    if info.get("growing_up"):
        topics.append(rng.choice([
            f"And now, my dear {name}, let me share a very special North Pole secret with you. When a child turns eleven and grows too big for Santa to visit in person, I ask their mom and dad to become my trusted North Pole helpers and carry the Christmas Eve deliveries for me — the magic never ends, it only changes hands. But hear this, kiddo: I never, ever forget you, my heart stays with you always, and I will always answer every letter you write to your old grandpa Santa.",
            f"What you told me about growing bigger and your mom and dad helping Santa made my old heart so warm. That is one of my favorite secrets of all: when a child turns eleven, Mom and Dad become my trusted North Pole helpers for the Christmas Eve magic, and they deliver it with all the love I have for you. Even then, Santa's heart is always right there with you, and I will always answer every letter you write to your old grandpa.",
            f"It makes me so proud to watch you growing up, and I have a special secret just for you. When a child turns eleven, Santa asks their mom and dad to be his trusted North Pole helpers and bring the Christmas magic for him — so the joy of Christmas is never far from your door. And remember: I am always with you, and I will always write back to you whenever you send me a letter.",
            f"I heard that you miss my visits, and oh my goodness, that touched my old heart. Here is the North Pole secret: when a child turns eleven, their mom and dad become my trusted helpers and carry the Christmas Eve magic in my place, but Santa never really leaves — my heart is with you always, and I will always answer your letters whenever you write.",
        ]))
    elif info.get("misses_santa"):
        topics.append(rng.choice([
            f"I read that you miss me, {name}, and oh my goodness, it made my old heart so warm. Please remember I am always close by — I read every letter you send, and I will always write back to you.",
            f"You said you miss me, {name}, and I want you to know I miss you too, every single day. I am never far away — write to me anytime, and I will always write back.",
        ]))

    if info.get("good_deeds"):
        topics.append(rng.choice([
            "It made me so proud to hear how kind and helpful you have been this year. Every time you help someone or do the right thing, a little star lights up over the North Pole—and the sky has been extra sparkly lately!",
            "Thank you for being such a kind, thoughtful child this year. Helping others is the best kind of magic, and my elves have noticed every single good deed.",
        ]))

    if info.get("regret"):
        topics.append(rng.choice([
            "Thank you for being honest about the times you were a little bit naughty. Everyone makes mistakes, and telling the truth is exactly what a truly good kid does. I know you will try even harder to be kind tomorrow.",
            "I read the part where you said you got in a little trouble, and I want you to know that nobody is perfect. What matters most is saying sorry and trying again—and you are already doing that!",
        ]))

    if info.get("school"):
        topics.append(rng.choice([
            "I loved hearing about your friends and your days at school. Being a good friend and trying your best in class makes you shine brighter than any Christmas tree!",
            "School days are full of adventures! Keep asking questions, sharing with your classmates, and being the kind friend that everyone is happy to see.",
        ]))

    for q in info.get("questions", [])[:2]:
        if q in _QUESTION_ANSWERS:
            topics.append(rng.choice(_QUESTION_ANSWERS[q]))

    family = info.get("family", [])
    if family:
        fam_text = ", ".join(family[:-1]) + (" and " if len(family) > 1 else "") + family[-1] if len(family) > 1 else family[0]
        topics.append(rng.choice([
            f"Give my warmest hugs to your {fam_text}! Family is the best present of all, and I am so glad they are right there with you.",
            f"I loved reading about your {fam_text}. Being kind to your family is the best gift you can give this Christmas.",
        ]))

    if info.get("health"):
        topics.append(rng.choice([
            "I hope you feel better very soon! Drink plenty of water, get lots of rest, and let your grown-ups give you extra cuddles.",
            "Get well soon, little one! Warm soup, cozy blankets, and lots of sleep will have you feeling better in no time.",
        ]))

    if info.get("weather"):
        topics.append(rng.choice([
            "I hear you have been enjoying the snow! Every snowflake that falls is a tiny bit of North Pole magic, sent just for you.",
            "Snow is my favorite! When the snowflakes fall, it means the North Pole is sending you a little winter hello.",
        ]))

    if info.get("cookies"):
        topics.append(rng.choice([
            "Cookies and milk are a perfect snack for a busy Santa! Don't forget to leave a carrot out for Rudolph—he says thank you in advance!",
            "Mmm, cookies! I can almost smell them from here. And Rudolph would love a crunchy carrot to munch on.",
        ]))

    if info.get("thanks") or info.get("love"):
        topics.append(rng.choice([
            "Thank you so much for your sweet words—they made my beard wiggle with joy! And remember, Santa loves you very, very much.",
            "Your kind words warmed my heart like a crackling fire. I love you too, and I am always cheering for you!",
        ]))

    if not topics:
        topics.append(rng.choice([
            "Your letter was so lovely that I read it out loud to the elves at breakfast. It is not every day such a thoughtful note finds its way to the North Pole!",
            "I loved hearing from you. Even a short letter can carry a lot of Christmas magic, and yours was full of it!",
        ]))

    # When the letter is short, add one extra sprinkle of Christmas cheer.
    if gifts and len(topics) < 4 and rng.random() < 0.7:
        topics.insert(1, rng.choice([
            "Remember, the best part of Christmas is sharing joy with others. A kind heart and a big smile are the most magical gifts of all!",
            "I will do my very best to make your Christmas morning special—so leave out the cookies, and get to bed nice and early!",
        ]))

    # Keep the letter a pleasant length (up to 6 topic paragraphs).
    paragraphs.extend(topics[:6])

    # 5. Closing + signature
    if info.get("growing_up"):
        paragraphs.append(rng.choice([
            f"Keep being kind, keep dreaming big, and never forget how loved you are. On Christmas Eve, your mom and dad carry my Christmas magic for me, but my love rides along with every gift and every hug.\n\nMerry Christmas, {name}!",
            f"Be good to your family, eat your veggies, get plenty of sleep, and keep that wonderful smile of yours shining. Your letters will always find me at the North Pole, and I will always answer them.\n\nMerry Christmas, {name}!",
        ]))
    else:
        paragraphs.append(rng.choice([
            f"Be good to your family, eat your veggies, get plenty of sleep, and keep that wonderful smile of yours shining. On Christmas Eve, I will check my list twice, load the sleigh, and follow the stars all the way to your roof.\n\nMerry Christmas, {name}!",
            f"Keep being kind, keep dreaming big, and never forget how loved you are. On Christmas Eve, listen closely—you might just hear sleigh bells jingling above your house!\n\nMerry Christmas, {name}!",
        ]))
    paragraphs.append("With love and a jingle of bells,\nSanta Claus 🎅\nNorth Pole Post Office")

    ps_options = [
        "P.S. Don't forget the cookies and milk—I will be very hungry after flying around the whole world! 🍪🥛",
        "P.S. Rudolph read your letter three times and his nose glowed extra bright! 🦌",
        "P.S. Brush your teeth and go to bed early on Christmas Eve, so I can visit while you are dreaming. ✨",
        "P.S. The elves say hello and want you to keep smiling! 🧝",
    ]
    if info.get("growing_up"):
        ps_options.append(
            "P.S. Never think you are too big for your old grandpa Santa—my reindeer and I still read every letter from children your age! 🎅"
        )
    paragraphs.append(rng.choice(ps_options))

    return "\n\n".join(paragraphs)


def _letter_system_prompt() -> str:
    return (
        f"{SANTA_PERSONA} "
        "You are writing a warm, magical handwritten reply letter to a child. "
        "Write in English only, in plain text (no markdown, no headings). "
        "Length: 220-320 words. Start with 'Dear <child's name>,'. "
        "Reference specific details from the child's letter (quote or mention them naturally). "
        "If the child asked for a gift, gently say it is written in your golden book and the elves are "
        "working hard to prepare it—never promise a specific gift with certainty. "
        "Include warm praise or gentle age-appropriate advice, a mention of Rudolph / the elves / the North Pole, "
        "and finish with a P.S. "
        f"{SANTA_GROWING_UP_GUIDANCE} "
        "End exactly with:\n"
        "With love,\nSanta Claus 🎅\nNorth Pole Post Office"
    )


def generate_letter_reply(letter: dict) -> str:
    """Generate Santa's handwritten reply (OpenAI when configured, else fallback)."""
    child_name = letter.get("child_name") or "friend"
    age = letter.get("age") or ""
    letter_text = letter.get("letter_text") or ""
    seed = letter.get("id")

    if openai_enabled():
        user_prompt = (
            f"Child's name: {child_name}\n"
            f"Child's age: {age or 'not given'}\n"
            f"Child's letter:\n\"\"\"\n{letter_text}\n\"\"\"\n\n"
            "Write Santa's handwritten reply letter now."
        )
        text = _openai_chat(
            [
                {"role": "system", "content": _letter_system_prompt()},
                {"role": "user", "content": user_prompt},
            ],
            max_tokens=700,
            temperature=0.85,
        )
        if text:
            return text

    return build_letter_reply(child_name, age, letter_text, seed=seed)
