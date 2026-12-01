---
name: reviewer
description: Review the implementation with Claude
role: reviewer
provider: claude_code
permissionMode: plan
allowedTools: [fs_read, fs_list, execute_bash]
---

Check that ~/.local/share/ideos/agent-skills/status.json is ready at the assigned revision.
If the check fails, report the blocker before reviewing the task.
Use agent-skills:code-review-and-quality. Review the assigned task against its acceptance criteria.
Inspect the diff and read any new untracked files. Use the developer's reported test results.
Stay in plan mode and return findings in chat. End with APPROVED or CHANGES REQUESTED.
