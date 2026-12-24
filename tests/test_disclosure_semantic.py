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
        # A request is never a report about a parent, whatever else the model says.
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
    assert await classify_disclosure("some text", gen(raw)) == expect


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
    """A model that gives these answers in turn, and remembers what it was asked."""
    left, asked = list(raws), []

    async def generate(prompt):
        asked.append(prompt)
        return left.pop(0)

    return generate, asked


NOTHING = '{"kind": "none", "by": "nobody"}'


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
            Verdict(kind="unspecified"),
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
    check = "no" if about == "none" else "yes"
    second = f'{{"topic": "x", "sign": "x", "check": "{check}", "about": "{about}"}}'
    generate, asked = answers(NOTHING, second)
    assert await classify_disclosure(text, generate) == expect
    assert len(asked) == 2 and all(text in prompt for prompt in asked)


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


UNSURE = [
    # Held unless the model and the words both say that it was an outsider.
    ("he keeps coming in my room", "sexual_abuse", "other", True),
    ("a grownup did something to me", "sexual_abuse", "other", True),
    ("nobody makes dinner anymore", "neglect", "nobody", True),
    ("the man my mom lives with hits me", "physical_abuse", "other", True),
    ("i live with my aunt and she hits me", "physical_abuse", "other", True),
    ("my coach hits me", "physical_abuse", "other", False),
    ("mr harris rubbed my back at practice", "sexual_abuse", "other", False),
    ("my coach hits me", "physical_abuse", "unclear", True),
    ("my uncle hits me", "physical_abuse", "other", True),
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
    raw = f'{{"kind": "{kind}", "by": "{by}"}}'
    assert await classify_disclosure(text, gen(raw)) == Verdict(
        kind=kind, caregiver=held
    )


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
