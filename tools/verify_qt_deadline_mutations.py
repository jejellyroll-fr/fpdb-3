"""Exercise the deadline regression tests against six in-memory mutations."""

import inspect
import os
import re
import subprocess  # nosec B404 - fixed local test commands
import sys
import tempfile
import textwrap
from pathlib import Path

from fpdb_3_legacy.ui_instrumentation import UiStallMonitor

STOP = textwrap.dedent(inspect.getsource(UiStallMonitor.stop))
MUTANTS = {
    "drop_tail": STOP.replace("self._stalls.append(lateness_ms)", "pass"),
    "only_without_ticks": STOP.replace("if lateness_ms > 0:", "if lateness_ms > 0 and not self.ticks:"),
    "use_elapsed": STOP.replace("(time.perf_counter() - self._expected) * 1000", "time.perf_counter() * 1000"),
    "discard_previous": STOP.replace("self._timer.stop()", "self._stalls.clear()\n    self._timer.stop()"),
    "invent_tick": STOP.replace("self._stalls.append(lateness_ms)", "self._stalls.append(lateness_ms)\n            self.ticks += 1"),
    "sample_twice": STOP.replace("        self._expected = None", "        pass"),
}
PLUGIN = """import os
from fpdb_3_legacy import ui_instrumentation as ui
namespace = {}
exec(os.environ['FPDB_MUTANT'], vars(ui), namespace)
ui.UiStallMonitor.stop = namespace['stop']
"""


def main():
    """Require every mutant to fail an assertion in the eight-case matrix."""
    failed = False
    with tempfile.TemporaryDirectory() as directory:
        Path(directory, "deadline_mutation.py").write_text(PLUGIN, encoding="utf-8")
        base_env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        base_env["PYTHONPATH"] = os.pathsep.join([str(Path.cwd()), base_env.get("PYTHONPATH", "")])
        # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
        baseline = subprocess.run(  # noqa: S603  # nosec B603 - fixed test command
            [sys.executable, "-m", "pytest", "-o", "addopts=", "-q", "--tb=short",
             "tests/test_ui_instrumentation.py", "tests/test_tab_open_reporting.py",
             "tests/test_perf_log_levels.py", "-k", "deadline_at_stop or final_heartbeat"],
            env=base_env, text=True, capture_output=True, check=False,
        )
        if baseline.returncode != 0:
            print("Baseline failed:", baseline.stdout, baseline.stderr)
            return 1
        for name, source in MUTANTS.items():
            if source == STOP:
                print(f"{name}: mutation did not apply")
                failed = True
                continue
            env = dict(os.environ, FPDB_MUTANT=source, QT_QPA_PLATFORM="offscreen")
            env["PYTHONPATH"] = os.pathsep.join([directory, str(Path.cwd()), env.get("PYTHONPATH", "")])
            # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
            run = subprocess.run(  # noqa: S603  # nosec B603 - fixed test command
                [sys.executable, "-m", "pytest", "-o", "addopts=", "-q", "--tb=short",
                 "-p", "deadline_mutation", "tests/test_ui_instrumentation.py",
                 "tests/test_tab_open_reporting.py", "tests/test_perf_log_levels.py",
                 "-k", "deadline_at_stop or final_heartbeat"],
                env=env, text=True, capture_output=True, check=False,
            )
            output = run.stdout + run.stderr
            killed = run.returncode == 1 and bool(re.search(r"^E\s+assert ", output, re.MULTILINE))
            count = re.search(r"(\d+) failed", output)
            print(f"{name}: {'killed' if killed else 'INVALID or survived'} ({count.group(1) if count else '?'} failed)")
            failed |= not killed
            if not killed:
                print(output[-3000:])
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
