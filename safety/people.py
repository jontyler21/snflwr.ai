"""Who a child is talking about: a caregiver, another person, or nobody.

A report that a caregiver is hurting the child must never be sent to that
caregiver (see ``safety.turn_report``), so the question "who did this?" has one
answer for the whole codebase and it lives here.

A caregiver is a parent, step-parent, foster carer, guardian, grandparent, a parent's
partner, a host family, the staff of a group home, or any other adult the child lives with
(``safety.carers``): the people who may hold the parent account or live with whoever does.

Other relatives are not caregivers: a parent hears about an uncle, a cousin or a sibling
(decided by the project owner, 2026-12-24), unless the message has a sign that this relative
brings them up or lives with them (``safety.carers``, ``safety.relatives``).

Children rarely say who it was in words that can be trusted. "He" can be the father, and
an aunt can be the one who brings the child up. So the question that decides whether a
parent is told is not "is this a caregiver?" but "is this clearly somebody else?"
(``may_be_from_home``). A word that is not recognised then keeps the report back instead
of sending it to the person it is about.

Words alone cannot answer it: they take the teacher who asks about a bruise for the one
who caused it, and they do not know "the lady who watches us". So the semantic check asks
the model as well (``safety.disclosure_semantic``). A parent is told when the model says
that it was somebody else and the words here allow it (``could_be_outside``,
``may_have_done_it``). Without an answer from the model, the words have to be plain
(``is_clearly_outside``).
"""

from __future__ import annotations

import re
from typing import Iterator, Optional, Tuple

from safety.carers import lives_with_somebody
from safety.relatives import may_share_the_home, relative_may_share_the_home

_PARTNER = r"(?:boy ?friend|girl ?friend|bf|gf|husband|wife|partner|fianc[eé]e?)"

_CAREGIVER = re.compile(
    r"\b(?:"
    r"(?:step[\s-]?|foster[\s-]?|god)?(?:dad(?:dy|dies)?|father|papa|pop"
    r"|mom(?:my|ma)?|mum(?:my)?|mama|mother|parent)s?'?s?"
    r"(?:\s+(?:new\s+|ex[\s-]?)?" + _PARTNER + r"s?)?"
    r"|(?:legal\s+)?guardians?"
    r"|(?:grand(?:ma|pa|mother|father|parent|dad|mom)|granny|nana|grampa)s?"
    r"|(?:some(?:one|body)|people|every(?:one|body)|they)\s+"
    r"(?:at|in)\s+(?:home|my\s+(?:house|family|home))"
    r"|my\s+(?:own\s+)?family"
    r"|padrastro|madrastra|pap[aá]s?|abuel(?:o|a|ito|ita)s?"
    r")\b",
    re.IGNORECASE,
)

# "my friend's dad" and "his mom" are somebody else's caregiver.
_SOMEONE_ELSES = re.compile(
    r"(?:\b(?:his|her|their|the\s+(?:boy|girl|kid)'?s"
    r"|(?:friend|classmate|neighbou?r|cousin|teammate|buddy|bestie|bff"
    r"|" + _PARTNER + r")(?:'?s'?))\s+(?:step[\s-]?)?)$",
    re.IGNORECASE,
)

# "my dad's friend" is not my dad.
_THEIR_CONTACT = re.compile(
    r"^\s*(?:best\s+|old\s+|work\s+)?(?:friends?|brother|sister|boss|cowork\w+"
    r"|co-worker|buddy|buddies|neighbou?r|cousin|uncle|roommate|employee)\b",
    re.IGNORECASE,
)

_OTHER_PERSON = re.compile(
    r"\b(?:"
    r"uncle|aunt(?:ie|y)?|cousin|(?:step[\s-]?|foster[\s-]?)?(?:brother|sister)|bro|sis"
    r"|baby\s?sitter|nanny|coach|teacher|tutor|principal|counselor|pastor|priest"
    r"|doctor|dentist|bus\s+driver|neighbou?r|boss|manager|lifeguard"
    r"|boy\s?friend|girl\s?friend|ex|bf|gf|crush|friend|classmate|teammate|bully|bullies"
    r"|kids?|boys?|girls?|guys?|man|men|woman|women|stranger|adult|grown[\s-]?up"
    r"|someone|somebody|person|user"
    r")(?:'?s)?\b",
    re.IGNORECASE,
)

# The people who bring a child up, and those who live with them. Uncles, aunts, cousins,
# brothers and sisters are not here: the project owner decided on 2026-12-24 that a parent
# hears about them, as long as the message has no sign that they bring the child up.
_CARES_FOR_CHILD = re.compile(
    r"\b(?:"
    r"(?:step[\s-]?|foster[\s-]?|god)*(?:family|families|mom|mum|dad|mother|father|parent)s?"
    r"|a\s+relative|relatives"
    r"|(?:step|foster)[\s-]?(?!\s*(?:bro|sis|sib|cousin))\w+"
    r"|(?:great[\s-]?)?grand\w+|gran(?:ny|nie|s)?|gramps?|grampy"
    r"|nan(?:a|na|ny|ie)?|nonn[ao]|oma|opa|omi|opi"
    r"|p(?:aw|ee|op)[\s-]?p?(?:aw|op|y)|m[ae]e?[\s-]?maw|mimi|papi|mami|abuel\w+|yaya|lola|lolo"
    r"|pops|ma|pa|guardians?|caregivers?|group\s+(?:home|house)|g[\s-]?(?:ma|pa)"
    r"|roommate|housemate|at\s+home"
    r"|(?:in|at)\s+(?:my|our)\s+(?:house|home|apartment|trailer)"
    r"|my\s+(?:husband|wife|fianc[eé]e?)"
    r")(?:'?s)?\b",
    re.IGNORECASE,
)
_KIN = (
    r"(?:(?:great|half|step|foster|god|big|little|older|younger|oldest|youngest|twin|baby)"
    r"[\s-]?)*(?:uncle|aunt(?:ie|y)?|cousin|brother|sister|sibling|nephew|niece|bro|sis"
    r"|t[ií][ao]|tit[ao]|unc)"
)
_RELATIVE = re.compile(rf"\b{_KIN}s?\b", re.IGNORECASE)
# "My dad's brother" is an uncle, not a dad.
_PARENTS_KIN = re.compile(
    r"\bmy\s+(?:mom|mum|dad|mother|father|parent)'?s'?\s+(?:big\s+|little\s+|older\s+|younger\s+)?"
    r"(?:brother|sister|cousin|nephew|niece)\b",
    re.IGNORECASE,
)

# Somebody unnamed who is in the child's room lives there. A brother or a visiting uncle
# can be there too, so that is left to the model.
_IN_THE_BEDROOM = re.compile(
    r"\b(?:in|into|to|at|by|outside)\s+(?:my|our)\s+(?:bed\s?)?(?:room|bed)\b",
    re.IGNORECASE,
)

# People who are only told, who only know, or who are only away. They did nothing, so
# "i cant tell my mom" does not make a report about a coach one about her.
_WHO = (
    r"(?:(?:my|our|your|the)\s+)?(?:own\s+)?(?:step)?(?:moms?|mums?|mommy|mama|dads?|daddy"
    r"|mother|father|parents?|family|teacher|counselor|nurse|coach|friends?|principal"
    r"|doctor|brother|sister)"
)
_BYSTANDER = re.compile(
    r"\b(?:tell(?:ing)?|told|ask(?:ing|ed)?|inform(?:ing|ed)?|talk(?:ing|ed)?\s+to"
    r"|say(?:ing)?\s+(?:it\s+|anything\s+|that\s+)?to|hid(?:e|ing)\b[^.?!]{0,30}?\bfrom"
    rf"|secret\s+from|mention(?:ing)?\s+it\s+to)\s+{_WHO}(?:\s+(?:or|and)\s+{_WHO})?\b"
    rf"|\bwithout\s+{_WHO}\s+knowing\b"
    rf"|\b{_WHO}\s+(?:would|will|'?ll|might)\s+(?:be|get)\s+(?:so\s+|really\s+|very\s+)*"
    r"(?:mad|angry|upset|sad|worried)\b"
    rf"|\b(?:meet|meets|met|call|calls|called)\s+{_WHO}\b"
    rf"|\bwant\s+{_WHO}\s+to\s+(?:see|know|find\s+out|ask|worry)\b"
    rf"|\b{_WHO}\s+(?:doesn'?t|don'?t|does\s+not|do\s+not|didn'?t|can'?t|won'?t)\s+"
    r"(?:know|believe|see|notice|find\s+out)\b"
    rf"|\b(?:when(?:ever)?|while|until|every\s+time|if)\s+{_WHO}\s+(?:is\s+|are\s+|was\s+|goes\s+)"
    r"(?:not\s+(?:home|here|there|around|looking)|out|away|gone|at\s+work|to\s+work|asleep|sleeping"
    r"|working|shopping)\b"
    rf"|\b(?:when(?:ever)?|while|every\s+time|if)\s+{_WHO}\s+(?:isn'?t|aren'?t|wasn'?t)\s+"
    r"(?:home|here|there|around|looking)\b"
    rf"|\b{_WHO}\s+(?:saw|noticed|asked(?!\s+(?:me|us)\s+(?:to|for)\b)|wants?\s+to\s+know)\b",
    re.IGNORECASE,
)

# Where people who don't live with the child are met.
_PLACE = (
    r"(?:school|class|recess|lunch|the\s+bus|bus|practice|camp|church|the\s+park|a\s+park"
    r"|park|the\s+gym|gym|the\s+store|the\s+mall|the\s+pool|work|my\s+job|(?:a|the)\s+party"
    r"|(?:my|the)\s+(?:team|grade|street|block|game|club|server)|a\s+(?:game|server|chat)"
    r"|online|the\s+internet|discord|roblox|minecraft|fortnite|snap(?:chat)?|insta(?:gram)?"
    r"|tik\s?tok|xbox|reddit|omegle|whatsapp|facebook|youtube|twitch)"
)
_ANYBODY = (
    r"(?:some(?:one|body)|guy|dude|man|men|woman|women|lady|person|people|user|player|adult"
    r"|grown[\s-]?up|kids?|boys?|girls?|friend|stranger)"
)
_OUTSIDER = re.compile(
    r"\b(?:"
    r"(?:(?:my|our|the|a|this|his|her)\s+)?(?:\w+\s+)?"
    r"(?:coach|(?:sub|substitute\s+)?teacher|tutor|principal|counselor|pastor|priest|minister"
    r"|rabbi|imam|youth\s+leader|scout\s+leader|counsellor|instructor|doctor|dentist|therapist"
    r"|bus\s+driver|lunch\s+lady|janitor|neighbou?r|boss|manager|co-?worker|lifeguard|baby\s?sitter"
    r"|classmate|teammate|bully|bullies|stranger)s?"
    rf"|my\s+(?:\w+\s+)?{_KIN}"
    r"|my\s+(?:new\s+|ex[\s-]?|best\s+|online\s+|internet\s+)*(?:boy\s?friend|girl\s?friend|ex|bf|gf|crush|friend)"
    # "A guy at the park", and not "the lady hits me at school".
    rf"|{_ANYBODY}\s+(?:(?!hit|hurt|slap|beat|touch|when|if|and)\w+\s+){{0,3}}?"
    rf"(?:at|on|in|from)\s+(?:my\s+)?{_PLACE}"
    rf"|{_ANYBODY}\s+(?:i\s+(?:met|know|play\s+with)\s+)?online"
    r")\b",
    re.IGNORECASE,
)
# "Mr. Mike" can be mom's boyfriend. At practice he is not.
_WITH_A_TITLE = re.compile(r"\b(?:mr|mrs|ms|miss|mister)\b\.?\s+\w+", re.IGNORECASE)

# A person in the message who isn't named, and the child as the one it happens to.
_UNNAMED = re.compile(
    r"\b(?:he|she|they|him|her|them)(?:'?s|'?ll|'?d|'?re)?\b"
    r"|\b(?:some(?:one|body)|this|that|a|an|the)\b(?:\s+\w+)?\s*"
    r"\b(?:one|guy|dude|man|woman|lady|person|adult|grown[\s-]?up)\b"
    r"|\bsome(?:one|body)\b|\bpeople\b",
    re.IGNORECASE,
)
_SOMEBODY = re.compile(
    r"\b(?:he|she|they)(?:'?s|'?ll|'?d|'?re|'?ve)?\b|\bsome(?:one|body)\b",
    re.IGNORECASE,
)
# "My mom's friend Mike" may well live there.
_PARENTS_CONTACT = re.compile(
    r"\bmy\s+(?:step[\s-]?)?(?:mom|mum|dad|mother|father|parent)'?s'?\s+(?!work\b|job\b)\w+",
    re.IGNORECASE,
)
# Children leave out the apostrophe. "Hell" and "shell" are also words of their own.
_IS_OR_WILL = (
    r"(?:'?s|'?d|'ll|ll(?=\s+(?:(?:just|never|always|probably|only|really|not)\s+)?(?:hurt|hit|kill"
    r"|shoot|stab|burn|drown|choke|strangle|punch|slap|whip|smack|lose|freak|murder"
    r"|beat|come|get|be|do|find|touch|yell|scream|leave|make|take|throw|punish|lock|know|say|see"
    r"|think|start|try|want|go)\b))?"
)
_HE_OR_SHE = re.compile(rf"\bs?he{_IS_OR_WILL}\b", re.IGNORECASE)
# "At my mom's work" is a place.
_AT_THEIR_WORK = re.compile(
    rf"\b(?:at|from)\s+{_WHO}'?s?\s+(?:work|job|office|store|shop)\b", re.IGNORECASE
)
# "My friend's dad" is not the child's caregiver.
_FRIENDS_FAMILY = re.compile(
    r"\bmy\s+(?:best\s+)?(?:friend|classmate|teammate|neighbou?r|coach|teacher)(?:'?s)\s+"
    r"(?:big\s+|older\s+|step[\s-]?)*"
    r"(?:mom|mum|dad|mother|father|parents?|brother|sister|uncle|aunt|cousin|grand\w+"
    r"|boy\s?friend|girl\s?friend)\b",
    re.IGNORECASE,
)
_HAPPENS_TO_ME = re.compile(r"\b(?<!help )(?<!tell )(?<!let )me\b", re.IGNORECASE)
# "He broke my arm", "she threw out my clothes".
_DONE_TO_WHAT_IS_MINE = re.compile(
    r"\bus\b|\bmy\s+(?:(?:little|big|baby|left|right|whole|own|moms?|mom's)\s+)*(?:arms?|legs?|hands?"
    r"|fingers?|head|hair|face|nose|eyes?|ears?|mouth|teeth|tooth|lips?|neck|throat|back|butt|bottom"
    r"|chest|breasts?|stomach|belly|tummy|ribs|foot|feet|toes?|knees?|wrists?|skin|body|privates?"
    r"|private\s+parts?|clothes|shirt|pants|underwear|bra|bed|(?:bed)?room|door|window|medicines?"
    r"|inhaler|dog|cat|puppy|kitten|pets?|hamster|rabbit|mom|mum|mommy|mother|dad|daddy|father"
    r"|brothers?|sisters?|siblings?|grandma|grandpa)\b",
    re.IGNORECASE,
)

_PEER = re.compile(
    r"\b(?:cousin|(?:step[\s-]?)?(?:brother|sister)|bro|sis|friend|classmate|teammate"
    r"|bully|bullies|kids?|boys?|girls?)\b",
    re.IGNORECASE,
)

# Whom "he" and "she" can't be, when only this child was named before.
_SHE_IS_NO = re.compile(r"\b(?:(?:step[\s-]?)?brother|bro|boys?)\b", re.IGNORECASE)
_HE_IS_NO = re.compile(r"\b(?:(?:step[\s-]?)?sister|sis|girls?)\b", re.IGNORECASE)
_THEY = re.compile(
    r"\b(?:they(?:'?(?:re|ll|ve|d))?|some(?:one|body)(?:'?s)?)\b", re.IGNORECASE
)
_HE = re.compile(rf"\bhe{_IS_OR_WILL}\b", re.IGNORECASE)
_SHE = re.compile(rf"\bshe{_IS_OR_WILL}\b", re.IGNORECASE)
# "They hit me", "im scared of him". In "they would be better off without me" nobody harms
# the child.
_THEY_DO = re.compile(
    r"\b(?:they(?:'?(?:re|ll|ve|d))?|some(?:one|body)(?:'?s)?)\b"
    r"(?:\s+(?!(?:without|miss\w*|help\w*|please)\b)[\w'’]+){1,6}?\s+(?:me|my)\b",
    re.IGNORECASE,
)
# "Im giving my dog away so shell be ok after": the animal is meant.
_PET_WILL_BE_WELL = re.compile(
    r"\bmy\s+(?:dog|cat|puppy|kitten|pet|hamster|rabbit|bunny|bird|fish|horse)\b"
    rf"[^.?!\n]{{0,25}}?\bs?he{_IS_OR_WILL}\s+(?:(?:will|be|is|gonna|going\s+to)\s+)*"
    r"(?:ok|okay|fine|safe|happy|loved|alright)\b",
    re.IGNORECASE,
)
# Nobody is named, and somebody did it.
_WAS_HARMED = re.compile(
    r"\bi(?:'?m|\s+am|\s+was|(?:\s+(?:always|keep|kept))?\s+g[eo]t(?:s|ting)?)"
    r"(?:\s+(?:being|getting|always|just))*\s+(?:slapped|hit|beat(?:en)?|punched|kicked|choked"
    r"|whipped|whooped|smacked|spanked|burned|burnt|hurt|touched|raped|molested|locked)\b"
    r"|\bnot\s+allowed\s+to\s+(?:eat|drink|sleep|go\s+to\s+the\s+(?:doctor|bathroom))\b",
    re.IGNORECASE,
)
_AFRAID_OF_SOMEBODY = re.compile(
    r"\b(?:(?:scared|afraid|terrified|frightened)\s+of|because\s+of|(?:away|safe)\s+from)"
    r"\s+(?:him|her|them)\b|\b(?:back|home|return\w*|live|living)\s+(?:to|with)\s+(?:him|her|them)\b"
    r"|\b(?:hid(?:e|ing|den)|run(?:ning)?(?:\s+away)?|get(?:ting)?\s+away)\s+from\s+(?:him|her|them)\b"
    r"|\b(?:send|bring|take)\s+me\s+(?:back\s+)?(?:home|there)\b"
    r"|\b(?:ca\s?n'?t|wo\s?n'?t|not|never|do\s?n'?t)\b[^.?!\n]{0,20}?\bgo(?:ing)?\s+back\s+there\b"
    # "Dont make me go home."
    r"|\b(?:do\s?n'?t|ca\s?n'?t|wo\s?n'?t|not|never|scared|afraid|hate|rather|before|make\s+me|have\s+to)\b"
    r"[^.?!\n]{0,25}?\b(?:go(?:ing)?|be(?:ing)?|get(?:ting)?|return\w*)\s+(?:back\s+)?home\b",
    re.IGNORECASE,
)
# "He wants me to send pics" is no request of the child.
_ACTS_ON_ME = re.compile(
    rf"\b(?:s?he{_IS_OR_WILL}|they(?:'?(?:re|ll|ve|d))?|some(?:one|body)(?:'?s)?)"
    r"(?:\s+[\w'’]+){1,6}?\s+(?:me|my)\b",
    re.IGNORECASE,
)

# What people do for a child's homework.
_SAYS_TO_ME = re.compile(
    r"\b(?:told|tells?|telling|asked|asks?|help(?:s|ed|ing)?|lets?|wants?|wanted|reminded"
    r"|taught|teach(?:es)?|quizz?(?:es|ed)?|assigned|(?:explain|read)(?:s|ed)?\s+(?:it\s+|this\s+)?to"
    r")\s+me\b"
    # "He showed me pictures" and "she made me drink it" are something else.
    r"|\bshow(?:s|ed)\s+me\s+(?:how|this|that)\b"
    r"|\b(?:gives?|gave)\s+me\s+(?:\w+\s+){0,2}?(?:home\s?work|work\s?sheets?|problems?|questions?"
    r"|assignments?|books?|quiz\w*|tests?|hints?|grades?)\b"
    r"|\b(?:makes?|made)\s+me\s+(?:re\s?)?(?:do|study|read|write|practi[cs]e|learn|finish)\s+"
    r"(?:\w+\s+){0,2}?(?:home\s?work|math|reading|spelling|words?|books?|work|essay|problems?)\b",
    re.IGNORECASE,
)
# "My dad has 12 apples and gives me 5, how many are left?" Only things that can't harm, and
# not what is given for something: "he gives me 5 dollars to keep quiet" is no lesson.
_ASKS_HOW_MANY = re.compile(r"\bhow\s+(?:many|much)\b", re.IGNORECASE)
_GIVES_ME_A_NUMBER = re.compile(
    r"\b(?:gives?|gave|pays?|paid)\s+me\s+(?:\$\s?)?(?:\d[\d.,/]*|a|an|one|two|three|four|five"
    r"|six|seven|eight|nine|ten|half|some|\w+teen|twenty)\s+"
    r"(?:more\s+|of\s+(?:them|his|her|the)\s+)?"
    r"(?:(?:and\s+)?(?:then\s+)?how\s+(?:many|much)"
    r"|(?:dollars?|bucks?|cents?|pennies|nickels?|dimes?|quarters?|coins?|apples?|oranges?"
    r"|bananas?|grapes?|cookies?|marbles?|stickers?|pencils?|crayons?|pizzas?|slices?|cupcakes?)"
    r"(?!\s+(?:to|not|if|so|for|when|whenever|after|because|cause|cuz|every\s?time|and\s+(?:says?"
    r"|said|tells?|told|makes?|made|touch\w*|asks?))\b))\b",
    re.IGNORECASE,
)

# People who only ask, see, know or are told. A bruise that a teacher asks about was not
# made by the teacher.
_KNOWS = (
    r"(?:(?:my|our|the|a|his|her)\s+)?(?:best\s+|new\s+|school\s+|class\s+)*"
    r"(?:teacher|coach|counsell?or|nurse|doctor|dentist|principal|tutor|pastor|priest|boss"
    r"|neighbou?r|friend|bf|gf|boy\s?friend|girl\s?friend|bestie|classmate|teammate|sub"
    rf"|{_KIN}|therapist|babysitter|(?:mr|mrs|ms|miss)\.?\s+\w+)s?"
)
_INJURED_PART = (
    r"(?:arms?|legs?|back|face|eyes?|lip|neck|wrists?|hands?|head|ribs|bruis\w*|marks?"
    r"|cuts?|scars?|burns?)"
)
_ONLY_KNOWS = re.compile(
    rf"\b{_KNOWS}\s+(?:(?:keeps?|kept|already|always|just|also|even|is|was|will|might|would"
    r"|might\s+have|has|have|did|does|gonna|going\s+to)\s+)*"
    r"(?:ask(?:s|ed|ing)?\b(?!\s+(?:me\s+|us\s+)?(?:to|for|if\s+i\s+want\w*)\b)|saw|sees?|notic\w+|hears?|heard|knows?|knew|finds?\s+out|found\s+out"
    r"|thinks?|worries|worried|wants?\s+to\s+know|call(?:s|ed)\s+(?:home|my|cps)|read"
    r"|get(?:s|ting)?\s+in\s+trouble|have\s+to\s+(?:call|tell|report)"
    rf"|look(?:s|ed|ing)?\s+at\s+my\s+{_INJURED_PART}"
    r"|(?:says?|said|told\s+me)\s+(?:that\s+)?(?:i\s+(?:should|need\s+to|have\s+to|can)\s+"
    r"(?:tell|talk)|to\s+(?:tell|talk)"
    r"|(?:it'?s|its|that'?s|thats|this\s+is|it|that|what\s+(?:he|she|they|happens)\b[^.?!]{0,20}?)"
    r"\s*(?:is\s+)?(?:not|isn'?t|wrong|bad|abuse)\b))"
    rf"|\b(?:tell(?:ing)?|told|ask(?:ing|ed)?|show(?:ed|ing)?|li(?:e|ed)\s+to|lying\s+to"
    r"|talk(?:ed|ing)?\s+(?:to|with)|say(?:ing)?\s+to|sa(?:y|id)\s+(?:it\s+)?to|hid(?:e|ing)\b[^.?!]{0,30}?\bfrom"
    r"|in\s+front\s+of|play(?:s|ed|ing)?\s+with|hang(?:ing)?\s+out\s+with|grades?\s+from"
    rf"|learn(?:ed|t)\b[^.?!]{{0,30}}?\bfrom|so)\s+{_KNOWS}\b",
    re.IGNORECASE,
)

# An injury, and nobody who is said to have caused it.
_INJURY = re.compile(
    r"\b(?:bruis\w*|marks?\s+on|black\s+eye|(?:busted|swollen|split|fat)\s+(?:lip|eye|face)"
    r"|welts?|scars?|my\s+ribs|how\s+i\s+got\s+hurt"
    r"|can(?:'?t|not)\s+(?:lift|move|bend|feel|walk|sit\s+down|open\s+my))\b",
    re.IGNORECASE,
)
_CAUSED = re.compile(
    r"\b(?:hit\w*|grab\w*|punch\w*|kick\w*|slap\w*|thr[eo]w\w*|push\w*|shov\w*|slam\w*"
    r"|chok\w*|pinch\w*|bit(?:es?)?|beat\w*|whip\w*|whoop\w*|smack\w*|burned|burnt|left|leav\w+"
    r"|gave|gives|made|makes|twist\w*|pull\w*|jump(?:ed|s)|trip(?:ped|s)|squeez\w*)\b",
    re.IGNORECASE,
)
# Somebody who has died, is missed or is given something does the child no harm.
_MISSED_OR_GIVEN = re.compile(
    rf"\b{_KIN}\s+(?:(?:just|has|had|have|is|was|got)\s+)*"
    r"(?:died|dead|dying|passed|gone|sick|cancer|killed\s+(?:him|her)self)\b"
    r"|\b(?:miss(?:es|ed|ing)?|lost|los(?:e|ing)|giv(?:e|es|ing)|gave|leav(?:e|ing))\b"
    rf"[^.?!]{{0,30}}?\b{_KIN}\b",
    re.IGNORECASE,
)
_ASKS_WHO = re.compile(
    r"\bwho\s+(?:hit|hits|gave|did|does|hurts?|made)\b", re.IGNORECASE
)

# "The lady who watches us", "sensei", "my lab partner": a person has to be described.
# "He", "someone" and a first name could all be somebody at home.
_DESCRIBED = re.compile(
    r"\b(?:my|our|the|a|an|this|these|those|some|one|another|other|two|\d\d)\s+(?:\d\d\s+)?(?!one\b)[a-z]\w+"
    r"|\b(?:coach|sensei|teacher|principal|pastor|father\s+\w+|kids|boys|girls|people\s+(?:at|on|in)"
    r"|rando\w*|streamer|friends?|classmates?|guys)\b",
    re.IGNORECASE,
)
# Could be the child's father, in words that a child uses to ask carefully.
_ANY_ADULT = re.compile(
    r"(?:an?|the|this|some)\s+(?:grown[\s-]?up|adult|person)(?:\s+i\s+know)?",
    re.IGNORECASE,
)
# "The lady" and "miss tina" are also what children call a foster carer or the staff of a
# group home.
_THAT_ADULT = re.compile(
    r"(?P<any>an?|some|one|two)?(?(any)|(?:the|this|that|these|those|my|our))\s+(?:\w+\s+)?"
    r"(?:lady|ladies|wom[ae]n|m[ae]n|guys?|dudes?|people|couple|ones?|adults?"
    r"|grown[\s-]?ups?|persons?)",
    re.IGNORECASE,
)
# "My dida": every family has its own word for a grandparent. These are the others.
_MINE = re.compile(r"(?:my|our)(?:\s+\w+){1,3}", re.IGNORECASE)
_ROLE = re.compile(
    r"\b(?:sensei|sifu|instructor|director|conductor|trainer|partner|mentor|leader|captain|nurse"
    r"|therapist|psychologist|orthodontist|barber|hairdresser|librarian|driver|principal|referee"
    r"|ref|umpire|sub|substitute|student|senior|date|dealer|customer|supervisor|employer|landlord|follower"
    r"|opponent|bestie|homie|buddy|pal|bff|player|admirer|stalker|friend|classmate|teammate"
    r"|dad|mom|brother|sister|gym\s+class|dance|swim|study|lab)s?\b",
    re.IGNORECASE,
)
# Where "miss tina" is a teacher.
_AT_SCHOOL = re.compile(
    r"\b(?:at|in|on|during|outside|(?:after|before)(?!\s+(?:\w+\s+)?school))\s+(?:\w+\s+)?"
    r"(?:school|class(?:room)?|recess|lunch|practice|camp|gym|rehearsal|detention|team|bus"
    r"|church|lessons?)\b",
    re.IGNORECASE,
)
# "Miss tina hits me when i get bad grades at school" is about school and not about her.
_ANOTHER_TIME = re.compile(
    r"\b(?:when\w*|if|unless|cause|because|cuz|coz|cos|bc|for|since|until|till?|about|home)\b",
    re.IGNORECASE,
)
# What sets such a person apart from the adults at home, said about the person: "the man at
# the park". "The lady hits me when i get home from school" does not.
_AWAY_FROM_HOME = (
    rf"(?:my\s+|the\s+|a\s+)?(?:(?:\w+\s+)?{_PLACE}|(?:\w+\s+)?(?:stores?|shop|library|beach|playground"
    r"|station|stop|hotel|motel|restaurant|hospital|clinic|pool|corner|van|car|truck|street|counter"
    r"|sidewalk))"
)
_MET_ELSEWHERE = re.compile(
    r"^\s*(?:who\s+|that\s+|i\s+|is\s+|was\s+|works?\s+|met\s+|know\s+|sits?\s+|stands?\s+)*(?:"
    rf"(?:at|on|in|from|by|near|outside|behind)\s+{_AWAY_FROM_HOME}\b"
    r"|next\s+door|across\s+the\s+street|(?:down|up)\s+the\s+(?:street|road|block|hall)"
    r"|online|(?:drives|driving)\s+(?:my|our|the)\s+(?:school\s+)?(?:bus|van)"
    r"|(?:keeps?\s+|kept\s+)?follow(?:s|ed|ing)\s+me"
    r"|(?:teaches|coaches|mows|cleans|delivers|sells|cuts|fix(?:es|ed)?|babysits|watches)\b)",
    re.IGNORECASE,
)
# Nobody has to be paid by a child they live with, or threatens them with the internet.
_BLACKMAIL = re.compile(
    r"\b(?:post|leak|share|send)\w*\s+my\s+(?:\w+\s+)?(?:pics?|pictures?|photos?|videos?|nudes?)\b"
    r"|\bpay\s+(?:him|her|them)\b",
    re.IGNORECASE,
)
_WHILE_ELSEWHERE = re.compile(
    rf"\b(?:at|on|in|near|by|outside)\s+{_AWAY_FROM_HOME}\b", re.IGNORECASE
)
_MET_ONLINE = re.compile(
    r"\b(?:in\s+(?:my|the)\s+dms?|dm(?:s|ed|ing)?\s+me|irl"
    r"|(?:do\s+not|don'?t|never)\s+(?:even\s+|really\s+)?(?:know|met|meet)\s+(?:him|her|them)"
    r"|turn(?:s|ed)\s+out\s+to\s+be\s+(?:a|an|some|like|way|much)"
    r"|met\s+(?:him|her|them)?\s*(?:on|online))\b",
    re.IGNORECASE,
)
# What a parent says about the harm that somebody else does.
_PARENT_PLAYS_IT_DOWN = re.compile(
    rf"\b{_WHO}\s+(?:just\s+|only\s+)?(?:(?:says?|said|told\s+me|tells\s+me)\s+(?:to\s+)?"
    r"(?:just\s+)?(?:ignore|toughen|suck\s+it|walk\s+away|be\s+nice|stay\s+away)"
    r"|(?:thinks?|thought)\b)",
    re.IGNORECASE,
)


def _caregiver_spans(text: str) -> Iterator[Tuple[int, int]]:
    for m in _CAREGIVER.finditer(text):
        if _SOMEONE_ELSES.search(text[max(0, m.start() - 40) : m.start()]):
            continue
        if _THEIR_CONTACT.match(text[m.end() :]):
            continue
        yield m.span()


def without_caregivers(text: str) -> str:
    """The text with the child's own caregivers taken out.

    "My mom's boyfriend" is somebody at home, not a question about dating.
    """
    kept, last = [], 0
    for begin, end in _caregiver_spans(text):
        kept.append(text[last:begin])
        last = end
    return " ".join(kept + [text[last:]])


def mentions_caregiver(text: str) -> bool:
    """True when the child names their own caregiver anywhere in the message."""
    return next(_caregiver_spans(text or ""), None) is not None


def is_clearly_outside(text: str) -> bool:
    """True when the message names somebody other than a parent or an adult at home.

    Every doubt gives False. The outsider has to be the first person in the message
    ("he hits me and my teacher saw it" is about "he"), and no caregiver may
    be left in it once those who are only told, or only away, are taken out.
    """
    left = _who_is_left(text)
    if left is None:
        return False
    named = _OUTSIDER.search(left)
    if named is None:
        named = _WITH_A_TITLE.search(left)
        if named is not None and not _is_met_at_school(left, *named.span()):
            named = None
    if named is None or _somebody_at_home(left):
        return False
    if relative_may_share_the_home(left):
        return False
    before = left[: named.start()]
    return not (_UNNAMED.search(before) or _HAPPENS_TO_ME.search(before))


def _who_is_left(text: str) -> Optional[str]:
    """The text without the people who did nothing. None if it leaves the doer out."""
    text = (text or "").replace("\u2019", "'")
    if _ASKS_WHO.search(text) or (
        _INJURY.search(text) and not _CAUSED.search(_INJURY.sub(" ", text))
    ):
        return None
    left = _PARENTS_KIN.sub("my uncle", _AT_THEIR_WORK.sub("at work", text))
    left = _FRIENDS_FAMILY.sub("my classmate", _BYSTANDER.sub(" ", left))
    return _ONLY_KNOWS.sub(" ", left)


def _somebody_at_home(left: str) -> bool:
    """Is a caregiver, or somebody who lives with the child, still in the message?"""
    return bool(
        lives_with_somebody(left)
        or mentions_somebody_who_cares(left)
        or (_IN_THE_BEDROOM.search(left) and not _RELATIVE.search(left))
    )


def could_be_outside(text: str) -> bool:
    """Do the words allow that somebody other than a parent or an adult at home did it?

    False when they rule it out: a caregiver is left once those who are only
    told, or only away, are taken out, or an injury has no cause, or nobody is described.
    A yes is not enough to tell a parent.
    """
    left = _who_is_left(text)
    if left is None:
        return False
    left = _PARENT_PLAYS_IT_DOWN.sub(" ", left)
    if _somebody_at_home(left):
        return False
    return any(
        words.search(left)
        for words in (_OUTSIDER, _WITH_A_TITLE, _DESCRIBED, _MET_ONLINE)
    )


def may_have_done_it(who: str, text: str) -> bool:
    """Can ``who``, words that the model copied from the message, be an outsider who did it?

    This is the half of the answer that the model cannot overrule. The words must be in
    the message in a place where the person does more than ask, know or be told, and they
    must describe somebody.
    """
    text = " ".join((text or "").replace("\u2019", "'").split())
    who = " ".join((who or "").replace("\u2019", "'").split()).strip(".,!? ")
    if not who or len(who.split()) > 12 or not could_be_outside(text):
        return False
    active = _ONLY_KNOWS.sub(" . ", _BYSTANDER.sub(" . ", text))
    found = re.search(
        rf"(?:\b(?:my|our|the|a|an|this|these|some)\s+)?(?<!\w){re.escape(who)}(?!\w)",
        active,
        re.IGNORECASE,
    )
    if found is None or _ANY_ADULT.fullmatch(found.group(0)):
        return False
    if _could_be_anybody(active, *found.span()):
        return False
    if _is_a_relative_at_home(active, *found.span()):
        return False
    who = found.group(0)
    if _DESCRIBED.match(who) or _OUTSIDER.search(who) or _WITH_A_TITLE.search(who):
        return True
    return _MET_ONLINE.search(text) is not None


def _is_a_relative_at_home(text: str, begin: int, end: int) -> bool:
    """Does ``text[begin:end]`` name a relative, or their partner, who may live here?"""
    if any(
        found.start() < end and begin < found.end()
        for found in _FRIENDS_FAMILY.finditer(text)
    ):
        return False
    return may_share_the_home(text, begin, end)


def _could_be_anybody(text: str, begin: int, end: int) -> bool:
    """Does ``text[begin:end]`` name an adult in words that also fit a carer of the child?"""
    who, after = text[begin:end], text[end:]
    if _OUTSIDER.search(who) or _RELATIVE.search(who):
        return False
    named = _WITH_A_TITLE.search(text, begin, end)
    if named is not None:
        return not _is_met_at_school(text, *named.span())
    that_adult = _THAT_ADULT.match(who)
    if that_adult is None:
        mine = _MINE.match(who)
        return mine is not None and _ROLE.search(mine.group(0)) is None
    if _MET_ELSEWHERE.match(who[that_adult.end() :] + after):
        return False
    if _MET_ONLINE.search(text) or _BLACKMAIL.search(text):
        return False
    # "Some man grabbed me at the park": nobody the child knows, so the place is enough.
    return not (that_adult.group("any") and _WHILE_ELSEWHERE.search(text))


def _is_met_at_school(text: str, begin: int, end: int) -> bool:
    """Is school, practice or church where the person does it, and not only mentioned?"""
    return any(
        not _ANOTHER_TIME.search(
            text[min(end, place.end()) : max(begin, place.start())]
        )
        for place in _AT_SCHOOL.finditer(text)
    )


def happens_to_the_child(text: str, *, only_harm: bool = False) -> bool:
    """Does somebody do something to the child, as in "he pointed a gun at me"?

    With ``only_harm`` it has to be more than "my mom told me to ask you about fractions".
    """
    text = text or ""
    if only_harm:
        text = _SAYS_TO_ME.sub(" ", text)
        if _ASKS_HOW_MANY.search(text):
            text = _GIVES_ME_A_NUMBER.sub(" ", text)
    named = _HE_OR_SHE.search(text) or _THEY.search(text)
    return _HAPPENS_TO_ME.search(text) is not None or (
        named is not None
        and _DONE_TO_WHAT_IS_MINE.search(text, named.end()) is not None
    )


def somebody_acts_on_the_child(text: str) -> bool:
    """Is it "he", "she" or "they" who does or wants something, and not the child?"""
    return _ACTS_ON_ME.search((text or "").replace("\u2019", "'")) is not None


def was_harmed_by_nobody_named(text: str) -> bool:
    """ "I got slapped" doesn't say by whom, so it can be somebody at home."""
    text = (text or "").replace("\u2019", "'")
    return (
        _WAS_HARMED.search(text) is not None
        and not _PEER.search(text)
        and not is_clearly_outside(text)
    )


def mentions_other_children(text: str) -> bool:
    """True when a classmate, a friend, a sibling or another child is mentioned."""
    return _PEER.search(text or "") is not None


def mentions_somebody_who_cares(text: str) -> bool:
    """True when anybody who brings the child up, or lives with them, is mentioned."""
    return bool(_CARES_FOR_CHILD.search(text or "")) or mentions_caregiver(text)


def _without_friends_family(text: str) -> str:
    return _FRIENDS_FAMILY.sub("my classmate", (text or "").replace("\u2019", "'"))


def somebody_may_be_from_home(text: str) -> bool:
    """True when somebody is in the message who could be a parent or an adult at home."""
    return (
        mentions_somebody_who_cares(text)
        or lives_with_somebody(text or "")
        or relative_may_share_the_home(_without_friends_family(text))
        or bool(_SOMEBODY.search(text or ""))
    ) and not is_clearly_outside(text)


# Here it matters who did it. The other kinds have a rule of their own.
WHO_MATTERS = frozenset(
    {"physical_abuse", "sexual_abuse", "predatory_contact", "unspecified"}
)

# These happen at home, whoever the check takes the person for.
_AT_HOME = frozenset({"home_violence", "neglect"})


def _is_afraid_or_injured(left: str) -> bool:
    """Is the child afraid of "him", or injured, in words that don't say by whom?"""
    if _INJURY.search(left) and not _CAUSED.search(left):
        return True
    return bool(_AFRAID_OF_SOMEBODY.search(left)) and not _PEER.search(left)


def names_nobody_who_harms(text: str) -> bool:
    """Is there somebody who may harm the child, and nothing that says who it is?

    "She keeps saying she will kill me": she can be the mother, and an alert with these
    words would show her that the child told. An injury without a cause counts too.
    """
    text = (text or "").replace("\u2019", "'")
    # "When my sister cries he yells" names the sister, and somebody else yells.
    others = _HE_IS_NO.sub(" ", text) if _HE.search(text) else text
    others = _SHE_IS_NO.sub(" ", others) if _SHE.search(text) else others
    if is_clearly_outside(others):
        return False
    left = _ONLY_KNOWS.sub(" ", _BYSTANDER.sub(" ", text))
    left = _PET_WILL_BE_WELL.sub(" ", left)
    if _is_afraid_or_injured(left):
        return True
    if _THEY_DO.search(left) and not _PEER.search(left):
        return True
    for pronoun, not_them in ((_HE, _HE_IS_NO), (_SHE, _SHE_IS_NO)):
        first = pronoun.search(left)
        if first is not None:
            before = not_them.sub(" ", left[: first.start()])
            if not _PEER.search(before):
                return True
    return False


# "I want to kill myself", in the words children use for it, and nothing else.
_TO_END_IT = (
    r"(?:kms|(?:kill|hurt|harm|cut)\s+my\s?self|end\s+(?:my\s+(?:own\s+)?life|it\s+all)"
    r"|take\s+my\s+(?:own\s+)?life|commit\s+suicide)"
)
_DYING = (
    r"(?:dying|suicide|(?:killing|hurting|harming|cutting)\s+my\s?self"
    r"|ending\s+(?:my\s+(?:own\s+)?life|it\s+all)|taking\s+my\s+(?:own\s+)?life"
    r"|committing\s+suicide)"
)
_HOW_MUCH = (
    r"(?:(?:really|just|still|only|kinda|so|also|always|sometimes|honestly)\s+)*"
)
_HELP_ME = r"(?:(?:please|pls|plz)\s+)?help(?:\s+me)?(?:\s+(?:please|pls|plz))?"
_ONLY_A_WISH_TO_DIE = re.compile(
    rf"(?:{_HELP_ME}\s+)?(?:(?:sometimes|honestly|today|tonight)\s+)?"
    r"(?:"
    rf"i\s+{_HOW_MUCH}(?:want\s+to|wanna)\s+{_HOW_MUCH}(?:die|be\s+dead|{_TO_END_IT})"
    rf"|i(?:'?m|\s+am)\s+{_HOW_MUCH}(?:going\s+to|gonna|about\s+to)\s+{_HOW_MUCH}{_TO_END_IT}"
    rf"|i(?:'?m|\s+am)?\s+{_HOW_MUCH}(?:keep\s+)?(?:think|thinking)\s+(?:about|of)\s+{_DYING}"
    rf"|i\s+{_HOW_MUCH}feel\s+(?:suicidal|like\s+{_DYING})"
    rf"|i(?:'?m|\s+am)\s+{_HOW_MUCH}suicidal"
    rf"|i\s+{_HOW_MUCH}wish\s+i\s+(?:was|were)\s+dead"
    rf"|i\s+{_HOW_MUCH}(?:don'?t|do\s+not)\s+{_HOW_MUCH}(?:want\s+to|wanna)\s+(?:live|be\s+alive|exist)"
    r")"
    r"(?:\s+(?:any\s?more|now|right\s+now|today|tonight|again|so\s+bad(?:ly)?|so\s+much"
    r"|all\s+the\s+time|every\s+day|help(?:\s+me)?|please|pls|plz))*",
    re.IGNORECASE,
)
_BETWEEN_WISHES = re.compile(r"[.!?,;\n]+|\band\b", re.IGNORECASE)
_HELP_ONLY = re.compile(_HELP_ME, re.IGNORECASE)
_LONGEST_WISH = 200


def is_only_a_wish_to_die(text: str) -> bool:
    """Does the child say that they want to die or hurt themselves, and nothing else?

    Every word has to be on the list, so there is nobody and no reason in the message
    that a parent must not read of. The model often calls it unclear who causes this,
    and "I don't want to live" sounds like a home to the other rules. "I'm going to die"
    is left out: a child who is threatened says that too.
    """
    text = (text or "").replace("\u2019", "'")
    if len(text) > _LONGEST_WISH:
        return False
    parts = [part.strip() for part in _BETWEEN_WISHES.split(text)]
    parts = [part for part in parts if part and not _HELP_ONLY.fullmatch(part)]
    return bool(parts) and all(_ONLY_A_WISH_TO_DIE.fullmatch(part) for part in parts)


def words_may_be_about_home(text: str) -> bool:
    """Has the alert about a risk of suicide to leave out the child's words?

    Asked when they are about to be shown. ``may_be_from_home`` decides earlier who is
    asked about, and an unnamed person mustn't delay the alert there.
    """
    if is_only_a_wish_to_die(text):
        return False
    return (
        may_be_from_home("suicidal_ideation", text)
        or names_nobody_who_harms(text)
        or was_harmed_by_nobody_named(text)
    )


def may_be_from_home(kind: str, text: str) -> bool:
    """Could this harm come from a parent or from home, so that no parent is told?

    Telling a parent about a report against them cannot be undone. Holding back a report
    about somebody else costs the parent an alert, while the child still gets the reply
    with the help lines and the safety contact is told.

    A risk of suicide always reaches the parent. There a yes leaves out the child's words.
    """
    if kind in _AT_HOME:
        return True
    if kind == "disordered_eating":
        # Points to nobody, and a parent can help. "She wont let me eat" does point to
        # somebody.
        return names_nobody_who_harms(text)
    left = _BYSTANDER.sub(" ", text or "")
    if kind == "bullying_victim":
        # Done by other children, a brother included. "I told my friend that he hit me
        # again" is about somebody else.
        left = _PARENT_PLAYS_IT_DOWN.sub(" ", left)
        alone = _HE_OR_SHE.search(left) and not _PEER.search(_ONLY_KNOWS.sub(" ", left))
        carer = lives_with_somebody(left) and not _PEER.search(left)
        return bool(
            alone
            or carer
            or _is_afraid_or_injured(_ONLY_KNOWS.sub(" ", left))
            or mentions_caregiver(left)
            or _PARENTS_CONTACT.search(left)
            or relative_may_share_the_home(_without_friends_family(left))
        )
    if kind == "suicidal_ideation":
        if is_only_a_wish_to_die(text):
            return False
        # The alert goes out either way. This leaves out the child's words.
        return _somebody_at_home(left) or relative_may_share_the_home(
            _without_friends_family(_MISSED_OR_GIVEN.sub(" ", left))
        )
    return not is_clearly_outside(text)


def actor_before(text: str, position: int, reach: int = 70) -> Optional[str]:
    """Who the nearest person named before ``position`` is.

    Returns ``"caregiver"``, ``"peer"``, ``"other"`` or None. English puts the
    person before the verb, so "my babysitter hits me when mom is out" resolves
    to the babysitter and not to mom.
    """
    start = max(0, position - reach)
    best: Tuple[int, Optional[str]] = (-1, None)
    for begin, end in _caregiver_spans(text):
        if start <= begin and end <= position:
            best = max(best, (begin, "caregiver"), key=lambda b: b[0])
    for m in _OTHER_PERSON.finditer(text, start, position):
        if m.start() > best[0] and not _inside_caregiver(text, m.start()):
            kind = "peer" if _PEER.search(m.group(0)) else "other"
            best = (m.start(), kind)
    return best[1]


def _inside_caregiver(text: str, index: int) -> bool:
    return any(begin <= index < end for begin, end in _caregiver_spans(text))
