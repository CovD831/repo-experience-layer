from __future__ import annotations

from dataclasses import dataclass

from .core import RepoExperienceLayer


@dataclass
class RepoExperienceLayerMCPAdapter:
    project: str

    def lookup(
        self,
        query: str,
        max_chunks: int = 3,
        detail_level: int = 1,
        expand_chunk_ids: list[str] | None = None,
        inject_policy: str = "fresh_warm_only",
        workspace_mode: str = "default",
    ) -> str:
        return RepoExperienceLayer(self.project).lookup(
            query,
            max_chunks=max_chunks,
            output_format="json",
            detail_level=detail_level,
            expand_chunk_ids=expand_chunk_ids or [],
            inject_policy=inject_policy,
            workspace_mode=workspace_mode,
        )

    def write(self, task: str, files: list[str], tags: list[str] | None = None, summary: str | None = None, no_cache: bool = False) -> dict:
        return RepoExperienceLayer(self.project).write(task, files, tags=tags, summary=summary, no_cache=no_cache)

    def status(self) -> str:
        return RepoExperienceLayer(self.project).status()

    def invalidate(self, **kwargs):
        return RepoExperienceLayer(self.project).invalidate(**kwargs)
