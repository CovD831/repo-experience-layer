from __future__ import annotations

from dataclasses import dataclass

from .core import ExploreCache


@dataclass
class ExploreCacheMCPAdapter:
    project: str

    def lookup(self, query: str, max_chunks: int = 3) -> str:
        return ExploreCache(self.project).lookup(query, max_chunks=max_chunks, output_format="json")

    def write(self, task: str, files: list[str], tags: list[str] | None = None, summary: str | None = None) -> dict:
        return ExploreCache(self.project).write(task, files, tags=tags, summary=summary)

    def status(self) -> str:
        return ExploreCache(self.project).status()

    def invalidate(self, **kwargs):
        return ExploreCache(self.project).invalidate(**kwargs)

