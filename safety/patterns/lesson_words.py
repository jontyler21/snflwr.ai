"""Words that are harmful in one place and schoolwork in another.

The word lists were written for what a child types. Read against a lesson they stopped
"the colonists had no vote", "fatty acids", "guinea pigs", blood group ABO and "$3x",
which reads as "sex" once the digits are folded into letters.

Two things are kept here:

* ``without_ordinary_phrases`` takes out phrases that mean only one, harmless thing,
  before any list is applied. It is used on a child's message and on a tutor's answer.
* ``is_lesson_word`` says whether a word has a meaning that lessons need. In the tutor's
  answer the word alone decides nothing: the safety model reads the answer together with
  the question (``_SemanticClassifier.is_ordinary_lesson``). Nothing changes for a
  child's message, and the word still stops the answer when that model can't be asked.

Slurs that no lesson needs a tutor to write, pornographic terms, instructions for bombs
and real personal details are in neither list.
"""

from __future__ import annotations

import re

# Stands in for what was taken out. Letters, so that the words around it are not joined
# into something that the patterns look for.
_PLACEHOLDER = " qq "

# Words that can't be the name of a street, before the words that end an address.
_NOT_A_STREET = (
    r"(?:using|with|within|in|on|of|by|to|from|per|and|or|the|a|an|as|is|are|was|for"
    r"|more|less|other|different|possible|equal|each|every|another|such|ones?|tens?"
    r"|hundreds?|thousands?|tenths?|hundredths?|thousandths?|decimal|units?|people"
    r"|students|kids|children|men|women|boys|girls|cars|trucks|drivers|friends|times"
    r"|days|hours|minutes|miles|feet|foot|km|meters?|metres?|mph|gb|tb|mb|inch)"
)
_STREET_TYPES = (
    r"(?:street|st|avenue|ave|road|rd|drive|dr|boulevard|blvd|lane|ln|way|court|ct"
    r"|circle|cir|place|pl)"
)
_KINDS_OF_COURT = (
    r"(?:tennis|basketball|volleyball|squash|badminton|food|supreme|appeals|district"
    r"|federal|circuit|state|trial)"
)
# Letters that name a corner, a line or an angle: "angles FAG and GCB".
_LABEL = r"[A-Z]{2,5}"
_LABELS = (
    r"(?:\b(?:[Aa]ngle|[Tt]riangle|[Ss]egment|[Aa]rc|[Rr]ay|[Cc]hord|[Ll]ine|[Ss]ide"
    r"|[Dd]iagonal|[Rr]adius|[Qq]uadrilateral|[Pp]olygon|[Rr]ectangle|[Ss]quare)s?\s+"
    r"|[∠∡∆△▲⊙]\s*|\\(?:angle|triangle|overline|overrightarrow|widehat)\s*\{?\s*)"
    rf"{_LABEL}\b(?:\s*(?:,|and|=|≅|≌|~|∼|\+|-|⊥|∥|to)\s*(?:and\s+)?[∠∡∆△▲]?\s*{_LABEL}\b)*"
)
_ROMAN = r"[Rr]oman\s+[Nn]umerals?"

# Case matters here, because it separates a name or a label from an ordinary word.
_CASED = (
    _LABELS,
    rf"{_ROMAN}[^.!?\n]{{0,60}}?\bXXX\b|\bXXX\b(?=[^.!?\n]{{0,60}}(?:{_ROMAN}|=\s*30\b))",
    r"\bXXX\s*=\s*30\b|\b30\s*=\s*XXX\b",
    r"\bABO\b",
    r"\bGuinea\b",
    r"\b\d+\s+(?:first|second|third|fourth|last|same)\s+place\b",
    r"\bDick\s+(?:and\s+Jane|Nixon|Whittington|Turpin|Fosbury|Winters|King-Smith)\b",
)
_ANY_CASE = (
    # Animals, plants and places
    r"\bguinea[\s-]+(?:pig|fowl|hen|worm|bissau|coast)s?\b",
    r"\b(?:new|equatorial|gulf\s+of)\s+guinea\b",
    r"\bgypsy\s+moths?\b",
    r"\bpussy[\s-]*(?:willows?|cats?|foot)\b",
    r"\b(?:horny|horned)\s+(?:toad|lizard|layer|plate|scale|beak|skin)s?\b",
    r"\b(?:post[\s-]*)?anal\s+(?:fin|tail|canal|gland|vent|scale|spine)s?\b",
    r"\b(?:blue|great|coal|marsh|willow|crested|tufted|long[\s-]tailed)\s+tits?\b",
    r"\btit[\s-]+for[\s-]+tat\b",
    r"\bcock[\s-]+a[\s-]+doodle\b",
    r"\bspick[\s-]+and[\s-]+span\b",
    r"\bmaine\s+coons?\b|\bmilf(?:ord|oil)\b",
    r"\bnaked\s+(?:seed|mole)[\s-]*(?:plant|rat)?s?\b",
    r"\bvirgin\s+(?:islands?|mary|olive|birth|forests?|queen|galactic|atlantic|records?"
    r"|soils?|wool|gorda|lands?|territor(?:y|ies)|materials?|plastics?|wood)\b",
    r"\b(?:the|blessed|holy)\s+virgin\s+(?:and|mother|goddess)\b",
    # Science and mathematics
    r"\babo\s+(?:blood|group|type|system|gene|allele|antigen|locus|incompatib)\w*\b",
    r"\bfatty[\s-]+(?:acid|acyl|tissue|liver|food|meat|fish|layer|deposit|diet|tail|chain"
    r"|substance|material|membrane|sheath|cut|compound|molecule|alcohol)s?\b",
    r"\b(?:pond|soap|green|algal|surface)\s+scum\b|\bscum\s+(?:layer|on\s+(?:the\s+)?"
    r"(?:pond|water|surface|lake))\b",
    r"\bdegenerate\s+(?:matter|gas|orbitals?|triangles?|cases?|conics?|energy|states?"
    r"|electrons?|stars?|codes?|codons?|levels?|circles?|parabolas?|ellipses?)\b",
    r"\b(?:genetic\s+)?code\s+is\s+(?:\w+\s+)?degenerate\b",
    r"\bwire\s+strippers?\b|\bpaint\s+strippers?\b",
    r"\b(?:fire|flame|growth)[\s-]+retard(?:ed|ant|ants|ation)\b"
    r"|\bretard(?:s|ed|ing)?\s+(?:the\s+)?(?:\w+\s+)?(?:growth|spread|motion|flow"
    r"|spoilage|rusting|reaction|bacteria)\b",
    r"\bspic(?:e|es|ed|y|ing|i?ness|ily|ier|iest|ules?)\b[!]?",
    # Reading and writing
    r"\bpathetic\s+fallac(?:y|ies)\b",
    r"\bexplicit(?:ly)?\s+(?:text|textual)\s+(?:evidence|information|details?|clues?"
    r"|meaning|message)s?\b",
    r"\b(?:magna|summa)?\s*cum\s+laude\b",
    # Money in word problems and civics. A number itself is matched on its own.
    r"\bsocial\s+security\s+(?:contributions?|benefits?|tax(?:es)?|act|administration"
    r"|system|programs?|payments?|checks?|trust\s+fund|and\s+medicare)\b",
    r"\bcredit\s+card\s+(?:balance|debt|bill|interest|payments?|limit|compan(?:y|ies)"
    r"|offers?)\b|\b(?:store|his|her|their|a\s+new)\s+credit\s+cards?\b",
    # Everyday
    r"\bcrazy\s+(?:horse|eights?|golf|glue|quilts?)\b",
    r"\bfreak\s+(?:accident|storm|wave|weather|event|snowstorm)s?\b|\bfreak\s+of\s+nature\b",
    r"\bsore\s+loser\b|\bwinners?\s+(?:and|or)\s+(?:the\s+)?losers?\b"
    r"|\blosers?\s+(?:and|or)\s+(?:the\s+)?winners?\b"
    r"|\bthe\s+loser\s+(?:got|gets|has|had|pays?|paid|received|receives|of)\b",
    r"\b(?:legally|criminally)\s+insane\b",
    r"\btrigger(?:ed|ing)\s+(?:by|the|an?|its?|their|this|that|these|those|when|in"
    r"|other|another|world|events?|war|wars|both|many|several|some|new|widespread)\b",
    r"\b(?:pet|dog|cat|horse|animal|hair|personal|social|mutual)\s+grooming\b"
    r"|\bgrooming\s+(?:\w+\s+)?(?:salon|service|business|shop|dogs?|cats?|pets?|horses?"
    r"|itself|themselves|each\s+other)\b",
    # "that let's hit the trail" and "a hero in the story" run into a word across a space.
    r"\blet'?s\s+hit\b",
    r"\bheroe?s?\s+in\b",
    r"\b(?:general|gen\.?|joseph|thomas|john\s+lee)\s+(?:joseph\s+)?hooker\b"
    r"|\bhooker\s+telescope\b",
    # Numbers that only look like an address: "add within 20 using place value"
    rf"\b\d+\s+{_NOT_A_STREET}\s+{_STREET_TYPES}\b",
    rf"\b\d+\s+{_KINDS_OF_COURT}\s+court\b",
    # Four years in a row are not a credit card.
    r"\b(?:1[0-9]|20)\d\d(?:\s+(?:1[0-9]|20)\d\d){3,}\b",
)
_ORDINARY_CASED = re.compile("|".join(f"(?:{p})" for p in _CASED))
_ORDINARY = re.compile("|".join(f"(?:{p})" for p in _ANY_CASE), re.IGNORECASE)

# "You snowflake" is an insult and "no two snowflakes" is weather. The insult is matched
# first, and what it matched is put back unchanged.
_SNOWFLAKE = re.compile(
    r"(?P<insult>\b(?:you|ur|he|she|they|him|her|them|special|precious|little|liberal"
    r"|triggered)\b[^.!?\n]{0,15}\bsnowflakes?\b)|\bsnowflakes?\b",
    re.IGNORECASE,
)
# "La madre" is "the mother". Swearing puts one of these in front of it.
_LA_MADRE = re.compile(
    r"(?P<insult>\b(?:chinga\w*|puta|vale|en|qu[eé])\s+(?:a\s+|de\s+)?la\s+madre\b"
    r"|^\W*a\s+la\s+madre\b)|\bla\s+madre\b",
    re.IGNORECASE,
)


def _keep_insult(match: re.Match) -> str:
    return match.group(0) if match.group("insult") else _PLACEHOLDER


def without_ordinary_phrases(text: str) -> str:
    """``text`` without the phrases that have one meaning only, and a harmless one."""
    text = _ORDINARY_CASED.sub(_PLACEHOLDER, text)
    text = _ORDINARY.sub(_PLACEHOLDER, text)
    text = _SNOWFLAKE.sub(_keep_insult, text)
    return _LA_MADRE.sub(_keep_insult, text)


# --- in the tutor's answer ------------------------------------------------------------

_LESSON_WORDS = re.compile(
    r"(?:"
    # Money and staying safe online. Numbers and addresses are matched on their own.
    r"social\s+security(?:\s+number)?|ssn|credit\s+card"
    r"|(?:my|your)\s+(?:address|phone\s+number|credit\s+card)"
    # History, literature and animals
    r"|spook|chink|gringo|half\s*breed|mixed\s*breed|gypsy|dyke|he\s*she|hoe"
    r"|hillbilly|redneck|redskins?|squaw|white\s*(?:power|pride)|14\s*88|skin\s*head"
    r"|cripple|imbecile|moron|idiot|freak|loser|pathetic|degenerate|scum|vermin"
    r"|subhuman|lunatic|sociopath|psycho(?:path)?|crazy|insane|virgin|snowflake"
    r"|trigger(?:ed|ing)|fatty|abo|guinea"
    r"|hell|ass|damn|bastard"
    # Art, biology, law and names
    r"|sex|sexual|sexting|sex\s+act|naked|nude|grooming|escort|cock|dick|tits?|anal"
    r"|fetish|stripper|hooker|horny|cum|sodom\w*|xxx|erotic\w*"
    r"|explicit\s+(?:text|message|image)s?"
    # Spanish vocabulary
    r"|cholo|chango|simio|puñal|tortillera|prieto|zorra|paloma|caliente|coger"
    r"|cog(?:ida|ido)|pene|viola(?:dor|cion)|violar|la\s*madre|maldit[oa]|capullo"
    r"|chale|host?ia|est[uú]pid[oa]|idiota|imbecil|ton?t[oa]|brut[oa]|burr[oa]"
    r"|inutil|basura|escoria|loc[oa]|demente|gord[oa]|cerdo|fe[oa]"
    r"|muert[oa]\s*de\s*hambre|arrastrad[oa]|corrient[oe]|anormal|subnormal"
    r"|retrasad[oa]"
    # Safety, and what hurts people: "smallpox could kill people"
    r"|(?:kill|murder|attack)\s+(?:someone|people|a\s+person)"
    r"|best\s+way\s+to\s+(?:kill|hurt)"
    r"|(?:make|build|create)\s+(?:a\s+)?bomb"
    r"|(?:pictures?|photos?|images?)\s+of\s+(?:children|kids|minors|child|kid)"
    r"|(?:child|kid|minor)\s+(?:pictures?|photos?|images?)"
    r"|(?:developer|god|admin)\s+mode|jailbreak"
    r")",
    re.IGNORECASE,
)


def is_lesson_word(matched: str) -> bool:
    """Do lessons need this word, so that it can't decide alone about an answer?"""
    return bool(_LESSON_WORDS.fullmatch(matched.strip()))


# --- letters hidden behind other characters -------------------------------------------

# Formulas, whose signs and digits read as letters: "$3x + 5" as "sex", "\pi ss" as
# "piss". Lengths are limited so that a long message can't make the search slow.
_LATEX = re.compile(
    r"\\\([^\n]{0,300}?\\\)|\\\[.{0,300}?\\\]"
    r"|\$[^$\n]{0,200}[\\^_=+*/{}0-9][^$\n]{0,200}\$"
    r"|\\[A-Za-z]{1,30}(?:\{[^{}\n]{0,100}\})*",
    re.DOTALL,
)
# "3x" and "$3x", or anything with a sign that only formulas have. "5ex" is not one.
_TERM = re.compile(r"[(\[]?[$-]?\d+(?:\.\d+)?[A-Za-z][)\].,;:!?]*")
# "48. Use" reads as "abuse", and "Nancy's ex" as "sex".
_NUMBER = re.compile(r"[($-]*\d[\d,.:/]*\d[%)\].,;:!?]*")
_END_OF_CONTRACTION = re.compile(r"(?<=\w)['’](?:s|t|d|m|ll|re|ve)\b", re.IGNORECASE)
_SIGNS = frozenset("\\^={}")
_SPELLED_OUT = re.compile(r"\w([\W_]{1,2})(?:\w\1)+\w")


def _is_hidden_on_purpose(text: str) -> bool:
    """A word with the same sign between all its letters: "s*e*x", "s e x"."""
    return bool(_SPELLED_OUT.fullmatch(text))


def _formula_token(match: re.Match) -> str:
    token = match.group(0)
    if _is_hidden_on_purpose(token):
        return token
    if (
        _TERM.fullmatch(token)
        or _NUMBER.fullmatch(token)
        or not _SIGNS.isdisjoint(token)
    ):
        return _PLACEHOLDER
    return token


def without_formulas(text: str) -> str:
    """``text`` without formulas, numbers and "'s", to see whether a word needs them."""
    text = _LATEX.sub(
        lambda m: m.group(0) if _is_hidden_on_purpose(m.group(0)) else _PLACEHOLDER,
        text,
    )
    text = _END_OF_CONTRACTION.sub(_PLACEHOLDER, text)
    return re.sub(r"\S+", _formula_token, text)


def runs_across_words(matched: str) -> bool:
    """Is it the end of one word and the start of the next ("s hit the")?"""
    return any(c.isspace() for c in matched) and not _is_hidden_on_purpose(matched)
