#!/usr/bin/env python3
"""
snflwr.ai — Interactive Production Setup

Walks you through setting up snflwr.ai for production use.
Generates all security keys automatically, asks only the questions
that require human input, and creates a ready-to-use .env file.

Usage:
    python scripts/setup_production.py

No technical knowledge required. Just answer the prompts.
"""

import os
import re
import secrets
import string
import sys
from datetime import datetime, timezone
from pathlib import Path

# Add parent directory so we can import project modules
sys.path.insert(0, str(Path(__file__).parent.parent))

# ---------------------------------------------------------------------------
# Values the school Docker stack is built around
# (docker/compose/docker-compose.yml; kept in step by tests/test_school_stack.py)
# ---------------------------------------------------------------------------

STACK_POSTGRES = {
    "pg_host": "postgres",
    "pg_port": "5432",
    "pg_database": "snflwr_db",
    "pg_user": "snflwr",
}
STACK_REDIS = {"redis_host": "redis", "redis_port": "6379"}

# The certified tutor and the base model it is built on, from
# core/serving_plan.CERTIFIED_BACKBONES. Written out here because this script
# runs before the app's dependencies are installed. enterprise/build.sh asks the
# registry itself and corrects these lines if they ever differ.
TUTOR_MODEL = "snflwr.ai-31b"
TUTOR_BASE_MODEL = "gemma4:31b"
SAFETY_MODEL = "granite4.1-guardian:8b-q4_K_M"
# Reads messages for signs of abuse, grooming or self-harm.
DISCLOSURE_MODEL = "gemma4:e4b"

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _bold(text):
    return text


def _green(text):
    return text


def _yellow(text):
    return text


def _red(text):
    return text


def _blue(text):
    return text


def _mask_secret(value: str, visible: int = 4) -> str:
    """Show only last N chars of a secret for verification."""
    s = str(value)
    if len(s) <= visible:
        return "***"
    return f"***{s[-visible:]}"


def banner():
    print()
    print("=" * 64)
    print("  snflwr.ai — Production Setup")
    print("  This will create a secure configuration for your deployment.")
    print("=" * 64)
    print()


def ask(prompt, default=None, secret=False, required=True, validator=None):
    """Ask the user a question with optional default and validation."""
    suffix = f" [{default}]" if default else ""
    while True:
        try:
            answer = input(f"  {prompt}{suffix}: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n\nSetup cancelled.")
            sys.exit(1)

        if not answer and default is not None:
            answer = default
        if required and not answer:
            print(_red("    This field is required. Please enter a value."))
            continue
        if validator:
            error = validator(answer)
            if error:
                print(_red(f"    {error}"))
                continue
        return answer


def ask_twice(prompt, validator):
    """Ask for an address that nobody would notice is wrong until it is needed."""
    while True:
        address = ask(prompt, validator=validator)
        again = ask("Type it once more, to catch a typing mistake")
        if again.lower() == address.lower():
            return address
        print(_red("    The two addresses are not the same. Please start again."))


def ask_yes_no(prompt, default=True):
    """Ask a yes/no question."""
    hint = "Y/n" if default else "y/N"
    while True:
        try:
            answer = input(f"  {prompt} [{hint}]: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print("\n\nSetup cancelled.")
            sys.exit(1)
        if not answer:
            return default
        if answer in ("y", "yes"):
            return True
        if answer in ("n", "no"):
            return False
        print(_yellow("    Please type 'y' or 'n'."))


def ask_choice(prompt, choices):
    """Ask the user to pick from a numbered list."""
    print(f"  {prompt}")
    for i, (label, _value) in enumerate(choices, 1):
        print(f"    {i}. {label}")
    while True:
        try:
            answer = input(f"  Enter number [1]: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n\nSetup cancelled.")
            sys.exit(1)
        if not answer:
            return choices[0][1]
        try:
            idx = int(answer) - 1
            if 0 <= idx < len(choices):
                return choices[idx][1]
        except ValueError:
            pass
        print(_yellow(f"    Please enter a number between 1 and {len(choices)}."))


def generate_secret(length=32):
    """Generate a cryptographically secure random string."""
    return secrets.token_hex(length)


def generate_password(length=24):
    """Generate a strong random password for a person to type.

    Leaves out ``$``, ``#`` and ``&``: Docker Compose, dotenv and the shell each
    give at least one of them a meaning, which would silently change the value.
    Always contains every character class that bootstrap_admin.py demands.
    """
    classes = (string.ascii_uppercase, string.ascii_lowercase, string.digits, "!@%^*")
    chars = "".join(classes)
    while True:
        password = "".join(secrets.choice(chars) for _ in range(length))
        if all(any(c in group for c in password) for group in classes):
            return password


# Characters that mean the same to every reader of the env file.
_PLAIN_ENV_VALUE = re.compile(r"[A-Za-z0-9_@%+=:,./^*!~-]*")


def env_value(value):
    """Return ``value`` written so that env-file readers give it back unchanged.

    Docker Compose expands ``$NAME`` in an unquoted value, so an SMTP password
    containing a dollar sign would reach the app altered. Single quotes switch
    that off, in Compose and in every other reader.
    """
    value = str(value)
    if _PLAIN_ENV_VALUE.fullmatch(value):
        return value
    return "'" + value + "'"


def validate_env_text(value):
    """Reject the characters that no quoting carries through every reader."""
    if any(c in value for c in "'\\\n\r") or "${" in value:
        # python-dotenv expands ${NAME} even inside single quotes.
        return "Single quotes, backslashes and ${ are not supported here."
    return None


def generate_fernet_key():
    """Generate a Fernet encryption key.

    The cryptography package is required and validated in main() before
    this function is called, so ImportError should never happen here.
    """
    from cryptography.fernet import Fernet

    return Fernet.generate_key().decode()


def validate_email(email):
    """Basic email validation."""
    if "@" not in email or "." not in email.split("@")[-1]:
        return "That doesn't look like a valid email address."
    return None


def validate_domain(domain):
    """Basic domain validation."""
    if domain in ("localhost", "127.0.0.1"):
        return None  # Allow localhost for home use
    if "." not in domain:
        return "Please enter a full domain (e.g. school.example.com) or 'localhost'"
    if domain.startswith("http"):
        return "Just the domain name, without http:// (e.g. school.example.com)"
    return None


def _auth_env_lines(
    jwt_secret, session_secret, csrf_secret, internal_api_key, webui_secret_key
):
    """Auth-secret .env lines, including the INTERNAL_API_KEY rotation timestamp
    so the key-age check is active on this provisioning path."""
    created_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return [
        f"JWT_SECRET_KEY={jwt_secret}",
        f"SESSION_SECRET={session_secret}",
        f"CSRF_SECRET={csrf_secret}",
        f"INTERNAL_API_KEY={internal_api_key}",
        f"INTERNAL_API_KEY_CREATED_AT={created_at}",
        f"WEBUI_SECRET_KEY={webui_secret_key}",
    ]


# ---------------------------------------------------------------------------
# Setup steps
# ---------------------------------------------------------------------------


def step_basics():
    """Collect basic deployment info."""
    print(_bold(_blue("\n--- Step 1 of 5: Basic Information ---\n")))
    print("  Let's start with some basics about where this will run.\n")

    domain = ask(
        "What domain will snflwr.ai be available at?\n"
        "  (e.g. learn.myschool.org or snflwr.example.com)\n"
        "  Domain",
        validator=validate_domain,
    )

    admin_email = ask(
        "\n  What email should receive security alerts?\n"
        "  (This is for the system administrator, not students or parents)\n"
        "  Admin email",
        validator=validate_email,
    )

    return {
        "domain": domain,
        "admin_email": admin_email,
        "base_url": f"https://{domain}",
    }


def step_database():
    """Configure database."""
    print(_bold(_blue("\n--- Step 2 of 5: Database ---\n")))
    print("  snflwr.ai needs a database to store profiles and conversations.\n")

    db_type = ask_choice(
        "Which database will you use?",
        [
            ("PostgreSQL (recommended; the school Docker stack uses it)", "postgresql"),
            ("SQLite (only without the school Docker stack)", "sqlite"),
        ],
    )

    config = {"db_type": db_type}

    if db_type == "postgresql":
        print()
        if ask_yes_no(
            "Use the PostgreSQL included in the Docker stack (docker-compose.yml)?",
            default=True,
        ):
            config.update(STACK_POSTGRES)
        else:
            config["pg_host"] = ask("PostgreSQL host", default="localhost")
            config["pg_port"] = ask("PostgreSQL port", default="5432")
            config["pg_database"] = ask("Database name", default="snflwr_production")
            config["pg_user"] = ask("Database username", default="snflwr_app")
        # Hex, because Open WebUI receives its password inside a database URL,
        # where characters such as @ or / would end the password early.
        config["pg_password"] = generate_secret()
        config["owui_db_password"] = generate_secret()
        print(
            _green(f"\n  A secure database password has been generated automatically.")
        )
    else:
        print(_green("\n  SQLite selected — no extra setup needed."))
        print(
            "  The database file will be created automatically when you start the app.\n"
        )

    return config


def step_email(admin_email):
    """Configure email for parent notifications."""
    print(_bold(_blue("\n--- Step 3 of 5: Parent Email Alerts ---\n")))
    print("  snflwr.ai can email parents when safety concerns are detected.")
    print("  This is important for COPPA compliance (protecting children's privacy).\n")

    enable_email = ask_yes_no(
        "Do you want to enable parent email alerts?", default=True
    )

    if not enable_email:
        print(
            _yellow(
                "\n  Email is off. Students cannot use the tutor until it is on, because nobody"
                "\n  could be told when a child reports harm by a parent. When you have an email"
                "\n  service, fill in the SMTP_ lines and SAFETY_CONTACT_EMAIL in the file that"
                "\n  this setup writes. A school version doesn't start before that."
            )
        )
        return {"smtp_enabled": False}

    print("\n  You'll need an email sending service. Common free options:")
    print("    - SendGrid (100 emails/day free)")
    print("    - Mailgun (5,000 emails/month free)")
    print("    - Your school's SMTP server\n")

    provider = ask_choice(
        "Which email service will you use?",
        [
            ("SendGrid", "sendgrid"),
            ("Mailgun", "mailgun"),
            ("Custom SMTP server", "custom"),
        ],
    )

    defaults = {
        "sendgrid": {
            "host": "smtp.sendgrid.net",
            "port": "587",
            "user_prompt": "SendGrid API key",
        },
        "mailgun": {
            "host": "smtp.mailgun.org",
            "port": "587",
            "user_prompt": "Mailgun SMTP password",
        },
        "custom": {"host": "", "port": "587", "user_prompt": "SMTP password"},
    }

    d = defaults[provider]

    smtp_host = (
        ask("SMTP server address", default=d["host"])
        if d["host"]
        else ask("SMTP server address")
    )
    smtp_port = ask("SMTP port", default=d["port"])

    if provider == "sendgrid":
        smtp_username = "apikey"
        print(f"  SMTP username: apikey (this is correct for SendGrid)")
    else:
        smtp_username = ask("SMTP username", validator=validate_env_text)

    smtp_password = ask(f"{d['user_prompt']}", validator=validate_env_text)
    from_email = ask("Send emails from this address", default="noreply@snflwr.ai")

    print(
        "\n  If a child says that a parent, grandparent or another adult at home is hurting"
    )
    print(
        "  them, or does not say who it was, no parent is told. Name the adult who is:"
    )
    print(
        "  a school counselor, for example. Students cannot use the tutor until somebody"
    )
    print(
        "  is named. They must not have an account here, so not an administrator. Ask"
    )
    print(
        "  them first. They get an email with a code, which you type on the admin page"
    )
    print("  after the start. Until then students cannot use the tutor either.")
    own = {admin_email.lower(), smtp_username.lower(), from_email.lower()}
    safety_contact = ask_twice(
        "Their email address",
        validator=lambda answer: (
            "That address is already used here. It has to be somebody else's."
            if answer.lower() in own
            else validate_email(answer)
        ),
    )

    return {
        "smtp_enabled": True,
        "smtp_host": smtp_host,
        "smtp_port": smtp_port,
        "smtp_username": smtp_username,
        "smtp_password": smtp_password,
        "smtp_from_email": from_email,
        "safety_contact_email": safety_contact,
    }


def step_redis():
    """Configure Redis."""
    print(_bold(_blue("\n--- Step 4 of 5: Performance & Rate Limiting ---\n")))
    print("  Redis improves performance and prevents abuse (rate limiting).")
    print("  The app will not start in production without it.\n")

    if ask_yes_no("Use the Redis included in the Docker stack?", default=True):
        return {
            "redis_enabled": True,
            **STACK_REDIS,
            "redis_password": generate_secret(),
        }

    use_redis = ask_yes_no("Will you be using your own Redis server?", default=True)

    if not use_redis:
        print(
            _yellow(
                "  Redis disabled. Set REDIS_ENABLED=true and its connection before you start."
            )
        )
        return {"redis_enabled": False}

    redis_host = ask("Redis host", default="localhost")
    redis_port = ask("Redis port", default="6379")

    use_redis_password = ask_yes_no(
        "Does your Redis server require a password?", default=False
    )
    redis_password = (
        ask("Redis password", validator=validate_env_text) if use_redis_password else ""
    )

    return {
        "redis_enabled": True,
        "redis_host": redis_host,
        "redis_port": redis_port,
        "redis_password": redis_password,
    }


def step_review_and_write(basics, database, email, redis):
    """Generate secrets, show summary, write .env file."""
    is_local = basics["domain"] in ("localhost", "127.0.0.1")
    step_label = "Saving configuration..." if is_local else "Step 5 of 5: Review & Save"
    print(_bold(_blue(f"\n--- {step_label} ---\n")))

    # Auto-generate all security keys
    print("  Generating secure keys automatically...\n")
    jwt_secret = generate_secret(32)
    session_secret = generate_secret(32)
    csrf_secret = generate_secret(32)
    internal_api_key = secrets.token_hex(32)
    webui_secret_key = secrets.token_hex(32)
    db_encryption_key = secrets.token_urlsafe(32)
    pii_encryption_key = generate_fernet_key()
    master_key_passphrase = secrets.token_urlsafe(32)
    admin_password = generate_password(16)

    print(_green("  All security keys generated.\n"))

    # Build the .env content
    lines = []
    env_label = "Local" if is_local else "Production"
    lines.append(
        "# ============================================================================="
    )
    lines.append(f"# snflwr.ai — {env_label} Configuration")
    lines.append(f"# Generated by setup script")
    lines.append("# IMPORTANT: Keep this file secure. Never commit it to git.")
    lines.append(
        "# ============================================================================="
    )
    lines.append("")
    lines.append(f"ENVIRONMENT={'development' if is_local else 'production'}")
    lines.append(f"BASE_URL={basics['base_url']}")
    cors_origins = (
        "http://localhost:3000,http://localhost:5173,http://localhost:39150,http://localhost:8080"
        if is_local
        else basics["base_url"]
    )
    lines.append(f"CORS_ORIGINS={cors_origins}")
    lines.append(f"ADMIN_EMAIL={basics['admin_email']}")
    lines.append(
        "# Address of your published privacy notice. Emails that ask a parent for consent"
    )
    lines.append("# link to it, so fill it in once the page can be opened.")
    lines.append("PRIVACY_POLICY_URL=")
    if not is_local:
        lines.append("# Send the CSRF cookie over HTTPS only (required in production)")
        lines.append("CSRF_COOKIE_SECURE=true")
    lines.append("")

    # Authentication (auto-generated — do not change unless rotating)
    lines.append("# Authentication (auto-generated — do not change unless rotating)")
    lines.extend(
        _auth_env_lines(
            jwt_secret, session_secret, csrf_secret, internal_api_key, webui_secret_key
        )
    )
    lines.append("")

    # Database
    lines.append("# Database")
    lines.append(f"DATABASE_TYPE={database['db_type']}")
    if database["db_type"] == "postgresql":
        lines.append(f"POSTGRES_HOST={database['pg_host']}")
        lines.append(f"POSTGRES_PORT={database['pg_port']}")
        lines.append(f"POSTGRES_DATABASE={database['pg_database']}")
        lines.append(f"POSTGRES_USER={database['pg_user']}")
        lines.append(f"POSTGRES_PASSWORD={database['pg_password']}")
        lines.append("# Encrypt database connections (required in production)")
        lines.append("POSTGRES_SSLMODE=require")
        lines.append("# Open WebUI's own database role, kept apart from student data")
        lines.append(f"OWUI_DB_PASSWORD={database['owui_db_password']}")
    lines.append("")

    # Models
    if not is_local:
        lines.append("# AI models (enterprise/build.sh keeps these in step with the")
        lines.append("# certified registry; the app refuses to serve any other tutor)")
        lines.append(f"OLLAMA_DEFAULT_MODEL={TUTOR_MODEL}")
        lines.append(f"CHAT_MODEL={TUTOR_BASE_MODEL}")
        lines.append(f"SAFETY_MODEL={SAFETY_MODEL}")
        lines.append(f"DISCLOSURE_MODEL={DISCLOSURE_MODEL}")
        lines.append("")

    # Encryption
    lines.append("# Encryption (auto-generated — BACK THESE UP to a password manager)")
    lines.append("DB_ENCRYPTION_ENABLED=true")
    lines.append(f"DB_ENCRYPTION_KEY={db_encryption_key}")
    lines.append("DB_KDF_ITERATIONS=256000")
    lines.append(f"ENCRYPTION_KEY={pii_encryption_key}")
    lines.append(
        "# Unlocks the encryption key inside every backup. Backups do not contain it:"
    )
    lines.append(
        "# keep a copy away from this server, or they cannot be read elsewhere."
    )
    lines.append(f"MASTER_KEY_PASSPHRASE={master_key_passphrase}")
    lines.append("")

    # Email
    lines.append("# Email Notifications")
    if not email.get("smtp_enabled") and not is_local:
        # Empty, so that Docker Compose stops and says what is missing. With "false"
        # the API would stop after its start, and say so only in its log.
        lines.append("# The school version doesn't start until these are filled in.")
        lines.append(
            "# SMTP_ENABLED=true turns email on. SAFETY_CONTACT_EMAIL is the adult"
        )
        lines.append(
            "# who is told when a child reports harm by a parent (enterprise/README.md)."
        )
        lines.append("SMTP_ENABLED=")
        lines.append("SMTP_HOST=")
        lines.append("SMTP_PORT=587")
        lines.append("SMTP_USERNAME=")
        lines.append("SMTP_PASSWORD=")
        lines.append("SMTP_FROM_EMAIL=")
        lines.append("SAFETY_CONTACT_EMAIL=")
        lines.append("SMTP_USE_TLS=true")
    elif not email.get("smtp_enabled"):
        lines.append("SMTP_ENABLED=false")
    else:
        lines.append("SMTP_ENABLED=true")
        lines.append(f"SMTP_HOST={email['smtp_host']}")
        lines.append(f"SMTP_PORT={email['smtp_port']}")
        lines.append(f"SMTP_USERNAME={env_value(email['smtp_username'])}")
        lines.append(f"SMTP_PASSWORD={env_value(email['smtp_password'])}")
        lines.append(f"SMTP_FROM_EMAIL={email['smtp_from_email']}")
        lines.append(f"SAFETY_CONTACT_EMAIL={email.get('safety_contact_email', '')}")
        lines.append("SMTP_USE_TLS=true")
    lines.append("")

    # Redis
    lines.append("# Redis")
    lines.append(f"REDIS_ENABLED={'true' if redis.get('redis_enabled') else 'false'}")
    if redis.get("redis_enabled"):
        lines.append(f"REDIS_HOST={redis['redis_host']}")
        lines.append(f"REDIS_PORT={redis['redis_port']}")
        if redis.get("redis_password"):
            lines.append(f"REDIS_PASSWORD={env_value(redis['redis_password'])}")
    lines.append("")

    # Safety (always on)
    lines.append("# Safety (always enabled — cannot be disabled in production)")
    lines.append("ENABLE_SAFETY_MONITORING=true")
    lines.append("SAFETY_PIPELINE_ENABLED=true")
    lines.append("")

    # Monitoring
    if not is_local:
        lines.append("# Monitoring, if you start docker-compose.monitoring.yml too.")
        lines.append("# Grafana: http://localhost:3005 on the server, name admin")
        lines.append(f"PROMETHEUS_METRICS_TOKEN={secrets.token_hex(32)}")
        lines.append(f"GRAFANA_PASSWORD={generate_password(20)}")
        lines.append("")

    # Admin bootstrap
    lines.append("# First Admin Account")
    lines.append(f"# Email: {basics['admin_email']}")
    lines.append(f"# Password: {admin_password}")
    lines.append("# >>> Change this password after your first login! <<<")
    lines.append(f"ADMIN_BOOTSTRAP_EMAIL={basics['admin_email']}")
    lines.append(f"ADMIN_BOOTSTRAP_PASSWORD={admin_password}")
    lines.append("")

    # Server
    lines.append("# Server")
    lines.append("API_HOST=0.0.0.0")
    lines.append("API_PORT=39150")
    lines.append("API_WORKERS=4")
    lines.append("API_RELOAD=false")
    lines.append("LOG_LEVEL=INFO")
    lines.append("")

    env_content = "\n".join(lines) + "\n"

    # Show summary
    print(_bold("  Here's what will be set up:\n"))
    print(f"    Domain:           {basics['domain']}")
    print(f"    Admin email:      {basics['admin_email']}")
    print(f"    Database:         {database['db_type']}")
    print(
        f"    Email alerts:     {'Enabled' if email.get('smtp_enabled') else 'Disabled'}"
    )
    print(
        f"    Redis:            {'Enabled' if redis.get('redis_enabled') else 'Disabled'}"
    )
    print(f"    Encryption:       Enabled (auto-generated keys)")
    print(f"    Safety pipeline:  Always on")
    print()

    # Write file
    env_path = Path(__file__).parent.parent / ".env.production"

    if env_path.exists():
        overwrite = ask_yes_no(
            f"\n  {_yellow('.env.production already exists.')} Overwrite it?",
            default=False,
        )
        if not overwrite:
            # Write to alternate path
            env_path = Path(__file__).parent.parent / ".env.production.new"
            print(f"  Writing to {env_path.name} instead.")

    fd = os.open(str(env_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(env_content)

    # Only return env_path — sensitive values are written to the file and
    # must not be kept in caller scope (avoids clear-text-logging taint).
    del admin_password, db_encryption_key, pii_encryption_key
    return env_path


def print_next_steps(env_path, is_local=False):
    """Print what to do next."""
    print(_bold(_green("\n" + "=" * 64)))
    print(_bold(_green("  Setup complete!")))
    print(_bold(_green("=" * 64)))

    if is_local:
        print(f"""
  Your configuration has been saved to: {_bold(str(env_path))}

  {_bold("Your account:")}
    Password: (saved in {env_path})
    {_yellow("Change this password after your first login!")}

  {_bold("What to do next:")}

    1. Start snflwr.ai:
       {_blue(f"export $(cat {env_path} | grep -v '^#' | xargs) && python -m api.server")}

    2. Open your browser to:
       {_blue("http://localhost:39150")}

    3. Log in with the email you entered and the password from {env_path}

    4. The setup wizard will walk you through adding your child's profile

  That's it! Your child's data stays on this computer.
""")
    else:
        print(f"""
  Your configuration has been saved to: {_bold(str(env_path))}
  File permissions set to owner-only (600).

  {_bold(_red("IMPORTANT — Save these keys somewhere safe (like a password manager):"))}
  {_bold(_red("If you lose them, encrypted data cannot be recovered."))}

    DB Encryption Key:  (saved in {env_path})
    PII Encryption Key: (saved in {env_path})
    Master Key Passphrase: (saved in {env_path}; unlocks your backups)

  {_bold("What to do next:")}

    1. Save the encryption keys from {env_path} to a password manager (1Password, Bitwarden, etc.)

    2. Build the Docker images (downloads the AI models):
       {_blue("enterprise/build.sh")}

    3. Set up the HTTPS certificate:
       {_blue("sudo enterprise/setup-letsencrypt.sh")}

    4. Start the application:
       {_blue("docker compose --env-file .env.production -f docker/compose/docker-compose.yml up -d")}
       (with an NVIDIA GPU, use the longer command that enterprise/build.sh prints)

    5. Create the first admin account:
       {_blue("docker exec -it -u snflwr snflwr-api python scripts/bootstrap_admin.py")}
       (a strong password you can use for it is saved in {env_path})

  The full guide is enterprise/README.md

  {_bold("Need help?")}
    Run the configuration checker anytime:
      {_blue("docker exec -u snflwr snflwr-api python scripts/validate_env.py")}
""")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def setup_local():
    """
    Fast-path setup for running on a home computer.

    Skips domain, email, and Redis — auto-configures everything for localhost
    with SQLite. The parent only needs to provide an email and password for
    their admin account.
    """
    print(_bold(_blue("\n--- Home Setup ---\n")))
    print("  Great! We'll keep things simple.\n")
    print("  snflwr.ai will run on this computer at http://localhost:39150")
    print("  Your child's data stays on this machine — nothing is sent to the cloud.\n")

    admin_email = ask(
        "What email address do you want for your account?\n"
        "  (This is just for logging in — we won't send anything to it)\n"
        "  Email",
        validator=validate_email,
    )

    basics = {
        "domain": "localhost",
        "admin_email": admin_email,
        "base_url": "http://localhost:39150",
    }
    database = {"db_type": "sqlite"}
    email = {"smtp_enabled": False}
    redis = {"redis_enabled": False}

    return basics, database, email, redis


def main():
    banner()

    # Check for cryptography package
    try:
        import cryptography
    except ImportError:
        print(_red("  The 'cryptography' package is not installed."))
        print(_red("  It's required for encrypting student data.\n"))
        print(f"  Install it with: {_blue('pip install cryptography')}\n")
        sys.exit(1)

    print("  This will walk you through setting up snflwr.ai.")
    print(
        "  All security keys are generated automatically — no technical knowledge needed.\n"
    )

    mode = ask_choice(
        "How will you be using snflwr.ai?",
        [
            ("Home use — just me and my family on this computer (fastest)", "local"),
            (
                "School or organization — deploying to a server for multiple users",
                "production",
            ),
        ],
    )

    if mode == "local":
        basics, database, email, redis = setup_local()
    else:
        print()
        ready = ask_yes_no("Ready to begin? (5 short steps, ~2 minutes)", default=True)
        if not ready:
            print("\n  No problem! Run this script again when you're ready.")
            sys.exit(0)

        basics = step_basics()
        database = step_database()
        email = step_email(basics["admin_email"])
        redis = step_redis()

    env_path = step_review_and_write(basics, database, email, redis)

    is_local = basics["domain"] in ("localhost", "127.0.0.1")
    print_next_steps(env_path, is_local=is_local)


if __name__ == "__main__":
    main()
