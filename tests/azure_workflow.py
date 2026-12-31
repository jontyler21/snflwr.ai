"""Runs the workflow that scripts/rented_card_azure.py writes, against a pretended Azure.

It knows what that workflow uses of the Workflow Definition Language, and refuses the
rest: https://learn.microsoft.com/en-us/azure/logic-apps/expression-functions-reference
"""

import json
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

_ZONES = {"Central Standard Time": "America/Chicago", "UTC": "UTC"}
_FORMATS = {"yyyyMMdd": "%Y%m%d", "HHmm": "%H%M", "yyyy-MM-ddTHH:mm:ss": "%Y-%m-%dT%X"}
_TOKENS = re.compile(r"\s*('(?:[^']|'')*'|-?\d+|\w+|\?\[|[\[\](),])")


def _time(text):
    return datetime.fromisoformat(re.sub(r"(\.\d{6})\d*", r"\1", text))


class Failed(Exception):
    pass


class Run:
    """One run of the workflow at ``now``. ``azure(method, uri)`` answers its calls."""

    def __init__(self, definition, parameters, now, azure):
        self._parameters, self._now, self._azure = parameters, now, azure
        self._outputs, self.states = {}, {}
        self._actions(definition["actions"])

    # Actions ---------------------------------------------------------------

    def _actions(self, actions):
        left = dict(actions)
        while left:
            name = next(
                n for n, a in left.items() if not set(a.get("runAfter", {})) & set(left)
            )
            action = left.pop(name)
            after = action.get("runAfter", {})
            if all(self.states[n] in states for n, states in after.items()):
                try:
                    self._act(name, action)
                    self.states[name] = "Succeeded"
                except Failed:
                    self.states[name] = "Failed"
            else:
                self._skip(name, action)

    def _skip(self, name, action):
        self.states[name] = "Skipped"
        for inside in (action, action.get("else", {})):
            for child, its in inside.get("actions", {}).items():
                self._skip(child, its)

    def _act(self, name, action):
        kind, inputs = action["type"], action.get("inputs")
        if kind == "Compose":
            self._outputs[name] = self._value(inputs)
        elif kind == "Query":
            self._outputs[name] = [
                item
                for item in self._value(inputs["from"])
                if self._value(inputs["where"], item)
            ]
        elif kind == "Http":
            assert inputs["authentication"] == {
                "type": "ManagedServiceIdentity",
                "audience": "https://management.azure.com/",
            }
            found = self._azure(inputs["method"], self._value(inputs["uri"]))
            if found is None:
                raise Failed(name)
            self._outputs[name] = found
        elif kind == "If":
            chosen, other = action, action.get("else", {"actions": {}})
            if not self._value(action["expression"]):
                chosen, other = other, chosen
            self._skip(name, {"actions": other["actions"]})
            self._actions(chosen["actions"])
            if "Failed" in [self.states[n] for n in chosen["actions"]]:
                raise Failed(name)
        else:
            raise AssertionError(f"{kind} is not known here")

    # Expressions -----------------------------------------------------------

    def _value(self, text, item=None):
        if not isinstance(text, str) or not text.startswith("@"):
            assert not isinstance(text, str) or "@{" not in text, text
            return text
        self._tokens, self._item = _TOKENS.findall(text[1:]), item
        assert "".join(self._tokens) == re.sub(
            r"\s+(?=(?:[^']*'[^']*')*[^']*$)", "", text[1:]
        )
        found = self._one()
        assert not self._tokens, self._tokens
        return found

    def _one(self):
        token = self._tokens.pop(0)
        if token.startswith("'"):
            found = token[1:-1].replace("''", "'")
        elif re.fullmatch(r"-?\d+", token):
            found = int(token)
        elif self._tokens and self._tokens[0] == "(":
            found = self._call(token)
        else:
            raise AssertionError(f"{token} is not known here")
        while self._tokens and self._tokens[0] in ("[", "?["):
            safe = self._tokens.pop(0) == "?["
            key = self._one()
            assert self._tokens.pop(0) == "]"
            found = (
                found.get(key) if safe and found is not None else found and found[key]
            )
        return found

    def _call(self, name):
        self._tokens.pop(0)
        given = []
        while self._tokens[0] != ")":
            given.append(self._one())
            if self._tokens[0] == ",":
                self._tokens.pop(0)
        self._tokens.pop(0)
        return getattr(self, f"_f_{name}")(*given)

    def _f_utcNow(self):
        return self._now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f0Z")

    def _f_convertTimeZone(self, time, source, target, shape):
        assert source == "UTC"
        local = _time(time).astimezone(ZoneInfo(_ZONES[target]))
        return local.strftime(_FORMATS[shape])

    def _f_formatDateTime(self, time, shape):
        return _time(time).strftime(_FORMATS[shape])

    def _f_dayOfWeek(self, time):
        return _time(time).isoweekday() % 7

    def _f_addMinutes(self, time, minutes):
        return (_time(time) + timedelta(minutes=minutes)).isoformat()

    def _f_ticks(self, time):
        return int(_time(time).timestamp() * 10**7)

    def _f_contains(self, where, what):
        return what in where

    def _f_item(self):
        return self._item

    def _f_body(self, name):
        return self._outputs[name]

    _f_outputs = _f_body

    def _f_parameters(self, name):
        return self._parameters[name]["value"]

    def _f_concat(self, *parts):
        return "".join(map(str, parts))

    def _f_string(self, value):
        return value if isinstance(value, str) else json.dumps(value)

    _f_int = staticmethod(int)
    _f_length = staticmethod(len)
    _f_and = staticmethod(lambda *parts: all(parts))
    _f_or = staticmethod(lambda *parts: any(parts))
    _f_not = staticmethod(lambda part: not part)
    _f_greater = staticmethod(lambda a, b: a > b)
    _f_less = staticmethod(lambda a, b: a < b)
    _f_lessOrEquals = staticmethod(lambda a, b: a <= b)
    _f_equals = staticmethod(lambda a, b: a == b)
