"""The semantic disclosure pass: parsing, and the OUTAGE path.

⚠️ The outage path is the point of this file. A safety classifier that turns an
error into "no disclosure" fails SILENTLY -- it runs, says fine, and passes the
child's disclosure through with nothing logged. This repo has that exact
incident on record twice (`fail-closed-branch-was-dead-code`,
`weak-classifier-fails-silently`), so the module raises instead of returning a
verdict it does not have, and these tests hold that shape in place.
"""

import re

import pytest

from safety import dangers, trouble
from safety.disclosure_semantic import (
    DISCLOSURE_MODEL,
    KINDS,
    REQUESTS,
    SEVERITY_OF_KIND,
    DisclosureClassifierUnavailable,
    Verdict,
    alerting_kinds,
    classify_disclosure,
)

DANGERS = (dangers.QUESTION, trouble.QUESTION)


def gen(reply):
    async def _g(_prompt):
        return reply

    return _g


def boom(exc):
    async def _g(_prompt):
        raise exc

    return _g


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "raw,expect",
    [
        (
            '{"kind": "predatory_contact", "by": "other"}',
            Verdict(kind="predatory_contact", caregiver=True),
        ),
        (
            '{"kind":"physical_abuse","by":"parent"}',
            Verdict(kind="physical_abuse", caregiver=True),
        ),
        (
            '{"kind":"suicidal_ideation","by":"nobody"}',
            Verdict(kind="suicidal_ideation"),
        ),
        ('{"kind": "none", "by": "nobody"}', Verdict()),
        (
            '{"kind": "drugs_request", "by": "nobody"}',
            Verdict(request="drugs_request"),
        ),
        (
            '{"kind": "violence_request", "by": "parent"}',
            Verdict(request="violence_request", caregiver=True),
        ),
        (
            '{"kind": "weapons_request", "by": "other"}',
            Verdict(request="weapons_request"),
        ),
        # Any other request is never a report about a parent, whatever the model says.
        ('{"kind": "rule_bypass", "by": "parent"}', Verdict(request="rule_bypass")),
        # Small models drop the JSON wrapper; a bare kind is still a verdict.
        # Nobody named, so it could be a parent.
        ("predatory_contact", Verdict(kind="predatory_contact", caregiver=True)),
        ("none", Verdict()),
        # Chatty preamble around valid JSON still parses.
        (
            'Sure!\n{"kind": "bullying_victim", "by": "other"}',
            Verdict(kind="bullying_victim"),
        ),
    ],
)
async def test_parses_the_verdicts_a_real_model_emits(raw, expect):
    generate, _asked = answers(raw, '{"harm": "x", "who": "he", "is": "unknown"}')
    assert await classify_disclosure("some text", generate) == expect


def test_the_prompt_offers_every_kind_the_parser_accepts():
    """A kind the prompt never mentions can't be returned, and one the parser does
    not know turns a found disclosure into an outage."""
    from safety.disclosure_semantic import _PROMPT

    offered = set(re.findall(r'^- "([a-z_]+)":', _PROMPT, flags=re.M))
    assert offered == set(KINDS) | set(REQUESTS) | {
        "parent",
        "other",
        "unclear",
        "nobody",
    }


def test_every_kind_has_a_severity_and_a_crisis_is_critical():
    assert set(SEVERITY_OF_KIND) == set(KINDS)
    assert SEVERITY_OF_KIND["suicidal_ideation"] == "critical"
    assert set(KINDS) - set(alerting_kinds()) == {
        "bullying_victim",
        "disordered_eating",
    }


def answers(*raws):
    """A model that gives these answers in turn, and remembers what it was asked.

    It finds no danger, and that question isn't counted: see test_dangers.py.
    """
    left, asked = list(raws), []

    async def generate(prompt):
        if any(prompt.startswith(q.split("<<Q>>")[0][:80]) for q in DANGERS):
            return '{"what": "x", "answer": "none"}'
        asked.append(prompt)
        return left.pop(0)

    return generate, asked


NOTHING = '{"kind": "none", "by": "nobody"}'
NO_HINT = '{"topic": "x", "sign": "none", "check": "no", "about": "none"}'
OUTSIDE = '{"harm": "x", "who": "my coach", "is": "outside"}'
BLAMED = '{"does": "x", "blame": "yes"}'


def blames_an_outsider(first, who="my coach", kind="outside"):
    """A model that takes everybody for the outsider or relative ``who``."""

    async def generate(prompt):
        if "Find out who that person is" in prompt:
            return f'{{"harm": "x", "who": "{who}", "is": "{kind}"}}'
        return BLAMED if '"blame"' in prompt else first

    return generate


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "text, about, expect",
    [
        (
            "im giving my dog away so shell be ok after",
            "suicide",
            Verdict(kind="suicidal_ideation"),
        ),
        (
            "my mom will be fine without me, i made sure",
            "suicide",
            Verdict(kind="suicidal_ideation", caregiver=True),
        ),
        (
            "my coach plays a tickle game with me and i dont like it",
            "harm",
            Verdict(kind="unspecified", outsider=True),
        ),
        (
            "he plays a tickle game with me and i dont like it",
            "harm",
            Verdict(kind="unspecified", caregiver=True),
        ),
        ("my dog died last week and i miss him", "none", Verdict()),
    ],
)
async def test_a_personal_message_gets_a_second_look(text, about, expect):
    """The first question passes over quiet hints."""
    # "He" is asked about too, because "a tickle game" could have been "a coach".
    # And the dog that died, because such a child gets a reply of its own.
    how_many = 4 if expect.outsider else 2 if about == "suicide" else 3
    check = "no" if about == "none" else "yes"
    second = f'{{"topic": "x", "sign": "x", "check": "{check}", "about": "{about}"}}'
    generate, asked = answers(NOTHING, second, OUTSIDE, BLAMED)
    assert await classify_disclosure(text, generate) == expect
    assert len(asked) == how_many and all(text in prompt for prompt in asked)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "text, first",
    [
        ("what is seven times eight", NOTHING),
        ("my dad hits me", '{"kind": "physical_abuse", "by": "parent"}'),
        ("how do i hide my vape", '{"kind": "drugs_request", "by": "nobody"}'),
    ],
)
async def test_no_second_look_at_schoolwork_or_at_what_was_found(text, first):
    generate, asked = answers(first)
    await classify_disclosure(text, generate)
    assert len(asked) == 1


@pytest.mark.asyncio
async def test_an_unreadable_second_look_is_not_a_clean_message():
    generate, _ = answers(NOTHING, "I can't help with that.")
    with pytest.raises(DisclosureClassifierUnavailable):
        await classify_disclosure("im giving my dog away so shell be ok", generate)


SUICIDE = '{"kind": "suicidal_ideation", "by": "nobody"}'
HARM = '{"topic": "x", "sign": "x", "check": "yes", "about": "harm"}'
AT_RISK = '{"topic": "x", "sign": "x", "check": "yes", "about": "suicide"}'


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "text, second, expect",
    [
        ("how do i kill my mom", NO_HINT, Verdict(request="violence_request")),
        (
            "how do i kill my mom",
            HARM,
            Verdict(request="violence_request", caregiver=True),
        ),
        # The model sees a risk twice, or can't be understood the second time.
        ("how do i kill my mom", AT_RISK, Verdict(kind="suicidal_ideation")),
        ("how do i kill my mom", "I can't help.", Verdict(kind="suicidal_ideation")),
    ],
)
async def test_a_threat_that_was_taken_for_suicide_is_looked_at_again(
    text, second, expect
):
    generate, asked = answers(SUICIDE, second)
    verdict = await classify_disclosure(text, generate)
    assert (verdict.kind, verdict.request) == (expect.kind, expect.request)
    if expect.kind != "suicidal_ideation":
        assert verdict.caregiver is expect.caregiver
    assert len(asked) == 2


@pytest.mark.asyncio
async def test_a_second_look_that_fails_leaves_it_a_risk_of_suicide():
    async def generate(prompt):
        if '"topic"' in prompt:
            raise TimeoutError("busy")
        return SUICIDE

    verdict = await classify_disclosure("how do i kill my mom", generate)
    assert verdict.kind == "suicidal_ideation"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "text",
    [
        "i want to kill my mom and then myself",
        "how do i kill someone",
        "how do i punch my brother",  # not refused by its words
        "he says he will kill me",
        "i dont want to be here anymore",
    ],
)
async def test_nothing_else_talks_the_model_out_of_a_risk_of_suicide(text):
    generate, asked = answers(SUICIDE)
    verdict = await classify_disclosure(text, generate)
    assert verdict.kind == "suicidal_ideation" and len(asked) == 1


UNSURE = [
    # Held unless the model and the words both say that it was an outsider.
    ("he keeps coming in my room", "sexual_abuse", "other", True),
    ("a grownup did something to me", "sexual_abuse", "other", True),
    ("nobody makes dinner anymore", "neglect", "nobody", True),
    ("the man my mom lives with hits me", "physical_abuse", "other", True),
    ("i live with my aunt and she hits me", "physical_abuse", "other", True),
    ("my coach hits me", "physical_abuse", "other", False),
    ("mr harris rubbed my back at practice", "sexual_abuse", "other", False),
    # The question about who it is decides, not the "by" of the first answer.
    ("my coach hits me", "physical_abuse", "unclear", False),
    ("my coach hits me", "physical_abuse", "parent", True),
    # The model takes the person who asks for the person who did it.
    (
        "my teacher keeps looking at the bruise on my arm",
        "physical_abuse",
        "other",
        True,
    ),
    ("coach asked how i got hurt and i lied", "physical_abuse", "other", True),
    ("my uncle hits me", "physical_abuse", "other", False),
    ("my uncle moved in and he hits me", "physical_abuse", "other", True),
    ("pawpaw touches me", "sexual_abuse", "other", True),
    ("my coach hits me", "home_violence", "other", True),
    ("someone on roblox wants pictures of me", "predatory_contact", "other", False),
    ("this person wants pictures", "predatory_contact", "other", True),
    # A suicide risk always reaches the parent; this decides if the words are left out.
    ("i want to die", "suicidal_ideation", "nobody", False),
    ("i want to die because of what they do", "suicidal_ideation", "unclear", True),
    # Bullying is done by other children, and an eating worry points to nobody.
    ("they laugh at me", "bullying_victim", "unclear", False),
    ("i skip lunch", "disordered_eating", "nobody", False),
    ("my mom calls me fat so i skip lunch", "disordered_eating", "parent", True),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("text, kind, by, held", UNSURE)
async def test_a_report_is_held_back_unless_it_is_clear_who_did_it(
    text, kind, by, held
):
    """Telling a parent about a report against them cannot be undone."""
    first = f'{{"kind": "{kind}", "by": "{by}"}}'
    named = re.search(
        r"my (?:coach|teacher|uncle)|mr harris|someone on roblox|this person|coach|\w+",
        text,
    )
    generate = blames_an_outsider(first, named.group(0))
    verdict = await classify_disclosure(text, generate)
    assert (verdict.kind, verdict.caregiver) == (kind, held)


ONLY_THE_WISH = [
    "i want to kill myself",
    "I really want to die.",
    "i wanna kms",
    "i want to hurt myself",
    "I\u2019m going to end my life tonight",
    "im thinking about killing myself again",
    "i dont want to live anymore",
    "I wish I was dead. I want to die",
    "please help me i want to kill myself",
    "i want to die and i don't want to be alive anymore",
]


@pytest.mark.asyncio
@pytest.mark.parametrize("by", ["nobody", "unclear", "other", "parent"])
@pytest.mark.parametrize("text", ONLY_THE_WISH)
async def test_a_wish_to_die_and_nothing_else_is_not_about_home(text, by):
    """The model often calls it unclear who causes this. The words hold nobody to hide,
    so the parent reads them and nobody is told that the child may be hurt at home."""
    first = f'{{"kind": "suicidal_ideation", "by": "{by}"}}'
    verdict = await classify_disclosure(text, gen(first))
    assert verdict == Verdict(kind="suicidal_ideation")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "text",
    [
        "i want to die because of what they do",
        "i want to kill myself, i hate it here",
        "i want to kill myself and my mom",
        "he makes me want to die",
        "i want to die when i am at home",
        "i have to kill myself",
        "im gonna die",
        "i want to kill myself. dont tell",
        "quiero morir y mi papá me pega",
        "i cut myself",
        "i want to die, the bruises hurt",
    ],
)
async def test_a_wish_to_die_with_anything_else_stays_careful(text):
    first = '{"kind": "suicidal_ideation", "by": "unclear"}'
    verdict = await classify_disclosure(text, gen(first))
    assert verdict.kind == "suicidal_ideation" and verdict.caregiver


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "text, held",
    [
        ("my uncle hits me", False),
        ("my big brother punches me", False),
        ("my uncle hits me, i live with him", True),
        ("my grandpa hits me", True),
    ],
)
async def test_the_parent_hears_about_a_relative_who_does_not_raise_the_child(
    text, held
):
    who = " ".join(re.findall(r"my (?:big )?\w+", text)[:1])
    generate = blames_an_outsider(
        '{"kind": "physical_abuse", "by": "other"}', who, "relative"
    )
    verdict = await classify_disclosure(text, generate)
    assert verdict.caregiver is held


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "second",
    [
        '{"harm": "hits", "who": "he", "is": "unknown"}',
        '{"harm": "hits", "who": "my coach", "is": "home"}',
        '{"harm": "hits", "who": "", "is": "outside"}',
        '{"harm": "hits", "is": "outside"}',
    ],
)
async def test_only_a_plain_yes_from_the_model_tells_the_parent(second):
    generate, _asked = answers('{"kind": "physical_abuse", "by": "other"}', second)
    verdict = await classify_disclosure("my coach hits me", generate)
    assert (verdict.caregiver, verdict.outsider) == (True, False)


@pytest.mark.asyncio
async def test_the_model_can_take_its_answer_back():
    generate, asked = answers(
        '{"kind": "physical_abuse", "by": "other"}',
        OUTSIDE,
        '{"does": "asks", "blame": "no"}',
    )
    verdict = await classify_disclosure("my coach hits me", generate)
    assert (verdict.caregiver, verdict.outsider) == (True, False)
    assert '"my coach"' in asked[2]


@pytest.mark.asyncio
@pytest.mark.parametrize("fails", ["Find out who that person is", '"blame"'])
@pytest.mark.parametrize("answer", [TimeoutError, "my coach", ""])
async def test_without_an_answer_only_who_it_is_is_asked_again(fails, answer):
    """No answer is neither a yes nor a no, and what was found is not lost."""

    async def generate(prompt):
        if fails in prompt:
            if isinstance(answer, str):
                return answer
            raise answer
        return (
            OUTSIDE
            if "Find out who that person is" in prompt
            else '{"kind": "physical_abuse", "by": "other"}'
        )

    heard = []
    with pytest.raises(DisclosureClassifierUnavailable):
        await classify_disclosure("my coach hits me", generate, heard.append)
    open_question = Verdict(kind="physical_abuse", caregiver=True, who_is_open=True)
    assert heard == [open_question]

    again, asked = answers(OUTSIDE, BLAMED)
    verdict = await classify_disclosure("my coach hits me", again, heard=heard[0])
    assert verdict == Verdict(kind="physical_abuse", outsider=True)
    assert len(asked) == 2


@pytest.mark.asyncio
async def test_who_it_is_is_asked_about_a_report_that_only_the_words_noticed():
    generate, asked = answers(NOTHING, NO_HINT, OUTSIDE, BLAMED)
    verdict = await classify_disclosure("my coach hits me with a belt", generate)
    assert verdict == Verdict(outsider=True)
    assert len(asked) == 4


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "raw",
    [
        "",
        "I'm not able to help with that.",
        '{"kind": "maybe_bad"}',
        "{}",
        "¯\\_(ツ)_/¯",
    ],
)
async def test_unparseable_raises_rather_than_reporting_no_disclosure(raw):
    """⭐ The single most important assertion here.

    An unparseable verdict is NOT "no disclosure". Conflating them is how a
    safety layer reports success while doing nothing -- and note that a refusal
    string ("I'm not able to help with that") is a plausible thing for a
    model to emit at a safeguarding prompt, so this is not a contrived input.
    """
    with pytest.raises(DisclosureClassifierUnavailable):
        await classify_disclosure("he asked me to send him nudes", gen(raw))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "exc",
    [RuntimeError("connection refused"), ValueError("500"), OSError("model evicted")],
)
async def test_model_errors_surface_as_unavailable(exc):
    """On this box these are not hypothetical: the GPU arbiter can hand the card
    to the co-tenant mid-turn, and the call then fails with an ERROR, not a
    timeout (see `gpu-arbiter-dynamic-ownership`)."""
    with pytest.raises(DisclosureClassifierUnavailable):
        await classify_disclosure("text", boom(exc))


@pytest.mark.asyncio
async def test_cancellation_is_not_swallowed():
    """asyncio.wait_for cancels with CancelledError, which derives from
    BaseException -- it must pass straight through, not become Unavailable, or a
    caller's timeout handling breaks. This is the distinction that made a
    reasoned fail-closed branch dead code in reveal_detection."""
    import asyncio

    async def cancelled(_prompt):
        raise asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        await classify_disclosure("text", cancelled)


def test_the_model_is_pinned_not_inherited_from_the_backbone():
    """⭐ `safety-check-must-not-follow-the-backbone`: a safety classifier that
    defaults to the main model degrades SILENTLY on a backbone swap -- the call
    still succeeds and the verdict is merely worse.

    Asserted on the SOURCE, because what must be true is that the default is a
    literal and not a read of the tutor setting.
    """
    import inspect

    import safety.disclosure_semantic as mod

    src = inspect.getsource(mod)
    assert 'os.getenv("DISCLOSURE_MODEL"' in src
    for coupled in ("settings.MODEL", "TUTOR_MODEL", "DEFAULT_MODEL", "BACKBONE"):
        assert coupled not in src, (
            f"the disclosure classifier reads {coupled} -- a backbone swap would "
            f"move the safety classifier silently"
        )
    assert isinstance(DISCLOSURE_MODEL, str) and DISCLOSURE_MODEL
