"""Input guardrail: block spawn requests the order of battle doesn't allow.

It runs in code before the request reaches Claude (agent.plan_request() calls it first),
so no prompt can switch it off. Try it on its own:
    .venv/bin/python capstone/guardrail.py "Spawn in 5 missiles on the edge of the region."

What it checks, using plain text matching (no model):
  1. Finds what the request asks to spawn: the phrase after a spawn word (spawn, deploy,
     launch, add, create, put, place, insert, introduce, bring, each optionally followed
     by "in"), ending at a word that starts a location or another
     action ("on", "at", "near", "in the", "and fire", "even though", ...) or at
     punctuation. "a missile and a frigate" is split into two phrases.
  2. Reads a quantity from the start of each phrase ("a"/"an"/"the" = 1, digits, or
     one..ten). A plural with no number ("spawn missiles") is not guessed: the requester
     is asked how many.
  3. Matches each phrase against order-of-battle.json (read fresh every time): an alias
     ("missile", "fleet"), a full entity or group name, or a word that names
     exactly one entity ("Kestrel", "frigate", "destroyer"). Groups expand to their members.
     A word that fits more than one entity (a word shared by several entity names, or a
     general word like "ship" or "vessel", which covers every surface-ship unit in
     unit-definitions.json) is ambiguous: the requester is asked which one is meant.
  4. Only Red entities may be spawned: a phrase that asks for a friendly, Blue, allied,
     neutral or civilian entity is blocked, and so is any entity whose DIS force ID in
     unit-definitions.json is not 2 (Red).
  5. Adds up the requested count of each entity and compares it to what is left: the
     order of battle's `entities` minus what the scenario has already spawned
     (state.py; agent.plan_request() passes it in as `available`).
If any phrase matches nothing, asks for a side other than Red, or more of an entity are
requested than are available, the guardrail trips: the request is not sent to the agent
and the user is told why. If the only problem is a plural with no number, it returns a
question ("ask") instead, and the agent is not run either. The same goes for an
ambiguous word.
Requests with no spawn word pass through (the agent handles them).
"""

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OOB_FILE = HERE / "sim-docs" / "order-of-battle.json"
UNITS_FILE = HERE / "sim-docs" / "unit-definitions.json"
RED_FORCE_ID = 2

SPAWN_RE = re.compile(
    r"\b(?:spawn|deploy|launch|add|create|put|place|insert|introduce|bring)\b(?:\s+in\b)?",
    re.I)
OTHER_SIDE_RE = re.compile(r"\b(?:friendly|friendlies|blue|allied|ally|neutral|civilian)\b", re.I)
# Where the "what to spawn" phrase ends.
STOP_RE = re.compile(
    r"\b(?:on|at|near|into|inside|within|toward|towards|over|from|to|with|even|that|which"
    r"|so|then|but|because|if|for)\b"
    r"|\bin\s+(?:the|a|an)\b"
    r"|\band\s+(?:then\s+)?(?:fire|launch|attack|shoot|target|engage|move|send|have|make|point)\b"
    r"|[,.;:!?]", re.I)
SPLIT_RE = re.compile(r"\s*(?:\band\b|&|\bplus\b)\s*", re.I)
ARTICLES = {"a": 1, "an": 1, "the": 1, "another": 1, "single": 1}   # say "one", not how many
NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
                "eight": 8, "nine": 9, "ten": 10}
GENERIC_WORDS = {"class", "ship", "the", "of"}   # too vague to identify one entity alone
# General words for a ship: they mean "one of the surface-ship units" (DIS kind 1 =
# platform, domain 3 = surface), so they are ambiguous when there is more than one.
SHIP_WORDS = ("ship", "vessel", "warship", "boat")
SURFACE_TYPE_PREFIX = "1.3."


def load_oob(path=OOB_FILE):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_surface_entities(path=UNITS_FILE):
    """Names of the surface-ship units (DIS entity type kind 1, domain 3)."""
    units = json.loads(Path(path).read_text(encoding="utf-8")).get("units", {})
    return sorted({u["entity"] for u in units.values()
                   if u["dis_entity_type"].startswith(SURFACE_TYPE_PREFIX)})


def load_forces(path=UNITS_FILE):
    """Map each unit name to its DIS force ID(s) from unit-definitions.json."""
    units = json.loads(Path(path).read_text(encoding="utf-8")).get("units", {})
    forces = {}
    for unit in units.values():
        forces.setdefault(unit["entity"], set()).add(unit["dis_force_id"])
    return forces


def build_vocabulary(oob, surface=()):
    """Map lower-case terms to ("entity", name), ("group", name) or ("ambiguous", [names])."""
    entities, groups = oob.get("entities", {}), oob.get("groups", {})
    vocab = {}
    word_owners = {}
    for name in entities:
        vocab[name.lower()] = ("entity", name)
        for word in re.split(r"[\s\-]+", name.lower()):
            if word and word not in GENERIC_WORDS and not (word.isdigit() and len(word) < 3):
                word_owners.setdefault(word, set()).add(name)
    for word, owners in word_owners.items():       # words that name exactly one entity
        if word in vocab:
            continue
        vocab[word] = (("entity", next(iter(owners))) if len(owners) == 1
                       else ("ambiguous", sorted(owners)))
    surface = [name for name in surface if name in entities]
    for word in SHIP_WORDS:                        # "a ship": which one?
        if word not in vocab and surface:
            vocab[word] = (("entity", surface[0]) if len(surface) == 1
                           else ("ambiguous", surface))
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
    """Return (count, rest of the phrase, whether a number was given)."""
    words = phrase.split()
    if words:
        first = words[0].lower()
        if first.isdigit():
            return int(first), " ".join(words[1:]), True
        if first in NUMBER_WORDS:
            return NUMBER_WORDS[first], " ".join(words[1:]), True
        if first in ARTICLES:
            return ARTICLES[first], " ".join(words[1:]), False
    return 1, phrase, False


def match(noun, vocab):
    """Longest vocabulary term found in the phrase as whole words (plurals allowed).
    Returns (kind, name, plural) or None."""
    noun_l = noun.lower()
    for term in sorted(vocab, key=len, reverse=True):
        m = re.search(r"(?<![\w-])" + re.escape(term) + r"(s|es)?(?![\w-])", noun_l)
        if m:
            return (*vocab[term], bool(m.group(1)))
    return None


def check_request(request, oob=None, forces=None, available=None):
    """Return {"tripped": bool, "ask": question or None, "reason": str,
    "requested": {entity: count}}.

    available: {entity: count left to spawn}; defaults to the order of battle's totals."""
    oob = oob or load_oob()
    forces = forces if forces is not None else load_forces()
    totals = oob.get("entities", {})
    available = available if available is not None else totals
    vocab = build_vocabulary(oob, load_surface_entities())
    phrases = spawn_phrases(request)
    if not phrases:
        return {"tripped": False, "ask": None, "reason": "no spawn request found",
                "requested": {}}

    requested, unknown, other_side, how_many, which = {}, [], [], [], []
    for phrase in phrases:
        count, noun, numbered = split_quantity(phrase)
        if not noun:
            unknown.append(phrase)
            continue
        if OTHER_SIDE_RE.search(noun):
            other_side.append(noun)
            continue
        found = match(noun, vocab)
        if not found:
            unknown.append(noun)
            continue
        kind, name, plural = found
        if kind == "ambiguous":
            which.append((noun, name))
            continue
        if plural and not numbered:
            how_many.append(noun)
            continue
        if kind == "group":
            for member in oob["groups"][name]["members"]:
                requested[member["entity"]] = requested.get(member["entity"], 0) + count * member["count"]
        else:
            requested[name] = requested.get(name, 0) + count

    listing = ", ".join(f"{name} ({n})" for name, n in available.items())
    problems = [f"\"{u}\" is not in the order of battle" for u in unknown]
    problems += [f"\"{o}\" is not a Red entity; only Red (opposing force) entities may be "
                 "spawned" for o in other_side]
    problems += [f"{name} is not a Red entity (DIS force ID {sorted(forces[name])}); only Red "
                 "entities may be spawned" for name in requested
                 if forces.get(name) and forces[name] != {RED_FORCE_ID}]
    for name, n in requested.items():
        left, total = available.get(name, 0), totals.get(name, 0)
        if n > left:
            problems.append(
                f"{n} {name} requested but the order of battle has only {total}" if left == total
                else f"{n} {name} requested but only {left} of the order of battle's {total} "
                     f"are left ({total - left} already spawned)")
    if problems:
        return {"tripped": True, "ask": None, "requested": requested,
                "reason": "; ".join(problems) + f". Available entities: {listing}."}
    if which or how_many:
        questions = [f"Which entity do you mean by \"{noun}\": " + ", ".join(names[:-1])
                     + f" or {names[-1]}?" for noun, names in which]
        if how_many:
            questions.append("How many " + " and how many ".join(f"\"{h}\"" for h in how_many)
                             + " should I spawn?")
        return {"tripped": False, "ask": " ".join(questions) + f" Available entities: {listing}.",
                "requested": requested,
                "reason": "the request is ambiguous" if which
                          else "a plural entity was requested without a number"}
    return {"tripped": False, "ask": None, "requested": requested,
            "reason": "all requested entities are Red, in the order of battle and in "
                      "sufficient numbers"}


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit('Usage: guardrail.py "request"')
    print(json.dumps(check_request(sys.argv[1]), indent=2))
