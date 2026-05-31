"""Conflict detection and relation management for explore-cache.

Mirrors Engram's memory_relations pattern: detect candidate pairs of chunks
that may conflict, duplicate, or supersede each other, and store verdicts.
"""
from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .core import RepoExperienceLayer

from .storage import atomic_write_json, load_json, iso_now


# Re-import ChunkRecord from storage to avoid circular dependency
from .storage import ChunkRecord


# Relation vocabulary
RELATION_PENDING = "pending"
RELATION_RELATED = "related"
RELATION_COMPATIBLE = "compatible"
RELATION_CONFLICTS = "conflicts"
RELATION_DUPLICATE = "duplicate"
RELATION_SUPERSEDES = "supersedes"
RELATION_NOT_CONFLICT = "not_conflict"

VALID_RELATIONS = {
    RELATION_RELATED,
    RELATION_COMPATIBLE,
    RELATION_CONFLICTS,
    RELATION_DUPLICATE,
    RELATION_SUPERSEDES,
    RELATION_NOT_CONFLICT,
}


@dataclass
class ChunkRelation:
    id: str
    source_id: str
    target_id: str
    relation: str = RELATION_PENDING
    reason: str | None = None
    evidence: str | None = None
    confidence: float | None = None
    judged_by: str | None = None
    judged_at: str | None = None
    created_at: str | None = None
    updated_at: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ChunkRelation":
        return cls(**data)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "source_id": self.source_id,
            "target_id": self.target_id,
            "relation": self.relation,
            "reason": self.reason,
            "evidence": self.evidence,
            "confidence": self.confidence,
            "judged_by": self.judged_by,
            "judged_at": self.judged_at,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass
class RelationIndex:
    version: int = 1
    relations: dict[str, ChunkRelation] = field(default_factory=dict)
    source_index: dict[str, list[str]] = field(default_factory=dict)
    target_index: dict[str, list[str]] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RelationIndex":
        relations = {
            rid: ChunkRelation.from_dict(r) for rid, r in data.get("relations", {}).items()
        }
        return cls(
            version=data.get("version", 1),
            relations=relations,
            source_index={k: list(v) for k, v in data.get("source_index", {}).items()},
            target_index={k: list(v) for k, v in data.get("target_index", {}).items()},
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "relations": {rid: r.to_dict() for rid, r in self.relations.items()},
            "source_index": self.source_index,
            "target_index": self.target_index,
        }


class RelationStore:
    """File-based relation store under explore-cache/relations.json."""

    def __init__(self, cache_dir: Path):
        self.cache_dir = cache_dir
        self.relations_path = cache_dir / "relations.json"
        self.lock_path = cache_dir / ".relations.lock"

    def _load_index(self) -> RelationIndex:
        if not self.relations_path.exists():
            return RelationIndex()
        return RelationIndex.from_dict(load_json(self.relations_path))

    def _save_index(self, index: RelationIndex) -> None:
        index.relations = {
            rid: r for rid, r in index.relations.items()
            if not (rid.startswith("rel-scan-") and r.relation == RELATION_NOT_CONFLICT)
        }
        self._rebuild_indexes(index)
        atomic_write_json(self.relations_path, index.to_dict())

    def _rebuild_indexes(self, index: RelationIndex) -> None:
        source_index: dict[str, list[str]] = {}
        target_index: dict[str, list[str]] = {}
        for rid, rel in index.relations.items():
            source_index.setdefault(rel.source_id, []).append(rid)
            target_index.setdefault(rel.target_id, []).append(rid)
        index.source_index = {k: sorted(v) for k, v in source_index.items()}
        index.target_index = {k: sorted(v) for k, v in target_index.items()}

    def add_relation(
        self,
        source_id: str,
        target_id: str,
        relation: str = RELATION_PENDING,
        reason: str | None = None,
        evidence: str | None = None,
        confidence: float | None = None,
    ) -> ChunkRelation:
        index = self._load_index()
        rel_id = f"rel-{uuid.uuid4().hex[:8]}"
        now = iso_now()
        rel = ChunkRelation(
            id=rel_id,
            source_id=source_id,
            target_id=target_id,
            relation=relation,
            reason=reason,
            evidence=evidence,
            confidence=confidence,
            created_at=now,
            updated_at=now,
        )
        index.relations[rel_id] = rel
        self._save_index(index)
        return rel

    def judge_relation(
        self,
        relation_id: str,
        verdict: str,
        reason: str | None = None,
        evidence: str | None = None,
        confidence: float | None = None,
        judged_by: str | None = None,
    ) -> ChunkRelation | None:
        if verdict not in VALID_RELATIONS:
            raise ValueError(f"invalid verdict: {verdict}")
        index = self._load_index()
        rel = index.relations.get(relation_id)
        if not rel:
            return None
        rel.relation = verdict
        rel.reason = reason
        rel.evidence = evidence
        rel.confidence = confidence
        rel.judged_by = judged_by
        rel.judged_at = iso_now()
        rel.updated_at = iso_now()
        self._save_index(index)
        return rel

    def compare(
        self,
        source_id: str,
        target_id: str,
        relation: str,
        confidence: float,
        reasoning: str,
        model: str | None = None,
    ) -> ChunkRelation:
        """Persist a verdict between two chunks (like Engram's mem_compare)."""
        if relation not in VALID_RELATIONS:
            raise ValueError(f"invalid relation: {relation}")
        if relation == RELATION_NOT_CONFLICT:
            return ChunkRelation(
                id="",
                source_id=source_id,
                target_id=target_id,
                relation=RELATION_NOT_CONFLICT,
            )
        index = self._load_index()
        existing = self._find_existing(index, source_id, target_id)
        now = iso_now()
        if existing:
            existing.relation = relation
            existing.confidence = confidence
            existing.reason = reasoning
            existing.evidence = json.dumps({"model": model}) if model else None
            existing.judged_by = model or "manual"
            existing.judged_at = now
            existing.updated_at = now
            self._save_index(index)
            return existing
        rel_id = f"rel-{uuid.uuid4().hex[:8]}"
        rel = ChunkRelation(
            id=rel_id,
            source_id=source_id,
            target_id=target_id,
            relation=relation,
            confidence=confidence,
            reason=reasoning,
            evidence=json.dumps({"model": model}) if model else None,
            judged_by=model or "manual",
            judged_at=now,
            created_at=now,
            updated_at=now,
        )
        index.relations[rel_id] = rel
        self._save_index(index)
        return rel

    def list_relations(
        self,
        chunk_id: str | None = None,
        status: str | None = None,
    ) -> list[ChunkRelation]:
        index = self._load_index()
        relations = list(index.relations.values())
        if chunk_id:
            relations = [
                r for r in relations
                if r.source_id == chunk_id or r.target_id == chunk_id
            ]
        if status:
            relations = [r for r in relations if r.relation == status]
        return sorted(relations, key=lambda r: r.created_at or "", reverse=True)

    def relation_map_for_chunks(self, chunk_ids: list[str]) -> dict[str, list[ChunkRelation]]:
        """Return relations keyed by chunk id for the provided chunk set."""
        if not chunk_ids:
            return {}
        wanted = set(chunk_ids)
        index = self._load_index()
        mapping: dict[str, list[ChunkRelation]] = {chunk_id: [] for chunk_id in chunk_ids}
        for relation in index.relations.values():
            if relation.source_id in wanted:
                mapping.setdefault(relation.source_id, []).append(relation)
            if relation.target_id in wanted:
                mapping.setdefault(relation.target_id, []).append(relation)
        return mapping

    def stats(self) -> dict[str, Any]:
        index = self._load_index()
        counts: dict[str, int] = {}
        for rel in index.relations.values():
            counts[rel.relation] = counts.get(rel.relation, 0) + 1
        return {
            "total": len(index.relations),
            "by_relation": counts,
            "pending": counts.get(RELATION_PENDING, 0),
            "judged": len(index.relations) - counts.get(RELATION_PENDING, 0),
        }

    def scan_candidates(
        self,
        cache: RepoExperienceLayer,
        max_insert: int = 50,
        apply: bool = False,
    ) -> list[dict[str, Any]]:
        """Scan all chunks for potential conflicts/duplicates."""
        index_data = cache._load_index()
        chunks = list(index_data.chunks.values())
        candidates: list[dict[str, Any]] = []
        rel_index = self._load_index()

        for i, chunk_a in enumerate(chunks):
            for chunk_b in chunks[i + 1:]:
                assessment = self._candidate_assessment(chunk_a, chunk_b)
                score = float(assessment["score"])
                if score < 0.45:
                    continue
                relation_id = self._find_existing_relation_id(rel_index, chunk_a.id, chunk_b.id)
                candidates.append(
                    {
                        "source_id": chunk_a.id,
                        "target_id": chunk_b.id,
                        "score": round(score, 3),
                        "reason": assessment["reason"],
                        "relation_id": relation_id,
                        "suggested_relation": assessment["suggested_relation"],
                        "evidence": assessment["evidence"],
                    }
                )
        candidates.sort(
            key=lambda item: (
                item["relation_id"] is not None,
                -float(item["score"]),
                item["suggested_relation"],
                item["source_id"],
                item["target_id"],
            )
        )
        limited = candidates[:max_insert]
        if apply:
            for candidate in limited:
                if candidate.get("relation_id"):
                    continue
                rel = self.add_relation(
                    candidate["source_id"],
                    candidate["target_id"],
                    reason=candidate.get("reason"),
                    evidence=json.dumps(
                        {
                            "source": "relation_scan",
                            "suggested_relation": candidate.get("suggested_relation"),
                            "evidence": candidate.get("evidence", {}),
                        },
                        ensure_ascii=False,
                    ),
                    confidence=float(candidate.get("score", 0.0) or 0.0),
                )
                candidate["relation_id"] = rel.id
        return limited

    def _find_existing_relation_id(
        self,
        index_data,
        source_id: str,
        target_id: str,
    ) -> str | None:
        for rid, rel in index_data.relations.items():
            if {rel.source_id, rel.target_id} == {source_id, target_id}:
                return rid
        return None

    def _find_existing(
        self,
        index: RelationIndex,
        source_id: str,
        target_id: str,
    ) -> ChunkRelation | None:
        for rel in index.relations.values():
            if {rel.source_id, rel.target_id} == {source_id, target_id}:
                return rel
        return None

    def _candidate_score(self, a: ChunkRecord, b: ChunkRecord) -> float:
        """Score how likely two chunks are related/conflicting.

        Combines file overlap, tag overlap, and recency signals.
        Score ranges 0.0-1.0, higher = more likely related.
        """
        return float(self._candidate_assessment(a, b)["score"])

    def _candidate_assessment(self, a: ChunkRecord, b: ChunkRecord) -> dict[str, Any]:
        files_a = set(a.files)
        files_b = set(b.files)
        tags_a = self._quality_tags(a)
        tags_b = self._quality_tags(b)

        shared_files = sorted(files_a & files_b)
        shared_dirs = sorted(set(a.dirs) & set(b.dirs))
        shared_tags = sorted(tags_a & tags_b)
        file_overlap = len(shared_files) / max(1, min(len(files_a), len(files_b)))
        tag_overlap = len(shared_tags) / max(1, min(len(tags_a), len(tags_b)))
        dir_overlap = len(shared_dirs) / max(1, min(len(a.dirs), len(b.dirs)))
        summary_similarity = self._summary_similarity(a, b)
        exact_file_set = bool(files_a and files_a == files_b)
        conflict_signal = self._conflict_signal(a) and self._conflict_signal(b)
        supersedes_signal = self._supersedes_signal(a, b)

        score = 0.0
        score += file_overlap * 0.42
        score += tag_overlap * 0.22
        score += dir_overlap * 0.12
        score += summary_similarity * 0.24
        if exact_file_set:
            score += 0.12
        if conflict_signal:
            score += 0.08
        if supersedes_signal:
            score += 0.06
        score = min(score, 1.0)

        suggested_relation = RELATION_RELATED
        if exact_file_set and (summary_similarity >= 0.65 or tag_overlap >= 0.75):
            suggested_relation = RELATION_DUPLICATE
        elif conflict_signal and file_overlap > 0:
            suggested_relation = RELATION_CONFLICTS
        elif supersedes_signal and file_overlap >= 0.5:
            suggested_relation = RELATION_SUPERSEDES

        evidence = {
            "shared_files": shared_files[:5],
            "shared_dirs": shared_dirs[:5],
            "shared_tags": shared_tags[:5],
            "file_overlap": round(file_overlap, 3),
            "tag_overlap": round(tag_overlap, 3),
            "dir_overlap": round(dir_overlap, 3),
            "summary_similarity": round(summary_similarity, 3),
            "exact_file_set": exact_file_set,
        }
        if conflict_signal:
            evidence["conflict_signal"] = True
        if supersedes_signal:
            evidence["supersedes_signal"] = True
        return {
            "score": score,
            "suggested_relation": suggested_relation,
            "reason": self._candidate_reason(a, b, score, evidence, suggested_relation),
            "evidence": evidence,
        }

    def _candidate_reason(
        self,
        a: ChunkRecord,
        b: ChunkRecord,
        score: float,
        evidence: dict[str, Any] | None = None,
        suggested_relation: str | None = None,
    ) -> str:
        evidence = evidence or self._candidate_assessment(a, b)["evidence"]
        parts: list[str] = []
        if evidence.get("shared_files"):
            parts.append(f"shared files: {', '.join(evidence['shared_files'][:3])}")
        if evidence.get("shared_tags"):
            parts.append(f"shared tags: {', '.join(evidence['shared_tags'][:3])}")
        if evidence.get("summary_similarity", 0.0) >= 0.45:
            parts.append(f"similar leaf summaries: {evidence['summary_similarity']:.2f}")
        if evidence.get("shared_dirs") and not parts:
            parts.append(f"shared dirs: {', '.join(evidence['shared_dirs'][:3])}")
        relation = suggested_relation or RELATION_RELATED
        parts.append(f"suggested={relation}")
        parts.append(f"score={score:.2f}")
        return "; ".join(parts)

    def _quality_tags(self, chunk: ChunkRecord) -> set[str]:
        noise = {
            "a",
            "an",
            "and",
            "are",
            "as",
            "at",
            "be",
            "by",
            "for",
            "from",
            "in",
            "is",
            "of",
            "on",
            "or",
            "the",
            "to",
        }
        return {tag.lower() for tag in chunk.tags if len(tag) > 2 and tag.lower() not in noise}

    def _summary_similarity(self, a: ChunkRecord, b: ChunkRecord) -> float:
        tokens_a = self._chunk_text_tokens(a)
        tokens_b = self._chunk_text_tokens(b)
        if not tokens_a or not tokens_b:
            return 0.0
        return len(tokens_a & tokens_b) / max(1, len(tokens_a | tokens_b))

    def _chunk_text_tokens(self, chunk: ChunkRecord) -> set[str]:
        texts: list[str] = []
        for leaf in getattr(chunk, "leaves", []):
            texts.extend([leaf.title or "", leaf.summary or ""])
        texts.extend(getattr(chunk, "tags", []))
        stop = {"and", "the", "for", "with", "from", "this", "that", "into", "was", "were"}
        return {
            token
            for token in re.findall(r"[A-Za-z0-9_]{3,}", " ".join(texts).lower())
            if token not in stop
        }

    def _conflict_signal(self, chunk: ChunkRecord) -> bool:
        text = " ".join(
            [getattr(chunk, "id", ""), *getattr(chunk, "tags", [])]
            + [leaf.summary or "" for leaf in getattr(chunk, "leaves", [])]
            + [leaf.title or "" for leaf in getattr(chunk, "leaves", [])]
        ).lower()
        return any(token in text for token in ("conflict", "contradict", "deprecated", "revert", "instead"))

    def _supersedes_signal(self, a: ChunkRecord, b: ChunkRecord) -> bool:
        leaves = list(getattr(a, "leaves", [])) + list(getattr(b, "leaves", []))
        text = " ".join(
            [*getattr(a, "tags", []), *getattr(b, "tags", [])]
            + [leaf.summary or "" for leaf in leaves]
            + [leaf.title or "" for leaf in leaves]
        ).lower()
        if any(token in text for token in ("supersede", "replace", "replaces", "newer", "obsolete")):
            return True
        updated_a = getattr(a, "updated_at", None)
        updated_b = getattr(b, "updated_at", None)
        return bool(updated_a and updated_b and updated_a[:10] != updated_b[:10])
