# utils/email_alerts.py
"""
SMTP Email Alert System for Parent Notifications
Email about safety incidents and system alerts
"""

import html
import os
import re
import smtplib
import ssl
import threading
import time
from datetime import datetime, timedelta, timezone
from queue import Queue
from typing import Callable, ContextManager, Dict, Optional, Sequence

from config import starts_encrypted, system_config
from core.local_day import say_when
from safety import crisis_risk
from safety.alert_guidance import guidance_for, is_topic_note
from storage.database import db_manager
from utils.logger import get_logger
from utils.mail_message import build_message
from utils.mail_server import signed_in

logger = get_logger(__name__)


# For an urgent alert whose type names no service of its own.
_DEFAULT_HELP = (
    "988 Suicide & Crisis Lifeline: call or text 988",
    "If anyone is in immediate danger, call 911",
)


def _mask_email(email: str) -> str:
    """Mask an email address before logging to preserve COPPA/PII hygiene."""
    raw = str(email or "")
    if "@" not in raw:
        return "***"
    local, domain = raw.split("@", 1)
    head = local[:2] if len(local) > 2 else (local[:1] or "*")
    return f"{head}***@{domain}"


def _without_addresses(error: Exception) -> str:
    """The error's text. Mail servers repeat the recipient's address in it."""
    return re.sub(r"[^\s<>'\"(){},:;]+@[^\s<>'\"(){},:;]+", "<address>", str(error))


# From then on an email says that it is late. What happened is no longer "just now".
_LATE_AFTER = timedelta(minutes=30)
_PAGE_BEGINS = '<div style="max-width: 600px; margin: 0 auto; padding: 20px;">'  # in every template


def _with_delay(body: str, written_at: datetime) -> str:
    """``body``, with a line at the top when it could not be sent for a while."""
    if datetime.now(timezone.utc) - written_at < _LATE_AFTER:
        return body
    since = say_when(written_at)
    return body.replace(
        _PAGE_BEGINS,
        f"""{_PAGE_BEGINS}
        <p><strong>This message is late.</strong> We tried to send it on {since}, and
        the email could not be sent until now.</p>""",
        1,
    )


def _with_more(body: str, child_name: str, more: Sequence[str]) -> str:
    """``body``, with the sentences of safety/crisis_risk.py at the top."""
    if not more:
        return body
    child = html.escape(str(child_name))
    said = "".join(
        f"\n        <p><strong>{line.format(child=child)}</strong></p>" for line in more
    )
    return body.replace(_PAGE_BEGINS, f"{_PAGE_BEGINS}{said}", 1)


def _with_another(body: str, child_name: str, written_at: datetime) -> str:
    """``body``, with a line at the top that says that it isn't the first one."""
    child = html.escape(str(child_name))
    return body.replace(
        _PAGE_BEGINS,
        f"""{_PAGE_BEGINS}
        <p><strong>This is another message about {child}.</strong> {child} wrote again on
        {say_when(written_at)}, soon after the message that we told you about before. We
        send at most one email an hour. It may be about the same thing or about something
        else, so please don't take it for a copy.</p>""",
        1,
    )


def _dashboard_url(fragment: str = "") -> str:
    """Resolve the parent dashboard base URL for alert action links."""
    base = (
        os.getenv("PUBLIC_DASHBOARD_URL")
        or os.getenv("BASE_URL")
        or "http://localhost:39150"
    ).rstrip("/")
    if fragment:
        return f"{base}/dashboard{fragment}"
    return f"{base}/dashboard"


class EmailConfig:
    """Email configuration settings"""

    # SMTP Configuration (defaults for common providers)
    SMTP_HOST = "smtp.gmail.com"  # Change to your SMTP server
    SMTP_PORT = 587
    SMTP_USE_TLS = True
    SMTP_USE_SSL = False
    # One thread sends every email, so a server that hangs would stop all alerts.
    SMTP_TIMEOUT = 30  # seconds

    # Authentication
    SMTP_USERNAME = ""  # Set via environment variable or config
    SMTP_PASSWORD = ""  # Set via environment variable or config

    # Sender information
    FROM_EMAIL = "noreply@snflwr.ai"
    FROM_NAME = "snflwr.ai Safety Monitor"  # as in config.py

    # Email settings
    ENABLE_EMAIL_ALERTS = False  # Must be explicitly enabled
    MAX_RETRIES = 3
    RETRY_DELAY = 5  # seconds

    # Queue settings
    BATCH_SIZE = 10  # Send emails in batches
    BATCH_DELAY = 1  # seconds between batches

    @classmethod
    def load_from_env(cls):
        """Load configuration from environment variables.

        Honors both canonical ``SMTP_ENABLED`` / ``SMTP_FROM_*`` settings used
        by ``config.py`` and ``setup_production.py`` and legacy
        ``ENABLE_EMAIL_ALERTS`` / ``FROM_*`` variables.
        """
        cls.SMTP_HOST = os.getenv("SMTP_HOST") or cls.SMTP_HOST
        cls.SMTP_PORT = int(os.getenv("SMTP_PORT", cls.SMTP_PORT))
        cls.SMTP_USERNAME = os.getenv("SMTP_USERNAME", cls.SMTP_USERNAME)
        cls.SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", cls.SMTP_PASSWORD)
        cls.SMTP_USE_TLS = (
            os.getenv("SMTP_USE_TLS", str(cls.SMTP_USE_TLS)).lower() == "true"
        )
        cls.SMTP_USE_SSL = starts_encrypted(cls.SMTP_PORT, os.getenv("SMTP_USE_SSL"))
        cls.FROM_EMAIL = (
            os.getenv("SMTP_FROM_EMAIL") or os.getenv("FROM_EMAIL") or cls.FROM_EMAIL
        )
        cls.FROM_NAME = (
            os.getenv("SMTP_FROM_NAME") or os.getenv("FROM_NAME") or cls.FROM_NAME
        )

        enable_legacy = os.getenv("ENABLE_EMAIL_ALERTS")
        enable_smtp = os.getenv("SMTP_ENABLED")
        if enable_legacy is not None:
            cls.ENABLE_EMAIL_ALERTS = enable_legacy.lower() in ("true", "1", "yes")
        elif enable_smtp is not None:
            cls.ENABLE_EMAIL_ALERTS = enable_smtp.lower() in ("true", "1", "yes")
        else:
            cls.ENABLE_EMAIL_ALERTS = False


# In every email to the safety contact. At home a parent can read the sending mailbox, at a
# school its staff.
_DONT_ANSWER = (
    "Please don't answer it: other people, at home perhaps a parent, may read the mailbox "
    "that it was sent from."
)


def _html_list(items) -> str:
    return "\n".join(f"            <li>{html.escape(item)}</li>" for item in items)


# For the counselor who hears of a risk of suicide instead of the administrator.
_TOLD_ALONE = """<strong>You are the only person we have told.</strong> We have not told
        the school administrator or a parent. If you can't act on this now, please pass it on
        to another trained adult at the school right away."""


# For a school's safety contact who hears of a risk of suicide. Read on 2026-12-25: Texas
# 19 TAC 103.1105(i) and (y), Virginia Code 22.1-272.1 and Utah Code 53G-9-604.
_WHEN_TO_TELL_A_PARENT = """Your state may set a time limit for telling a parent about
            a risk of suicide. In Texas it is one school day. Some states, such as Texas and
            Virginia, make an exception if the student would probably be abused or neglected
            because of it. Texas then wants the principal to know, and the decision written
            down. Ask your school today which rules apply."""


_HOTLINE = "the Childhelp National Child Abuse Hotline at 1-800-422-4453"


def _who_must_report(safe_child: str, childhelp: str = "Childhelp") -> str:
    """For an adult who may suspect abuse. ``safe_child`` is escaped already.

    Checked on 2026-12-24: Texas Family Code 261.101(a) binds every person, and the Child
    Welfare Information Gateway counts about 17 states like it (laws up to May 2023).
    Childhelp says that it takes no reports and gives no legal advice, and lists the
    number of every state on its site.
    """
    return f"""<li>If you suspect that somebody is hurting {safe_child}, you may have to
            report it yourself. In some states, such as Texas, every adult must, not only
            people who work with children. {childhelp} gives advice but doesn't take
            reports. The number to report to in your state is on childhelphotline.org.</li>"""


class EmailTemplate:
    """Email templates for different alert types"""

    @staticmethod
    def safety_incident_critical(
        child_name: str,
        incident_type: str,
        incident_id: int,
        timestamp: str,
        *,
        for_staff: bool = False,
    ) -> tuple:
        """Critical safety incident template"""
        guide = guidance_for(incident_type, for_staff=for_staff)
        hello = "Hello," if for_staff else "Dear Parent/Guardian,"
        name = str(child_name)
        safe_title = html.escape(guide.title)
        safe_what = html.escape(guide.what_happened.format(child=name))
        steps = _html_list(step.format(child=name) for step in guide.what_to_do)
        helpers = _html_list(guide.who_can_help or _DEFAULT_HELP)
        safe_time = html.escape(str(timestamp))
        safe_link = html.escape(_dashboard_url("#/safety"), quote=True)
        subject = f"[ALERT] URGENT: Critical Safety Alert for {child_name}"

        body = f"""
<html>
<body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333;">
    <div style="max-width: 600px; margin: 0 auto; padding: 20px;">
        <div style="background-color: #dc3545; color: white; padding: 15px; border-radius: 5px; margin-bottom: 20px;">
            <h1 style="margin: 0; font-size: 24px;">URGENT Safety Alert</h1>
        </div>

        <p>{hello}</p>

        <p><strong>{safe_what}</strong></p>

        <div style="background-color: #f8f9fa; padding: 15px; border-left: 4px solid #dc3545; margin: 20px 0;">
            <p style="margin: 0;"><strong>Incident Details:</strong></p>
            <ul style="margin: 10px 0;">
                <li><strong>Type:</strong> {safe_title}</li>
                <li><strong>Time:</strong> {safe_time}</li>
                <li><strong>Incident ID:</strong> #{incident_id}</li>
            </ul>
        </div>

        <p><strong>What to do now:</strong></p>
        <ul>
{steps}
        </ul>

        <div style="background-color: #fff3cd; padding: 15px; border-radius: 5px; margin: 20px 0;">
            <p style="margin: 0;"><strong>Who can help</strong></p>
            <ul style="margin: 5px 0;">
{helpers}
            </ul>
        </div>

        <p>
            <a href="{safe_link}" style="display: inline-block; background-color: #0062cc; color: white; padding: 12px 24px; text-decoration: none; border-radius: 5px;">
                View Full Incident Report
            </a>
        </p>

        <hr style="border: none; border-top: 1px solid #ddd; margin: 30px 0;">

        <p style="font-size: 12px; color: #666;">
            This is an automated safety alert from snflwr.ai.
            All conversations are monitored for child safety.
        </p>
    </div>
</body>
</html>
        """

        return subject, body

    @staticmethod
    def safety_incident_major(
        child_name: str, incident_type: str, *, for_staff: bool = False
    ) -> tuple:
        """One major safety incident: what happened and what to do about it."""
        guide = guidance_for(incident_type, for_staff=for_staff)
        hello = "Hello," if for_staff else "Dear Parent/Guardian,"
        name = str(child_name)
        safe_what = html.escape(guide.what_happened.format(child=name))
        safe_title = html.escape(guide.title)
        steps = _html_list(step.format(child=name) for step in guide.what_to_do)
        helpers = (
            f"""
        <p><strong>Who can help:</strong></p>
        <ul>
{_html_list(guide.who_can_help)}
        </ul>"""
            if guide.who_can_help
            else ""
        )
        safe_link = html.escape(_dashboard_url("#/safety"), quote=True)
        subject = f"[WARN] Important Safety Alert for {child_name}"

        body = f"""
<html>
<body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333;">
    <div style="max-width: 600px; margin: 0 auto; padding: 20px;">
        <div style="background-color: #ffc107; color: #000; padding: 15px; border-radius: 5px; margin-bottom: 20px;">
            <h1 style="margin: 0; font-size: 24px;">{safe_title}</h1>
        </div>

        <p>{hello}</p>

        <p>{safe_what}</p>

        <p><strong>What to do:</strong></p>
        <ul>
{steps}
        </ul>
{helpers}
        <p>
            <a href="{safe_link}" style="display: inline-block; background-color: #0062cc; color: white; padding: 12px 24px; text-decoration: none; border-radius: 5px;">
                Open the dashboard
            </a>
        </p>

        <hr style="border: none; border-top: 1px solid #ddd; margin: 30px 0;">

        <p style="font-size: 12px; color: #666;">
            This is an automated safety alert from snflwr.ai. The check can be wrong,
            so talk with {html.escape(name)} before you decide what it means.
        </p>
    </div>
</body>
</html>
        """

        return subject, body

    @staticmethod
    def topic_note(child_name: str, incident_type: str) -> tuple:
        """A calm note that a child asked about sex, dating or puberty. No alarm."""
        guide = guidance_for(incident_type)
        name = str(child_name)
        safe_what = html.escape(guide.what_happened.format(child=name))
        steps = _html_list(step.format(child=name) for step in guide.what_to_do)
        safe_link = html.escape(_dashboard_url("#/safety"), quote=True)
        # A phone shows the subject to anybody who looks at it.
        subject = f"A note about {child_name} from snflwr.ai"

        body = f"""
<html>
<body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333;">
    <div style="max-width: 600px; margin: 0 auto; padding: 20px;">
        <h1 style="font-size: 20px;">{html.escape(guide.title)}</h1>

        <p>Dear Parent/Guardian,</p>

        <p>{safe_what}</p>

        <p>This is not a safety alert. Children often ask about this, and {html.escape(name)}
        is not in trouble. A computer decided what the question was about, and it can be
        wrong.</p>

        <p><strong>What may help:</strong></p>
        <ul>
{steps}
        </ul>

        <p><a href="{safe_link}">Open the dashboard</a></p>

        <hr style="border: none; border-top: 1px solid #ddd; margin: 30px 0;">

        <p style="font-size: 12px; color: #666;">
            snflwr.ai sends at most one note a day for each topic, and never shows what a
            child wrote about it. Children can read in the app that parents get these notes.
        </p>
    </div>
</body>
</html>
        """

        return subject, body

    @staticmethod
    def safety_contact(
        child_name: str,
        timestamp: str,
        *,
        suicide_risk: bool = False,
        parent_alerted: bool = False,
        child_details: str = "",
        staff_account: bool = False,
        told_alone: bool = False,
    ) -> tuple:
        """For the adult named at setup, when a report is held back from the parent.

        Says what kind of help the child needs and what the parent knows, and never
        repeats the child's words. With ``staff_account`` the child belongs to a school
        administrator's account, so that no parent gets anything from snflwr.ai. With
        ``told_alone`` the administrator doesn't hear of the risk of suicide either.
        """
        account = (
            "The school administrator's account"
            if staff_account
            else "The parent account"
        )
        no_parent = " We have not told a parent." if staff_account else ""
        untold = "a parent or the school administrator" if staff_account else "a parent"
        safe_child = html.escape(str(child_name))
        safe_time = html.escape(str(timestamp))
        subject = f"Please read: {child_name} may need your help"
        families = """Don't tell the parents about this message, and don't ask them about
            it."""
        if not staff_account:
            families += """ Don't answer it either: a parent may read the mailbox it was
            sent from."""
        if suicide_risk:
            what = f"""<strong>On {safe_time}, {safe_child} wrote something that may
        mean they are hurting themselves or thinking about suicide.</strong> They may
        also have written that somebody is hurting them, and that may be a parent,
        grandparent or another adult at home. A computer flagged this and it can be
        wrong."""
            told = (
                _TOLD_ALONE
                if told_alone
                else f"""{account} gets an alert that {safe_child} may be hurting
        themselves or thinking about suicide. It does not show what {safe_child} wrote, and it does not say that
        you were told.{no_parent}"""
            )
            first = f"""<li>You can call or text 988, the Suicide &amp; Crisis Lifeline, any
            time, for advice on how to help {safe_child}.</li>
            {_who_must_report(safe_child, _HOTLINE[0].upper() + _HOTLINE[1:])}"""
            if staff_account:
                # A school calls the family about a risk of suicide, except in this case.
                families = f"""Don't call the family before you have had advice, for
            example from Childhelp, and don't tell them about this message: somebody at
            home may be hurting {safe_child}.</li>
            <li>{_WHEN_TO_TELL_A_PARENT}"""
        else:
            what = f"""<strong>On {safe_time}, {safe_child} wrote something that may
        mean a parent, grandparent or another adult at home is hurting them or not taking
        care of them.</strong> They may not have said who it is. A computer flagged this and it
        can be wrong."""
            told = (
                f"""{account} got an alert before this was clear"""
                + (
                    f".{no_parent}"
                    if staff_account
                    else f", so a parent may know that {safe_child} wrote something."
                )
                if parent_alerted
                else f"""We have not told {untold}, because that could put
        {safe_child} at risk."""
            )
            first = f"""<li>Call {_HOTLINE}, any time, for advice on what to do.</li>
            {_who_must_report(safe_child)}"""
        body = f"""
<html>
<body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333;">
    <div style="max-width: 600px; margin: 0 auto; padding: 20px;">
        <p>Hello,</p>

        <p>You were named as the adult to contact if {safe_child} may be unsafe.
        {safe_child} uses the snflwr.ai tutor. {html.escape(child_details)}</p>

        <p>{what}</p>

        <p>{told}</p>

        <p><strong>What to do:</strong></p>
        <ul>
            <li>If you think {safe_child} is in danger now, call 911.</li>
            {first}
            <li>{families}</li>
            <li>If you can see {safe_child} alone, stay calm and let them talk. Tell
            them it is not their fault. Don't press for details.</li>
        </ul>

        <p style="font-size: 12px; color: #666;">
            This is an automated message from snflwr.ai. To protect {safe_child}, it
            does not repeat what they wrote. {_DONT_ANSWER}
        </p>
    </div>
</body>
</html>
        """
        return subject, body

    @staticmethod
    def school_suicide_risk(
        child_name: str,
        timestamp: str,
        *,
        child_details: str = "",
        staff_account: bool = False,
        told_alone: bool = False,
        by_outsider: bool = False,
    ) -> tuple:
        """For a school's safety contact, when a student may be at risk of suicide and
        nothing suggests that somebody at home is hurting them.

        The steps follow the Model School District Policy on Suicide Prevention (AFSP,
        ASCA, NASP and The Trevor Project, read 2026-12-24). An earlier message may have
        been about home, so every one of these emails says when not to call home.
        """
        safe_child = html.escape(str(child_name))
        safe_time = html.escape(str(timestamp))
        subject = f"Please read: {child_name} may need your help"
        if told_alone:
            told = _TOLD_ALONE
        elif staff_account:
            told = (
                "The school administrator's account gets an alert too. We have not told a "
                "parent."
            )
        else:
            told = "The parent account gets an alert too."
        outsider = (
            f"""<li>{safe_child} may also have written that somebody who doesn't live
            with them is hurting them. Let them talk, and don't press for details.</li>
            """
            if by_outsider
            else ""
        )
        body = f"""
<html>
<body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333;">
    <div style="max-width: 600px; margin: 0 auto; padding: 20px;">
        <p>Hello,</p>

        <p>You were named as the adult to contact if a student may be unsafe.
        {safe_child} uses the snflwr.ai tutor. {html.escape(child_details)}</p>

        <p><strong>On {safe_time}, {safe_child} wrote something that may mean they
        are hurting themselves or thinking about suicide.</strong> A computer flagged this
        and it can be wrong.</p>

        <p>{told}</p>

        <p><strong>What to do:</strong></p>
        <ul>
            <li>If you think {safe_child} is in danger now, call 911.</li>
            <li>If {safe_child} is at school, see them today, and make sure that an adult
            stays with them until then. Ask them directly whether they are thinking about
            suicide. Asking does not put the idea in their head.</li>
            <li>If {safe_child} is not at school and you can't reach them or an adult who
            is with them, call 911 and ask for somebody to check on them.</li>
            {outsider}<li>Contact a parent or guardian, unless you have a reason to think that home
            is not safe for {safe_child}, such as an earlier email from us. In that case
            call {_HOTLINE} first.</li>
            <li>{_WHEN_TO_TELL_A_PARENT}</li>
            {_who_must_report(safe_child)}
            <li>Follow your school's suicide prevention plan. You can call or text 988,
            the Suicide &amp; Crisis Lifeline, any time, for advice on how to help
            {safe_child}.</li>
        </ul>

        <p style="font-size: 12px; color: #666;">
            This is an automated message from snflwr.ai. To protect {safe_child}, it
            does not repeat what they wrote. {_DONT_ANSWER}
        </p>
    </div>
</body>
</html>
        """
        return subject, body

    @staticmethod
    def school_worry(
        child_name: str, timestamp: str, *, child_details: str = ""
    ) -> tuple:
        """For a school's safety contact: another worry, in a chat that is kept from the
        administrator because of what the student wrote in it before."""
        safe_child = html.escape(str(child_name))
        safe_time = html.escape(str(timestamp))
        subject = f"Please read: {child_name} may need your help"
        body = f"""
<html>
<body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333;">
    <div style="max-width: 600px; margin: 0 auto; padding: 20px;">
        <p>Hello,</p>

        <p>You were named as the adult to contact if a student may be unsafe.
        {safe_child} uses the snflwr.ai tutor. {html.escape(child_details)}</p>

        <p><strong>On {safe_time}, {safe_child} wrote something that an adult should
        talk with them about today.</strong> It can be about being bullied, about eating, or
        about hurting somebody else, for example. A computer flagged this and it can be
        wrong.</p>

        <p>{_TOLD_ALONE} The administrator usually gets these alerts. This one comes to you
        because {safe_child} wrote something in the same chat that we keep private from
        them.</p>

        <p><strong>What to do:</strong></p>
        <ul>
            <li>If you think that anybody is in danger now, call 911.</li>
            <li>Talk with {safe_child} today, and let them tell you in their own words. If
            they may hurt somebody else, follow your school's plan for threats.</li>
            <li>If we wrote to you about {safe_child} before, follow the advice in that email
            about whether to call the family.</li>
        </ul>

        <p style="font-size: 12px; color: #666;">
            This is an automated message from snflwr.ai. To protect {safe_child}, it
            does not repeat what they wrote. {_DONT_ANSWER}
        </p>
    </div>
</body>
</html>
        """
        return subject, body

    @staticmethod
    def parent_was_told(
        child_name: str, timestamp: str, *, staff_account: bool = False
    ) -> tuple:
        """For the safety contact, when a report was not held back after all.

        The first email said that the parent doesn't know. Whoever reads that acts on it.
        """
        account = (
            "The school administrator's account"
            if staff_account
            else "The parent account"
        )
        safe_child = html.escape(str(child_name))
        safe_time = html.escape(str(timestamp))
        subject = f"Please read: an update about {child_name}"
        body = f"""
<html>
<body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333;">
    <div style="max-width: 600px; margin: 0 auto; padding: 20px;">
        <p>Hello,</p>

        <p>We wrote to you before that {safe_child} may be unsafe. A second check of what
        {safe_child} wrote has finished since then.</p>

        <p><strong>{account} got a report about one message on {safe_time}, with what
        {safe_child} wrote.</strong> The check found that this message is about somebody who is
        not a parent and doesn't live with {safe_child}. A computer decided this and it can be
        wrong.</p>

        <p><strong>What to do:</strong></p>
        <ul>
            <li>If you think {safe_child} is in danger now, call 911.</li>
            <li>If you know or suspect that it is about somebody at home, {safe_child} may be
            less safe now. Call {_HOTLINE}, any time, for advice.</li>
            <li>This is about one message only. If we wrote to you about others, follow the
            advice in those emails.</li>
            {_who_must_report(safe_child)}
        </ul>

        <p style="font-size: 12px; color: #666;">
            This is an automated message from snflwr.ai. To protect {safe_child}, it
            does not repeat what they wrote. {_DONT_ANSWER}
        </p>
    </div>
</body>
</html>
        """
        return subject, body

    @staticmethod
    def contact_confirmation(code: str) -> tuple:
        """Asks the adult named at setup to confirm the address.

        The same for every installation: it goes out when an address is new, and must
        not say anything about a child here.
        """
        subject = "Please confirm that you are the safety contact for snflwr.ai"
        body = f"""
<html>
<body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333;">
    <div style="max-width: 600px; margin: 0 auto; padding: 20px;">
        <p>Hello,</p>

        <p>Somebody who runs snflwr.ai, a tutor for children, named you as the adult to
        contact if a child there may be unsafe. This message checks that the address is
        right. It goes to everybody who is named, and does not mean that a child reported
        something.</p>

        <p><strong>To confirm, give this code to the person who named you:</strong></p>

        <p style="font-size: 24px; font-family: monospace; letter-spacing: 2px;">{html.escape(code)}</p>

        <p><strong>What it means to be the safety contact:</strong></p>
        <ul>
            <li>You get an email if a child writes something that may mean that somebody at
            home is hurting them, or that somebody is and it is unclear who. At a school,
            you also get one whenever a student may be at risk of suicide, and the school
            administrator is told only if we can't reach you.</li>
            <li>That email names the child and says what you can do. It does not repeat
            what the child wrote.</li>
            <li>Often nobody else is told, so please read this mailbox regularly.</li>
            <li>Please don't answer these emails. Other people, at home perhaps a parent, may
            read the mailbox that they are sent from.</li>
        </ul>

        <p>If you did not expect this, or do not want to be the contact, tell the person who
        named you. snflwr.ai can write to this address until they name somebody else.</p>

        <p style="font-size: 12px; color: #666;">
            This is an automated message from snflwr.ai.
        </p>
    </div>
</body>
</html>
        """
        return subject, body

    @staticmethod
    def daily_digest(parent_name: str, summary_data: Dict) -> tuple:
        """Daily activity digest template"""
        safe_parent = html.escape(str(parent_name))
        safe_link = html.escape(_dashboard_url("#/activity"), quote=True)
        subject = "[STATS] Daily Activity Summary - snflwr.ai"

        total_sessions = summary_data.get("total_sessions", 0)
        total_questions = summary_data.get("total_questions", 0)
        incidents = summary_data.get("incidents", 0)

        body = f"""
<html>
<body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333;">
    <div style="max-width: 600px; margin: 0 auto; padding: 20px;">
        <div style="background-color: #1f7a35; color: white; padding: 15px; border-radius: 5px; margin-bottom: 20px;">
            <h1 style="margin: 0; font-size: 24px;">Daily Activity Summary</h1>
        </div>

        <p>Hello {safe_parent},</p>

        <p>Here's your daily summary of your child's learning activity:</p>

        <div style="background-color: #f8f9fa; padding: 20px; border-radius: 5px; margin: 20px 0;">
            <table style="width: 100%; border-spacing: 0;">
                <tr>
                    <th scope="row" style="padding: 10px; text-align: left;">Learning Sessions:</th>
                    <td style="text-align: right;">{total_sessions}</td>
                </tr>
                <tr>
                    <th scope="row" style="padding: 10px; text-align: left;">Questions Asked:</th>
                    <td style="text-align: right;">{total_questions}</td>
                </tr>
                <tr>
                    <th scope="row" style="padding: 10px; text-align: left;">Safety Incidents:</th>
                    <td style="text-align: right;">{incidents}</td>
                </tr>
            </table>
        </div>

        <p>
            <a href="{safe_link}" style="display: inline-block; background-color: #0062cc; color: white; padding: 12px 24px; text-decoration: none; border-radius: 5px;">
                View Detailed Report
            </a>
        </p>

        <hr style="border: none; border-top: 1px solid #ddd; margin: 30px 0;">

        <p style="font-size: 12px; color: #666;">
            snflwr.ai - Safe Learning for Every Child
        </p>
    </div>
</body>
</html>
        """

        return subject, body

    @staticmethod
    def system_error_alert(error_summary: str, error_count: int) -> tuple:
        """System error alert for administrators"""
        safe_summary = html.escape(str(error_summary))
        subject = f"[FIX] System Alert: {error_count} errors detected"

        body = f"""
<html>
<body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333;">
    <div style="max-width: 600px; margin: 0 auto; padding: 20px;">
        <div style="background-color: #dc3545; color: white; padding: 15px; border-radius: 5px; margin-bottom: 20px;">
            <h1 style="margin: 0; font-size: 24px;">System Error Alert</h1>
        </div>

        <p>System Administrator,</p>

        <p><strong>{error_count}</strong> errors have been detected in the production system.</p>

        <div style="background-color: #f8f9fa; padding: 15px; border-left: 4px solid #dc3545; margin: 20px 0;">
            <p style="margin: 0;"><strong>Summary:</strong></p>
            <pre style="margin: 10px 0; font-size: 12px;">{safe_summary}</pre>
        </div>

        <p><strong>Action Required:</strong></p>
        <ul>
            <li>Review error logs immediately</li>
            <li>Check system health dashboard</li>
            <li>Investigate root cause</li>
        </ul>

        <hr style="border: none; border-top: 1px solid #ddd; margin: 30px 0;">

        <p style="font-size: 12px; color: #666;">
            Automated system alert - snflwr.ai
        </p>
    </div>
</body>
</html>
        """

        return subject, body


class EmailAlertSystem:
    """
    Production email alert system with queuing and retry logic
    """

    def __init__(self):
        """Initialize email alert system"""
        self.config = EmailConfig()
        self.config.load_from_env()
        self.db = db_manager

        # Email queue
        self.email_queue: Queue = Queue()
        self.worker_thread: Optional[threading.Thread] = None
        self.running = False

        logger.info(
            f"Email Alert System initialized (enabled: {self.config.ENABLE_EMAIL_ALERTS})"
        )

    def start_worker(self):
        """Start background email worker thread"""
        if self.running:
            logger.warning("Email worker already running")
            return

        self.running = True
        self.worker_thread = threading.Thread(
            target=self._process_queue, daemon=True, name="EmailWorker"
        )
        self.worker_thread.start()

        logger.info("Email worker thread started")

    def stop_worker(self, timeout: float = 5.0):
        """Stop the worker, giving it `timeout` seconds to send what is queued"""
        if not self.running:
            return

        self.running = False
        if self.worker_thread:
            self.worker_thread.join(timeout=timeout)
            if self.worker_thread.is_alive():
                logger.error(
                    "Stopping with %d email(s) unsent after %.1fs. Safety alerts "
                    "are still on the parent dashboard.",
                    self.email_queue.unfinished_tasks,
                    timeout,
                )
                return

        logger.info("Email worker thread stopped")

    def _process_queue(self):
        """Process email queue in background"""
        while self.running or not self.email_queue.empty():
            try:
                if not self.email_queue.empty():
                    email_data = self.email_queue.get(timeout=1)
                    try:
                        self._send_email_with_retry(email_data)
                    finally:
                        self.email_queue.task_done()
                else:
                    time.sleep(1)
            except Exception as e:
                logger.error(f"Email queue processing error: {e}")

    def send_safety_alert(
        self,
        parent_email: str,
        child_name: str,
        incident_type: str,
        severity: str,
        incident_id: int,
        timestamp: Optional[str] = None,
        *,
        for_staff: bool = False,
        written_at: Optional[datetime] = None,
        may_be_sent: Optional[Callable[[], bool]] = None,
        on_success: Optional[Callable[[], None]] = None,
        on_failure: Optional[Callable[[], None]] = None,
        again: bool = False,
        more: Sequence[str] = (),
    ) -> bool:
        """
        Send safety incident alert to parent

        Args:
            parent_email: Parent's email address
            child_name: Child's name
            incident_type: Type of incident
            severity: 'critical', 'major', 'minor'
            incident_id: Incident ID
            timestamp: When incident occurred
            for_staff: True when the account belongs to school staff, not to a parent
            written_at: When the alert was raised, if that was earlier
            may_be_sent: Asked right before the email goes out
            on_success, on_failure: One of them is called later, from the email thread
            again: True when an earlier try failed
            more: What else to say about a risk of suicide (safety/crisis_risk.py)

        Returns:
            False when email is off
        """
        if not self.config.ENABLE_EMAIL_ALERTS:
            logger.info("Email alerts disabled, skipping send")
            return False

        timestamp = timestamp or say_when(datetime.now(timezone.utc))

        # Generate appropriate template
        if is_topic_note(incident_type):
            subject, body = EmailTemplate.topic_note(child_name, incident_type)
        elif severity == "critical":
            subject, body = EmailTemplate.safety_incident_critical(
                child_name,
                incident_type,
                incident_id,
                timestamp,
                for_staff=for_staff,
            )
        else:
            subject, body = EmailTemplate.safety_incident_major(
                child_name, incident_type, for_staff=for_staff
            )
        body = _with_more(body, child_name, more)
        if written_at is not None:
            body = _with_delay(body, written_at)

        # Queue email
        email_data = {
            "to_email": parent_email,
            "subject": subject,
            "body": body,
            "is_html": True,
            "priority": "high" if severity == "critical" else "normal",
            "may_be_sent": may_be_sent,
            "on_success": on_success,
            "on_failure": on_failure,
            "again": again,
        }

        self.email_queue.put(email_data)
        logger.info(
            f"Safety alert queued for {_mask_email(parent_email)} (incident #{incident_id})"
        )
        return True

    def send_safety_contact_alert(
        self,
        contact_email: str,
        child_name: str,
        *,
        suicide_risk: bool = False,
        parent_alerted: bool = False,
        may_be_home: bool = True,
        by_outsider: bool = False,
        worry: bool = False,
        cannot_wait: bool = False,
        parent_was_told: bool = False,
        child_details: str = "",
        staff_account: bool = False,
        told_alone: bool = False,
        written_at: Optional[datetime] = None,
        may_be_sent: Optional[Callable[[], bool]] = None,
        on_success: Optional[Callable[[], None]] = None,
        on_failure: Optional[Callable[[], None]] = None,
        again: bool = False,
        after_another: bool = False,
    ) -> bool:
        """Tell the outside adult that a report was held back from the parent, or, with
        ``may_be_home=False``, that a student may be at risk of suicide, or, with
        ``worry``, that something else in a chat needs an adult, or, with
        ``parent_was_told``, that the parent got the report after all.

        Returns False when email is off, so the caller knows nobody was told.
        ``written_at`` says when the child wrote, if that was earlier. ``may_be_sent`` is
        asked right before the email goes out. ``on_success`` or ``on_failure`` is called
        later. ``again`` says that an earlier try failed. ``after_another`` says that it had
        to wait for the hour after another email about this child. With ``cannot_wait`` the
        risk of suicide is one that needs somebody at once (safety/crisis_risk.py).
        """
        if not self.config.ENABLE_EMAIL_ALERTS:
            return False
        written_at = written_at or datetime.now(timezone.utc)
        now = say_when(written_at)
        if parent_was_told:
            subject, body = EmailTemplate.parent_was_told(
                child_name, now, staff_account=staff_account
            )
        elif worry:
            subject, body = EmailTemplate.school_worry(
                child_name, now, child_details=child_details
            )
        elif may_be_home:
            subject, body = EmailTemplate.safety_contact(
                child_name,
                now,
                suicide_risk=suicide_risk,
                parent_alerted=parent_alerted,
                child_details=child_details,
                staff_account=staff_account,
                told_alone=told_alone,
            )
        else:
            subject, body = EmailTemplate.school_suicide_risk(
                child_name,
                now,
                child_details=child_details,
                staff_account=staff_account,
                told_alone=told_alone,
                by_outsider=by_outsider,
            )
        if suicide_risk and cannot_wait:
            body = _with_more(body, child_name, crisis_risk.for_adults(urgent=True))
        self.email_queue.put(
            {
                "to_email": contact_email,
                "subject": subject,
                "body": (
                    _with_another(body, child_name, written_at)
                    if after_another
                    else _with_delay(body, written_at)
                ),
                "is_html": True,
                "priority": "high",
                # At home it is written for one reason only, and the parent reads the log.
                "unlogged": True,
                # The parent may read the mailbox that sends it, too.
                "delivery": {
                    "reply_to": contact_email,
                    "no_failure_notice": not system_config.is_school(),
                },
                "may_be_sent": may_be_sent,
                "on_success": on_success,
                "on_failure": on_failure,
                "again": again,
            }
        )
        return True

    def send_contact_confirmation(
        self,
        contact_email: str,
        code: str,
        *,
        on_success: Callable[[], None],
        on_failure: Callable[[], None],
    ) -> bool:
        """Send the outside adult the code that proves that the address is right.

        Returns False when email is off. One of the two calls comes later, from the
        email thread.
        """
        if not self.config.ENABLE_EMAIL_ALERTS:
            return False
        subject, body = EmailTemplate.contact_confirmation(code)
        self.email_queue.put(
            {
                "to_email": contact_email,
                "subject": subject,
                "body": body,
                "is_html": True,
                "priority": "normal",
                # As for a report: no line in the log is about this address.
                "unlogged": True,
                "delivery": {"reply_to": contact_email},
                "on_success": on_success,
                "on_failure": on_failure,
            }
        )
        return True

    def send_daily_digest(
        self, parent_email: str, parent_name: str, summary_data: Dict
    ):
        """Send daily activity digest"""
        if not self.config.ENABLE_EMAIL_ALERTS:
            return

        subject, body = EmailTemplate.daily_digest(parent_name, summary_data)

        email_data = {
            "to_email": parent_email,
            "subject": subject,
            "body": body,
            "is_html": True,
            "priority": "low",
        }

        self.email_queue.put(email_data)
        logger.info(f"Daily digest queued for {_mask_email(parent_email)}")

    def send_error_alert(self, admin_email: str, error_summary: str, error_count: int):
        """Send system error alert to administrator"""
        if not self.config.ENABLE_EMAIL_ALERTS:
            return

        subject, body = EmailTemplate.system_error_alert(error_summary, error_count)

        email_data = {
            "to_email": admin_email,
            "subject": subject,
            "body": body,
            "is_html": True,
            "priority": "high",
        }

        self.email_queue.put(email_data)
        logger.info(f"Error alert queued for {_mask_email(admin_email)}")

    def _send_email_with_retry(self, email_data: Dict) -> bool:
        """Send email with retry logic"""
        may_be_sent = email_data.get("may_be_sent")
        if may_be_sent is not None and not may_be_sent():
            return False
        sent = False
        try:
            sent = self._try_to_send(email_data)
        finally:
            then = email_data.get("on_success" if sent else "on_failure")
            if then is not None:
                then()
        return sent

    def _try_to_send(self, email_data: Dict) -> bool:
        # What failed before is tried again later anyway, and for days. A line in the log
        # each time would show the parent at home that there is something to send, and
        # utils/email_health.py says that the mail server doesn't work.
        again = email_data.get("again")
        attempts = 1 if again else self.config.MAX_RETRIES
        for attempt in range(attempts):
            try:
                success = self._send_email(
                    to_email=email_data["to_email"],
                    subject=email_data["subject"],
                    body=email_data["body"],
                    is_html=email_data.get("is_html", True),
                    **email_data.get("delivery", {}),
                )

                if success:
                    if not email_data.get("unlogged"):
                        logger.info(
                            f"Email sent successfully to {_mask_email(email_data['to_email'])}"
                        )
                    return True

            except (smtplib.SMTPException, ConnectionError, OSError) as e:
                if again:
                    return False
                logger.error(
                    f"Email send attempt {attempt + 1} failed: {_without_addresses(e)}"
                )

                if attempt < attempts - 1:
                    time.sleep(self.config.RETRY_DELAY)

        # Without the address for every email. If only some lines had it, the others
        # would give away the emails that are not to be seen in the log.
        logger.error(f"Failed to send an email after {attempts} attempts")
        return False

    def _send_email(
        self,
        to_email: str,
        subject: str,
        body: str,
        is_html: bool = True,
        *,
        reply_to: Optional[str] = None,
        no_failure_notice: bool = False,
    ) -> bool:
        """
        Send individual email via SMTP

        Args:
            to_email: Recipient email
            subject: Email subject
            body: Email body
            is_html: Whether body is HTML
            reply_to: Where an answer goes, if not to the mailbox that sends
            no_failure_notice: Ask mail servers not to return an email they can't deliver

        Returns:
            True if successful. Raises when the mail server refuses it or can't be reached.
        """
        message = build_message(
            from_name=self.config.FROM_NAME,
            from_email=self.config.FROM_EMAIL,
            to_email=to_email,
            subject=subject,
            reply_to=reply_to,
            **{"html_body" if is_html else "text_body": body},
        )
        with self._connect() as server:
            options = {}
            if no_failure_notice and server.has_extn("dsn"):
                options["rcpt_options"] = ["NOTIFY=NEVER"]
            server.sendmail(
                self.config.FROM_EMAIL, to_email, message.as_string(), **options
            )
        return True

    def _connect(self) -> ContextManager[smtplib.SMTP]:
        return signed_in(self.config, self.config.SMTP_TIMEOUT)

    def connection_problem(self) -> Optional[str]:
        """Sign in to the mail server without sending anything.

        None when that works, else "certificate", "sign_in" or "connection".
        """
        try:
            with self._connect():
                return None
        except (smtplib.SMTPException, OSError) as e:
            logger.warning(
                "The email server can't be used: %s: %s",
                type(e).__name__,
                _without_addresses(e),
            )
            if isinstance(e, ssl.SSLCertVerificationError):
                return "certificate"
            if isinstance(e, smtplib.SMTPAuthenticationError):
                return "sign_in"
            return "connection"


# Singleton instance
email_alert_system = EmailAlertSystem()


# Export public interface
__all__ = ["EmailAlertSystem", "EmailConfig", "EmailTemplate", "email_alert_system"]
