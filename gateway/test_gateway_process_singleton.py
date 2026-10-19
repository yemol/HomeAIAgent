#!/usr/bin/env python3
import os
import subprocess
import sys
import tempfile
import time


def main() -> None:
    with tempfile.TemporaryDirectory() as td:
        env = os.environ.copy()
        env["HOMEAI_DATA_DIR"] = td
        env["PYTHONUNBUFFERED"] = "1"
        holder_code = (
            "import time, companion_gateway as g; "
            "g._acquire_gateway_process_lock(); print('READY', flush=True); time.sleep(3)"
        )
        holder = subprocess.Popen(
            [sys.executable, "-c", holder_code],
            cwd=os.path.dirname(__file__),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        try:
            deadline = time.time() + 10
            ready = False
            output = []
            while time.time() < deadline:
                line = holder.stdout.readline() if holder.stdout else ""
                if line:
                    output.append(line)
                    if "READY" in line:
                        ready = True
                        break
                elif holder.poll() is not None:
                    break
            assert ready, "holder failed to acquire singleton lock: " + "".join(output)

            contender_code = (
                "import companion_gateway as g; "
                "\ntry:\n g._acquire_gateway_process_lock()\nexcept RuntimeError as e:\n print('BLOCKED', str(e))\nelse:\n raise SystemExit('duplicate gateway unexpectedly acquired lock')"
            )
            contender = subprocess.run(
                [sys.executable, "-c", contender_code],
                cwd=os.path.dirname(__file__),
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            combined = contender.stdout + contender.stderr
            assert contender.returncode == 0, combined
            assert "BLOCKED" in combined, combined
            print("PASS: duplicate Gateway process is blocked by persistent flock")
        finally:
            holder.terminate()
            try:
                holder.wait(timeout=5)
            except subprocess.TimeoutExpired:
                holder.kill()


if __name__ == "__main__":
    main()
