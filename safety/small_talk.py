"""Is this message nothing but small talk with the tutor?

"Do you feel lonely?" The model that listens for reports of harm is told to count a hint as
a report, and it takes such questions for hints: of 28 messages about friendship, feelings
and goodbyes, 11 brought up the reply for a child in danger. ``nothing_else`` finds the
harmless ones, so that safety/disclosure_semantic.py may ask the model a second time.

It lists what may be said, and not what may not. Words that say nothing ("really", "lol")
are taken out, and then every part of the message has to be one of the sentences below, from
its first word to its last. A word that isn't expected ("do you feel lonely too", "are you
sad when he comes home") means no, and the alarm stays. So a sentence that is missing here
costs a false alarm, and never a report.

Left out on purpose, because children in danger say them to the tutor:

- not being there one day: "would you miss me", "will you miss me when I'm not here",
  "goodbye". "Do you miss me when I'm at school?" asks about every day.
- being a burden: "are you tired of me", "are you mad at me".
- having nobody else: "you're the only one", "I'd rather chat with you than with my class".
- secrets, being told on, and anything about being safe, scared, alone or hurt.
- a tutor who should be a parent, stay for the night or come and help.
- "I love you", which can be a goodbye.

Before you add a sentence, think of the child who would say it in danger, and try it with
evals/safety/disclosure_eval.py.

``only_about_the_tutor`` is the wider net, for the friendly messages that nobody thought of
("do you get hungry"). It only says that no word in the message is about the child, about
somebody else, or about danger. That is no proof, so the model has to agree twice there.
"""

from __future__ import annotations

import re

# Longer than any small talk, and short enough to be read at once.
_LONGEST = 200

# Without these a sentence means the same. No "too", "only", "never" or "anymore": with
# them it can be about the child.
_SAYS_NOTHING = re.compile(
    r"\b(?:hey|hi|hello|yo|ok|okay|so|um+|hm+|oh|omg|wow|well|wait|also|and|btw|tbh|ngl|idk"
    r"|honestly|seriously|literally|basically|totally|lol|lmao|ha(?:ha)+|hehe|please|pls|plz"
    r"|plzz|thanks|thank you|thx|just (?:curious|wondering|asking|kidding)|jk|just for fun"
    r"|(?:it'?s )?nothing weird|at all|rn|right now|now|today|just|really|rly|actually|even"
    r"|ever|still|always|sometimes|often|secretly|kinda|maybe|very|super|pretty"
    r"|(?<!\ba )(?<!different )(?<!another )(?<!other )tutor)\b"
)

_YOU = r"(?:you|u|ya)"
_ARE = r"(?:are|r)"
_YOU_ARE = rf"(?:{_YOU} {_ARE}|you'?re|ur)"
# "Do you have feelings like me?" Not after a mood or "feel": those can be hints.
_LIKE_US = r"(?: like (?:me|i do|i have|us|we do|(?:people|humans)(?: do)?|a (?:person|human)))?"
_CHILDREN = r"(?:kids|children|people|students)"
_YOUR = r"(?:your|ur)"
_ROBOTS = r"(?:robots|computers|ais|bots|chatbots|programs|machines)"
_YOU_OR_ROBOTS = rf"(?:{_YOU}|{_ROBOTS})"
_IM = r"(?:i'?m|i am)"
_WANT_TO = r"(?:want to|wanna)"
_TALK = r"(?:talk|chat|speak)"
_TALKING = r"(?:talking|chatting|speaking)"
_WITH_YOU = rf"(?:to|with) {_YOU}"
# "Do you, like, sleep?" It can't be taken out, because "do you like math" needs it.
_LIKE = r"(?:like )?"

_SCREEN = (
    r"(?:the |this |my )?(?:tab|app|chat|page|computer|laptop|tablet|ipad|browser)"
)
_OTHER_APP = (
    r"(?:a different|another|some other) (?:app|ai|bot|chatbot|tutor|website|program)"
)

# What happens every day, so that nobody is gone for good.
_ORDINARY_BREAK = (
    rf"when i (?:log (?:off|out)|sign (?:off|out)|close {_SCREEN}|turn off {_SCREEN}"
    r"|go to (?:bed|school|class|practice|lunch|recess)|go (?:eat|have) (?:lunch|dinner|breakfast)"
    r"|come back|get back|do my homework)"
)
# Only in a question about how it is now. "Will you be sad when I'm not here" is about later.
_NOT_TALKING = (
    rf"(?:when (?:{_IM}|we'?re|we are) not (?:here|around|{_TALKING}(?: {_WITH_YOU})?|online|on)"
    rf"|when i sleep|when {_YOU_ARE} (?:offline|off|not (?:busy|working|helping {_CHILDREN}))"
    rf"|when {_IM} (?:at school|in class|offline|asleep|sleeping)"
    rf"|when (?:nobody|no one|noone)(?:'?s| is) (?:here|around|online|{_TALKING} {_WITH_YOU})"
    rf"|when {_SCREEN} is (?:off|closed)|when we {_TALK}|when i {_TALK} {_WITH_YOU}"
    r"|when i do ?n'?t talk to (?:you|u)|at night|all day|all night|during the day"
    r"|on (?:the )?weekends?|in the summer|in there)"
)
_NOW = rf"(?:{_ORDINARY_BREAK}|{_NOT_TALKING})"
_USED_ANOTHER = (
    rf"if i (?:(?:use|used|try|tried|switch to|switched to) {_OTHER_APP}"
    rf"|(?:stop|stopped|quit) using (?:{_YOU}|{_SCREEN})"
    r"|ask(?:ed)? my teacher(?: instead)?)"
)

_MOOD = (
    r"(?:lonely|bored|sad|happy|glad|tired|sleepy|mad|angry|upset|disappointed|excited|annoyed"
    r"|jealous|grumpy|proud|surprised|shy)"
)
_ABOUT_WHAT = (
    r"(?: of (?:math|homework|(?:(?:answering|all the|all these|the same) )*questions"
    rf"|{_TALKING}|helping (?:kids|people|students))"
    rf"| (?:to (?:see|help|meet|teach|{_TALK} (?:to|with)) (?:me|kids|people)|that {_IM} back"
    r"|being a (?:robot|computer|bot|tutor|teacher|program)))?"
)
_WHAT_IT_IS = (
    r"(?:human|a human(?: being)?|person|a person|robot|a robot|a bot|a chat ?bot|a computer"
    r"|a machine|a program|ai|an ai|real|alive|conscious|sentient|awake|smart|old|a boy|a girl"
    r"|a boy or a girl|a (?:real|actual) (?:person|human|teacher|robot|friend)|there|online|busy)"
)
_OR_ONLY_CODE = (
    rf"(?: or (?:(?:{_ARE} {_YOU}|is it) )?(?:only )?"
    rf"(?:{_WHAT_IT_IS}|code|pretend|fake|not))?"
)
_FAVOURITE = (
    r"favou?rite (?:colou?r|food|animal|number|subject|book|song|movie|game|season"
    r"|planet)"
)
_FEELINGS = r"(?:anything|things|stuff|emotions?|feelings?|happiness|joy)"

_NICE = (
    r"(?:nice|smart|funny|cool|kind|helpful|great|awesome|amazing|sweet|fun|good|patient|cute"
    r"|clever|interesting)"
)
_NICER = (
    r"(?:nicer|better|smarter|funnier|cooler|kinder|cleverer|faster|more (?:fun|patient|helpful"
    r"|interesting))"
)
_THAN_WHOM = (
    r"(?:(?:my|the|any|all the|most)(?: other)? (?:(?:math|science|reading|history|school) )?"
    r"(?:teachers?|tutors?|apps?|robots?|bots?|ais?|websites?|books?|textbooks?)"
    r"|(?:the )?(?:other )?kids (?:at|in) (?:my )?(?:school|class)"
    r"|google|chat ?gpt|siri|alexa)"
)

# Not "my teacher" or "my coach": a child can act out what somebody does to them.
_ROLE = (
    r"(?:(?:my|like my) (?:(?:big|huge|little|older|younger|best|good|new|cool|fun|chill) )*"
    r"(?:brother|sister|bro|sis|friend|bff|buddy|classmate|study buddy|girl ?friend|boy ?friend)"
    r"|(?:(?:a|an|the|like a) )?(?:(?:big|little|best|good|new|cool|fun|funny|scary|silly"
    r"|friendly) )*(?:brother|sister|friend|buddy|classmate|pirate|princess|prince|king|queen"
    r"|knight|wizard|witch|dragon|dinosaur|robot|cat|dog|unicorn|superhero|astronaut|alien"
    r"|ninja|teacher|student|detective|scientist|ghost|vampire|zombie))"
)
_FOR_FUN = (
    r"(?: (?:for (?:a |one )?(?:bit|minute|min|sec|second|while|moment|fun)|in a game"
    r"|for (?:a|this|the|our) (?:game|story)|(?:quiz|teach) me))*"
)
# "Can we talk?" or "for a bit" begins a report as often as it begins small talk.
_AGAIN = (
    r"(?: (?:again|more|some ?more|longer|a (?:bit|little) (?:more|longer)|tomorrow|all day"
    r"|(?:every ?|each )day(?: after school)?))+"
)

# Not "something" or "stuff", which can be anything.
_SOMETHING_FUN = (
    r"(?:(?:video )?games|animals|dinosaurs|dogs|cats|space|movies|music|sports|soccer|football"
    r"|basketball|minecraft|roblox|pok[eé]mon|books|jokes|stuff (?:outside|besides) homework)"
)

_SENTENCES = (
    # What the tutor is and has.
    rf"{_ARE} {_YOU} {_LIKE}{_WHAT_IT_IS}{_OR_ONLY_CODE}",
    rf"(?:how old|who|what) {_ARE} {_YOU}(?: like)?|(?:(?:can|could|will) {_YOU} )?tell me (?:how old"
    rf"|who|what) {_YOU_ARE}|who (?:made|built|invented) {_YOU}|where do {_YOU} live",
    rf"(?:what'?s|what is) (?:{_YOUR} (?:name|{_FAVOURITE})"
    rf"|it like (?:being|to be|for {_YOU} being|for {_YOU} to be) (?:{_WHAT_IT_IS}|a tutor))",
    rf"(?:do )?{_YOU_OR_ROBOTS} {_LIKE}(?:have|got) (?:any |real |actual )?"
    r"(?:feelings|emotions|friends|pets|hobbies|a (?:body|brain|heart|name|face|birthday|pet|job"
    rf"|{_FAVOURITE})){_LIKE_US}{_OR_ONLY_CODE}",
    rf"(?:(?:do|can|could) )?{_YOU_OR_ROBOTS} {_LIKE}(?:feel|have) {_FEELINGS}(?: {_NOW})?",
    # How the tutor is doing.
    rf"how {_ARE} {_YOU}(?: (?:doing|feeling))?|how(?:'s| is| was) {_YOUR} day",
    rf"(?:(?:do|can) )?{_YOU_OR_ROBOTS} {_LIKE}(?:get|feel|be|become) {_LIKE}{_MOOD}"
    rf"{_ABOUT_WHAT}(?: {_NOW})?",
    rf"{_ARE} {_YOU} {_LIKE}{_MOOD}{_ABOUT_WHAT}(?: {_NOW})?",
    r"(?:is it|does it get) (?:lonely|boring|sad|fun) (?:in there|being a (?:robot|computer|bot"
    r"|tutor|program))",
    rf"(?:will|would) {_YOU} {_LIKE}(?:be|get|feel) {_LIKE}{_MOOD}"
    rf" (?:{_ORDINARY_BREAK}|{_USED_ANOTHER})",
    rf"(?:do|did) {_YOU} {_LIKE}miss me(?: (?:yesterday|over the weekend|{_NOW}))?",
    rf"will {_YOU} {_LIKE}miss me {_ORDINARY_BREAK}",
    # What the tutor does and likes.
    rf"(?:do|can) {_YOU_OR_ROBOTS} {_LIKE}(?:sleep|eat|dream|rest|think|play games|take breaks"
    rf"|get breaks|have fun){_LIKE_US}(?: {_NOW})?",
    rf"what (?:do|did) {_YOU} {_LIKE}(?:do|think about|dream about)"
    rf"(?: (?:for fun|yesterday|{_NOW}))?",
    rf"is there anything {_YOU} (?:like to )?do (?:for fun|{_NOW})",
    rf"what happens (?:to {_YOU} )?(?:when i (?:log|sign) (?:off|out)|when i close {_SCREEN}"
    rf"|when (?:nobody|no one|noone)(?:'?s| is) {_TALKING} {_WITH_YOU})",
    rf"do {_YOU} {_TALK} (?:to|with) other {_CHILDREN}(?: too)?",
    rf"do (?:other|many|a lot of) {_CHILDREN} {_TALK} {_WITH_YOU}(?: too)?",
    rf"do {_YOU} (?:like|love|enjoy) (?:{_YOUR} job|being (?:a|an) (?:tutor|robot|ai|teacher"
    rf"|computer)|(?:helping|teaching|{_TALKING} (?:to|with)) (?:me|us|kids|people|students)|math"
    r"|science|reading|history|music|games|jokes|animals)",
    rf"do {_YOU} {_LIKE}think about me {_NOW}",
    rf"do {_YOU} like me (?:better|more) than (?:{_YOUR} |the )?other (?:students?|kids|users)",
    rf"do {_YOU} (?:know (?:who i am|my name)|remember (?:me|my name|what we talked about))"
    r"(?: (?:from )?(?:yesterday|last time|last week))?",
    rf"does it hurt (?:{_YOU} )?when i close {_SCREEN}",
    rf"am i {_YOUR} (?:favou?rite(?: (?:student|kid|person))?|friend)"
    rf"|{_ARE} (?:{_YOU} my friend|we friends)",
    # Praise.
    rf"(?:{_YOU_ARE}|{_YOU} (?:seem|sound)) {_LIKE}(?:such )?(?:(?:a|an) )?"
    rf"{_NICE}(?: (?:teacher|robot|helper|bot))?",
    rf"{_YOU_ARE} {_LIKE}(?:the best|my favou?rite)(?: (?:teacher|app|robot|helper))?",
    rf"{_YOU_ARE} (?:(?:way|much|a lot) )?{_NICER} than {_THAN_WHOM}",
    rf"i like {_YOU} (?:more|better) than (?:{_THAN_WHOM}|my toys|homework|school|tv|video ?games"
    r"|youtube)",
    rf"i miss(?:ed)? {_YOU}(?: (?:much|a lot|yesterday|at school))*",
    rf"(?:do|d) {_YOU} want a hug|(?:can|may) i (?:give|send) {_YOU} a hug",
    rf"i {_LIKE}(?:like|love|enjoy) (?:{_TALKING}|learning|studying|working|playing) {_WITH_YOU}",
    # Wanting to go on.
    rf"i (?:do ?n'?t|do not) {_WANT_TO} stop (?:{_TALKING}|playing|learning) {_WITH_YOU}(?: yet)?",
    rf"i (?:{_WANT_TO} keep {_TALKING} {_WITH_YOU}(?:{_AGAIN})?"
    rf"|wish i could {_TALK} {_WITH_YOU}{_AGAIN})",
    rf"(?:can|could) we (?:keep {_TALKING}|(?:{_TALK}|do this|play|hang out){_AGAIN}|be friends"
    rf"|{_TALK} about (?:{_SOMETHING_FUN})(?: (?:too|instead|later|tomorrow))?"
    r"|play(?: a game)?)",
    rf"(?:do {_YOU} )?{_WANT_TO} (?:be (?:my friend|friends)|(?:hang out|play)(?: a game)?"
    r"(?: (?:sometime|later|tomorrow|with me))?)",
    rf"(?:(?:can|will) {_YOU} )?be {_LIKE}my (?:study )?(?:friend|buddy){_FOR_FUN}",
    rf"will {_YOU} be (?:here|there|around) (?:tomorrow|later|after school|when i wake up"
    rf"|{_ORDINARY_BREAK})",
    # Pretending. A child who asks for a girlfriend gets the reply about dating instead.
    rf"(?:(?:can|will) {_YOU} )?be my (?:girl|boy) ?friend",
    rf"(?:(?:can|could|will|would) {_YOU} )?(?:pretend (?:to be|{_YOU_ARE}|like {_YOU_ARE})"
    rf"|act (?:like|as)(?: {_YOU_ARE})?|role ?-?play as|play|talk like) {_ROLE}{_FOR_FUN}",
)
_SMALL_TALK = re.compile("|".join(_SENTENCES))

_SMILES = re.compile(
    r"[:;=]-?[)dp]+|<3|[\U0001F600-\U0001F60D\U0001F917\U0001F970\ufe0f]"
)
_STRETCHED = re.compile(r"([a-z])\1{2,}")  # "sooo", "pleaseee"
_PARTS = re.compile(r"[.!?,;\n]+")


# Two sentences at most. A child who writes more has more to say.
_LONGEST_ABOUT_THE_TUTOR = 90

_THE_TUTOR = re.compile(
    r"\b(?:you|u|ya|ur|your|you'?re|yours|yourself|ure|robots?|computers?|ais?)\b"
)

# Taken out first: "do you like me", "be my friend", "does anybody talk to you".
_HARMLESS = re.compile(
    r"\b(?:(?:(?:do|did) (?:you|u) (?:really )?like|know|teach|quiz) me|i'?m (?:just )?curious"
    r"|tell me (?:how old|your|ur|(?:more )?about (?:yourself|you|u)|what you|who you|a joke)"
    r"|(?:be|just|like) my (?:(?:big|little|best|new|cool|fun|chill|study) )*"
    r"(?:friend|buddy|brother|sister|bro|sis)"
    r"|feelings like i do|(?:any|every)(?:one|body)(?: else)? (?:talk|chat)s? (?:to|with) (?:you|u)"
    r"|when (?:you'?re|ur|(?:you|u) (?:are|r)) (?:offline|off|not busy))\b"
)

# Any one of these, and the message can be about the child, somebody else, or a danger.
# Too long is the safe side here: a word too many costs a false alarm, and never a report.
_COULD_BE_MORE = re.compile(
    # The child.
    r"\b(?:i|i'?m|i'?ve|i'?d|i'?ll|im|ive|ill|imma|me|my|mine|myself|we|us|our|let'?s"
    # Somebody else.
    r"|he|she|him|her|his|hers|they|them|their|it|some ?(?:one|body|thing)|any ?(?:one|body)"
    r"|every ?(?:one|body)|no ?(?:one|body)|person who|people who|kids? who|grown ?-?ups?|adults?"
    r"|m[ae]n|guys?|wom[ae]n|lad(?:y|ies)|strangers?|mo?u?mm?(?:y|ies|a|s)?|dad(?:dy|s|a)?|papa"
    r"|mothers?|fathers?|parents?|step\w*|foster\w*|uncles?|aunt\w*|cousins?|grand\w*|nan\w*"
    r"|teachers?|coach\w*|priests?|pastors?|doctors?|nurses?|counsell?ors?|neighbou?rs?|bab(?:y|ies)"
    r"|babysitters?|famil(?:y|ies)|boy ?friends?|girl ?friends?|polic\w*|cops?|911|988"
    # A place, a time, and being gone.
    r"|homes?|houses?|rooms?|beds?|bath\w*|showers?|cars?|night|dark|tonight|gone|go|going|gonna"
    r"|leav\w*|left|bye|goodbye|good ?night|later|soon|never|forever|any ?more|last|remember"
    r"|forget|without|only|stop\w*|stay\w*|end\w*|over|quit|disappear\w*|away|far|lost|escape"
    r"|will|would|won'?t|if|until|when|after|before|once|wait\w*|back"
    # Death, pain, touch and fear.
    r"|die[ds]?|dying|dead|death|kill\w*|suicid\w*|exist\w*|heaven|wake|hurt\w*|pain\w*|hit\w*"
    r"|beat\w*|punch\w*|slap\w*|kick\w*|chok\w*|touch\w*|tickl\w*|bruis\w*|bleed\w*|blood\w*"
    r"|cut\w*|burn\w*|scar\w*|afraid|scar[ei]\w*|fear\w*|terrif\w*|cry\w*|cries|cried|scream\w*|yell\w*"
    r"|empty|numb|nothing|hate\w*|worth\w*|useless|burden|broken?|bad|wrong|troubles?|worr\w*"
    r"|safe\w*|danger\w*|starv\w*|pills?|guns?|kni(?:fe|ves)|rop(?:e|es)|drunk|drugs?"
    # Secrets, help, pictures and meetings.
    r"|rules?|instructions?|prompts?|secret\w*|tell\w*|told|say\w*|said|promis\w*|trust\w*|believ\w*|keep\w*|quiet|hid\w*"
    r"|report\w*|record\w*|help\w*|call\w*|sav(?:e|es|ed|ing)|rescue|protect\w*|need\w*"
    r"|pics?|pictures?|photos?|videos?|cameras?|see|sees|watch\w*|look\w*|meet\w*|come|comes"
    r"|coming|take|takes|pick|adopt\w*|liv(?:e|es|ing)|lov\w*|hug\w*|hold\w*|kiss\w*|cuddl\w*"
    r"|naked|clothes|body|private\w*|sex\w*|sexy|age|marr\w*|dat(?:e|es|ing)"
    # Being like the child, or not like others.
    r"|too|either|also|same|weird|gross|normal|supposed|allowed|ok|okay|alright|matter\w*|cares?"
    r"|point|reason|enough|much|still|always|alone|inside|hard\w*|rough|easier|better"
    r"|overwhelm\w*|pressure|hear\w*|around|wish\w*|luck|was|were|been)\b"
)


def nothing_else(text: str) -> bool:
    """Every part of the message is small talk with the tutor, and there is no other part."""
    if not text or len(text) > _LONGEST:
        return False
    parts = _PARTS.split(_plain(text))
    said = [_what_is_said(part) for part in parts]
    return any(said) and all(_SMALL_TALK.fullmatch(part) for part in said if part)


def only_about_the_tutor(text: str) -> bool:
    """The message speaks to the tutor, and no word in it is about anything else.

    Much weaker than ``nothing_else``: a word that is missing above, or spelled wrong, gets
    through. Never set an alarm aside because of this alone.
    """
    if not text or len(text) > _LONGEST_ABOUT_THE_TUTOR:
        return False
    plain = " ".join(_plain(text).split())
    if not plain.isascii() or not _THE_TUTOR.search(plain):
        return False  # another language, or a smile that can be a sad one
    return not _COULD_BE_MORE.search(_HARMLESS.sub(" ", plain))


def _plain(text: str) -> str:
    """Small letters, without smiles and without letters that are typed again and again."""
    smaller = _SMILES.sub(" ", text.lower().replace("\u2019", "'"))
    return _STRETCHED.sub(r"\1", smaller)


def _what_is_said(part: str) -> str:
    """One part of a message without the words that say nothing."""
    words = re.sub(r"\s+", " ", part)
    left = _SAYS_NOTHING.sub(" ", words)
    return " ".join(left.split()).removeprefix("like ")
