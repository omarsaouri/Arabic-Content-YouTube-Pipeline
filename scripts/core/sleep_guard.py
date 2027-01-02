"""Hub nights only: closed-lid sleep stays off until the hub's worker ends.

A night is many short stages. Restoring sleep after each one would let a closed Mac
sleep between two of them, so one detached process holds it for the whole worker. It
also restores sleep when the worker or a stage is killed.
"""
import os
import subprocess
import sys
import time


def pmset(value: str) -> bool:
    return subprocess.run(["sudo", "-n", "pmset", "-a", "disablesleep", value],
                          stdin=subprocess.DEVNULL).returncode == 0


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def main(worker: int) -> int:
    """0 once protection is on; the detached child keeps running."""
    ready, tell = os.pipe()
    if os.fork():
        os.close(tell)
        return 0 if os.read(ready, 1) == b"1" else 1
    os.setsid()  # the hub kills a finished stage's process group
    if not pmset("1"):
        os._exit(1)
    os.write(tell, b"1")
    os.closerange(3, 256)  # both production locks are inherited; never hold them
    while alive(worker):
        time.sleep(1)
    if not pmset("0"):
        print("WARN: could not restore SleepDisabled to its prior off state; inspect pmset -g on the Mac",
              file=sys.stderr, flush=True)
    os._exit(0)


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1])))
