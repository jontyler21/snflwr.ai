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

import hashlib
import math
import os
import re
import shutil
import threading
from collections import Counter, OrderedDict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Collection, Dict, List, Optional, Set, Tuple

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
            meta.setdefault(current_list_key, []).append(
                stripped[2:].strip().strip("\"'")
            )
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
                    x.strip().strip("\"'") for x in val[1:-1].split(",") if x.strip()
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
        _slugify(t, fallback="") for t in tags if isinstance(t, str) and t.strip()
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


class _ScreenedNotes:
    """Screens notes that are read, and an unchanged one only the first time.

    Every chat turn reads the child's whole vault, and screening a page of text takes
    tens of milliseconds. The answer depends on nothing but the text, so a changed note
    is screened again. Only passes are remembered: a note that was blocked, or whose
    check failed, is screened every time. Keeps hashes, never what a child wrote.
    """

    def __init__(self, limit: int = 10_000) -> None:
        self._limit = limit
        self._passed: OrderedDict[bytes, None] = OrderedDict()
        self._lock = threading.Lock()

    def validate(self, title: str, body: str) -> VaultValidationResult:
        # The length keeps "ab" + "c" apart from "a" + "bc".
        key = hashlib.sha256(f"{len(title)}:{title}{body}".encode("utf-8")).digest()
        with self._lock:
            if key in self._passed:
                self._passed.move_to_end(key)
                return VaultValidationResult(True)
        validation = validate_academic_note(title, body)
        if validation.allowed:
            with self._lock:
                self._passed[key] = None
                if len(self._passed) > self._limit:
                    self._passed.popitem(last=False)
        return validation


_screened_notes = _ScreenedNotes()


def _tokenize(text: str) -> List[str]:
    return [
        tok for tok in _TOKEN_RE.findall((text or "").lower()) if tok not in _STOPWORDS
    ]


def _same_stem(word: str, other: str) -> bool:
    """Do two words begin alike, as "fraction" and "fractions" do?"""
    return other.startswith(word[:5]) or word.startswith(other[:5])


def _score(
    query: Set[str],
    note: VaultNote,
    doc_tokens: List[str],
    df: Counter[str],
    num_docs: int,
) -> float:
    """How well a note answers the query. ``df`` counts the notes that have each word."""
    tf = Counter(doc_tokens)
    title_tokens = set(_tokenize(f"{note.title} {note.subject} {' '.join(note.tags)}"))
    score = 0.0
    for word in query:
        has_stem = len(word) >= 4
        matches = tf.get(word, 0)
        if matches == 0 and has_stem:
            matches = sum(n for other, n in tf.items() if _same_stem(word, other))
        if matches == 0:
            continue
        idf = math.log(1.0 + (num_docs + 1.0) / (df.get(word, 0) + 1.0))
        score += (1.0 + math.log(matches)) * idf
        if word in title_tokens or (
            has_stem and any(_same_stem(word, other) for other in title_tokens)
        ):
            score += 1.5 * idf
    return score


def _rank(
    query: Set[str], notes: List[VaultNote], doc_tokens_list: List[List[str]]
) -> List[Tuple[float, VaultNote]]:
    """The notes that match the query, the best first, and the newest of equals."""
    df = Counter(tok for doc_tokens in doc_tokens_list for tok in set(doc_tokens))
    scored = [
        (_score(query, note, doc_tokens, df, len(notes)), note)
        for note, doc_tokens in zip(notes, doc_tokens_list)
    ]
    matching = [pair for pair in scored if pair[0] > 0.0]
    matching.sort(key=lambda pair: (pair[0], pair[1].updated_at), reverse=True)
    return matching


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

    def _note_path(
        self, profile_id: str, note_id: str, *, create: bool = False
    ) -> Path:
        pdir = self._profile_dir(profile_id, create=create)
        safe_slug = _slugify(note_id, fallback="note")
        path = (pdir / f"{safe_slug}.md").resolve()
        if not path.is_relative_to(pdir.resolve()):
            raise ValueError("Path traversal rejected")
        return path

    def _find_note(self, profile_id: str, note_id: str) -> Optional[Path]:
        """The file of the listed note with this id, or None, and never another file.

        A note written by hand keeps its own name, such as "My Notes.md" or
        "Math/Fractions.md", so an id is matched as it is. Rewriting it into the
        tidy form would name a different file, which could then be opened, changed
        or deleted in its place.
        """
        pdir = self._profile_dir(profile_id, create=False)
        parts = (note_id or "").split("/")
        # No empty, ".." or hidden part, and nothing that another system reads as one.
        if any(not p or p.startswith((".", "_")) or "\\" in p for p in parts):
            return None
        exact = os.path.join(str(pdir), *parts) + ".md"
        # os.path answers False, not an error, for a name the disk cannot hold.
        # A link anywhere on the way makes the real path differ.
        if not os.path.isfile(exact) or os.path.realpath(exact) != exact:
            return None
        return Path(exact)

    @staticmethod
    def _note_files(pdir: Path) -> List[Path]:
        """Every note file in a child's folder and its subfolders.

        SilverBullet makes a subfolder for a page such as "Math/Fractions". Links,
        and files and folders whose names start with "." or "_", are left out.
        """
        found: List[Path] = []
        for folder, subfolders, names in os.walk(pdir, followlinks=False):
            subfolders[:] = [d for d in subfolders if not d.startswith((".", "_"))]
            for name in names:
                path = Path(folder) / name
                if name.startswith((".", "_")) or not name.endswith(".md"):
                    continue
                if path.is_symlink():
                    logger.warning("Skipping symlink in the vault: %s", name)
                    continue
                found.append(path)
        return sorted(found)

    def _read_note_file(self, profile_id: str, path: Path) -> Optional[VaultNote]:
        try:
            data = path.read_bytes()
        except OSError:
            return None
        try:
            raw, is_utf8 = data.decode("utf-8"), True
        except UnicodeDecodeError:
            # Show the parent what can be read of it, and keep it from the tutor:
            # text that was decoded wrongly cannot be screened.
            raw, is_utf8 = data.decode("utf-8", errors="replace"), False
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
        inside = path.relative_to(self._profile_dir(profile_id, create=False))
        validation = (
            _screened_notes.validate(title, body)
            if is_utf8
            else VaultValidationResult(
                False,
                "This note is not saved as UTF-8 text, so the tutor does not use it.",
                "encoding_error",
            )
        )
        return VaultNote(
            note_id=inside.with_suffix("").as_posix(),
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
        for path in self._note_files(pdir):
            note = self._read_note_file(profile_id, path)
            if note is not None:
                notes.append(note)
        notes.sort(key=lambda n: n.updated_at, reverse=True)
        return notes

    def get_note(self, profile_id: str, note_id: str) -> Optional[VaultNote]:
        path = self._find_note(profile_id, note_id)
        return None if path is None else self._read_note_file(profile_id, path)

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
        path = self._find_note(profile_id, note_id) if note_id else None
        if path is None:
            slug = _slugify(note_id or title, fallback="study-note")
            path = self._note_path(profile_id, slug, create=True)
            # An id that names no note must not write over a note of another name.
            if note_id and note_id != slug and path.exists():
                return None, VaultValidationResult(
                    False,
                    "That note is no longer there, so nothing was changed.",
                    "note_not_found",
                )

        if not path.exists():
            if len(self._note_files(pdir)) >= MAX_NOTES_PER_PROFILE:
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
        path = self._find_note(profile_id, note_id)
        if path is None:
            return False
        path.unlink()
        return True

    def folder_of(self, profile_id: str) -> str:
        """The name of a child's folder, or "" for an id that cannot have one."""
        try:
            return _sanitize_profile_id(profile_id)
        except ValueError:
            return ""

    def folders(self) -> List[str]:
        """The names of the folders in the vault, whoever they belong to."""
        root = self.root_dir
        if not root.is_dir():
            return []
        return sorted(p.name for p in root.iterdir() if p.is_dir())

    def files(self, profile_id: str) -> List[Tuple[Path, datetime]]:
        """Every file in a child's folder, and when it was last changed.

        SilverBullet can add pictures and folders, so this is more than the notes.
        A date inside a note counts only if it is later than the file's own: copying
        a vault keeps the first and may reset the second, or the other way round.
        Links are left out, because what they point to is not the child's.
        """
        try:
            pdir = self._profile_dir(profile_id, create=False)
        except ValueError:
            return []
        now = datetime.now(timezone.utc)
        found: List[Tuple[Path, datetime]] = []
        for folder, _, names in os.walk(pdir, followlinks=False):
            for name in names:
                path = Path(folder) / name
                if path.is_symlink():
                    continue
                try:
                    changed = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
                except FileNotFoundError:
                    continue  # deleted a moment ago
                inside = self._date_in(path)
                if inside is not None and changed < inside <= now:
                    changed = inside
                found.append((path, changed))
        return sorted(found)

    @staticmethod
    def _date_in(path: Path) -> Optional[datetime]:
        """The ``updated_at`` of a note, or None."""
        if path.suffix != ".md":
            return None
        try:
            meta, _ = _parse_frontmatter(path.read_text(encoding="utf-8"))
            when = datetime.fromisoformat(str(meta.get("updated_at")))
        except (OSError, ValueError):
            return None
        return when if when.tzinfo else when.replace(tzinfo=timezone.utc)

    def wipe_profile_vault(self, profile_id: str) -> int:
        """Delete all notes and folder for a child profile (COPPA right to delete).

        Raises OSError when something is left: a deletion that failed has to be seen.
        """
        try:
            pdir = self._profile_dir(profile_id, create=False)
        except ValueError:
            return 0
        if not pdir.exists():
            return 0
        count = sum(1 for _ in pdir.rglob("*.md"))
        # One file that cannot be deleted must not keep the others.
        shutil.rmtree(pdir, ignore_errors=True)
        from utils.logger import sanitize_log_value

        if pdir.exists():
            raise OSError("Some files in a child's Study Vault could not be deleted")
        logger.info(
            "Wiped Study Vault for profile %s (%d notes removed)",
            sanitize_log_value(profile_id),
            count,
        )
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

            # Lightweight BM25-style TF-IDF scoring over title, subject, tags, body
            doc_tokens_list = [
                _tokenize(f"{n.title} {n.subject} {' '.join(n.tags)} {n.content}")
                for n in notes
            ]
            scored = _rank(set(q_tokens), notes, doc_tokens_list)
            if not scored:
                return []

            k = (
                max_notes
                if max_notes is not None
                else int(
                    os.getenv("VAULT_MAX_NOTES", str(system_config.VAULT_MAX_NOTES))
                )
            )
            budget = (
                max_chars
                if max_chars is not None
                else int(
                    os.getenv(
                        "VAULT_MAX_CONTEXT_CHARS",
                        str(system_config.VAULT_MAX_CONTEXT_CHARS),
                    )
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
                hits.append(
                    VaultSearchHit(note=note, score=round(score, 3), excerpt=excerpt)
                )
                used_chars += len(excerpt) + len(note.title) + 20
            return hits
        except (
            Exception
        ) as exc:  # fail-safe: working memory outage must never break tutoring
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

    def status(self, profile_ids: Optional[Collection[str]] = None) -> Dict[str, Any]:
        """Settings and counts, counting only these children's notes if they are given."""
        root = self.root_dir
        only = (
            None
            if profile_ids is None
            else {_sanitize_profile_id(profile_id) for profile_id in profile_ids}
        )
        profile_count = 0
        note_count = 0
        if root.exists():
            for child in root.iterdir():
                if (
                    child.is_dir()
                    and not child.name.startswith(".")
                    and not child.name.startswith("_")
                    and (only is None or child.name in only)
                ):
                    profile_count += 1
                    note_count += len(self._note_files(child))
        return {
            "enabled": self.enabled,
            "engine": "silverbullet-markdown",
            "license": "MIT",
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


# =============================================================================
# Spaced-Repetition Flashcard & Anki (.tsv / .apkg) Export (zero dependencies)
# =============================================================================

_QA_PAIR_RE = re.compile(r"(?ms)^Q:\s*(.+?)\nA:\s*(.+?)(?=\nQ:|\n##|\Z)")
_DOUBLE_COLON_RE = re.compile(r"^(?P<front>[^:\n]{2,140}?)\s*::\s*(?P<back>.+)$")
_HEADING_RE = re.compile(r"^#{2,3}\s+(.+?)\s*$")


@dataclass(frozen=True)
class StudyFlashcard:
    front: str
    back: str
    tags: Tuple[str, ...]
    note_id: str
    subject: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "front": self.front,
            "back": self.back,
            "tags": list(self.tags),
            "note_id": self.note_id,
            "subject": self.subject,
        }


def extract_flashcards_from_note(note: VaultNote) -> List[StudyFlashcard]:
    """Extract Anki-ready study flashcards from a single compliant VaultNote.

    Recognizes (in priority order):
      1. Explicit `Q: ...` / `A: ...` pairs
      2. `Term :: Definition` lines
      3. Markdown `## Heading` + body sections
      4. Fallback summary card (`Title (subject)` -> note content)
    Non-compliant notes (personal/S9051B/unsafe) ALWAYS return an empty list.
    """
    if not note.compliant or not note.content.strip():
        return []

    base_tags = tuple(
        dict.fromkeys([f"snflwr::{note.subject}"] + [t for t in note.tags if t])
    )
    cards: List[StudyFlashcard] = []
    body = note.content.strip()

    def card(front: str, back: str) -> StudyFlashcard:
        return StudyFlashcard(
            front=front,
            back=back,
            tags=base_tags,
            note_id=note.note_id,
            subject=note.subject,
        )

    # 1. Explicit Q: / A: blocks
    for m in _QA_PAIR_RE.finditer(body):
        q = re.sub(r"\s+", " ", m.group(1)).strip()
        a = re.sub(r"\s+", " ", m.group(2)).strip()
        if q and a:
            cards.append(card(q, a))
    if cards:
        return cards

    # 2. Term :: Definition lines
    for line in body.splitlines():
        m = _DOUBLE_COLON_RE.match(line.strip())
        if m:
            front = m.group("front").strip(" -*")
            back = m.group("back").strip()
            if front and back:
                cards.append(card(front, back))
    if cards:
        return cards

    # 3. Markdown ## / ### subsections
    sections: List[Tuple[str, List[str]]] = []
    current_head: Optional[str] = None
    current_lines: List[str] = []
    for line in body.splitlines():
        hm = _HEADING_RE.match(line.strip())
        if hm:
            if current_head and current_lines:
                sections.append((current_head, current_lines))
            current_head = hm.group(1).strip()
            current_lines = []
        elif current_head is not None and line.strip():
            current_lines.append(line.strip())
    if current_head and current_lines:
        sections.append((current_head, current_lines))
    for head, lines in sections:
        answer = " ".join(lines).strip()
        if head and answer:
            cards.append(card(f"{note.title}: {head}", answer))
    if cards:
        return cards

    # 4. Fallback single summary card for the note
    compact = re.sub(r"\s+", " ", body).strip()
    return [card(f"{note.title} ({note.subject})", compact)]


def collect_profile_flashcards(
    profile_id: str, *, vault: Optional[StudyVault] = None
) -> List[StudyFlashcard]:
    """Collect all compliant academic flashcards for a child profile."""
    active_vault = vault or study_vault
    cards: List[StudyFlashcard] = []
    for note in active_vault.list_notes(profile_id):
        if note.compliant:
            cards.extend(extract_flashcards_from_note(note))
    return cards


def export_flashcards_tsv(cards: List[StudyFlashcard]) -> str:
    """Render flashcards as an Anki-ready UTF-8 TSV file (#separator:tab)."""
    lines = [
        "#separator:tab",
        "#html:false",
        "#tags column:3",
    ]
    for card in cards:
        front = card.front.replace("\t", " ").replace("\n", " ")
        back = card.back.replace("\t", " ").replace("\n", " ")
        tags = " ".join(card.tags)
        lines.append(f"{front}\t{back}\t{tags}")
    return "\n".join(lines) + "\n"


def export_flashcards_apkg(
    cards: List[StudyFlashcard], *, deck_name: str = "snflwr.ai Study Vault"
) -> bytes:
    """Build a standards-compliant Anki `.apkg` archive using Python stdlib only.

    Produces a valid ZIP containing `collection.anki2` (SQLite) and `media` (`{}`),
    importable directly into Anki Desktop, AnkiDroid, and AnkiMobile.
    """
    import io
    import json
    import sqlite3
    import tempfile
    import time
    import zipfile

    now_sec = int(time.time())
    now_ms = int(time.time() * 1000)
    deck_id = int(hashlib.sha256(deck_name.encode("utf-8")).hexdigest()[:12], 16)
    model_id = 1607392319  # stable Basic (Front/Back) Anki model id

    models = {
        str(model_id): {
            "id": model_id,
            "name": "snflwr.ai Basic",
            "type": 0,
            "mod": now_sec,
            "usn": -1,
            "sortf": 0,
            "did": deck_id,
            "tmpls": [
                {
                    "name": "Card 1",
                    "ord": 0,
                    "qfmt": "{{Front}}",
                    "afmt": "{{FrontSide}}<hr id=answer>{{Back}}",
                    "bqfmt": "",
                    "bafmt": "",
                    "did": None,
                }
            ],
            "flds": [
                {
                    "name": "Front",
                    "ord": 0,
                    "sticky": False,
                    "rtl": False,
                    "font": "Arial",
                    "size": 20,
                },
                {
                    "name": "Back",
                    "ord": 1,
                    "sticky": False,
                    "rtl": False,
                    "font": "Arial",
                    "size": 20,
                },
            ],
            "css": ".card { font-family: system-ui, sans-serif; font-size: 20px; text-align: center; color: #1e293b; background-color: #ffffff; }",
            "latexPre": "",
            "latexPost": "",
            "req": [[0, "all", [0]]],
        }
    }
    decks = {
        "1": {
            "id": 1,
            "name": "Default",
            "mod": now_sec,
            "usn": 0,
            "desc": "",
            "dyn": 0,
            "conf": 1,
            "extendRev": 50,
            "extendNew": 10,
        },
        str(deck_id): {
            "id": deck_id,
            "name": deck_name,
            "mod": now_sec,
            "usn": -1,
            "desc": "Exported from snflwr.ai Academic Study Vault (NY S9051B & COPPA compliant)",
            "dyn": 0,
            "conf": 1,
            "extendRev": 50,
            "extendNew": 10,
        },
    }
    dconf = {
        "1": {
            "id": 1,
            "name": "Default",
            "mod": 0,
            "usn": 0,
            "maxTaken": 60,
            "autoplay": True,
            "timer": 0,
            "replayq": True,
            "new": {
                "bury": True,
                "delays": [1, 10],
                "initialFactor": 2500,
                "ints": [1, 4, 7],
                "order": 1,
                "perDay": 20,
            },
            "rev": {
                "bury": True,
                "ease4": 1.3,
                "fuzz": 0.05,
                "ivlFct": 1,
                "maxIvl": 36500,
                "perDay": 100,
            },
            "lapse": {
                "delays": [10],
                "leechAction": 0,
                "leechFails": 8,
                "minInt": 1,
                "mult": 0,
            },
        }
    }

    with tempfile.NamedTemporaryFile(suffix=".anki2", delete=False) as tmp:
        db_path = Path(tmp.name)

    try:
        conn = sqlite3.connect(str(db_path))
        cur = conn.cursor()
        cur.executescript("""
            CREATE TABLE col (
                id integer primary key, crt integer not null, mod integer not null,
                scm integer not null, ver integer not null, dty integer not null,
                usn integer not null, ls integer not null, conf text not null,
                models text not null, decks text not null, dconf text not null,
                tags text not null
            );
            CREATE TABLE notes (
                id integer primary key, guid text not null, mid integer not null,
                mod integer not null, usn integer not null, tags text not null,
                flds text not null, sfld text not null, csum integer not null,
                flags integer not null, data text not null
            );
            CREATE TABLE cards (
                id integer primary key, nid integer not null, did integer not null,
                ord integer not null, mod integer not null, usn integer not null,
                type integer not null, queue integer not null, due integer not null,
                ivl integer not null, factor integer not null, reps integer not null,
                lapses integer not null, left integer not null, odue integer not null,
                odid integer not null, flags integer not null, data text not null
            );
            CREATE TABLE revlog (
                id integer primary key, cid integer not null, usn integer not null,
                ease integer not null, ivl integer not null, lastIvl integer not null,
                factor integer not null, time integer not null, type integer not null
            );
            CREATE TABLE graves (
                usn integer not null, oid integer not null, type integer not null
            );
            """)
        cur.execute(
            "INSERT INTO col VALUES (1, ?, ?, ?, 11, 0, 0, 0, ?, ?, ?, ?, '{}')",
            (
                now_sec,
                now_ms,
                now_ms,
                json.dumps({"curDeck": deck_id, "curModel": model_id}),
                json.dumps(models),
                json.dumps(decks),
                json.dumps(dconf),
            ),
        )

        for idx, card in enumerate(cards, start=1):
            nid = now_ms + idx
            cid = now_ms + 100_000 + idx
            guid = hashlib.sha256(
                f"{card.note_id}:{card.front}:{idx}".encode("utf-8")
            ).hexdigest()[:10]
            flds = f"{card.front}\x1f{card.back}"
            csum = int(
                hashlib.sha1(
                    card.front.encode("utf-8"), usedforsecurity=False
                ).hexdigest()[:8],
                16,
            )
            tags_str = f" {' '.join(card.tags)} " if card.tags else ""
            cur.execute(
                "INSERT INTO notes VALUES (?, ?, ?, ?, -1, ?, ?, ?, ?, 0, '')",
                (nid, guid, model_id, now_sec, tags_str, flds, card.front, csum),
            )
            cur.execute(
                "INSERT INTO cards VALUES (?, ?, ?, 0, ?, -1, 0, 0, ?, 0, 0, 0, 0, 0, 0, 0, 0, '')",
                (cid, nid, deck_id, now_sec, idx),
            )

        conn.commit()
        conn.close()

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(db_path, arcname="collection.anki2")
            zf.writestr("media", "{}")
        return buf.getvalue()
    finally:
        db_path.unlink(missing_ok=True)
