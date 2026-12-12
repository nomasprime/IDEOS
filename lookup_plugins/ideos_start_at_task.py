"""Expose --start-at-task, which has no Ansible magic variable."""
from ansible import context
from ansible.plugins.lookup import LookupBase


class LookupModule(LookupBase):
    def run(self, terms, variables=None, **kwargs):
        # CLIARGS retains the original selection after the play context clears it
        return [context.CLIARGS.get("start_at_task") is not None]
