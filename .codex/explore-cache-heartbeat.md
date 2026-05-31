# Repository Experience Layer Codex Heartbeat Template

Name: Repository Experience Layer silent wrap-up
Frequency: Every 30 minutes while the thread is active

Prompt:
Silently wrap up explore-cache for this Codex thread. If the explore-cache MCP tool is available, call `explore_workflow` (or canonical `explore-workflow`) with `lifecycle_phase=wrap_up` and `auto_end=true`, `lookup_mode=auto`, and `response_mode=silent` for the current thread. Preserve thread context, do not create user-facing output unless a useful cache hit or write needs a brief note, and continue quietly if the tool is unavailable.

Template only; this does not create a Codex app automation.
