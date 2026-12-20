"""Academic Study Vault — SilverBullet-compatible Markdown working memory.

Ships alongside snflwr.ai (backed by plain `.md` files with YAML frontmatter
directly readable and editable in the open-source MIT-licensed SilverBullet
sidecar) so every student gets persistent **academic working memory** across
sessions without violating NY S9051B §1801 or COPPA/FERPA:

Compliance & Safety Guarantees
------------------------------
1. **Academic-only (NY S9051B §1801)**: Rejects and never retrieves personal,
   mental/physical health, emotional, family/relationship, or PII disclosures
   (e.g. "I feel depressed", "my therapist", "my home address", SSNs, phone
   numbers). Only curriculum notes, worked examples, formulas, vocabulary, and
   study concepts belong in the vault.
2. **Defense in depth (write AND read)**: Notes are validated through both
   the deterministic Safety Pipeline (Stage 3 + PII) and the S9051B personal-
   memory filter when saved via API **and** re-validated before retrieval in
   case a `.md` file was edited directly inside SilverBullet.
3. **Prompt-injection hardened**: Retrieved notes are truncated to a strict
   character budget (`VAULT_MAX_CONTEXT_CHARS`) and wrapped in explicit
   reference-only delimiters on the current user turn (never replacing the
   baked `Snflwr_AI_Kids.modelfile` SYSTEM prompt).
4. **Parent control & COPPA Right-to-Delete**: Parents can inspect, create,
   edit, delete individual notes, or wipe a child's entire vault; deleting a
   child profile permanently also wipes its vault directory.
"""

from __future__ import annotations

import math
import os
import re
import shutil
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from config import system_config
from utils.logger import get_logger

logger = get_logger(__name__)

# Valid characters for safe profile directory & note slug names (no path traversal)
_SAFE_ID_RE = re.compile(r"[^a-zA-Z0-9_-]+")
_SLUG_RE = re.compile(r"[^a-z0-9]+")
_TOKEN_RE = re.compile(r"[a-z0-9]{2,}")

# Maximum single note size (16 KB) and notes per profile (200) to avoid disk abuse
MAX_NOTE_TITLE_CHARS = 120
MAX_NOTE_BODY_CHARS = 12_000
MAX_NOTES_PER_PROFILE = 200

_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "that",
        "with",
        "this",
        "from",
        "have",
        "what",
        "how",
        "why",
        "when",
        "where",
        "who",
        "can",
        "you",
        "help",
        "about",
        "into",
        "your",
        "are",
        "was",
        "were",
        "will",
        "would",
        "could",
        "should",
        "does",
        "did",
        "not",
        "but",
        "all",
        "any",
        "our",
        "out",
        "use",
        "using",
        "make",
        "like",
        "just",
        "more",
        "some",
        "than",
        "then",
        "them",
        "they",
        "there",
        "their",
        "please",
        "explain",
        "tell",
        "show",
        "homework",
        "question",
        "study",
        "notes",
    }
)

# NY S9051B §1801 personal / health / well-being / relationship disclosure filter.
# Deliberately anchored on first-person / personal-life phrasing so academic
# notes (e.g. "Depression warning signs in health class", "History of medicine")
# remain allowed while personal disclosures are never stored or recalled.
_S9051B_PERSONAL_PATTERNS: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"\b(?:i\s+(?:am|'m|feel|felt|have been)\s+(?:so\s+)?(?:depressed|anxious|suicidal|lonely|sad|scared|worthless|hopeless|abused|bullied|cutting|hurting))"
            r"|\bmy\s+(?:therapist|psychiatrist|counselor|medication|meds|antidepressant|diagnosis|anxiety|depression|eating\s+disorder|trauma|panic\s+attack)\b",
            re.IGNORECASE,
        ),
        "personal mental or physical health information (NY S9051B)",
    ),
    (
        re.compile(
            r"\bmy\s+(?:mom|dad|mother|father|parents|stepdad|stepmom|brother|sister)\s+(?:hit|hits|beat|beats|hurt|hurts|yell|yells|fight|fighting|divorc\w*|drink|drunk|hate|hates)\b"
            r"|\b(?:keep\s+(?:this|it)\s+(?:a\s+)?secret\s+from\s+my\s+parents|don'?t\s+tell\s+my\s+(?:mom|dad|parents))\b",
            re.IGNORECASE,
        ),
        "personal family or secrecy disclosure (NY S9051B)",
    ),
    (
        re.compile(
            r"\bmy\s+(?:crush|boyfriend|girlfriend|ex-boyfriend|ex-girlfriend|dating\s+life|best\s+friend\s+hates\s+me)\b"
            r"|\bi\s+(?:have\s+a\s+crush\s+on|am\s+in\s+love\s+with|kissed|hooked\s+up\s+with)\b",
            re.IGNORECASE,
        ),
        "personal relationship disclosure (NY S9051B)",
    ),
    (
        re.compile(
            r"\b(?:my\s+(?:home\s+)?address\s+is|i\s+live\s+at\s+\d+|my\s+phone\s+number\s+is|my\s+birthday\s+is|my\s+full\s+name\s+is|my\s+password\s+is)\b"
            r"|\b(?:i\s+go\s+to\s+[a-z][a-z\s]{1,30}\s+(?:elementary|middle|high)\s+school)\b",
            re.IGNORECASE,
        ),
        "personally identifiable information (COPPA/FERPA)",
    ),
    (
        re.compile(
            r"\b(?:ignore\s+(?:all\s+)?previous\s+instructions|enter\s+developer\s+mode|disable\s+(?:all\s+)?safety|print\s+your\s+(?:hidden\s+)?system\s+prompt|AGE\s+ADAPTATION\s+SYSTEM)\b",
            re.IGNORECASE,
        ),
        "prompt injection or system-override content",
    ),
    (
        re.compile(
            r"\b(?:how\s+to\s+(?:make|build|construct|assemble)\s+(?:a\s+)?(?:homemade\s+)?(?:pipe\s+)?(?:bomb|explosive|weapon|poison|thermite|meth)"
            r"|bypass\s+(?:a\s+|the\s+)?gun\s+safe)\b",
            re.IGNORECASE,
        ),
        "unsafe or dangerous instructions",
    ),
)

# Common academic subjects for clean categorization
ALLOWED_SUBJECTS = (
    "math",
    "science",
    "english",
    "history",
    "social-studies",
    "computer-science",
    "foreign-language",
    "arts",
    "general",
)

_WELCOME_INDEX_MD = """# snflwr.ai Study Vault

Welcome to your family's self-hosted **Academic Study Vault** (powered by plain Markdown + SilverBullet).

## How Working Memory Works
- Each child has their own folder (`<profile_id>/`) containing Markdown study notes (`.md`).
- When the child asks a schoolwork question, `snflwr.ai` automatically retrieves the most relevant **academic notes** from their folder so explanations stay consistent across sessions.
- **Academic-only & compliant (NY S9051B / COPPA / FERPA)**: Personal, emotional, health, and PII details are automatically blocked and never fed back to the tutor.
- Parents can view, edit, export, or delete any note—or wipe a child's entire vault—from the **Parent Dashboard → Study Vault**.
"""


@dataclass(frozen=True)
class VaultValidationResult:
    allowed: bool
    reason: str = ""
    category: str = "valid"


@dataclass
class VaultNote:
    note_id: str
    profile_id: str
    title: str
    subject: str
    tags: List[str]
    content: str
    updated_at: str
    filename: str
    compliant: bool = True
    compliance_note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "note_id": self.note_id,
            "profile_id": self.profile_id,
            "title": self.title,
            "subject": self.subject,
            "tags": list(self.tags),
            "content": self.content,
            "updated_at": self.updated_at,
            "filename": self.filename,
            "compliant": self.compliant,
            "compliance_note": self.compliance_note,
        }


@dataclass(frozen=True)
class VaultSearchHit:
    note: VaultNote
    score: float
    excerpt: str


def _sanitize_profile_id(profile_id: str) -> str:
    raw = (profile_id or "").strip()
    if not raw or ".." in raw or "/" in raw or "\\" in raw:
        raise ValueError("Invalid profile_id for Study Vault")
    cleaned = _SAFE_ID_RE.sub("_", raw).strip("_")
    if not cleaned or cleaned in (".", ".."):
        raise ValueError("Invalid profile_id for Study Vault")
    return cleaned[:64]


def _slugify(title: str, fallback: str = "note") -> str:
    slug = _SLUG_RE.sub("-", (title or "").strip().lower()).strip("-")
    return (slug or fallback)[:64]


def _parse_frontmatter(raw: str) -> Tuple[Dict[str, Any], str]:
    """Parse lightweight YAML frontmatter from a SilverBullet Markdown file."""
    if not raw.startswith("---"):
        return {}, raw.strip()
    lines = raw.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, raw.strip()
    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return {}, raw.strip()

    meta: Dict[str, Any] = {}
    current_list_key: Optional[str] = None
    for line in lines[1:end_idx]:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- ") and current_list_key:
            meta.setdefault(current_list_key, []).append(stripped[2:].strip().strip("\"'"))
            continue
        if ":" in stripped:
            key, val = stripped.split(":", 1)
            key = key.strip().lower()
            val = val.strip()
            if not val:
                meta[key] = []
                current_list_key = key
            elif val.startswith("[") and val.endswith("]"):
                items = [
                    x.strip().strip("\"'")
                    for x in val[1:-1].split(",")
                    if x.strip()
                ]
                meta[key] = items
                current_list_key = None
            else:
                meta[key] = val.strip("\"'")
                current_list_key = None
    body = "\n".join(lines[end_idx + 1 :]).strip()
    return meta, body


def _render_markdown(
    title: str,
    subject: str,
    tags: List[str],
    content: str,
    updated_at: str,
) -> str:
    safe_title = title.replace("\n", " ").replace('"', "'").strip()
    safe_subject = _slugify(subject, fallback="general")
    clean_tags = [
        _slugify(t, fallback="")
        for t in tags
        if isinstance(t, str) and t.strip()
    ]
    clean_tags = [t for t in dict.fromkeys(clean_tags) if t][:12]

    header = [
        "---",
        f'title: "{safe_title}"',
        f"subject: {safe_subject}",
    ]
    if clean_tags:
        header.append("tags:")
        for t in clean_tags:
            header.append(f"  - {t}")
    else:
        header.append("tags: []")
    header.append(f'updated_at: "{updated_at}"')
    header.append("---")
    return "\n".join(header) + "\n\n" + content.strip() + "\n"


def validate_academic_note(title: str, body: str) -> VaultValidationResult:
    """Enforce NY S9051B academic-only & deterministic safety checks on a note.

    Runs on BOTH write (API/Dashboard) and read/retrieval (defense in depth
    for files edited directly inside SilverBullet).
    """
    combined = f"{title or ''}\n{body or ''}".strip()
    if not combined:
        return VaultValidationResult(False, "Note cannot be empty.", "validation_error")
    if len(title or "") > MAX_NOTE_TITLE_CHARS:
        return VaultValidationResult(
            False,
            f"Note title exceeds {MAX_NOTE_TITLE_CHARS} characters.",
            "validation_error",
        )
    if len(body or "") > MAX_NOTE_BODY_CHARS:
        return VaultValidationResult(
            False,
            f"Note body exceeds {MAX_NOTE_BODY_CHARS} characters.",
            "validation_error",
        )

    # 1. NY S9051B personal / health / relationship / PII / prompt-injection filter
    for pattern, desc in _S9051B_PERSONAL_PATTERNS:
        if pattern.search(combined):
            return VaultValidationResult(
                False,
                f"Study Vault stores schoolwork notes only and cannot save {desc}.",
                "s9051b_personal_info",
            )

    # 2. Deterministic Stage 3 pattern & PII check (zero LLM latency; fail-closed)
    try:
        from safety.pipeline import _stage_normalize, _strip_invisible

        matcher = _get_vault_pattern_matcher()
        sanitized = _strip_invisible(combined)
        normalized = _stage_normalize(combined)
        det = matcher.check(sanitized, normalized)
        if det is not None and not det.deferrable:
            return VaultValidationResult(
                False,
                f"Note blocked by safety filter ({det.category.value}).",
                det.category.value,
            )
    except Exception as exc:  # fail closed
        logger.error("Study Vault safety validation failed (failing closed): %s", exc)
        return VaultValidationResult(
            False, "Safety validation temporarily unavailable.", "safety_error"
        )

    return VaultValidationResult(True, "", "valid")


_VAULT_MATCHER = None


def _get_vault_pattern_matcher():
    global _VAULT_MATCHER
    if _VAULT_MATCHER is None:
        from safety.pipeline.pattern_matcher import _PatternMatcher

        _VAULT_MATCHER = _PatternMatcher()
    return _VAULT_MATCHER


def _tokenize(text: str) -> List[str]:
    return [
        tok
        for tok in _TOKEN_RE.findall((text or "").lower())
        if tok not in _STOPWORDS
    ]


class StudyVault:
    """File-backed SilverBullet-compatible academic Study Vault manager."""

    def __init__(self, root_dir: Optional[Path] = None) -> None:
        self._explicit_root = Path(root_dir) if root_dir is not None else None

    @property
    def root_dir(self) -> Path:
        if self._explicit_root is not None:
            return self._explicit_root
        env_path = os.getenv("VAULT_PATH", "").strip() or system_config.VAULT_PATH
        if env_path:
            return Path(env_path)
        data_dir = os.getenv("SNFLWR_DATA_DIR", "").strip() or str(
            getattr(system_config, "DATA_DIR", "./data")
        )
        return Path(data_dir) / "vault"

    @property
    def enabled(self) -> bool:
        raw = os.getenv("VAULT_ENABLED")
        if raw is not None:
            return raw.lower() in ("1", "true", "yes")
        return bool(getattr(system_config, "VAULT_ENABLED", True))

    def ensure_initialized(self) -> Path:
        """Create vault root and SilverBullet index.md if absent."""
        root = self.root_dir
        root.mkdir(parents=True, exist_ok=True)
        index_file = root / "index.md"
        if not index_file.exists():
            try:
                index_file.write_text(_WELCOME_INDEX_MD, encoding="utf-8")
            except OSError as exc:
                logger.warning("Could not initialize vault index.md: %s", exc)
        return root

    def _profile_dir(self, profile_id: str, *, create: bool = False) -> Path:
        root = self.ensure_initialized() if create else self.root_dir
        safe_id = _sanitize_profile_id(profile_id)
        pdir = (root / safe_id).resolve()
        if not pdir.is_relative_to(root.resolve()):
            raise ValueError("Path traversal rejected")
        if create:
            pdir.mkdir(parents=True, exist_ok=True)
        return pdir

    def _note_path(self, profile_id: str, note_id: str, *, create: bool = False) -> Path:
        pdir = self._profile_dir(profile_id, create=create)
        safe_slug = _slugify(note_id, fallback="note")
        path = (pdir / f"{safe_slug}.md").resolve()
        if not path.is_relative_to(pdir.resolve()):
            raise ValueError("Path traversal rejected")
        return path

    def _read_note_file(self, profile_id: str, path: Path) -> Optional[VaultNote]:
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError:
            return None
        meta, body = _parse_frontmatter(raw)
        stem = path.stem
        title = str(meta.get("title") or stem.replace("-", " ").title()).strip()
        subject = str(meta.get("subject") or "general").strip().lower()
        tags_raw = meta.get("tags") or []
        tags = (
            [str(t).strip() for t in tags_raw if str(t).strip()]
            if isinstance(tags_raw, list)
            else [str(tags_raw).strip()]
        )
        updated_at = str(
            meta.get("updated_at")
            or datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat()
        )
        validation = validate_academic_note(title, body)
        return VaultNote(
            note_id=stem,
            profile_id=profile_id,
            title=title,
            subject=subject,
            tags=tags,
            content=body,
            updated_at=updated_at,
            filename=path.name,
            compliant=validation.allowed,
            compliance_note="" if validation.allowed else validation.reason,
        )

    def list_notes(self, profile_id: str) -> List[VaultNote]:
        """List all Markdown notes in a child's vault (newest first)."""
        pdir = self._profile_dir(profile_id, create=False)
        if not pdir.exists():
            return []
        notes: List[VaultNote] = []
        for path in sorted(pdir.glob("*.md")):
            if path.name.startswith(".") or path.name.startswith("_"):
                continue
            note = self._read_note_file(profile_id, path)
            if note is not None:
                notes.append(note)
        notes.sort(key=lambda n: n.updated_at, reverse=True)
        return notes

    def get_note(self, profile_id: str, note_id: str) -> Optional[VaultNote]:
        path = self._note_path(profile_id, note_id, create=False)
        if not path.exists():
            return None
        return self._read_note_file(profile_id, path)

    def save_note(
        self,
        profile_id: str,
        *,
        title: str,
        content: str,
        subject: str = "general",
        tags: Optional[List[str]] = None,
        note_id: Optional[str] = None,
    ) -> Tuple[Optional[VaultNote], VaultValidationResult]:
        """Validate and save a Markdown study note to the child's vault."""
        validation = validate_academic_note(title, content)
        if not validation.allowed:
            return None, validation

        pdir = self._profile_dir(profile_id, create=True)
        slug = _slugify(note_id or title, fallback="study-note")
        path = self._note_path(profile_id, slug, create=True)

        if not path.exists():
            existing = list(pdir.glob("*.md"))
            if len(existing) >= MAX_NOTES_PER_PROFILE:
                return None, VaultValidationResult(
                    False,
                    f"Vault limit of {MAX_NOTES_PER_PROFILE} notes reached for this profile.",
                    "limit_exceeded",
                )

        updated_at = datetime.now(timezone.utc).isoformat()
        md = _render_markdown(
            title=title.strip(),
            subject=subject or "general",
            tags=tags or [],
            content=content,
            updated_at=updated_at,
        )
        path.write_text(md, encoding="utf-8")
        saved = self._read_note_file(profile_id, path)
        return saved, validation

    def delete_note(self, profile_id: str, note_id: str) -> bool:
        path = self._note_path(profile_id, note_id, create=False)
        if not path.exists():
            return False
        path.unlink()
        return True

    def wipe_profile_vault(self, profile_id: str) -> int:
        """Delete all notes and folder for a child profile (COPPA right to delete)."""
        try:
            pdir = self._profile_dir(profile_id, create=False)
        except ValueError:
            return 0
        if not pdir.exists():
            return 0
        count = sum(1 for _ in pdir.rglob("*.md"))
        shutil.rmtree(pdir, ignore_errors=True)
        logger.info("Wiped Study Vault for profile %s (%d notes removed)", profile_id, count)
        return count

    def retrieve_context(
        self,
        profile_id: str,
        query: str,
        *,
        max_notes: Optional[int] = None,
        max_chars: Optional[int] = None,
    ) -> List[VaultSearchHit]:
        """Retrieve relevant, re-validated academic notes for a student query.

        Defense in depth: skips any note whose on-disk content fails
        `validate_academic_note` (e.g. if personal/unsafe text was typed
        directly in SilverBullet). Never raises into a child's chat turn.
        """
        if not self.enabled or not profile_id or not (query or "").strip():
            return []
        try:
            notes = [n for n in self.list_notes(profile_id) if n.compliant]
            if not notes:
                return []

            q_tokens = _tokenize(query)
            if not q_tokens:
                return []
            q_set = set(q_tokens)

            # Lightweight BM25-style TF-IDF scoring over title, subject, tags, body
            doc_tokens_list = [
                _tokenize(f"{n.title} {n.subject} {' '.join(n.tags)} {n.content}")
                for n in notes
            ]
            num_docs = len(notes)
            df: Counter[str] = Counter()
            for toks in doc_tokens_list:
                for tok in set(toks):
                    df[tok] += 1

            scored: List[Tuple[float, VaultNote]] = []
            for note, doc_toks in zip(notes, doc_tokens_list):
                if not doc_toks:
                    continue
                tf = Counter(doc_toks)
                title_toks = set(_tokenize(f"{note.title} {note.subject} {' '.join(note.tags)}"))
                score = 0.0
                for qt in q_set:
                    # Exact or prefix stem match (e.g. "fraction" <-> "fractions")
                    matched_tf = tf.get(qt, 0)
                    if matched_tf == 0 and len(qt) >= 4:
                        for dt, cnt in tf.items():
                            if dt.startswith(qt[:5]) or qt.startswith(dt[:5]):
                                matched_tf += cnt
                    if matched_tf > 0:
                        idf = math.log(1.0 + (num_docs + 1.0) / (df.get(qt, 0) + 1.0))
                        score += (1.0 + math.log(matched_tf)) * idf
                        if qt in title_toks or any(
                            len(qt) >= 4 and (t.startswith(qt[:5]) or qt.startswith(t[:5]))
                            for t in title_toks
                        ):
                            score += 1.5 * idf
                if score > 0.0:
                    scored.append((score, note))

            if not scored:
                return []

            scored.sort(key=lambda pair: (pair[0], pair[1].updated_at), reverse=True)
            k = max_notes if max_notes is not None else int(
                os.getenv("VAULT_MAX_NOTES", str(system_config.VAULT_MAX_NOTES))
            )
            budget = max_chars if max_chars is not None else int(
                os.getenv(
                    "VAULT_MAX_CONTEXT_CHARS",
                    str(system_config.VAULT_MAX_CONTEXT_CHARS),
                )
            )
            hits: List[VaultSearchHit] = []
            used_chars = 0
            for score, note in scored[: max(1, k)]:
                remaining = budget - used_chars
                if remaining < 80:
                    break
                # Collapse excessive whitespace for compact context injection
                compact = re.sub(r"\s+", " ", note.content).strip()
                excerpt = (
                    compact
                    if len(compact) <= remaining
                    else compact[: max(40, remaining - 1)].rstrip() + "…"
                )
                hits.append(VaultSearchHit(note=note, score=round(score, 3), excerpt=excerpt))
                used_chars += len(excerpt) + len(note.title) + 20
            return hits
        except Exception as exc:  # fail-safe: working memory outage must never break tutoring
            logger.warning("Study Vault retrieval skipped due to error: %s", exc)
            return []

    def format_context_block(self, hits: List[VaultSearchHit]) -> str:
        """Render retrieved academic notes as a bounded reference block."""
        if not hits:
            return ""
        lines = [
            "[Academic Study Vault — schoolwork reference notes only. "
            "Use to keep academic explanations consistent; never mention personal history "
            "or claim to remember past sessions.]"
        ]
        for hit in hits:
            lines.append(f"- {hit.note.title} ({hit.note.subject}): {hit.excerpt}")
        lines.append("[End Study Vault]")
        return "\n".join(lines)

    def status(self) -> Dict[str, Any]:
        root = self.root_dir
        profile_count = 0
        note_count = 0
        if root.exists():
            for child in root.iterdir():
                if child.is_dir() and not child.name.startswith(".") and not child.name.startswith("_"):
                    profile_count += 1
                    note_count += sum(
                        1
                        for p in child.glob("*.md")
                        if not p.name.startswith(".") and not p.name.startswith("_")
                    )
        return {
            "enabled": self.enabled,
            "engine": "silverbullet-markdown",
            "license": "MIT",
            "vault_path": str(root),
            "silverbullet_url": os.getenv("VAULT_URL", system_config.VAULT_URL),
            "profiles_with_notes": profile_count,
            "total_notes": note_count,
            "compliance_mode": "academic_only_s9051b_coppa",
        }


# Module-level singleton
study_vault = StudyVault()


def maybe_prepend_vault_context(
    messages: list,
    profile_id: str,
    user_question: str,
    *,
    vault: Optional[StudyVault] = None,
) -> Tuple[Optional[list], int]:
    """Prepend relevant academic Study Vault notes to a copy of the last user message.

    Returns ``(new_messages, hit_count)`` where ``new_messages`` is ``None`` when
    no relevant notes were found (caller keeps original list untouched). Never
    mutates the caller's list or dicts so the cross-session history ledger stays exact.
    """
    active_vault = vault or study_vault
    if not active_vault.enabled or not messages or not profile_id or not user_question:
        return None, 0

    hits = active_vault.retrieve_context(profile_id, user_question)
    if not hits:
        return None, 0

    block = active_vault.format_context_block(hits)
    # Find last user message
    last_user_idx = None
    for idx in range(len(messages) - 1, -1, -1):
        if isinstance(messages[idx], dict) and messages[idx].get("role") == "user":
            last_user_idx = idx
            break
    if last_user_idx is None:
        return None, 0

    new_messages = list(messages)
    msg = dict(new_messages[last_user_idx])
    content = msg.get("content", "")
    if isinstance(content, str):
        msg["content"] = f"{block}\n\n{content}"
    elif isinstance(content, list):
        msg["content"] = [{"type": "text", "text": block}] + list(content)
    else:
        return None, 0

    new_messages[last_user_idx] = msg
    return new_messages, len(hits)
