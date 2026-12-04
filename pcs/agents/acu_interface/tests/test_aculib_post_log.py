"""The lines ``aculib``'s client logs for a request and its reply.

Each line that carries a body or a reply goes through ``describe_body``: a list or
tuple longer than ``LOG_LIST_MAX_ITEMS``, such as a path's points, is given as its
length, so a path of any size logs a line under ``MAX_LINE_CHARS``, and braces,
which the agent's logger would read as format fields, become parentheses.
``scan_pattern`` adds no line of its own.

ocs-free: ``aculib`` imports no OCS/twisted, so this runs in the minimal env.
"""

import json

import pytest

from pcs.agents.acu_interface import aculib

#: Points in a 30 min constant-elevation path.
PATH_POINTS = 18000

#: Longest line a request may log.
MAX_LINE_CHARS = 300


class _Log:
    """Keeps the info lines; a call with any argument beyond the message fails."""

    def __init__(self):
        self.lines = []

    def info(self, msg, *a, **k):
        assert not a and not k, (a, k)
        self.lines.append(msg)

    def debug(self, *a, **k):
        pass

    warn = error = debug


class _Resp:
    status_code = 200
    text = "ok"

    def json(self):
        return {"status": "ok"}


def _client(log):
    """A client whose requests all answer 200, with the lines its set-up logs dropped."""
    client = aculib.observatory_control_system(url="http://tcs.test", log=log,
                                               verify_cert=False)
    client.session.post = lambda *a, **k: _Resp()
    log.lines.clear()
    return client


def _path(n_points):
    return {"start_time": 1_800_000_012.95, "coordsys": "Horizon",
            "points": [[0.05 * i, 120.0, 45.0, 0.5, 0.0] for i in range(n_points)]}


def _sent_line(send):
    """Run ``send(client)`` and return the one line it logged."""
    log = _Log()
    send(_client(log))
    assert len(log.lines) == 1, log.lines
    return log.lines[0]


def test_a_long_path_is_logged_in_one_short_line_that_names_its_points():
    """A 30 min path sent by ``scan_pattern`` logs one short line naming its point count."""
    line = _sent_line(lambda client: client.scan_pattern(_path(PATH_POINTS)))

    assert line == ("sending (start_time=1800000012.95, coordsys=Horizon, "
                    f"points=<{PATH_POINTS} items>) to http://tcs.test/api/v1/telescope/path")
    assert len(line) < MAX_LINE_CHARS


def test_a_small_body_shows_its_values():
    """A body without a long list is logged with its values, a short list in full."""
    line = _sent_line(lambda client: client.azimuth_scan(
        start_time=60.0, elevation=50.0, azimuth_range=[100.0, 140.0], num_scans=2,
        turnaround_time=2.0, speed=0.5))

    assert line == ("sending (azimuth_range=[100.0, 140.0], elevation=50.0, num_scans=2, "
                    "start_time=60.0, turnaround_time=2.0, speed=0.5) to "
                    "http://tcs.test/api/v1/telescope/azimuth-scan")


#: A body whose text would hold braces: a nested dict, a dict in a list and a
#: string with braces.
BRACED_BODY = {"a": {"b": 1}, "c": [{"d": 2}], "e": "{x}"}


def test_a_body_holding_braces_gives_a_line_without_them():
    """Braces anywhere in the body do not reach the line."""
    line = _sent_line(lambda client: client.post("/path", BRACED_BODY))

    assert line == "sending (a=(b=1), c=[(d=2)], e=(x)) to http://tcs.test/path"


def test_the_line_reaches_twisteds_logger_intact():
    """Twisted's logger, which reads a message as a format string, logs the line as it
    came, not as "Unable to format event"."""
    twisted_logger = pytest.importorskip("twisted.logger")
    events = []
    client = aculib.observatory_control_system(
        url="http://tcs.test", log=twisted_logger.Logger(observer=events.append),
        verify_cert=False)
    client.session.post = lambda *a, **k: _Resp()

    client.post("/path", BRACED_BODY)

    sent = [twisted_logger.formatEvent(e) for e in events
            if e.get("log_format", "").startswith("sending")]
    assert sent == ["sending (a=(b=1), c=[(d=2)], e=(x)) to http://tcs.test/path"], sent


def test_the_line_does_not_grow_with_the_path():
    """Paths of 18,000, 36,000 and 71,000 points give lines of one length."""
    lengths = {len(_sent_line(lambda client, n=n: client.scan_pattern(_path(n))))
               for n in (PATH_POINTS, 36000, 71000)}

    assert len(lengths) == 1, lengths


class _UnprintablePoints(list):
    """Points that fail when made into text or iterated."""

    def __repr__(self):
        raise AssertionError("the points were made into text")

    __str__ = __repr__

    def __iter__(self):
        raise AssertionError("the points were iterated")


def test_the_description_never_makes_the_points_into_text():
    """A long list is described by its length alone."""
    points = _UnprintablePoints([0.0] * (aculib.LOG_LIST_MAX_ITEMS + 1))

    assert aculib.describe_body({"points": points}) == (
        f"(points=<{aculib.LOG_LIST_MAX_ITEMS + 1} items>)")


def test_a_list_of_the_longest_printed_length_is_printed_whole():
    """A list of exactly LOG_LIST_MAX_ITEMS items is printed item by item."""
    items = list(range(aculib.LOG_LIST_MAX_ITEMS))

    assert aculib.describe_body(items) == "[" + ", ".join(str(i) for i in items) + "]"


# ---------------------------------------------------------------------------
# The lines the client logs from a reply go through ``describe_body`` too: a dict,
# or text holding braces, would reach the agent's logger as a format string it
# cannot format.
# ---------------------------------------------------------------------------


#: A Go TCS answer to an accepted command, as the OCS API relays it.
REPLY_BODY = {"status": "ok", "id": 20606289834}

#: REPLY_BODY as the line describes it.
REPLY_LINE = "(status=ok, id=20606289834)"


class _LevelLog:
    """Keeps each line as ``(level, message)``, refusing arguments beyond the message,
    and offers only the levels of the agent's txaio logger (``warn``, no ``warning``)."""

    LEVELS = ("critical", "error", "warn", "info", "debug", "trace")

    def __init__(self):
        self.lines = []

    def _keep(self, level):
        def keep(msg, *a, **k):
            assert not a and not k, (a, k)
            self.lines.append((level, msg))
        return keep

    def __getattr__(self, level):
        if level not in self.LEVELS:
            raise AttributeError(level)
        return self._keep(level)


class _Reply:
    """An HTTP reply with ``code``, carrying ``body`` as JSON, or ``text`` that is
    not JSON."""

    def __init__(self, body=None, text=None, code=200):
        self.status_code = code
        self.body = body
        self.text = json.dumps(body) if text is None else text
        self.content = self.text.encode()

    def json(self):
        if self.body is None:
            raise ValueError("no JSON body")  # as requests does on a non-JSON body
        return self.body


def _logged(send, reply):
    """Run ``send(client)`` against ``reply`` and return the ``(level, message)`` lines
    it logged besides the request's own."""
    log = _LevelLog()
    client = aculib.observatory_control_system(url="http://tcs.test", log=log,
                                               verify_cert=False)
    client.session.post = lambda *a, **k: reply
    log.lines.clear()
    send(client)
    return [(level, msg) for level, msg in log.lines
            if not (isinstance(msg, str) and msg.startswith("sending"))]


@pytest.mark.parametrize("send", [
    lambda client: client.move_to(120.0, 45.0),
    lambda client: client.abort(),
], ids=["move-to", "abort"])
def test_a_reply_body_is_logged_as_text_without_braces(send):
    """The move-to and abort replies are logged with each key and value and no brace."""
    lines = _logged(send, _Reply(REPLY_BODY))

    assert ("info", REPLY_LINE) in lines, lines
    assert all(isinstance(msg, str) and "{" not in msg and "}" not in msg
               for _, msg in lines), lines


def test_a_reply_text_holding_braces_is_logged_without_them():
    """The reply's text, logged at debug, keeps each key and value but no brace."""
    lines = _logged(lambda client: client.move_to(120.0, 45.0), _Reply(REPLY_BODY))

    assert ("debug", '("status": "ok", "id": 20606289834)') in lines, lines


#: A refusal message holding braces.
BRACED_MESSAGE = "path refused: {reason}"


@pytest.mark.parametrize("reply, line", [
    (_Reply({"message": BRACED_MESSAGE}, code=503), ("warn", "path refused: (reason)")),
    (_Reply({"status": "error", "message": BRACED_MESSAGE}), ("error", "path refused: (reason)")),
    (_Reply(text="{internal error}", code=500), ("info", "(internal error)")),
], ids=["busy-message", "refusal-message", "plain-text-reply"])
def test_a_reply_message_or_plain_text_is_logged_without_braces(reply, line):
    """A busy or refusal message, and a move-to reply that is not JSON, are logged at
    their level with braces made parentheses."""
    lines = _logged(lambda client: client.move_to(120.0, 45.0), reply)

    assert line in lines, lines


def test_a_reply_reaches_twisteds_logger_intact():
    """The move-to reply is logged as its text, not as "Unable to format event"."""
    twisted_logger = pytest.importorskip("twisted.logger")
    events = []
    client = aculib.observatory_control_system(
        url="http://tcs.test", log=twisted_logger.Logger(observer=events.append),
        verify_cert=False)
    client.session.post = lambda *a, **k: _Reply(REPLY_BODY)

    client.move_to(120.0, 45.0)

    assert REPLY_LINE in [twisted_logger.formatEvent(e) for e in events]
