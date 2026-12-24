#!/usr/bin/env python3
"""リポジトリのテストをまとめて走らせる。

    python dev/run_tests.py            # 全部
    python dev/run_tests.py --only php # pytest / lint / php / mcp のどれかだけ

1. pytest（`pytest.ini` の testpaths。テストが本物の作業データや OpenSearch・
   管理 DB に触らないよう、`conftest.py` が置き場を一時ディレクトリへ向ける）
2. git 管理下の PHP 全部の `php -l`
3. PHP のテスト（`tools/**/test_*.php`・`tests/*_test.php`・`domains/**/tests/*_test.php`）。
   どれも失敗すると終了コードが 0 以外になる
4. MCP サーバ（docker/mcp）の型検査 `npm run check`。`node_modules` が無ければ飛ばす

4 つの段は同時に走らせ、出力は段ごとに終わってからまとめて出す。pytest は pytest-xdist が
あれば CPU の数だけ分けて走らせる（無ければ 1 つずつ。`--serial` で段も pytest も順番に走る）。

OpenSearch は繋がらない宛先にしておく。PHP のテストが手元の索引を探しに行かない。
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
STEPS = ("pytest", "lint", "php", "mcp")


def tracked(*patterns: str) -> list[str]:
    result = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "ls-files", *patterns],
        capture_output=True, text=True, encoding="utf-8", check=True,
    )
    return [line for line in result.stdout.splitlines() if line.strip()]


def run(cmd: list[str], *, cwd: Path = REPO_ROOT) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd, cwd=cwd, env=os.environ.copy(), text=True, encoding="utf-8", errors="replace",
        capture_output=True,
    )


def output_of(result: subprocess.CompletedProcess) -> str:
    return (result.stdout + result.stderr).strip()


# 段は (うまくいったか, 出す文字) を返す。
def step_pytest(serial: bool) -> tuple[bool, str]:
    cmd = [sys.executable, "-m", "pytest", "-q"]
    if not serial and importlib.util.find_spec("xdist"):
        cmd += ["-n", "auto"]
    result = run(cmd)
    output = output_of(result)
    if result.returncode != 0:
        # 全部通ったのに終わり際に落ちることがあるので、終了コードを残す。
        output += f"\n[pytest] 終了コード {result.returncode}（0x{result.returncode & 0xFFFFFFFF:08X}）"
    return result.returncode == 0, output


def step_lint(serial: bool) -> tuple[bool, str]:
    files = tracked("*.php")

    def lint(path: str) -> tuple[str, int, str]:
        result = run(["php", "-l", path])
        return path, result.returncode, output_of(result)

    with ThreadPoolExecutor(max_workers=os.cpu_count() or 4) as pool:
        failures = [(path, out) for path, code, out in pool.map(lint, files) if code != 0]
    lines = [f"[lint] {path}\n{out}" for path, out in failures]
    lines.append(f"[lint] php -l {len(files)} 本、失敗 {len(failures)}")
    return not failures, "\n".join(lines)


def step_php(serial: bool) -> tuple[bool, str]:
    files = tracked("tools/*test_*.php", "tests/*_test.php", "domains/*/tests/*_test.php")
    with ThreadPoolExecutor(max_workers=1 if serial else os.cpu_count() or 4) as pool:
        results = list(pool.map(lambda path: run(["php", path]), files))
    failures = [(path, output_of(result)) for path, result in zip(files, results) if result.returncode != 0]
    lines = [f"[php] FAILED {path}\n{out}" for path, out in failures]
    lines.append(f"[php] {len(files)} 本、失敗 {len(failures)}")
    return not failures, "\n".join(lines)


def step_mcp(serial: bool) -> tuple[bool, str]:
    mcp_dir = REPO_ROOT / "docker" / "mcp"
    if not (mcp_dir / "node_modules").is_dir():
        return True, "[mcp] docker/mcp/node_modules が無いので飛ばします（npm ci で入る）"
    npm = "npm.cmd" if os.name == "nt" else "npm"
    check = run([npm, "run", "check"], cwd=mcp_dir)
    if check.returncode != 0:
        return False, output_of(check)
    # 型の検査だけでは、道具の応答の形が変わっても気づけない。手元の偽の API を相手に道具を呼ぶ試験も走らせる。
    test = run([npm, "test"], cwd=mcp_dir)
    return test.returncode == 0, output_of(check) + "\n" + output_of(test)


def main() -> int:
    parser = argparse.ArgumentParser(description="リポジトリのテストをまとめて走らせる。")
    parser.add_argument("--only", choices=STEPS, action="append", help="この段だけ走らせる（複数可）")
    parser.add_argument("--serial", action="store_true", help="段も pytest も 1 つずつ順番に走らせる")
    args = parser.parse_args()

    sys.stdout.reconfigure(encoding="utf-8")
    os.environ.setdefault("PYTHONUTF8", "1")
    os.environ["OPENSEARCH_URL"] = "http://127.0.0.1:9"
    steps = {"pytest": step_pytest, "lint": step_lint, "php": step_php, "mcp": step_mcp}
    names = args.only or list(STEPS)

    def timed(name: str) -> tuple[str, bool, str, float]:
        started = time.monotonic()
        ok, output = steps[name](args.serial)
        return name, ok, output, time.monotonic() - started

    failed = []
    with ThreadPoolExecutor(max_workers=1 if args.serial else len(names)) as pool:
        for future in as_completed([pool.submit(timed, name) for name in names]):
            name, ok, output, seconds = future.result()
            print(f"== {name}\n{output}\n== {name}: {'OK' if ok else 'FAILED'}（{seconds:.1f} 秒）", flush=True)
            if not ok:
                failed.append(name)
    if failed:
        print("失敗: " + ", ".join(failed))
        return 1
    print("すべて OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
