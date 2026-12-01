"""Input guardrail: block spawn requests for entities the order of battle doesn't have.

It runs in code before the request reaches Claude (agent.plan_request() calls it first),
so no prompt can switch it off. Try it on its own:
    .venv/bin/python week-06/guardrail.py "Spawn in 5 missiles on the edge of the region."

What it checks, using plain text matching (no model):
  1. Finds what the request asks to spawn: the phrase after a spawn word (spawn, spawn
     in, deploy, launch, add, create), ending at a word that starts a location or another
     action ("on", "at", "near", "in the", "and fire", "even though", ...) or at
     punctuation. "a missile and a Boeing 737" is split into two phrases.
  2. Reads a quantity from the start of each phrase ("a"/"an"/"the" = 1, digits, or
     one..ten); a bare plural counts as 1.
  3. Matches each phrase against order-of-battle.json (read fresh every time): an alias
     ("missile", "Boeing 737", "fleet"), a full entity or group name, or a word that names
     exactly one entity ("Kestrel", "frigate", "destroyer"). Groups expand to their members.
  4. Adds up the requested count of each entity and compares it to `entities`.
If any phrase matches nothing, or more of an entity are requested than are available,
the guardrail trips: the request is not sent to the agent and the user is told why.
Requests with no spawn word pass through (the agent handles them).
"""

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OOB_FILE = HERE / "sim-docs" / "order-of-battle.json"

SPAWN_RE = re.compile(r"\b(?:spawn|deploy|launch|add|create)\b(?:\s+in\b)?", re.I)
# Where the "what to spawn" phrase ends.
STOP_RE = re.compile(
    r"\b(?:on|at|near|into|inside|within|toward|towards|over|from|to|with|even|that|which"
    r"|so|then|but|because|if|for)\b"
    r"|\bin\s+(?:the|a|an)\b"
    r"|\band\s+(?:then\s+)?(?:fire|launch|attack|shoot|target|engage|move|send|have|make|point)\b"
    r"|[,.;:!?]", re.I)
SPLIT_RE = re.compile(r"\s*(?:\band\b|&|\bplus\b)\s*", re.I)
QUANTITY_WORDS = {"a": 1, "an": 1, "the": 1, "another": 1, "single": 1, "one": 1, "two": 2,
                  "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
                  "nine": 9, "ten": 10}
GENERIC_WORDS = {"class", "ship", "the", "of"}   # too vague to identify one entity alone


def load_oob(path=OOB_FILE):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def build_vocabulary(oob):
    """Map lower-case terms to ("entity", name) or ("group", name)."""
    entities, groups = oob.get("entities", {}), oob.get("groups", {})
    vocab = {}
    word_owners = {}
    for name in entities:
        vocab[name.lower()] = ("entity", name)
        for word in re.split(r"[\s\-]+", name.lower()):
            if word and word not in GENERIC_WORDS and not (word.isdigit() and len(word) < 3):
                word_owners.setdefault(word, set()).add(name)
    for word, owners in word_owners.items():       # words that name exactly one entity
        if len(owners) == 1 and word not in vocab:
            vocab[word] = ("entity", next(iter(owners)))
    for name in groups:
        vocab[name.lower()] = ("group", name)
    for alias, target in oob.get("aliases", {}).items():
        kind = "group" if target in groups else "entity"
        vocab[alias.lower()] = (kind, target)
    return vocab


def spawn_phrases(request):
    """Return the phrases (original wording) naming what the request asks to spawn."""
    phrases = []
    for verb in SPAWN_RE.finditer(request):
        rest = request[verb.end():]
        stop = STOP_RE.search(rest)
        chunk = rest[:stop.start()] if stop else rest
        phrases += [p.strip() for p in SPLIT_RE.split(chunk) if p.strip()]
    return phrases


def split_quantity(phrase):
    words = phrase.split()
    if words:
        first = words[0].lower()
        if first.isdigit():
            return int(first), " ".join(words[1:])
        if first in QUANTITY_WORDS:
            return QUANTITY_WORDS[first], " ".join(words[1:])
    return 1, phrase


def match(noun, vocab):
    """Longest vocabulary term found in the phrase as whole words (plurals allowed)."""
    noun_l = noun.lower()
    for term in sorted(vocab, key=len, reverse=True):
        if re.search(r"(?<![\w-])" + re.escape(term) + r"(?:s|es)?(?![\w-])", noun_l):
            return vocab[term]
    return None


def check_request(request, oob=None):
    """Return {"tripped": bool, "reason": str, "requested": {entity: count}}."""
    oob = oob or load_oob()
    available = oob.get("entities", {})
    vocab = build_vocabulary(oob)
    phrases = spawn_phrases(request)
    if not phrases:
        return {"tripped": False, "reason": "no spawn request found", "requested": {}}

    requested, unknown = {}, []
    for phrase in phrases:
        count, noun = split_quantity(phrase)
        if not noun:
            unknown.append(phrase)
            continue
        found = match(noun, vocab)
        if not found:
            unknown.append(noun)
            continue
        kind, name = found
        if kind == "group":
            for member in oob["groups"][name]["members"]:
                requested[member["entity"]] = requested.get(member["entity"], 0) + count * member["count"]
        else:
            requested[name] = requested.get(name, 0) + count

    listing = ", ".join(f"{name} ({n})" for name, n in available.items())
    problems = [f"\"{u}\" is not in the order of battle" for u in unknown]
    problems += [f"{n} {name} requested but the order of battle has only {available.get(name, 0)}"
                 for name, n in requested.items() if n > available.get(name, 0)]
    if problems:
        return {"tripped": True, "requested": requested,
                "reason": "; ".join(problems) + f". Available entities: {listing}."}
    return {"tripped": False, "requested": requested,
            "reason": "all requested entities are in the order of battle in sufficient numbers"}


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit('Usage: guardrail.py "request"')
    print(json.dumps(check_request(sys.argv[1]), indent=2))
