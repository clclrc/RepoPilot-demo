from __future__ import annotations

from app.state import CommandResult, FailureSummary


class FailureAnalyzer:
    def summarize(self, command_result: CommandResult | None) -> FailureSummary | None:
        if command_result is None or command_result.exit_code == 0:
            return None
        fragments = []
        if command_result.timed_out:
            fragments.append("Validation command timed out.")
        if command_result.stderr.strip():
            fragments.append(command_result.stderr.strip().splitlines()[-1])
        elif command_result.stdout.strip():
            fragments.append(command_result.stdout.strip().splitlines()[-1])
        else:
            fragments.append("Validation command failed without output.")
        return FailureSummary(should_retry=False, summary=" ".join(fragments))

