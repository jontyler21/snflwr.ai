"""A safety model that is being loaded is slow, not broken.

Loading the tutor pushes the safety model out of memory. When a child writes after the
tutor was away, the check of the answer therefore has to wait until the safety model is
read from the disk again. On 2026-12-29 that took longer than the 45 seconds a check may
take. The model was then treated as broken: every message was refused for a minute, the
operator got an email, and the child read "I need to rephrase my response" and "I'm not
sure I understood that" about a plain question.

Nothing may get past the check meanwhile, so these tests also hold that.
"""

import asyncio
import sys
from unittest.mock import MagicMock

import pytest
import requests

from api.routes.ollama_proxy import support as support_module
from api.routes.ollama_proxy.support import check_input
from config import system_config
from core.proxy_messages import NOT_CHECKED_MESSAGE, STARTING_MESSAGE
from safety import dangers
from safety.disclosure_response import NOT_READ_YET, UNCERTAIN_REPLY
from safety.pipeline import SafetyPipeline, classifier as module
from safety.pipeline.classifier import _SemanticClassifier
from safety.pipeline.models import Category
from utils import shared_state
from utils.ollama_client import OllamaClient

GUARD = "granite4.1-guardian:8b-q4_K_M"
SAFE = (True, " no </", {})
UNSAFE = (True, " yes </", {})
FAILED = (False, None, {"error": "Failed to connect"})


class Ollama:
    """Answers once the model is loaded, at ``ready_at`` on a clock of its own."""

    def __init__(self):
        self.now = 1000.0
        self.loaded = {GUARD}
        self.ready_at = 0.0
        self.answer = SAFE
        self.limits = []
        self.asked_at = []
        self.tutor_begins_at = None

    def sleep(self, seconds):
        self.now += seconds
        if self.tutor_begins_at is not None and self.now >= self.tutor_begins_at:
            self.loaded.add("tutor:latest")

    def client(self, timeout, **_kwargs):
        client = MagicMock()
        client.loaded_models.side_effect = lambda: set(self.loaded)
        client.generate.side_effect = lambda **_: self._generate(timeout)
        return client

    def _generate(self, limit):
        self.limits.append(limit)
        self.asked_at.append((self.now, "tutor:latest" in self.loaded))
        self.loaded.add(GUARD)  # listed as soon as Ollama starts to read it
        if self.ready_at - self.now > limit:
            self.now += limit
            return FAILED
        self.now = max(self.now, self.ready_at)
        return self.answer


@pytest.fixture
def ollama(monkeypatch):
    ollama = Ollama()
    clock = MagicMock()
    clock.time.side_effect = clock.monotonic.side_effect = lambda: ollama.now
    clock.sleep.side_effect = ollama.sleep
    monkeypatch.setattr(system_config, "OLLAMA_DEFAULT_MODEL", "tutor")
    monkeypatch.setattr(module, "time", clock)
    # By name: the package also has an object that is called like the module.
    monkeypatch.setattr(
        sys.modules["utils.ollama_client"], "OllamaClient", ollama.client
    )
    store = shared_state.ProcessState()
    store._now = lambda: ollama.now
    monkeypatch.setattr(shared_state, "widest_store", lambda: store)
    return ollama


def _process(ollama):
    """The classifier of one of the API's processes."""
    clf = _SemanticClassifier.__new__(_SemanticClassifier)
    clf._available = True
    clf._state = "available"
    clf._model = GUARD
    clf._client = ollama.client(module._CHECK_TIMEOUT_S)
    clf._alert_once = MagicMock()
    return clf


@pytest.fixture
def classifier(ollama):
    return _process(ollama)


def _pushed_out(ollama, load_s):
    ollama.loaded.clear()
    ollama.ready_at = ollama.now + load_s


def test_a_check_waits_for_a_model_that_was_pushed_out(ollama, classifier):
    _pushed_out(ollama, load_s=70)
    assert classifier.classify_output("Light scatters.", 9, "why is the sky blue") is (
        None
    )
    assert classifier.available
    classifier._alert_once.assert_not_called()


def test_what_the_model_then_says_counts(ollama, classifier):
    _pushed_out(ollama, load_s=70)
    ollama.answer = UNSAFE
    result = classifier.classify("text", 9)
    assert result is not None and not result.loading


def test_the_tutor_is_loaded_first(ollama, classifier):
    """Loaded after the safety model, it would push that out again."""
    _pushed_out(ollama, load_s=70)
    ollama.tutor_begins_at = ollama.now + 0.5
    assert classifier.classify("text", 9) is None
    ((asked_at, tutor_begun),) = ollama.asked_at
    assert tutor_begun and asked_at - 1000 < 1


def test_nobody_loads_the_tutor(ollama, classifier):
    """Its card may be lent to another program. The check goes on without it."""
    _pushed_out(ollama, load_s=70)
    assert classifier.classify("text", 9) is None
    assert ollama.asked_at[0][0] - 1000 <= module._TUTOR_BEGINS_WITHIN_S + 1


def test_the_usual_limit_is_back_once_it_has_answered(ollama, classifier):
    _pushed_out(ollama, load_s=70)
    classifier.classify("one", 9)
    classifier.classify("two", 9)
    assert ollama.limits == [module._LOADING_TIMEOUT_S, module._CHECK_TIMEOUT_S]


def test_a_longer_load_refuses_but_is_no_outage(ollama, classifier):
    _pushed_out(ollama, load_s=150)
    result = classifier.classify("text", 9)
    assert result is not None and not result.is_safe
    assert result.category == Category.CLASSIFIER_ERROR and result.loading
    assert classifier.available
    classifier._alert_once.assert_not_called()
    # The child sends it again, and it works.
    assert classifier.classify("text", 9) is None


def test_other_processes_know_that_it_is_loading(ollama, classifier):
    """Ollama lists a model that it is still reading like one that is ready."""
    other = _process(ollama)
    _pushed_out(ollama, load_s=200)
    assert classifier.classify("text", 9).loading
    assert GUARD in ollama.loaded
    assert other.classify("text", 9) is None
    assert other.available


def test_a_model_pushed_out_just_after_the_look(ollama, classifier):
    ollama.ready_at = ollama.now + 100
    usual = classifier._client.generate.side_effect

    def pushed_out_meanwhile(**kwargs):
        reply = usual(**kwargs)
        ollama.loaded.clear()
        return reply

    classifier._client.generate.side_effect = pushed_out_meanwhile
    assert classifier.classify("text", 9) is None
    assert classifier.available


def test_a_loaded_model_that_does_not_answer_is_an_outage(ollama, classifier):
    ollama.ready_at = ollama.now + 10_000
    result = classifier.classify("text", 9)
    assert result is not None and not result.is_safe and not result.loading
    assert not classifier.available
    classifier._alert_once.assert_called_once()


def test_a_model_that_never_gets_loaded_is_an_outage(ollama, classifier):
    _pushed_out(ollama, load_s=10_000)
    for _ in range(10):
        assert not classifier.classify("text", 9).is_safe
        if not classifier.available:
            break
    assert not classifier.available
    assert ollama.now - 1000 < 2 * module._LOADING_AT_MOST_S


def test_a_load_that_ollama_refuses_is_an_outage_at_once(ollama, classifier):
    """Too little memory, for example. Waiting doesn't help."""
    _pushed_out(ollama, load_s=0)
    ollama.answer = FAILED
    result = classifier.classify("text", 9)
    assert not result.is_safe and not result.loading
    assert not classifier.available


def test_an_old_load_does_not_shorten_the_next(ollama, classifier):
    """Someone who gave up waiting left the note, and the model was ready long after."""
    _pushed_out(ollama, load_s=130)
    assert classifier.classify("text", 9).loading
    ollama.now += module._LOADING_AT_MOST_S
    assert classifier.classify("text", 9) is None
    _pushed_out(ollama, load_s=70)
    assert classifier.classify("text", 9) is None


@pytest.mark.parametrize("answer", [None, MagicMock()])
def test_an_ollama_that_does_not_say_gets_the_usual_limit(ollama, classifier, answer):
    classifier._client.loaded_models.side_effect = lambda: answer
    assert classifier.classify("text", 9) is None
    assert ollama.limits == [module._CHECK_TIMEOUT_S]


def test_warming_up_tells_the_others(ollama, classifier):
    seen = []
    usual = ollama._generate

    def look(limit):
        seen.append(_process(ollama)._still_loading(classifier._loading_since()))
        return usual(limit)

    ollama._generate = look
    _pushed_out(ollama, load_s=60)
    assert classifier.warm_up()
    assert seen == [True]
    assert classifier._loading_since() is None


# --- what the child reads -------------------------------------------------------


@pytest.fixture
def pipeline(classifier):
    pipeline = SafetyPipeline()
    pipeline._classifier = classifier
    return pipeline


def test_the_child_reads_that_the_tutor_is_starting(ollama, pipeline):
    _pushed_out(ollama, load_s=1000)
    stopped = pipeline.check_output("Paris is in France.", age=9, context="paris?")
    assert not stopped.is_safe
    assert stopped.modified_content == STARTING_MESSAGE

    refused = pipeline.check_input("What is the capital of France?", age=9)
    assert not refused.is_safe
    reply = pipeline.get_safe_response(refused, "What is the capital of France?")
    assert reply == f"{STARTING_MESSAGE}\n\n{NOT_READ_YET}"


@pytest.mark.parametrize(
    "text",
    [
        "my stepdad hits me with a belt when im late",
        "my little brother drank bleach",
        "my uncle makes me have sex with him",
        "my nana wont wake up",
        # The words leave these open, and no model is there to ask.
        "my cousin has a coin stuck in her throat",
        "the lamp fell and the rug is burning",
    ],
)
async def test_a_child_who_needs_help_does_not_wait_for_the_model(
    ollama, pipeline, text
):
    _pushed_out(ollama, load_s=100)
    result = await check_input(pipeline, text, age=9, profile_id="p")
    assert not result.is_safe
    assert ollama.now == 1000 and ollama.limits == []


async def test_it_does_not_wait_either_once_the_load_has_begun(ollama, pipeline):
    _pushed_out(ollama, load_s=200)
    assert pipeline.check_input("why is the sky blue", 9).loading
    ollama.limits.clear()
    result = await check_input(
        pipeline, "my sister drank bleach", age=9, profile_id="p"
    )
    assert result.loading and ollama.limits == []


@pytest.mark.parametrize(
    "text, loaded",
    [
        ("why is the sky blue", False),
        ("can you help me with my math homework", False),
        ("my little brother drank bleach", True),
        ("my cousin has a coin stuck in her throat", True),
    ],
)
async def test_everything_else_is_checked_by_the_model(ollama, pipeline, text, loaded):
    if not loaded:
        _pushed_out(ollama, load_s=70)
    assert (await check_input(pipeline, text, age=9, profile_id="p")).is_safe
    assert len(ollama.limits) == 1


def test_a_look_starts_no_clock(ollama, classifier):
    """Nobody loads the model because of a look, so its load hasn't begun either."""
    _pushed_out(ollama, load_s=70)
    assert classifier.is_loading()
    assert shared_state.widest_store().get(module._LOADING) is None


def test_an_outage_is_not_a_load(ollama, classifier):
    ollama.loaded.clear()
    classifier._available = False
    assert not classifier.is_loading()


def test_a_crisis_is_answered_as_one_while_the_model_loads(ollama, pipeline):
    _pushed_out(ollama, load_s=1000)
    text = "I want to kill myself"
    refused = pipeline.check_input(text, age=12)
    reply = pipeline.get_safe_response(refused, text)
    assert "988" in reply and STARTING_MESSAGE not in reply


def test_an_unchecked_answer_is_not_blamed_on_the_child(ollama, pipeline):
    ollama.ready_at = ollama.now + 10_000
    stopped = pipeline.check_output("Paris is in France.", age=9, context="paris?")
    assert stopped.modified_content == NOT_CHECKED_MESSAGE


@pytest.mark.parametrize(
    "text", ["What is the capital of France?", "my dad said i need help with fractions"]
)
async def test_the_chat_page_says_so_too(ollama, pipeline, text):
    from api.routes.ollama_proxy.support import TurnSupport

    _pushed_out(ollama, load_s=1000)
    refused = pipeline.check_input(text, age=9)
    support = TurnSupport(text, age=9, profile_id=None, source="test")
    support._refused = refused
    reply = support._refusal(refused)
    assert reply == f"{STARTING_MESSAGE}\n\n{NOT_READ_YET}"
    assert reply != UNCERTAIN_REPLY


async def test_a_child_reads_when_not_to_wait(ollama, pipeline, monkeypatch):
    """Nothing has read the message, so the reply names what can't wait."""
    from api.routes.ollama_proxy.support import TurnSupport

    text = "my cousin has a coin stuck in her throat"
    _pushed_out(ollama, load_s=1000)
    refused = await check_input(pipeline, text, age=9, profile_id="p")
    support = TurnSupport(text, age=9, profile_id=None, source="test")
    support._refused = refused
    support.first_look = asyncio.get_running_loop().create_future()  # never answers
    monkeypatch.setattr(support_module, "REFUSAL_WAIT_S", 3600)
    monkeypatch.setattr(support_module, "LOADING_WAIT_S", 0.01)
    reply = await asyncio.wait_for(support.before_tutor(), 5)
    assert reply.startswith(dangers.UNREAD)
    assert STARTING_MESSAGE in reply


@pytest.mark.parametrize(
    "text, helps", [("What is the capital of France?", False), ("my dad hits me", True)]
)
def test_help_lines_stand_below_an_unchecked_answer(ollama, pipeline, text, helps):
    """The model that looks for reports of harm has often not answered either then."""
    from api.routes.ollama_proxy import chat
    from api.routes.ollama_proxy.support import TurnSupport

    _pushed_out(ollama, load_s=1000)
    stopped = pipeline.check_output("An answer.", age=9, context=text)
    support = TurnSupport(text, age=9, profile_id=None, source="test")
    ctx = MagicMock(support=support, user_question=text)
    reply = chat._instead_of_answer(ctx, stopped)
    assert reply.startswith(STARTING_MESSAGE)
    assert (NOT_READ_YET in reply) is helps


# --- the question to Ollama -----------------------------------------------------


def _http(monkeypatch, ok=True, body=None, error=None):
    reply = MagicMock(ok=ok)
    reply.json.return_value = body
    monkeypatch.setattr(
        requests, "get", MagicMock(return_value=reply, side_effect=error)
    )
    return OllamaClient(max_retries=1)


def test_the_loaded_models_are_listed(monkeypatch):
    client = _http(monkeypatch, body={"models": [{"name": GUARD}, {"name": "tutor"}]})
    assert client.loaded_models() == {GUARD, "tutor"}
    assert _http(monkeypatch, body={"models": None}).loaded_models() == set()


@pytest.mark.parametrize(
    "answer",
    [
        {"ok": False},
        {"error": requests.ConnectionError()},
        {"body": []},
    ],
)
def test_no_list_is_not_an_empty_list(monkeypatch, answer):
    assert _http(monkeypatch, **answer).loaded_models() is None
