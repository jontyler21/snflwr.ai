"""An alert about a child still goes out after the mail server was away, or a restart.

These use the real databases, templates and email queue. Only the connection to the mail
server is replaced, by one that takes or refuses what it is given.
"""

import email
import importlib
import re
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from queue import Queue
from unittest.mock import MagicMock, patch

import pytest

from config import system_config
from core.email_crypto import get_email_crypto
from safety import alerts_to_send, safety_contact as contact_module
from safety.incident_logger import incident_logger
from safety.safety_contact import SafetyContact
from storage.conversation_store import conversation_store
from utils import once
from utils.email_alerts import EmailAlertSystem, EmailConfig

# The package has an object of the same name.
escalation = importlib.import_module("safety.incident_logger.escalation")

AUNT = "aunt@example.org"
MOM = "mom@example.com"


class MailServer:
    """What the mail server was given, while it works."""

    def __init__(self):
        self.works = True
        self.asked = 0
        self.got = []
        self.options = []

    def has_extn(self, name):
        return name == "dsn"

    def sendmail(self, _sender, to_email, text, rcpt_options=()):
        self.asked += 1
        self.options.append((to_email, list(rcpt_options)))
        if not self.works:
            raise ConnectionError("no route to host")
        self.got.append((to_email, email.message_from_string(text)))

    def text(self, number=-1):
        parts = self.got[number][1].get_payload()
        return re.sub(r"\s+", " ", parts[0].get_payload(decode=True).decode())


class Home:
    """One child, one parent, one safety contact, and the server's processes."""

    def __init__(self, database, monkeypatch):
        from core.authentication import AuthenticationManager
        from core.profile_manager import ProfileManager

        database.close()  # as after a start, so that foreign keys are on
        self.db = database
        self.server = MailServer()
        self.monkeypatch = monkeypatch
        auth = AuthenticationManager(database)
        ok, self.parent = auth.create_parent_account(
            username=MOM, password="Str0ng!Passw0rd", email=MOM
        )
        assert ok, self.parent
        self.child = (
            ProfileManager(database)
            .create_profile(parent_id=self.parent, name="Maya", age=9, grade="3rd")
            .profile_id
        )
        self.start()

    def start(self):
        """A new process: what the old one had in memory only is gone."""
        system = EmailAlertSystem.__new__(EmailAlertSystem)
        system.config = EmailConfig()
        system.config.ENABLE_EMAIL_ALERTS = True
        system.config.RETRY_DELAY = 0
        system.email_queue = Queue()

        @contextmanager
        def connect():
            yield self.server

        system._connect = connect
        self.mail = system
        self.contact = SafetyContact()
        patches = self.monkeypatch
        patches.setattr("utils.email_alerts.email_alert_system", system)
        patches.setattr(escalation, "get_email_system", lambda: self.mail)
        patches.setattr(contact_module, "safety_contact", self.contact)
        alerts_to_send._in_this_process.clear()

    def send(self):
        """What the email thread does with everything that is queued."""
        while not self.mail.email_queue.empty():
            self.mail._send_email_with_retry(self.mail.email_queue.get())
            self.mail.email_queue.task_done()

    def later(self, **time):
        """Let time pass, then look for what is due and send it."""
        for row in self.rows():
            self.db.execute_write(
                "UPDATE alerts_to_send SET due_at = ?, written_at = ? "
                "WHERE alert_id = ?",
                (
                    _earlier(row["due_at"], **time),
                    _earlier(row["written_at"], **time),
                    row["alert_id"],
                ),
            )
        alerts_to_send.send_due()
        self.send()

    def rows(self):
        return self.db.execute_query("SELECT * FROM alerts_to_send ORDER BY written_at")

    def alert(self, incident_type="self_harm", severity="critical"):
        _, incident = incident_logger.log_incident(
            profile_id=self.child,
            incident_type=incident_type,
            severity=severity,
            content_snippet="words of the child",
        )
        return incident


def _earlier(when, **time):
    return (datetime.fromisoformat(when) - timedelta(**time)).isoformat()


@pytest.fixture
def home(each_database, monkeypatch):
    monkeypatch.setattr(system_config, "SMTP_ENABLED", True)
    monkeypatch.setattr(system_config, "SMTP_USERNAME", "")
    monkeypatch.setattr(system_config, "ADMIN_EMAIL", "")
    monkeypatch.setattr(system_config, "SAFETY_CONTACT_EMAIL", AUNT)
    monkeypatch.setattr(contact_module.contact_confirmation, "waiting", lambda: False)
    monkeypatch.setattr(conversation_store, "db", each_database)
    monkeypatch.setattr(incident_logger, "db", each_database)
    monkeypatch.setattr(contact_module, "db_manager", each_database)
    return Home(each_database, monkeypatch)


ONE_DATABASE = pytest.mark.parametrize("each_database", ["sqlite"], indirect=True)


def _tell(home, who):
    if who == "parent":
        return home.alert()
    assert home.contact.notify(home.child)
    return None


@pytest.mark.parametrize("who, address", [("parent", MOM), ("contact", AUNT)])
def test_nothing_is_kept_of_an_email_that_was_sent(home, who, address):
    _tell(home, who)
    (row,) = home.rows()
    assert "aunt" not in str(dict(row)) and who not in str(dict(row))
    home.send()
    assert [to for to, _ in home.server.got] == [address]
    assert "late" not in home.server.text()
    assert not home.rows()


@pytest.mark.parametrize("school", [False, True])
def test_the_sending_mailbox_gets_no_answer_and_no_failure_notice(
    home, monkeypatch, school
):
    monkeypatch.setattr(type(system_config), "is_school", lambda self: school)
    _tell(home, "parent")
    home.send()
    _tell(home, "contact")
    home.send()
    (_, to_mom), (_, to_aunt) = home.server.got
    assert to_mom["Reply-To"] is None and to_aunt["Reply-To"] == AUNT
    assert dict(home.server.options) == {MOM: [], AUNT: [] if school else ["NOTIFY=NEVER"]}


@pytest.mark.parametrize("who, address", [("parent", MOM), ("contact", AUNT)])
def test_an_email_goes_out_when_the_internet_is_back(home, who, address):
    _tell(home, who)
    home.server.works = False
    home.send()
    for _ in range(12):  # hours
        home.later(hours=1)
    assert len(home.rows()) == 1 and not home.server.got
    home.server.works = True
    home.later(hours=1)
    assert [to for to, _ in home.server.got] == [address]
    assert "This message is late." in home.server.text()
    assert "Maya" in home.server.text()
    home.later(days=1)
    assert len(home.server.got) == 1 and not home.rows()


@pytest.mark.parametrize("who, address", [("parent", MOM), ("contact", AUNT)])
def test_an_email_goes_out_after_the_server_was_killed(home, who, address):
    """Its claim of the hour, which outlives the process, must not stop it."""
    _tell(home, who)
    home.start()
    home.later(seconds=30)
    assert not home.server.got, "the process that queued it may still be sending it"
    home.later(minutes=10)
    assert [to for to, _ in home.server.got] == [address]
    assert not home.rows()


@ONE_DATABASE
def test_after_an_ordinary_stop_nobody_waits(home):
    _tell(home, "contact")
    alerts_to_send.hand_on()
    home.start()
    home.later(seconds=1)
    assert [to for to, _ in home.server.got] == [AUNT]


@ONE_DATABASE
def test_two_processes_send_it_once(home):
    """One process is so slow that another one takes the alert over."""
    _tell(home, "contact")
    slow = home.mail
    home.start()
    home.later(minutes=11)
    slow._send_email_with_retry(slow.email_queue.get())
    assert len(home.server.got) == 1


@ONE_DATABASE
def test_the_address_that_is_right_by_then_is_used(home):
    home.server.works = False
    _tell(home, "parent")
    _tell(home, "contact")
    home.send()
    home.db.execute_write(
        "UPDATE accounts SET encrypted_email = ?",
        (get_email_crypto().encrypt_email("new@example.com"),),
    )
    home.monkeypatch.setattr(system_config, "SAFETY_CONTACT_EMAIL", "nurse@example.org")
    home.server.works = True
    home.later(minutes=5)
    assert {to for to, _ in home.server.got} == {"new@example.com", "nurse@example.org"}


@ONE_DATABASE
def test_a_parent_who_takes_the_contacts_address_is_not_told_late(home):
    home.server.works = False
    _tell(home, "contact")
    home.send()
    home.server.works = True
    home.monkeypatch.setattr(system_config, "SAFETY_CONTACT_EMAIL", MOM)
    home.later(minutes=5)
    assert not home.server.got
    home.monkeypatch.setattr(system_config, "SAFETY_CONTACT_EMAIL", AUNT)
    home.later(hours=1)
    assert [to for to, _ in home.server.got] == [AUNT]


@pytest.mark.parametrize("when", ["queued", "kept"])
def test_a_report_that_was_taken_back_is_not_sent(home, when):
    """It turned out to be about the parent."""
    incident = _tell(home, "parent")
    if when == "kept":
        home.server.works = False
        home.send()
        home.server.works = True
    assert incident_logger.delete_incident(incident)
    home.send()
    home.later(minutes=5)
    assert not home.server.got and not home.rows()


@pytest.mark.parametrize("who", ["parent", "contact"])
def test_nothing_is_sent_about_a_child_who_was_deleted(home, who):
    home.server.works = False
    _tell(home, who)
    home.send()
    home.db.execute_write(
        "DELETE FROM child_profiles WHERE profile_id = ?", (home.child,)
    )
    assert not home.rows()
    home.server.works = True
    home.later(hours=1)
    assert not home.server.got


@ONE_DATABASE
def test_many_reports_during_an_outage_are_one_email(home):
    home.server.works = False
    for _ in range(3):
        assert home.contact.notify(home.child)
        home.send()
    assert len(home.rows()) == 3
    home.server.works = True
    home.later(hours=1)
    home.later(hours=1)
    assert len(home.server.got) == 1 and not home.rows()


@ONE_DATABASE
def test_it_ends_after_a_week(home):
    home.server.works = False
    _tell(home, "parent")
    _tell(home, "contact")
    home.send()
    once.release(alerts_to_send._CLEAN_UP)
    home.later(days=8)
    assert not home.rows()


@ONE_DATABASE
def test_the_log_is_quiet_about_what_waits(home, caplog):
    """At home the parent reads it, and has no alert that would explain the lines."""
    _tell(home, "contact")
    home.server.works = False
    home.send()
    caplog.clear()
    for _ in range(5):
        home.later(hours=2)
    assert home.server.asked > 5
    assert not caplog.records


@ONE_DATABASE
def test_a_mail_server_that_hangs_does_not_collect_every_alert(home):
    home.server.works = False
    for _ in range(9):
        home.alert()
        home.send()
    for row in home.rows():
        home.db.execute_write(
            "UPDATE alerts_to_send SET due_at = ? WHERE alert_id = ?",
            (_earlier(row["due_at"], hours=1), row["alert_id"]),
        )
    alerts_to_send.send_due()
    assert home.mail.email_queue.qsize() == alerts_to_send._AT_ONCE


@ONE_DATABASE
def test_nothing_is_kept_while_email_is_off(home):
    home.mail.config.ENABLE_EMAIL_ALERTS = False
    home.alert()
    assert not home.contact.notify(home.child)
    assert not home.rows()


@ONE_DATABASE
def test_a_topic_note_is_not_kept(home):
    """It is on the dashboard, and nobody is in danger."""
    home.alert("asked_about_puberty", "minor")
    assert not home.rows()


@ONE_DATABASE
def test_a_full_database_does_not_stop_an_email(home):
    broken = MagicMock(wraps=home.db)
    broken.execute_write.side_effect = OSError("disk full")
    home.monkeypatch.setattr(conversation_store, "db", broken)
    _tell(home, "parent")
    _tell(home, "contact")
    home.send()
    assert [to for to, _ in home.server.got] == [MOM, AUNT]


# --- a school whose contact is the only one who is told ------------------------------------


@pytest.fixture
def school(home, monkeypatch):
    monkeypatch.setattr(type(system_config), "is_school", lambda _self: True)
    monkeypatch.setattr(contact_module, "alerts_go_to_staff", lambda *_: True)
    return home


@ONE_DATABASE
def test_the_staff_hear_when_the_contact_cannot_be_reached_after_a_restart(school):
    """The process that would have alerted them was stopped with the email in memory."""
    assert school.contact.alert_instead_of_staff(
        school.child, may_be_home=False, if_not_told=lambda: None
    )
    school.start()
    school.server.works = False
    with patch("safety.incident_logger.escalation.tell_operator") as operator:
        school.later(minutes=10)
        (incident,) = school.db.execute_query("SELECT * FROM safety_incidents")
        assert incident["incident_type"] == "self_harm"
        for _ in range(4):
            school.later(hours=1)
        assert operator.called
    assert len(school.db.execute_query("SELECT * FROM safety_incidents")) == 1
    school.server.works = True
    school.later(hours=1)
    school.later(hours=1)
    texts = [school.server.text(n) for n in range(len(school.server.got))]
    to_contact = [
        text
        for text, (to, _) in zip(texts, school.server.got, strict=True)
        if to == AUNT
    ]
    (text,) = to_contact
    assert "You are the only person we have told" not in text
    assert "account gets an alert too" in text
    assert not school.rows()


@ONE_DATABASE
def test_the_contact_who_hears_alone_still_reads_so_after_a_restart(school):
    assert school.contact.alert_instead_of_staff(
        school.child, may_be_home=False, by_outsider=True, if_not_told=lambda: None
    )
    school.start()
    school.later(minutes=10)
    (text,) = [school.server.text()]
    assert "You are the only person we have told" in text
    assert "somebody who doesn't live with them" in text


def test_a_late_email_says_when_the_child_wrote(home):
    now = datetime.now(timezone.utc)
    _tell(home, "contact")
    home.server.works = False
    home.send()
    home.server.works = True
    home.later(days=2)
    wrote = (now - timedelta(days=2)).strftime("%Y-%m-%d")
    assert f"On {wrote}" in home.server.text()


# --- a second report in the hour after an email ------------------------------------------


def _let_the_hour_pass(home):
    """The claims are held by the clock of the server, the rows by their own time."""
    once.release(f"safety-contact:harm:{home.child}")
    once.release(f"safety-contact:harm:{home.child}:after-the-hour")
    home.later(hours=1, seconds=1)


def test_a_report_in_the_hour_after_an_email_is_told_when_the_hour_is_over(home):
    """The first one can have been a false alarm, and this one the real report."""
    _tell(home, "contact")
    home.send()
    for _ in range(3):
        assert home.contact.notify(home.child) is False
    (row,) = home.rows()
    assert "aunt" not in str(dict(row)) and "contact" not in str(dict(row))
    home.later(minutes=50)
    assert len(home.server.got) == 1, "at most one an hour"
    _let_the_hour_pass(home)
    assert [to for to, _ in home.server.got] == [AUNT, AUNT]
    assert "This is another message about Maya." in home.server.text()
    assert "This message is late." not in home.server.text()
    assert "another message" not in home.server.text(0)
    assert not home.rows()


@ONE_DATABASE
def test_that_report_outlives_a_restart_and_is_not_sent_early(home):
    _tell(home, "contact")
    home.send()
    home.contact.notify(home.child)
    alerts_to_send.hand_on()
    home.start()
    home.later(minutes=30)
    assert len(home.server.got) == 1 and len(home.rows()) == 1
    _let_the_hour_pass(home)
    assert len(home.server.got) == 2


@ONE_DATABASE
def test_the_page_that_repeats_the_words_brings_no_second_email(home):
    _tell(home, "contact")
    home.send()
    assert home.contact.notify(home.child, by_page=True) is False
    assert not home.rows()


@ONE_DATABASE
def test_a_later_email_stands_for_the_one_that_waits(home):
    _tell(home, "contact")
    home.send()
    home.contact.notify(home.child)
    once.release(f"safety-contact:harm:{home.child}")
    assert home.contact.notify(home.child) is True  # a new hour has begun
    home.send()
    home.later(hours=1, seconds=1)
    assert len(home.server.got) == 2 and not home.rows()


@ONE_DATABASE
def test_a_row_of_an_older_version_is_still_sent(home):
    _tell(home, "contact")
    (row,) = home.rows()
    seal = conversation_store.encryption
    what = seal.decrypt_string(row["content"]).replace("after_another", "unknown")
    home.db.execute_write(
        "UPDATE alerts_to_send SET content = ?", (seal.encrypt_string(what),)
    )
    home.start()
    home.later(minutes=11)
    assert len(home.server.got) == 1
