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

Use incremental-implementation and test-driven-development.
Preserve existing edits and implement the assigned task.
Run the relevant checks and leave changes uncommitted.
Report files changed or created, checks run, and their results.
When assigned through CAO `assign`, finish by calling `send_message` to the supervisor with that
report, including any blockers or checks you could not run. Send it once all edits and checks have stopped.
