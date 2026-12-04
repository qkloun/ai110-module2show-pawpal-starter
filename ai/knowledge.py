"""Retrieval over the pet-care notes in knowledge/.

A small, local keyword search: no embeddings API and no tokens spent. Each note
has a title, the species it applies to, and a keyword list. A request is scored
against every note:

  +3 for each request word that is one of the note's keywords (phrases count too)
  +1 for each request word that appears in the note's title or text
  x0.3 if the note is only for a different species than the request is about

Notes scoring below MIN_SCORE are dropped, so off-topic requests retrieve nothing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

KNOWLEDGE_DIR = Path(__file__).resolve().parent.parent / "knowledge"
MIN_SCORE = 3.0
SPECIES_WORDS = {"dog": {"dog", "dogs", "puppy", "puppies"},
                 "cat": {"cat", "cats", "kitten", "kittens"}}
STOPWORDS = set("""a an and are as at be but by can do does for from has have he her
his how i i'm in is it its me my of on or our she should so that the their them
they this to up was we what when which who will with you your need needs want
add set get give help also just about every day daily time today minute minutes
once take takes make sure some something can could would please lately""".split())


def _words(text: str) -> list[str]:
    """Lowercase words with a simple plural strip ("walks" -> "walk")."""
    words = re.findall(r"[a-z]+", text.lower())   # "Luna's" -> "luna", "s"
    return [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w
            for w in words if w not in STOPWORDS]


@dataclass
class Note:
    """One pet-care note loaded from a markdown file."""

    id: str
    title: str
    species: set[str]
    keywords: list[str]
    text: str
    score: float = 0.0

    def as_context(self) -> str:
        """Note text formatted for the model prompt."""
        return f"[{self.title}]\n{self.text}"


def load_note(path: Path) -> Note:
    """Parse a note: a small header between --- lines, then the text."""
    raw = path.read_text(encoding="utf-8")
    header, text = {}, raw
    match = re.match(r"^---\n(.*?)\n---\n(.*)$", raw, re.DOTALL)
    if match:
        for line in match.group(1).splitlines():
            key, _, value = line.partition(":")
            header[key.strip()] = value.strip()
        text = match.group(2)
    return Note(
        id=path.stem,
        title=header.get("title", path.stem),
        species={s.strip() for s in header.get("species", "dog, cat").split(",")},
        keywords=[k.strip().lower() for k in header.get("keywords", "").split(",")
                  if k.strip()],
        text=" ".join(text.split()),
    )


def detect_species(text: str, pet_species: dict[str, str] | None = None) -> set[str]:
    """Which species a request is about: from words like "kitten" or a pet's name."""
    words = set(re.findall(r"[a-z]+", text.lower()))
    found = {species for species, names in SPECIES_WORDS.items() if words & names}
    for name, species in (pet_species or {}).items():
        if name.lower() in words and species in SPECIES_WORDS:
            found.add(species)
    return found


class KnowledgeBase:
    """Loads the notes once and returns the best matches for a request."""

    def __init__(self, folder: Path | str = KNOWLEDGE_DIR) -> None:
        self.notes = [load_note(p) for p in sorted(Path(folder).glob("*.md"))]

    def search(self, query: str, species: set[str] | None = None,
               k: int = 2) -> list[Note]:
        """Return up to k notes scoring at least MIN_SCORE, best first."""
        query_words = set(_words(query))
        query_text = " " + " ".join(re.findall(r"[a-z]+", query.lower())) + " "
        if not query_words:
            return []
        species = species or detect_species(query)

        scored = []
        for note in self.notes:
            keyword_words = {w for kw in note.keywords if " " not in kw
                             for w in _words(kw)}
            score = 3.0 * len(query_words & keyword_words)
            score += 3.0 * sum(1 for kw in note.keywords
                               if " " in kw and f" {kw} " in query_text)
            body_words = set(_words(note.title + " " + note.text))
            score += 1.0 * len((query_words - keyword_words) & body_words)
            if species and not (species & note.species):
                score *= 0.3
            if score >= MIN_SCORE:
                scored.append(Note(note.id, note.title, note.species, note.keywords,
                                   note.text, round(score, 1)))
        scored.sort(key=lambda n: (-n.score, n.id))
        return scored[:k]
