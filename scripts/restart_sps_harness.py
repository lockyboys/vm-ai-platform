import subprocess
import sys


def main() -> int:
    cmd = [
        "sudo",
        "-n",
        "systemd-run",
        "--collect",
        "--quiet",
        "--unit=sps-harness-restart-once",
        "systemctl",
        "restart",
        "sps-harness.service",
    ]
    completed = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        sys.stderr.write(completed.stderr or "restart failed\n")
        return completed.returncode
    print("Scheduled sps-harness.service restart via systemd-run.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
