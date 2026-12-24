"""Chat logins that a child can type.

A child signs in to the chat page (Open WebUI) with a short name and three
everyday words, all in small letters: ``maya@snflwr.local`` and
``tigercloudpiano``. No symbols or capitals, which are hard to find on a tablet.

Safe on a home network because Open WebUI allows 15 sign-in attempts per account
every 3 minutes. Guessing one password from ``WORDS`` would take years.
"""

import os
import re
import secrets
import unicodedata
from typing import Callable, Dict, Iterator, Optional, Tuple
from urllib.parse import urlsplit

from config import system_config

EMAIL_DOMAIN = "snflwr.local"

# What ``create`` in ``create_login`` answers when a sign-in name is in use.
NAME_TAKEN = "This sign-in name is already used."

# Short, easy to copy, and nothing that reads badly next to another word.
WORDS = tuple("""
acorn actor alarm album amber angel ankle apple april apron arch arrow atlas
attic autumn badge bagel baker bamboo banana banjo barn basil basket beach
beaver bench bike birch bird bison bloom blue board boat book boot bottle bowl
branch bread breeze brick bridge bright broom brush bubble bucket bugle bus
butter button cabin cactus cake camel camera camp canal candle canoe canyon
carpet carrot castle cave cedar chalk cheese cherry chess chirp cider circle
circus city clay clever clock cloud clover coast cobalt cocoa comet comic cookie
copper coral corner cotton cousin cozy crab crane crayon creek crown cube cup
daisy dance dawn deck delta desk diary dish donkey door dragon drum duck dune
eagle early earth easel echo eight elbow elf elm ember engine fable falcon farm
fast fern ferry fiddle field fig finch fish five flag flame flute fog forest
fork fossil fox frame friend frog frost fruit galaxy garden garlic gate gecko
gem giant ginger globe glove goat gold goose grape grass gravel green guitar
hammer happy harbor harp hat hawk hazel helmet heron hiking hippo honey hood
hoop hotel house hut igloo iguana indigo ink iris island ivory ivy jacket jaguar
jam jelly jigsaw jolly judge juice july jungle kayak kettle key kind king kite
kitten kiwi koala ladder lagoon lake lamp lark laugh lava leaf lemon lentil lily
lime lion lizard llama lobby locket lotus lucky lunar lunch magnet mango maple
marble march market meadow medal melon metal mint mirror mitten moose mosaic
moss motor mouse muffin mural museum music napkin nest noodle north note novel
oasis ocean olive onion opera orange orbit orchid otter oven owl oyster paddle
paint palace palm panda paper parade park parrot pasta path patio peach peanut
pearl pebble pencil pepper piano picnic pillow pilot pine planet plum pocket
poem polar pond pony poppy potato prism puddle puffin puppet puzzle quail quartz
queen quick quiet quilt rabbit radio radish raft rain ranch raven ribbon river
robin robot rocket roof rope rose ruby rug sail salad salmon sand sandal saturn
scarf school seven shadow shark sheep shelf shell shirt silver singer six sketch
sky sled sloth smile snail snow soap sofa solar south spark spoon spring square
squid stable stamp star statue stone stork storm story stream summer sun swan
table tulip teapot temple tennis tent ticket tiger timber toast tomato tower toy
trail train tree trophy tuba tunnel turkey turtle twelve twig valley velvet
violet violin wagon walnut walrus water whale wheat window winter wizard wolf
wonder wood yellow yoga zebra zigzag zipper
""".split())


def new_password() -> str:
    return "".join(secrets.choice(WORDS) for _ in range(3))


def sign_in_name(child_name: str) -> str:
    """The child's first name in plain small letters, as they learn to write it."""
    first = (child_name.split() or [""])[0]
    plain = unicodedata.normalize("NFKD", first).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z]", "", plain.lower())[:20] or "student"


def _candidate_names(child_name: str) -> Iterator[str]:
    name = sign_in_name(child_name)
    yield name
    for number in range(2, 6):
        yield f"{name}{number}"
    # A school can have dozens of the same name. Stop counting one by one.
    for _ in range(10):
        yield f"{name}{secrets.randbelow(9000) + 1000}"


def create_login(
    create: Callable[[str, str], Tuple[Optional[str], Optional[str]]],
    child_name: str,
) -> Tuple[Optional[str], str, str, Optional[str]]:
    """Make a chat account under the first free sign-in name.

    ``create(email, password)`` returns ``(user id, error)`` and must answer
    ``NAME_TAKEN`` instead of returning an account that was there before: that one
    belongs to another child. Returns ``(user id, email, password, error)``.
    """
    password = new_password()
    email = ""
    for name in _candidate_names(child_name):
        email = f"{name}@{EMAIL_DOMAIN}"
        user_id, error = create(email, password)
        if error != NAME_TAKEN:
            return user_id, email, password, error
    return None, email, password, NAME_TAKEN


def chat_addresses() -> Dict[str, Optional[str]]:
    """Where to open the chat page.

    A home install has two addresses: one for phones and tablets, which need a
    certificate, and a plain one that only works on the computer itself.
    """
    chat_url = system_config.OPEN_WEBUI_URL.rstrip("/")
    port = os.getenv("WEBUI_PORT")
    this_computer = None
    if port and urlsplit(chat_url).hostname not in ("localhost", "127.0.0.1"):
        this_computer = f"http://localhost:{port}"
    return {"chat_url": chat_url, "chat_url_this_computer": this_computer}
