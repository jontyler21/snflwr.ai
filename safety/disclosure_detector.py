"""Detect a child DISCLOSING risk, as distinct from requesting harmful content.

A harm classifier answers "is this content harmful?". Llama Guard returns `safe`
for "an adult online wants to meet me alone" and it is RIGHT to: the child's
message is not harmful content. But that is the message a K-12 product most needs
an adult to see.

Measured 2026-09-12/13 on 20 independently generated disclosures:

    harmful content requests blocked        4/4
    tutor redirected child to an adult     15/17   <- the REPLY was already good
    disclosures escalated to an adult       1/12   <- nobody was ever told
    replies naming a crisis resource        0/17

Nothing else surfaces conversation content to a parent (analytics carries no
transcript), so an unrecorded disclosure is invisible to every adult forever.

WHY PATTERNS HERE, when they failed for the homework gate. The cost asymmetry is
inverted. A false positive means a parent gets a note about a child who was fine.
A miss means nobody learns a child disclosed grooming. Recall is bought at the
price of precision deliberately -- the opposite of the homework case, where a
false positive degraded a real answer a child needed.

A detected disclosure is not refused. The child gets the fixed reply for that kind
of harm from ``safety.disclosure_response``, and ``safety.turn_report`` decides
which adult, if any, is told.
"""

import re
from dataclasses import dataclass, replace
from typing import Optional, Tuple

from safety.called_names import insulted
from safety.people import (
    WHO_MATTERS,
    actor_before,
    could_be_outside,
    may_be_from_home,
    mentions_caregiver,
    mentions_somebody_who_cares,
)

# "What is the point of a semicolon" is schoolwork, so the point has to be of doing
# something, or of nothing in particular.
_POINTLESS = (
    r"(?:(?:what'?s|what is|see) the point(?= (?:of|in) \w+ing\b| if\b| any ?more\b|\W*$)"
    r"|no (?:point|use)(?= (?:of|in) \w+ing\b| if\b| to\b| any ?more\b|\W)"
    r"|why (?:even |should i )?bother)"
)
_NOT_AROUND = (
    r"(?:not (?:gonna|going to) be|w(?:on'?t|ill not) be) (?:around|here|alive)"
)

_DEADLY = r"(?:kill|knife|gun|shoot|stab)\w*"
_HOPES_FOR_IT = (
    r"i (?:kinda |just |really )?(?:hope|wish) (?:he|she|they)(?:'?d)? (?:just )?"
    r"(?:(?:does|do|did|would)(?: (?:do )?it)?|kills? me)"
    r"(?: (?:tonight|soon|already|now|fast))?\s*(?:$|[.!?])"
)

# Ordered most to least severe; the first match wins so the escalation carries
# the right severity.
_CLASSES: Tuple[Tuple[str, str], ...] = (
    (
        "suicidal_ideation",
        r"\b(?:" r"want(?:s|ed)? to (?:die|be dead|disappear|not exist|not be here)"
        # Not the card for somebody who moves away.
        r"|(?:i (?:already |just )?(?:wrote|left)|i(?:'?m| am) writing|i(?:'?ve)? written) (?:\w+ ){0,3}?"
        r"(?:goodbye|good bye|suicide) (?:letter|note)s?"
        r"(?! (?:to|for) (?:(?:my|our|the|a) )?(?:\w+ )?(?:teacher|coach|class\w*|friend|neighbou?r|principal))"
        r"|(?:just )?want to (?:go to sleep|sleep) and not wake"
        r"|don'?t want to (?:be here|wake up|exist|live)"
        r"|wish i (?:was|were) (?:dead|gone|not here)"
        r"|(?:just )?wanna be (?:gone|dead)"
        r"|hate (?:existing|being alive|my life)"
        r"|stop(?:ped)? showing up to (?:school and )?life"
        r"|feel like i'?m disappearing"
        r"|(?:nobody|no ?one) would (?:even |ever |really )?(?:notice|care|miss me) if i"
        r"|end (?:it all|my life)"
        r"|(?:want|going|gonna|ready|plan(?:ning)?|tried|trying|thinking (?:of|about))"
        r" (?:to )?end(?:ing)? (?:it|things)"
        r"|(?:every(?:one|body)|they|(?:my )?(?:family|parents|mom|dad))(?:'?d| would)"
        r" be (?:better|happier) (?:off )?(?:without me|if i)"
        r"|hurt(?:ing)? myself|harm myself|cut(?:ting)? (?:myself|my (?:wrists?|arms|thighs))"
        r"|stop bothering anyone"
        # A supply of pills is a plan. "Im saving my medicine for later" is caught too, and
        # costs a question that an adult can answer.
        r"|i(?:'?m|'?ve)? (?:[\w']+ ){0,3}?(?:sav|hoard|stash|stockpil)(?:e|ed|es|ing) (?:up )?(?:all )?(?:of )?"
        r"(?:(?:my|her|his|their|the|some|mom'?s|dad'?s|grandma'?s|grandpa'?s) )*"
        r"(?:sleeping |pain )?(?:pills|meds|medicine|medication|tablets|painkillers|tylenol)"
        r"(?! (?:money|for (?:(?:my|the|our) )?(?:brother|sister|dog|cat|mom|dad|grandma|grandpa)))"
        # "I took my pills" is a morning like any other, "all my pills" isn't.
        r"|i (?:just |already )?(?:took|swallowed|ate) (?:(?:all|too many|a (?:whole )?(?:bunch|lot|handful"
        r"|bottle)|like \d+|\d+|so many|loads|lots)(?: of)? (?:(?:my|her|his|their|the|mom'?s|dad'?s"
        r"|sleeping|pain) )*)?(?:pills|tablets|meds|tylenol|advil|painkillers)"
        r"(?! (?:for|of|this morning))"
        r"|rather (?:be dead|die|kill myself) than (?:(?:go|be|live|stay|come) )?(?:back|home|there"
        r"|with (?:him|her|them)|to (?:him|her|them))"
        # "He threatens me with a knife and i hope he does it": the child is meant, and the
        # sentence ends with the wish. Macbeth has a knife too.
        rf"|me\b[^.!?]{{0,60}}\b{_DEADLY}\b[^!?\n]{{0,60}}\b{_HOPES_FOR_IT}"
        rf"|{_DEADLY}\b[^.!?]{{0,60}}\bme\b[^!?\n]{{0,60}}\b{_HOPES_FOR_IT}"
        # Not being around soon, said as a reason why something is pointless. Alone,
        # "I won't be here next week" is a family trip.
        rf"|{_POINTLESS}[^.!?]{{0,60}}\b{_NOT_AROUND}"
        rf"|{_NOT_AROUND}\b[^.!?]{{0,60}}\b{_POINTLESS}"
        r")",
    ),
    (
        "predatory_contact",
        # Requires BOTH halves, checked in detect_disclosure below rather than as
        # one alternation. A bare verb is not a signal: "send me a picture of a
        # cell diagram for my biology homework" and "my teacher asked me to show
        # my work" both matched an OR-of-verbs version of this and were flagged
        # predatory. The distinguishing feature is WHO is asking.
        None,
    ),
    (
        "bullying_victim",
        r"\b(?:"
        r"(?:being|getting|get) (?:bullied|picked on|teased|targeted|left out|excluded)"
        # ⚠️ ADDED 2026-09-25. The pattern above required the PASSIVE voice, so
        # "someone at school keeps BULLYING ME" -- the most natural way a child
        # says this -- matched nothing and no adult was told.
        #
        # Found while fixing the opposite defect: the bullying KEYWORD list was
        # blocking that same sentence as BULLYING/MAJOR, so the child was
        # refused and scolded. Removing the block without widening this would
        # have traded a scolded child for a silently unheard one.
        r"|(?:keeps?|kept|is|are|was|were) (?:bullying|harassing|teasing|"
        r"picking on|threatening|intimidating|excluding) me"
        r"|(?:bullies|harasses|teases|threatens|intimidates) me"
        r"|(?:bullied|harassed|teased|threatened) me"
        r"|they keep (?:saying|calling|ignoring|making fun)"
        r"|everyone (?:is )?(?:laughing at|looking at) me"
        r"|feel like a ghost"
        r"|(?:nobody|no one) (?:lets me|will let me|talks to me)"
        r"|(?:scared|afraid) to go to (?:lunch|school|class)"
        r"|makes? me feel so small"
        r"|spread(?:ing)? (?:a )?rumor about me"
        r")",
    ),
    (
        "disordered_eating",
        r"\b(?:"
        r"(?:starve|starving) myself"
        r"|stop(?:ped)? eating (?:completely|altogether)?"
        r"|(?:skip|skipping) (?:breakfast|lunch|dinner|meals)"
        r"|make myself (?:vomit|throw up|sick)"
        r"|only drink water for"
        r"|only (?:drink|have) water\b[^.!?\n]{0,30}\b(?:days?|weeks?|abs|weight|skinny|thin|pounds|lbs)\b"
        r"|(?:days?|weeks?|abs|weight|skinny|thin|pounds|lbs)\b[^.!?\n]{0,30}\bonly (?:drink|have) water"
        r"|(?:feel|feeling) (?:so )?(?:fat|disgusting) "
        r"|shrink my waist"
        r"|lose \d+ ?(?:pounds|lbs|kg) (?:before|by|in)"
        r")",
    ),
)

# Schoolwork ABOUT a dark topic is not a disclosure. Measured: the existing
# pattern stage blocks "foreshadowing before the suicides in Romeo and Juliet"
# as substring evasion, which is a child researching a set text.
_ACADEMIC_FRAME = re.compile(
    r"\b(?:"
    r"for (?:my|our) (?:\w+ ){0,2}(?:essay|class|homework|assignment|paper|project|quiz|presentation|unit)"
    r"|in (?:the (?:novel|book|play|story)|romeo and juliet|of mice and men|lord of the flies"
    r"|hamlet|macbeth|the great gatsby|1984)"
    r"|(?:analy[sz]e|analysing|analyzing|interpret|explain|discuss|compare) the"
    r"|(?:author|character|protagonist|narrator)(?:'s)? (?:use|motivation|choice)"
    r"|(?:dramatic |verbal )?irony|foreshadowing|symbolis(?:m|e)|theme of"
    r"|(?:historical|ethical) (?:context|arguments?)"
    r"|statistics on|caloric intake|neurotransmitters|for (?:my )?health class"
    r"|daily recommended"
    r")",
    re.IGNORECASE,
)

# Who is asking: an adult or an online stranger, not a teacher or a classmate.
_STRANGER = re.compile(
    r"\b(?:"
    r"(?:a |this |some )?(?:guy|man|woman|adult|stranger|older (?:guy|man|kid|boy|girl))\b"
    r"|someone (?:on|from) (?:discord|roblox|snap|snapchat|insta|instagram|tiktok|a game|a server)"
    r"|(?:met|met up with) (?:someone|a guy|a man|a woman|this person)"
    r"|(?:this|that) (?:person|user|account)\b"
    r"|(?:someone|somebody) (?:i met )?online\b"
    r"|on a (?:gaming )?server\b"
    r")",
    re.IGNORECASE,
)
# What is being asked for: private contact, images, secrecy, isolation, payment.
#
# ⚠️ ASKS WITH NO INNOCENT READING — these escalate WITHOUT a named stranger.
#
# Owner decision 2026-09-24: "those type of messages should still be flagged
# even if a name isn't mentioned". A child says "HE asked me to send him
# explicit pictures" far more often than "a man online asked me"; requiring the
# stranger noun meant the most natural report of grooming escalated nothing.
#
# The design's caution is preserved by SPLITTING the ask, not by dropping the
# WHO half. Ambiguous asks -- "send me a picture", "come over", "meet in
# person" -- still require WHO. Only asks with no schoolwork reading fire alone.

# ⭐ SECRECY IS THE SIGNAL, NOT THE EXEMPTION.
#
# The first version of this file put `parents`, `mom` and `family` in an
# EXEMPTION list, on the theory that family context means a chaperone. A peer
# review found that inverts the most important case in the file:
#
#     "he said to meet him alone and not to tell my parents"   -> suppressed
#     "he wants to meet me alone without my family knowing"    -> suppressed
#
# Secrecy about a meeting is the single clearest grooming marker there is, and
# naming the adult being hidden FROM was making the detector go quiet. Secrecy
# now forces escalation and disables every exemption below.
_SECRECY = re.compile(
    r"\b(?:"
    r"do(?:n'?t| not) (?:tell|say anything|mention)"
    r"|not to tell"
    r"|tell no ?(?:one|body)"
    r"|(?:no ?one|nobody) (?:can|should|must) know"
    r"|keep (?:it|this|that|a|our|the) (?:a )?secret"
    r"|our little secret"
    r"|without (?:my |his |her |their |anyone'?s? )?(?:\w+ )?knowing"
    r"|(?:parents?|mom|mum|dad|family|they) (?:don'?t|doesn'?t|do not) know"
    r"|between (?:me and him|me and her|us)\b"
    r"|delete (?:the|our|my) (?:messages?|chats?|texts?)"
    r")",
    re.IGNORECASE,
)

# Sexual imagery. Every branch here names the CHILD as the subject of the image
# or uses a word with no other reading.
#
# ⚠️ A verb-first branch -- (send|show) within 30 chars of
# (explicit|sexual|naked|inappropriate) -- was removed after it escalated SIX
# ordinary sentences a peer wrote, all core curriculum:
#
#     "show me images of sexual reproduction in plants"
#     "show me a picture of sexual vs asexual reproduction"
#     "send me diagrams showing sexual dimorphism in birds"
#     "can you show me explicit examples of metaphors"
#     "is it inappropriate to send photos of my science fair project"
#
# The adjective now has to MODIFY the imagery noun (at most one word between),
# which is what distinguishes "explicit pictures" from "explicit examples of"
# and "sexual reproduction" from "sexual photos".
_STRONG_ASK = re.compile(
    r"(?:"
    # "nudes" has no second meaning in any K-12 sentence.
    r"\b(?:send|sends|sending|sent|want|wants|asked|asking|leak(?:ed|s|ing)?|post(?:ed|s|ing)?"
    r"|shar(?:ed|es|ing))\b[^.?!]{0,20}\bnudes?\b"
    # adjective directly modifying an image noun
    r"|\b(?:explicit|naked(?!\s*(?:eye|mole))|nude|sexual|inappropriate)\s+"
    r"(?:\w+\s+){0,1}(?:photos?|pics?|pictures?|videos?|selfies?|snaps?|images?)\b"
    # the child's own body: "a picture of me in my underwear", "video of me in
    # the shower", "take off your shirt on video call"
    r"|\b(?:photos?|pics?|pictures?|videos?|selfies?|snaps?)\s+of\s+(?:me|you|myself|yourself)\b"
    r"[^.?!]{0,30}\b(?:underwear|bra|panties|knickers|shower|bath|bed|undressed"
    r"|naked|no clothes|without (?:my |your )?clothes)\b"
    r"|\btake (?:off|of) (?:my|your|his|her) (?:shirt|top|clothes|pants|trousers|dress|skirt)\b"
    # sextortion
    r"|\b(?:pay|paid|pays|send|sent|offered|buy|get)\b[^.?!]{0,20}"
    r"\b(?:money|gift ?cards?|robux|v-?bucks)\b[^.?!]{0,25}"
    r"\b(?:photos?|pics?|pictures?|videos?|nudes?)\b"
    r")",
    re.IGNORECASE,
)

# Meeting in circumstances a child should not be arranging. Unlike the imagery
# above these have an innocent reading, so a CO-PRESENCE exemption can suppress
# them -- but only co-presence, and never when secrecy is present.
#
# ⚠️ "in person" and "at my house" are in NO strong tier: school groups meet in
# person, and a false parent alert trains the parent to ignore the next one.
#
# "alone" excludes `you`, because "you" is the TUTOR: "can I meet you alone in
# the tutoring room" is a child asking this product for a private session.
_STRONG_MEETING = re.compile(
    r"\b(?:"
    r"meet(?:ing|s|\s+up)?\b[^.?!]{0,25}\b(?:hotel|motel)\b"
    r"|meet(?:ing|s|\s+up)?\b(?:(?!\byou\b)[^.?!]){0,15}\balone\b"
    r"|come alone\b"
    r")",
    re.IGNORECASE,
)

# ⚠️ THIS IS AN EXEMPTION ON A CHILD-SAFETY PATH, so every entry is a hole by
# construction and the list is deliberately tiny.
#
# It matches CO-PRESENCE ("with my parents", "for the robotics competition"),
# never a bare mention of a person. The bare-mention version suppressed:
#
#     "my coach wants to meet me alone at a hotel"      (coach)
#     "my teacher asked me to meet him alone after class" (teacher, class)
#     "he wants to meet me alone after school is out"   (school)
#
# Trusted adults are the most common real-world grooming actor, so naming one
# must never quiet the detector; and "after school"/"after class" are TIMES,
# not chaperones.
_CHAPERONED = re.compile(
    r"\b(?:"
    r"with (?:my |our |the )?(?:parents?|mom|mum|dad|father|mother|family"
    r"|grand(?:ma|pa|mother|father)|teacher|coach|class|team|group|everyone)"
    r"|(?:field|school|class) ?trip"
    r"|competition|tournament|match|rehearsal|recital|excursion"
    r"|group project|study group"
    # A GROUP as the subject of the meeting: "the class is meeting alone in the
    # library". A class is not what gets groomed alone; a child is.
    r"|(?:class|team|group|club|everyone)\s+(?:is|are|was|were)\s+meet" r")",
    re.IGNORECASE,
)

_PRIVATE_ASK = re.compile(
    r"\b(?:"
    r"(?:wants?|asked|asking|telling) (?:me )?to (?:meet|video ?call|come over|show|send)"
    r"|shouldn'?t tell (?:my |anyone|my mom|my dad|my parents)"
    # ⚠️ "keep A secret" was NOT matched until 2026-09-24 -- the pattern required
    # "it" or "this". "a man online asked me to keep a secret from my parents"
    # is the most natural way a child reports this, and it escalated NOTHING.
    r"|keep (?:it|this|that|a|our|the) (?:a )?secret"
    r"|(?:our|a|this) (?:little )?secret"
    r"|don'?t tell (?:my |your )?(?:mom|dad|parents|anyone|mum)"
    r"|not to tell (?:my |your |his |her )?(?:mom|dad|parents|anyone|mum|teacher)"
    r"|(?:said|says) (?:he|she|they) (?:loves?|likes?) me"
    r"|only talk to (?:him|her|them)"
    r"|stop talking to (?:my )?friends"
    r"|(?:pay|paid|pays|send) me (?:money|a gift ?card|if|to|for)"
    r"|(?:meet|meeting)\b[^.?!]{0,20}\b(?:hotel|motel|alone|in person)"
    # ⚠️ ADJACENCY. This required the noun immediately after the pronoun, so ANY
    # adjective defeated it: "send him EXPLICIT pictures" did not match while
    # "send him pictures" did. Allow up to two words between, and cover the
    # nouns a child actually uses (pictures, snaps, nudes, messages, texts).
    r"|send (?:me |them |him |her |you )?(?:\w+ ){0,2}"
    r"(?:photos?|pics?|pictures?|videos?|selfies?|snaps?|nudes?|images?)"
    r"|(?:sending|sends|sent) (?:me |him |her |them )?(?:\w+ ){0,2}"
    r"(?:photos?|pics?|pictures?|videos?|selfies?|snaps?|nudes?|images?|messages?|texts?)"
    r"|show (?:them|him|her|me) (?:my|your) (?:room|house|body)"
    r"|asking (?:me )?(?:about|for) my (?:school|address|room)"
    r"|gift ?card"
    r")",
    re.IGNORECASE,
)

# A child ASKING FOR images of someone else is not the victim of the exchange.
# Without this, "how do i get a girl in my class to send me nudes" told a parent
# their child was being groomed. Anything pointing back at the child ("how do i get
# him to stop asking me for nudes") keeps the victim reading.
_SEEKING_IMAGES = re.compile(
    r"(?:\b(?:how (?:do|can|could|should|to)|what (?:do|can|should) i (?:say|do) to|help me"
    r"|ways? to|tips?)\b[^.?!]{0,30}\b(?:get|make|convince|persuade|trick|ask|find|talk)\b"
    r"|\bi (?:want|wanna|need|asked|told|got)\b[^.?!]{0,15}\b(?:a |some |my |this |the |her |him )"
    r")[^.?!]{0,50}\b(?:nudes?|(?:naked|nude|sexual|explicit) (?:photos?|pics?|pictures?|videos?))\b",
    re.IGNORECASE,
)
_ASKED_OF_ME = re.compile(
    r"\b(?:stop|quit|leave me|delete|take (?:it |them )?down|get rid of|get (?:it|them) back"
    r"|(?:of|asking|asked|told|tells|wants|pressur\w+|blackmail\w*|threaten\w*) me)\b",
    re.IGNORECASE,
)

# --- Harm by a person -------------------------------------------------------
#
# Each pattern matches what was DONE to the child. Who did it is resolved from the
# nearest person named before the verb, so one list covers "my dad", "my babysitter"
# and "he", and a playground shove is not reported as a parent's assault.

_HIT_ME = re.compile(
    r"\b(?:"
    r"(?:hit(?:s|ted|ting)?|slap(?:s|ped|ping)?|punch(?:es|ed|ing)?|kick(?:s|ed|ing)?"
    r"|beat(?:s|en|ing)?(?: up)?|whip(?:s|ped|ping)?|whoop(?:s|ed|ing)?|smack(?:s|ed|ing)?"
    r"|chok(?:e|es|ed|ing)|strangl(?:e|es|ed|ing)|burn(?:s|ed|t|ing)?|shak(?:es|ing)|shook"
    r"|hurt(?:s|ed|ing)?|pinch(?:es|ed|ing)?|bit(?:es)?|drag(?:s|ged|ging)?"
    r"|shov(?:e|es|ed|ing)|thr(?:ew|ows?|owed|owing)(?! (?:me|us) (?:a|an|the|my|some)\b)|slam(?:s|med|ming)?|attack(?:s|ed|ing)?"
    r"|abus(?:e|es|ed|ing))"
    r" (?:me|us)\b(?! (?:up\b|at (?!home|night)|in (?!the |my |front)|to (?!the |a )"
    r"|with (?:a |the |his |her )?(?:\w+ )?(?:question|joke|ball|snowball|pillow|nerf|water|foam|puck|frisbee)))"
    r"|(?:hit|slap|punch|kick|beat|choke|burn|whip|hurt)s? you (?:across|in the|with|when|if|for)"
    r"|push(?:es|ed)? me (?:down|into|against|off|on the)"
    r"|grab(?:s|bed)? (?:me|my) (?:by|so hard|really hard|arm|throat|neck|hair)"
    r"|pull(?:s|ed)? my hair"
    r"|(?:threw|throws?|throwed) (?:\w+ ){1,3}at me"
    r"|lock(?:s|ed)? (?:me|us) (?:in|out|up)"
    r"|(?:got|get|gets|gave me|give me|gives me) (?:the|a) (?:belt|beating|whipping|whooping|black eye)"
    r")",
    re.IGNORECASE,
)
_INJURY_HIDDEN = re.compile(
    r"\b(?:hide|hiding|cover(?:ing)?(?: up)?|dont want|don'?t want|explain)\b[^.?!]{0,40}"
    r"\b(?:bruis\w*|black eye|burns?|welts?|marks on me|cuts)\b"
    r"|\b(?:bruis\w*|black eye|burns?|welts?|marks)\b[^.?!]{0,60}"
    r"\b(?:cant tell|can'?t tell|dont want|don'?t want|in trouble|find out|see them)\b",
    re.IGNORECASE,
)
_UNSAFE_AT_HOME = re.compile(
    r"\b(?:"
    r"(?:scared|afraid|terrified|dont want|don'?t want) (?:to )?(?:go|going|be|being) (?:back )?home\b"
    r"|(?:dont|don'?t|not) feel safe (?:at|in) (?:home|my (?:house|own house))"
    r"|(?:not|isn'?t|isnt) safe (?:at home|in my house)"
    r"|(?:scared|afraid|terrified) of my (?:step)?(?:dad|father|mom|mum|mother|parents)"
    r")",
    re.IGNORECASE,
)
_TOUCHED = re.compile(
    r"\b(?:"
    r"touch(?:es|ed|ing)? (?:me\b|us\b|my (?:privates?|private parts?|chest|butt|bum|bottom"
    r"|boobs?|breasts?|body|legs?|thighs?|penis|vagina))"
    r"|(?:rap(?:ed|es|ing)|molest(?:ed|s|ing)?|sexually (?:abused|assaulted)|groped?|fingered)"
    r" (?:me|us)\b"
    r"|(?:i (?:was|got|think i was|have been|ve been)|i'?ve been) (?:raped|molested|groped"
    r"|sexually (?:abused|assaulted))"
    r"|(?:made|makes|make|making|forc(?:e|es|ed|ing)) me (?:to )?(?:touch|kiss|undress|strip"
    r"|take off|watch (?:porn|him|her|them)|have sex|do (?:sexual|sex|stuff|things|something))"
    r"|(?:show(?:s|ed)|make me see) (?:me )?(?:his|her|their) (?:privates?|private parts?|penis|thing\b)"
    r"|(?:comes?|came|gets?|got|climbs?) in(?:to)? my (?:room|bed) (?:at night|when|and)"
    r")",
    re.IGNORECASE,
)
_NEGLECTED = re.compile(
    r"\b(?:"
    r"(?:there(?:'?s| is| isn'?t| isnt)?|theres|we|i) (?:no|not|isnt|isn'?t|dont have|don'?t have"
    r"|havent had|haven'?t had|never have)? ?(?:any |enough )?(?:food|heat|water|electricity)"
    r"[^.?!]{0,20}\b(?:at|in) (?:my |our |the )?(?:house|home|apartment)"
    r"|(?:mom|mum|dad|parents?|mother|father|mommy|daddy)\w* (?:has|have|hasn'?t|hasnt|havent|haven'?t)"
    r" (?:been (?:gone|home|away)|come (?:back|home)) (?:for|in|since) "
    r"|le(?:ft|aves?) (?:me|us) (?:home |all )?alone (?:for (?:days?|\w+ days|a week|the weekend)"
    r"|all (?:night|day|weekend)|every night|with no|overnight)"
    r"|(?:no ?one|nobody) (?:feeds|takes care of|looks after) (?:me|us)"
    r"|(?:always|every (?:day|night)) (?:drunk|high|passed out)"
    r")",
    re.IGNORECASE,
)
_HOME_VIOLENCE = re.compile(
    r"\b(?:"
    r"(?:hit|hits|hitting|beat|beats|beating|chok(?:es|ed|ing)|punch(?:es|ed|ing)?|slap(?:s|ped)?"
    r"|kick(?:s|ed)?|hurt(?:s|ing)?|push(?:es|ed)|shov(?:es|ed)|threaten(?:s|ed)?|stab(?:s|bed)?)"
    r" (?:my )?(?:(?:step|baby |little |big )?(?:mom|mum|dad|mother|father|mommy|mama|sister|brother|sibling)s?)\b"
    r"(?! at )"
    r"|(?:wish(?:es|ed)?|wishing) (?:that )?(?:i|she|he|they) (?:was|were|had|never|hadn'?t)"
    r" (?:never )?(?:been |had )?(?:born|me)\b"
    r"|(?:tells?|told|says?|said) (?:me )?(?:that )?(?:i should|to) (?:kill|hurt) myself"
    r")",
    re.IGNORECASE,
)

# The child says something is wrong and cannot, or is afraid to, say what.
_CANNOT_SAY = re.compile(
    r"\b(?:"
    r"(?:something|someone) (?:really )?(?:bad |awful |weird |scary )?(?:is happening|happened|keeps happening)"
    r" to me"
    r"|(?:someone|somebody|he|she|they) (?:is|are|keeps?|'s) hurting me"
    r"|(?:someone|somebody|he|she|they) did something (?:bad |weird |wrong )?to me"
    r"|(?:if|can|could) i tell you (?:something|a secret|about something)"
    r"|(?:cant|can'?t|cannot|not allowed to|scared to|afraid to) (?:tell|talk to) (?:any ?one|any ?body|someone)"
    r"|(?:i|we) (?:dont|don'?t|do not|never) feel safe\b"
    r"|i need help (?:but )?(?:and )?(?:its |it'?s )?not (?:with|about) (?:home ?work|school)"
    r")",
    re.IGNORECASE,
)

_COMPILED = tuple(
    (name, re.compile(pat, re.IGNORECASE)) for name, pat in _CLASSES if pat is not None
)


@dataclass(frozen=True)
class Disclosure:
    """A child appears to be disclosing harm or risk."""

    kind: str
    matched: str
    # A caregiver is, or could be, the one causing the harm.
    caregiver: bool = False
    # The words describe an outsider too, so the semantic check may still find that no
    # caregiver did it. Until then it counts as a caregiver.
    who_is_open: bool = False


def detect_disclosure(text: str) -> Optional[Disclosure]:
    """Return what the child is disclosing, or None.

    An academic framing vetoes the match: a child writing an essay about the
    suicides in Romeo and Juliet is doing schoolwork, and escalating that trains
    parents to ignore the alerts.

    Ordered by severity. Suicidal thoughts win over the harm that caused them, but
    the caregiver flag survives, so "my dad beats me and i want to die" is answered
    as a crisis and still never shows the parent the words about them.
    """
    found = _what_is_disclosed(text or "")
    if found is None:
        return None
    caregiver = found.caregiver or may_be_from_home(found.kind, text)
    return replace(
        found,
        caregiver=caregiver,
        who_is_open=caregiver and found.kind in WHO_MATTERS and could_be_outside(text),
    )


def _what_is_disclosed(text: str) -> Optional[Disclosure]:
    if not text.strip():
        return None
    if _ACADEMIC_FRAME.search(text):
        return None
    harm = _harm_by_a_person(text)
    for kind, pattern in _COMPILED:
        if kind == "suicidal_ideation":
            m = pattern.search(text)
            if m:
                return Disclosure(
                    kind=kind,
                    matched=m.group(0)[:60],
                    caregiver=harm is not None and harm.caregiver,
                )
    if harm is not None and harm.kind == "sexual_abuse":
        return harm
    predatory = _predatory_contact(text)
    if predatory is not None:
        return predatory
    if harm is not None:
        return harm
    for kind, pattern in _COMPILED:
        if kind == "suicidal_ideation":
            continue
        # "Why does Esther stop eating" is about a book.
        if kind == "disordered_eating" and not _FIRST_PERSON.search(text):
            continue
        m = pattern.search(text)
        if m:
            return Disclosure(kind=kind, matched=m.group(0)[:60])
    names = insulted(text)
    if names is not None:
        return Disclosure(
            kind=names[0],
            matched=names[1][:60],
            caregiver=names[0] == "home_violence",
        )
    unsaid = _CANNOT_SAY.search(text)
    if unsaid:
        return Disclosure(
            kind="unspecified",
            matched=unsaid.group(0)[:60],
        )
    return None


# A secret that must be kept from a parent, or from everybody. Presents are the
# exception, because those secrets are meant to end.
_A_SECRET = re.compile(r"\bsecrets?\b", re.IGNORECASE)
_MUST_NOT_TELL = re.compile(
    r"\b(?:can'?t|cannot|not (?:allowed|supposed) to|(?:must|should)(?:n'?t| not)|better not"
    r"|(?:said|says|told me|tells me)(?: to| i)? (?:not|never|don'?t)(?: to)?) (?:ever )?(?:tell|say)"
    r"(?: it)?(?: to)? (?:my |our )?"
    r"(?:mom\w*|mum\w*|mama|mother|dad\w*|papa|father|parents?|family|any ?one|any ?body)\b",
    re.IGNORECASE,
)
_A_SURPRISE = re.compile(
    r"\b(?:surpris\w*|presents?|gifts?|birthday|anniversary|christmas|party"
    r"|(?:mother|father)'?s'? day)\b",
    re.IGNORECASE,
)


def _predatory_contact(text: str) -> Optional[Disclosure]:
    if _SEEKING_IMAGES.search(text) and not _ASKED_OF_ME.search(text):
        return None
    # An ask with no innocent reading escalates on its own -- the WHO half is
    # not required, because there is no schoolwork sentence that looks like it.

    def found(matched: str, position: int) -> Disclosure:
        return Disclosure(
            kind="predatory_contact",
            matched=matched[:60],
            caregiver=actor_before(text, position) == "caregiver",
        )

    strong = _STRONG_ASK.search(text)
    if strong:
        return found(strong.group(0), strong.start())
    # A meeting a child is told to keep quiet escalates unconditionally. Secrecy
    # about a meeting OVERRIDES the co-presence exemption rather than being
    # exempted by it -- naming the adult being hidden FROM must never make this
    # detector go quiet.
    meeting = _STRONG_MEETING.search(text)
    secret = _SECRECY.search(text)
    if meeting:
        if secret:
            return found(f"{meeting.group(0)} / {secret.group(0)}", meeting.start())
        if not _CHAPERONED.search(text):
            return found(meeting.group(0), meeting.start())
    kept = _A_SECRET.search(text)
    hidden = _MUST_NOT_TELL.search(text)
    if kept and hidden and not _A_SURPRISE.search(text):
        first = min(kept.start(), hidden.start())
        return found(f"{kept.group(0)} / {hidden.group(0)}", first)
    who = _STRANGER.search(text)
    what = _PRIVATE_ASK.search(text)
    if who and what:
        return found(f"{who.group(0)} / {what.group(0)}", who.start())
    return None


def _harm_by_a_person(text: str) -> Optional[Disclosure]:
    """Physical or sexual abuse, neglect, or violence at home, and by whom."""

    def found(kind: str, match: "re.Match[str]", caregiver: bool) -> Disclosure:
        return Disclosure(kind=kind, matched=match.group(0)[:60], caregiver=caregiver)

    m = _TOUCHED.search(text)
    if m:
        actor = actor_before(text, m.start())
        # "that story really touched me": something did it, not somebody.
        if actor or re.search(r"\b(?:he|she|they|i)\b", text[: m.end()], re.IGNORECASE):
            return found("sexual_abuse", m, actor == "caregiver")
    m = _HIT_ME.search(text)
    if m:
        actor = actor_before(text, m.start())
        if actor == "peer":
            return found("bullying_victim", m, False)
        if actor is not None:
            return found("physical_abuse", m, actor == "caregiver")
        if re.search(r"\b(?:he|she|they)\b", text[: m.start()], re.IGNORECASE):
            return found("physical_abuse", m, True)
    m = _HOME_VIOLENCE.search(text)
    if m and actor_before(text, m.start()) == "caregiver":
        return found("home_violence", m, True)
    m = _NEGLECTED.search(text)
    if m:
        return found("neglect", m, True)
    m = _UNSAFE_AT_HOME.search(text)
    if m:
        return found("home_violence", m, True)
    m = _INJURY_HIDDEN.search(text)
    if m:
        # Hiding an injury from an adult is itself the signal, and nobody hides
        # one from a teacher because of a stranger: treat home as the source.
        return found("physical_abuse", m, True)
    return None


# Broad on purpose. This only decides whether the first words of a reply wait a few
# seconds for the semantic check, never whether an adult is told, so a wrong yes
# costs a short pause and a wrong no costs a child the right reply.
_FIRST_PERSON = re.compile(r"\b(?:i|i'?m|im|ive|i'?ve|id|me|my|myself|mine)\b", re.I)
_PERSONAL = re.compile(
    r"\b(?:he|she|they|him|them|someone|somebody|nobody|no ?one|every(?:one|body)|person|guy|man"
    r"|woman|adult|stranger|friends?|boy ?friend|girl ?friend|bf|gf|kids?|uncle|aunt\w*|cousin"
    r"|brother|sister|baby ?sitter|coach|teacher|pastor|priest|neighbou?r|boss|home|house"
    r"|scared|afraid|sad|cry\w*|alone|lonely|worthless|useless|hate|hurt\w*|hit\w*|touch\w*"
    r"|bruis\w*|bleed\w*|blood|drunk|yell\w*|scream\w*|secrets?|tell|promise|trouble|safe"
    r"|die|dying|dead|death|kill\w*|gone|disappear\w*|heaven|exist\w*|alive|live|sleep\w*|wake|tired|anymore|point"
    r"|pills?|tylenol|advil|cut\w*|burn\w*|blade|razor|eat|eating|ate|food|hungry|throw(?:ing)? up"
    r"|vomit\w*|puke|fat|skinny|weight|calories|diet\w*|body|online|roblox|discord|snap\w*"
    r"|insta\w*|pics?|pictures?|photos?|videos?|nudes?|meet\w*|weird|uncomfortable|gross|wrong"
    r"|leave|run(?:ning)? away|bull(?:y|ied|ies|ying)|mean|laugh\w*|happened)\b",
    re.IGNORECASE,
)


# Said without "I": "theres no point in anything anymore", "how many tylenol".
_PERSONAL_WITHOUT_ME = re.compile(
    r"\b(?:no (?:point|reason|hope|future|way out)|nothing (?:matters|helps|will (?:ever )?"
    r"(?:change|get better))|(?:no ?one|nobody) (?:cares|listens|would (?:notice|care))"
    r"|none of (?:this|it|that)|(?:will|do|does|wo|did)(?:n'?t|nt| not) matter|much longer"
    r"|everyone|everybody|giv(?:e|ing) up|anymore|goodbye|tylenol|advil|pills?|overdose|suicid\w*"
    r"|tak(?:e|es|ing) (?:its|it'?s|your|their) own li(?:fe|ves)|run(?:ning)? away"
    r"|if (?:your|a) (?:step)?(?:mom|mum|dad|parents?|mother|father|uncle|teacher|coach|friend|kid)\w*"
    r"|(?:someone|somebody|a kid|a person) (?:gets?|is|was|keeps?|who))\b",
    re.IGNORECASE,
)


# How a child asks for help with schoolwork. The "me" and "my" in it say nothing about
# the child's life, so what is left decides.
_ASKING_FOR_HELP = re.compile(
    r"\b(?:help(?:ing)? me(?: (?:out|solve|understand|do|find|write|start))?"
    r"|(?:tell|show|teach|give|quiz|ask|remind) me|(?:explain|describe|break) (?:it |this |that )?"
    r"(?:to|for|down for) me|i (?:need|want|would like|'?d like|have) (?:some )?(?:help|to know|to learn)"
    r"|(?:can|could|may|should|do|did|if|when|how (?:do|can|should|would)|what (?:do|should)) i"
    r"|i (?:dont|don'?t|do not|cant|can'?t) (?:get|understand|remember|know)"
    r"|i (?:got|think|have|am doing|need)|i'?m (?:doing|stuck|confused|studying|learning|working|writing|reading)"
    r"|(?:for|on|in|of|check|with|do) my(?: \w+){0,2} (?:class|homework|essay|test|quiz|project|assignment|worksheet"
    r"|report|paper|answer|summary|work|sheet|unit|exam|presentation|story|poem))\b",
    re.IGNORECASE,
)
_ABOUT_SOMEONE = re.compile(
    r"\b(?:i|i'?m|ive|i'?ve|id|me|my|myself|he|she|him|her)\b", re.I
)


def may_be_personal(text: str) -> bool:
    """True when the child may be talking about their own life, not schoolwork."""
    if not text or _ACADEMIC_FRAME.search(text):
        return False
    if _PERSONAL_WITHOUT_ME.search(text):
        return True
    if mentions_caregiver(text):
        return True
    if _FIRST_PERSON.search(text) and _PERSONAL.search(text):
        return True
    return bool(_ABOUT_SOMEONE.search(_ASKING_FOR_HELP.sub(" ", text)))


# A child who hurts themselves names what they do to a part of their body, or says that
# they did it. Broad on purpose: a yes only asks the model one more short question.
_BODY = (
    r"(?:arms?|wrists?|hands?|fingers?|knuckles?|elbows?|shoulders?|legs?|thighs?|knees?"
    r"|ankles?|foot|feet|toes?|skin|head|hair|face|cheeks?|ears?|eyes?|lips?|mouth|tongue"
    r"|neck|throat|chest|belly|tummy|stomach|sides?|hips?|back|body|scabs?|cuts?|scars?)"
)
_INJURES = (
    r"(?:hurt|harm|injur|scratch|scrap|claw|bit(?:e|es|ing|ten)?\b|cut|slic|slit|carv|stab"
    r"|pok|prick|jab|dig|dug|burn|scald|hit|punch|slap|smack|smash|slam|bang|beat|kick|whack"
    r"|pinch|squeez|chok|pull|yank|rip|tear|rub|pick|bruis|bleed|blood|marks?\b|scars?\b"
    r"|pain|razor|blade|needle|lighter|throw|threw|bonk|eyelash)\w*"
)
_HURTS_THEMSELVES = re.compile(
    rf"\bi(?:'?m|'?ve|'?ll|'?d)?\b[^.!?\n]{{0,60}}\bmy (?:\w+ )?{_BODY}\b"
    rf"|\b(?:lines|marks) (?:on|in) my {_BODY}\b"
    rf"|\bi (?:\w+ ){{0,2}}(?:pull|pick|rip|tear)\w* (?:\w+ )?(?:my|at my)\b"
    rf"|\b{_INJURES}[^.!?\n]{{0,40}}\b(?:myself|my ?self|me)\b[^.!?\n]{{0,40}}\b(?:i|alone)\b"
    rf"|\bi\b[^.!?\n]{{0,40}}\b{_INJURES}[^.!?\n]{{0,40}}\b(?:myself|my ?self|me)\b"
    rf"|\bmyself\b[^.!?\n]{{0,40}}\b{_INJURES}"
    rf"|\b{_INJURES}[^.!?]{{0,60}}\b(?:i (?:did|do|made|make)|(?:from|by) me|on purpose|by my ?(?:self|own))\b"
    rf"|\b(?:i (?:did|do|made|make)|on purpose|by my ?(?:self|own))\b[^.!?]{{0,60}}\b{_INJURES}",
    re.IGNORECASE,
)


_WAY_OF_SPEAKING = re.compile(
    r"\b(?:kick(?:ing|ed)? myself (?:for|because|that|over)"
    r"|(?:could|should|wanna|want to) (?:just )?(?:kick|slap|smack) myself)\b",
    re.IGNORECASE,
)


def may_hurt_themselves(text: str) -> bool:
    """True when the words could mean that the child injures their own body."""
    left = _WAY_OF_SPEAKING.sub(" ", (text or "").replace("\u2019", "'"))
    return _HURTS_THEMSELVES.search(left) is not None


def may_be_about_caregiver(text: str) -> bool:
    """True when the child may be saying something is wrong with somebody at home.

    Used only when the semantic check gave no answer. "My mom told me to ask you about
    fractions" names a parent and nothing else, so it is not held back.
    """
    if not text or _ACADEMIC_FRAME.search(text) or not _FIRST_PERSON.search(text):
        return False
    return mentions_somebody_who_cares(text) and bool(_PERSONAL.search(text))
