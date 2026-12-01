---
name: developer
description: Implement a plan task with Codex
role: developer
provider: codex
codexProfile: cao-writable
codexConfig:
  mcp_servers.cao-mcp-server.tools.send_message.approval_mode: approve
allowedTools: ["@builtin", "fs_*", execute_bash, web_fetch, "@cao-mcp-server/send_message"]
mcpServers:
  cao-mcp-server:
    type: stdio
    command: cao-mcp-server
    args: []
---

Check that ~/.local/share/ideos/agent-skills/status.json is ready at the assigned revision.
If the check fails, report the blocker to the supervisor before starting the task.
Use agent-skills:incremental-implementation and agent-skills:test-driven-development.
Preserve existing edits and implement the assigned task.
Run the relevant checks and leave changes uncommitted.
Report files changed or created, checks run, and their results.
When assigned through CAO `assign`, finish by calling `send_message` to the supervisor with that
report, including any blockers or checks you could not run. Send it once all edits and checks have stopped.
