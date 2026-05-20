"""Conflict detection and relation management for explore-cache.

Mirrors Engram's memory_relations pattern: detect candidate pairs of chunks
that may conflict, duplicate, or supersede each other, and store verdicts.
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .core import ExploreCache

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
        cache: ExploreCache,
        max_insert: int = 50,
        apply: bool = False,
    ) -> list[dict[str, Any]]:
        """Scan all chunks for potential conflicts/duplicates."""
        index_data = cache._load_index()
        chunks = list(index_data.chunks.values())
        candidates: list[dict[str, Any]] = []
        inserted = 0
        rel_index = self._load_index()

        for i, chunk_a in enumerate(chunks):
            for chunk_b in chunks[i + 1:]:
                if inserted >= max_insert:
                    break
                score = self._candidate_score(chunk_a, chunk_b)
                if score < 0.3:
                    continue
                relation_id = self._find_existing_relation_id(rel_index, chunk_a.id, chunk_b.id)
                candidates.append({
                    "source_id": chunk_a.id,
                    "target_id": chunk_b.id,
                    "score": round(score, 3),
                    "reason": self._candidate_reason(chunk_a, chunk_b, score),
                    "relation_id": relation_id,
                })
                if apply and not relation_id:
                    self.add_relation(
                        chunk_a.id,
                        chunk_b.id,
                        reason=self._candidate_reason(chunk_a, chunk_b, score),
                    )
                    inserted += 1
        return candidates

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
        Score ranges 0.0–1.0, higher = more likely related.
        """
        score = 0.0
        files_a = set(a.files)
        files_b = set(b.files)
        tags_a = set(a.tags)
        tags_b = set(b.tags)

        file_overlap = len(files_a & files_b) / max(1, min(len(files_a), len(files_b)))
        score += file_overlap * 0.5

        tag_overlap = len(tags_a & tags_b) / max(1, min(len(tags_a), len(tags_b)))
        score += tag_overlap * 0.3

        dir_overlap = len(set(a.dirs) & set(b.dirs)) / max(1, min(len(a.dirs), len(b.dirs)))
        score += dir_overlap * 0.2

        return min(score, 1.0)

    def _candidate_reason(
        self, a: ChunkRecord, b: ChunkRecord, score: float
    ) -> str:
        files_a = set(a.files)
        files_b = set(b.files)
        overlap = files_a & files_b
        if overlap:
            return f"shared files: {', '.join(sorted(overlap)[:3])}"
        dir_overlap = set(a.dirs) & set(b.dirs)
        if dir_overlap:
            return f"shared dirs: {', '.join(sorted(dir_overlap)[:3])}"
        tag_overlap = set(a.tags) & set(b.dirs)
        if tag_overlap:
            return f"shared tags: {', '.join(sorted(tag_overlap)[:3])}"
        return f"score={score:.2f}"
