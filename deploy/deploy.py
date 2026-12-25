import json
import os
import subprocess
import sys
import argparse
import time
import tempfile
import atexit
import shlex
import re
import queue
import threading
from pathlib import Path

from scratch_tmp import CONTAINER_TMP_DIR, SCRATCH_TMP_DIR
from scraping_stack import (
    SCRAPING_COMPOSE_PROJECT,
    build_scraping_compose,
    scraper_image_source_hash,
)

# Web アプリ本体の deploy 手順をまとめたスクリプト。
# 共有データは remote 側に残しつつ、コードと設定だけを安全に更新する。

# Store temp key paths for cleanup
_temp_key_paths = []
_cleanup_registered = False
DEFAULT_SCRAPER_IMAGE_NAME = "miyabe-tools-scraper"
DEFAULT_GIJIROKU_LOOP_SECONDS = 86400
DEFAULT_REIKI_LOOP_SECONDS = 86400
DEFAULT_SCRAPER_FAIL_SLEEP_SECONDS = 900
WORKSPACE_ROOT = Path(__file__).resolve().parents[1]

def _current_windows_user_sid():
    result = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-Command",
            "[System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value",
        ],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    sid = result.stdout.strip()
    if not sid:
        raise RuntimeError("Could not determine current Windows user SID.")
    return sid


def _restrict_private_key_permissions(path):
    if os.name != 'nt':
        os.chmod(path, 0o600)
        return

    sid = _current_windows_user_sid()
    subprocess.run(
        [
            "icacls",
            path,
            "/inheritance:r",
            "/grant:r",
            f"*{sid}:F",
        ],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _register_temp_key_for_cleanup(temp_path):
    global _cleanup_registered
    _temp_key_paths.append(temp_path)
    if not _cleanup_registered:
        atexit.register(cleanup_temp_keys)
        _cleanup_registered = True


def _write_temp_ssh_key(key_bytes, *, source_label):
    fd, temp_path = tempfile.mkstemp(prefix='ssh_key_')
    os.close(fd)
    with open(temp_path, 'wb') as handle:
        handle.write(key_bytes)
    _restrict_private_key_permissions(temp_path)
    _register_temp_key_for_cleanup(temp_path)
    print(f"SSH key prepared from {source_label}: {temp_path}")
    return temp_path


def prepare_ssh_key(key_path):
    """Copy a local SSH key to a temp file with stable permissions."""
    with open(key_path, 'rb') as handle:
        key_bytes = handle.read()
    return _write_temp_ssh_key(key_bytes, source_label=key_path)


def wsl_mount_path_to_windows_path(path):
    """Convert /mnt/i/path used in WSL to I:\\path for Windows-side fallback reads."""
    match = re.match(r'^/mnt/([A-Za-z])/(.+)$', str(path).strip())
    if not match:
        return ''
    drive = match.group(1).upper()
    rest = match.group(2).replace('/', '\\')
    return f"{drive}:\\{rest}"


def read_windows_file_bytes_from_wsl(windows_path):
    """Read a Windows file from WSL even when the drive is not mounted under /mnt."""
    script = (
        "$path = [Console]::In.ReadToEnd();"
        "$bytes = [System.IO.File]::ReadAllBytes($path.Trim());"
        "[Console]::OpenStandardOutput().Write($bytes, 0, $bytes.Length)"
    )
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", script],
            input=windows_path.encode('utf-8'),
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=False,
        )
    except FileNotFoundError:
        print("Error: powershell.exe was not found; cannot read Windows SSH key from WSL.")
        sys.exit(1)
    except subprocess.CalledProcessError as e:
        stderr = e.stderr.decode('utf-8', errors='replace')
        print(f"Error reading SSH key from Windows path: {windows_path}")
        print(f"Stderr: {stderr}")
        sys.exit(1)

    return result.stdout


def prepare_ssh_key_from_wsl_path(wsl_key_path):
    """Read an SSH key via WSL and copy it to a local temp file."""
    if os.name != 'nt':
        try:
            return prepare_ssh_key(wsl_key_path)
        except OSError as e:
            windows_path = wsl_mount_path_to_windows_path(wsl_key_path)
            if not windows_path:
                raise
            print(f"WSL path is not directly readable ({e}); trying Windows path: {windows_path}")
            key_bytes = read_windows_file_bytes_from_wsl(windows_path)
            if not key_bytes:
                print(f"Error: SSH key at Windows path is empty: {windows_path}")
                sys.exit(1)
            return _write_temp_ssh_key(key_bytes, source_label=windows_path)

    windows_path = wsl_mount_path_to_windows_path(wsl_key_path)
    if windows_path and os.path.exists(windows_path):
        return prepare_ssh_key(windows_path)

    try:
        result = subprocess.run(
            ["wsl.exe", "sh", "-lc", f"cat {shlex.quote(wsl_key_path)}"],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except FileNotFoundError:
        print("Error: wsl.exe was not found, but deploy.json specifies wsl_key_path.")
        sys.exit(1)
    except subprocess.CalledProcessError as e:
        if windows_path:
            print(f"WSL key read failed; trying Windows path: {windows_path}")
            key_bytes = read_windows_file_bytes_from_wsl(windows_path)
            if key_bytes:
                return _write_temp_ssh_key(key_bytes, source_label=windows_path)
        stderr = e.stderr.decode('utf-8', errors='replace')
        print(f"Error reading SSH key from WSL path: {wsl_key_path}")
        print(f"Stderr: {stderr}")
        sys.exit(1)

    if not result.stdout:
        print(f"Error: SSH key at WSL path is empty: {wsl_key_path}")
        sys.exit(1)

    return _write_temp_ssh_key(result.stdout, source_label=wsl_key_path)


def prepare_ssh_key_from_config(config):
    """Resolve and stage the SSH key defined in deploy config."""
    wsl_key_path = str(config.get('wsl_key_path', '')).strip()
    key_path = str(config.get('key_path', '')).strip()

    if wsl_key_path:
        config['key_path'] = prepare_ssh_key_from_wsl_path(wsl_key_path)
        return config['key_path']

    if key_path:
        config['key_path'] = prepare_ssh_key(key_path)
        return config['key_path']

    print("Error: deploy config must contain either key_path or wsl_key_path")
    sys.exit(1)


def cleanup_temp_keys():
    """Remove temporary SSH key files."""
    while _temp_key_paths:
        temp_path = _temp_key_paths.pop()
        if os.path.exists(temp_path):
            os.remove(temp_path)
            print(f"Cleaned up temp SSH key: {temp_path}")

def load_config(config_path):
    with open(config_path, 'r') as f:
        return json.load(f)

def resolve_remote_dest_dir(path):
    remote_dir = str(path).strip()
    if not remote_dir:
        print("Error: dest_dir must not be empty")
        sys.exit(1)
    if remote_dir.startswith('/'):
        return remote_dir
    return f"~/{remote_dir.lstrip('~/')}"

def resolve_remote_shared_data_dir(config):
    shared_data_dir = str(config.get('shared_data_dir', '/mnt/big/miyabe-tools')).strip()
    if not shared_data_dir:
        print("Error: shared_data_dir must not be empty")
        sys.exit(1)
    if not shared_data_dir.startswith('/'):
        print("Error: shared_data_dir must be an absolute path on the remote host")
        sys.exit(1)
    return shared_data_dir

def run_command(cmd, capture_output=True, ignore_error=False):
    """Executes a shell command."""
    print(f"Running: {cmd}")
    try:
        if capture_output:
            result = subprocess.run(cmd, shell=True, check=not ignore_error, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            return result.stdout.strip()
        else:
            subprocess.run(cmd, shell=True, check=not ignore_error)
            return None
    except subprocess.CalledProcessError as e:
        if ignore_error:
            return None
        print(f"Error executing command: {cmd}")
        print(f"Stdout: {e.stdout}")
        print(f"Stderr: {e.stderr}")
        sys.exit(1)

def docker_login(registry, username, password):
    """Logs in to a Docker registry without echoing the password into process logs."""
    print(f"Running: docker login {registry} -u {username} --password-stdin")
    try:
        subprocess.run(
            ["docker", "login", registry, "-u", username, "--password-stdin"],
            input=str(password),
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
    except subprocess.CalledProcessError as e:
        print(f"Error logging in to Docker registry: {registry}")
        print(f"Stdout: {e.stdout}")
        print(f"Stderr: {e.stderr}")
        sys.exit(1)

def terminate_local_process(process: subprocess.Popen) -> None:
    try:
        process.terminate()
    except Exception:
        pass
    try:
        process.wait(timeout=5)
        return
    except Exception:
        pass
    try:
        process.kill()
    except Exception:
        pass
    try:
        process.wait(timeout=5)
    except Exception:
        pass


def ssh_exec(config, command, *, stream=False, timeout_seconds=None):
    """Executes a command on the remote server via SSH."""
    command_bytes = command.replace('\r\n', '\n').replace('\r', '\n').encode('utf-8')
    ssh_args = [
        "ssh",
        "-i",
        config['key_path'],
        "-p",
        str(config.get('port', 22)),
        "-o",
        "StrictHostKeyChecking=no",
        f"{config['user']}@{config['host']}",
        "sh",
        "-s",
    ]
    debug_cmd = " ".join(shlex.quote(part) for part in ssh_args)
    print(f"Running: {debug_cmd}")
    if stream:
        process = subprocess.Popen(
            ssh_args,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        assert process.stdin is not None
        process.stdin.write(command_bytes)
        process.stdin.close()
        output_queue = queue.Queue()

        def enqueue_output() -> None:
            assert process.stdout is not None
            for line in process.stdout:
                output_queue.put(line)
            output_queue.put(None)

        reader = threading.Thread(target=enqueue_output, daemon=True)
        reader.start()
        deadline = time.monotonic() + timeout_seconds if timeout_seconds is not None else None
        try:
            while True:
                if deadline is not None and time.monotonic() > deadline:
                    terminate_local_process(process)
                    print(f"Error executing remote command via SSH: timed out after {timeout_seconds}s")
                    print(f"Remote script:\n{command}")
                    sys.exit(124)
                try:
                    line = output_queue.get(timeout=1)
                except queue.Empty:
                    if process.poll() is not None and output_queue.empty():
                        break
                    continue
                if line is None:
                    break
                print(line.decode('utf-8', errors='replace'), end="")
            returncode = process.wait(timeout=5)
        except KeyboardInterrupt:
            terminate_local_process(process)
            print("Interrupted; local SSH process was terminated.")
            raise
        if returncode != 0:
            print(f"Error executing remote command via SSH: {debug_cmd}")
            print(f"Remote script:\n{command}")
            sys.exit(returncode)
        return ""

    try:
        result = subprocess.run(
            ssh_args,
            input=command_bytes,
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout_seconds,
        )
        return result.stdout.decode('utf-8', errors='replace').strip()
    except subprocess.TimeoutExpired:
        print(f"Error executing remote command via SSH: timed out after {timeout_seconds}s")
        print(f"Remote script:\n{command}")
        sys.exit(124)
    except subprocess.CalledProcessError as e:
        print(f"Error executing remote command via SSH: {debug_cmd}")
        print(f"Remote script:\n{command}")
        print(f"Stdout: {e.stdout.decode('utf-8', errors='replace') if isinstance(e.stdout, bytes) else e.stdout}")
        print(f"Stderr: {e.stderr.decode('utf-8', errors='replace') if isinstance(e.stderr, bytes) else e.stderr}")
        sys.exit(1)

def ssh_exec_sensitive(config, command, *, timeout_seconds=None):
    """Executes a sensitive remote shell script without printing its body on failure."""
    command_bytes = command.replace('\r\n', '\n').replace('\r', '\n').encode('utf-8')
    ssh_args = [
        "ssh",
        "-i",
        config['key_path'],
        "-p",
        str(config.get('port', 22)),
        "-o",
        "StrictHostKeyChecking=no",
        f"{config['user']}@{config['host']}",
        "sh",
        "-s",
    ]
    debug_cmd = " ".join(shlex.quote(part) for part in ssh_args)
    print(f"Running: {debug_cmd} [sensitive script redacted]")
    try:
        result = subprocess.run(
            ssh_args,
            input=command_bytes,
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout_seconds,
        )
        return result.stdout.decode('utf-8', errors='replace').strip()
    except subprocess.TimeoutExpired:
        print(f"Error executing sensitive remote command via SSH: timed out after {timeout_seconds}s")
        sys.exit(124)
    except subprocess.CalledProcessError as e:
        print(f"Error executing sensitive remote command via SSH: {debug_cmd}")
        print(f"Stdout: {e.stdout.decode('utf-8', errors='replace') if isinstance(e.stdout, bytes) else e.stdout}")
        print(f"Stderr: {e.stderr.decode('utf-8', errors='replace') if isinstance(e.stderr, bytes) else e.stderr}")
        sys.exit(1)

def ssh_copy_content(config, content, remote_path):
    """Copies string content to a remote file via SSH."""
    ssh_base = f"ssh -i {config['key_path']} -p {config.get('port', 22)} -o StrictHostKeyChecking=no {config['user']}@{config['host']}"
    full_cmd = f"{ssh_base} \"cat > {remote_path}\""
    
    try:
        process = subprocess.Popen(full_cmd, shell=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        stdout, stderr = process.communicate(input=content)
        
        if process.returncode != 0:
            print(f"Error copying content to {remote_path}")
            print(f"Stderr: {stderr}")
            sys.exit(1)
    except Exception as e:
        print(f"Error in ssh_copy_content: {e}")
        sys.exit(1)


def remote_scraping_compose_cmd(dest_dir: str, compose_args: str) -> str:
    """Builds a docker compose command for the scraper stack with its own project name."""
    # Web と scraper が同じ compose project だと、scraper 側の --remove-orphans が web/php を巻き込む。
    return (
        f"cd {dest_dir} && "
        f"docker compose -p {SCRAPING_COMPOSE_PROJECT} -f docker-compose.scraping.yml {compose_args}"
    )


def remote_scraper_cleanup_cmd(scraper_image_name: str = DEFAULT_SCRAPER_IMAGE_NAME) -> str:
    """Builds a shell snippet that removes stray standalone scraper containers."""
    # 旧 deploy や手動調査で `docker run miyabe-tools-scraper ...` を残すと、
    # その単発コンテナが scrape_state.json を上書きして live progress を壊す。
    # さらに host 側に残った legacy wrapper / 直実行プロセスも random 名 container を増やすので、先に止める。
    return f"""
pkill -f 'tools/gijiroku/scrape_all_minutes.py' >/dev/null 2>&1 || true
pkill -f 'tools/reiki/scrape_all_reiki.py' >/dev/null 2>&1 || true
docker ps -a --filter ancestor={shlex.quote(scraper_image_name)} --format '{{{{.Names}}}}' | while IFS= read -r name; do
  case "$name" in
    {SCRAPING_COMPOSE_PROJECT}-*) ;;
    miyabe-tools-scraper-gijiroku-1|miyabe-tools-scraper-reiki-1) docker rm -f "$name" >/dev/null 2>&1 || true ;;
    "") ;;
    *) docker rm -f "$name" >/dev/null 2>&1 || true ;;
  esac
done
""".strip()


def remote_stop_scraping_stack_cmd(scraper_image_name: str = DEFAULT_SCRAPER_IMAGE_NAME) -> str:
    """Builds a shell snippet that stops managed scraper processes and containers."""
    return f"""
if [ -f docker-compose.scraping.yml ]; then
  docker compose -p {SCRAPING_COMPOSE_PROJECT} -f docker-compose.scraping.yml stop scraper-beat scraper-gijiroku scraper-reiki scraper-redis >/dev/null 2>&1 || true
  docker compose -p {SCRAPING_COMPOSE_PROJECT} -f docker-compose.scraping.yml stop scraper-gijiroku-index scraper-reiki-index scraper-news >/dev/null 2>&1 || true
  docker compose -p {SCRAPING_COMPOSE_PROJECT} -f docker-compose.scraping.yml rm -f scraper-beat scraper-gijiroku scraper-reiki scraper-redis >/dev/null 2>&1 || true
  docker compose -p {SCRAPING_COMPOSE_PROJECT} -f docker-compose.scraping.yml rm -f scraper-gijiroku-index scraper-reiki-index scraper-news >/dev/null 2>&1 || true
fi
{remote_scraper_cleanup_cmd(scraper_image_name)}
""".strip()


def remote_user_ids(config: dict) -> tuple[str, str]:
    uid = ssh_exec(config, "id -u").strip()
    gid = ssh_exec(config, "id -g").strip()
    if uid == "" or gid == "":
        raise RuntimeError("Could not determine remote uid/gid.")
    return uid, gid


def remote_has_nvidia_runtime(config: dict) -> bool:
    """サーバーの Docker が GPU を容器へ渡せるか（NVIDIA Container Toolkit が入っているか）。

    入っていないサーバーで GPU を求めると容器が起きないので、あるときだけ渡す。
    """
    output = ssh_exec(config, "docker info --format '{{json .Runtimes}}' 2>/dev/null || true")
    return '"nvidia"' in output


def ensure_remote_scraping_compose(
    config,
    dest_dir: str,
    shared_data_dir: str,
    scraper_image_name: str = DEFAULT_SCRAPER_IMAGE_NAME,
    *,
    gijiroku_loop_seconds: int = DEFAULT_GIJIROKU_LOOP_SECONDS,
    reiki_loop_seconds: int = DEFAULT_REIKI_LOOP_SECONDS,
    fail_sleep_seconds: int = DEFAULT_SCRAPER_FAIL_SLEEP_SECONDS,
):
    uid, gid = remote_user_ids(config)
    ocr_gpu = remote_has_nvidia_runtime(config)
    print(f"OCR の GPU: {'使う' if ocr_gpu else '使わない（サーバーの Docker に nvidia の runtime が無い）'}")
    compose_text = build_scraping_compose(
        image_name=scraper_image_name,
        shared_data_dir=shared_data_dir,
        uid=uid,
        gid=gid,
        gijiroku_loop_seconds=gijiroku_loop_seconds,
        reiki_loop_seconds=reiki_loop_seconds,
        fail_sleep_seconds=fail_sleep_seconds,
        ocr_gpu=ocr_gpu,
    )
    ssh_copy_content(config, compose_text + "\n", f"{dest_dir}/docker-compose.scraping.yml")


def remote_scraper_image_stamp_path(dest_dir: str) -> str:
    return f"{dest_dir}/work/celery/scraper-image.sha256"


def remote_file_text(config, remote_path: str) -> str:
    quoted = shlex.quote(remote_path)
    return ssh_exec(config, f"if [ -f {quoted} ]; then cat {quoted}; fi")


def ensure_scraper_image(config, dest_dir: str, image_name: str = DEFAULT_SCRAPER_IMAGE_NAME) -> None:
    expected_hash = scraper_image_source_hash(WORKSPACE_ROOT)
    stamp_path = remote_scraper_image_stamp_path(dest_dir)
    image_present = ssh_exec(
        config,
        f"docker image inspect {image_name} >/dev/null 2>&1 && echo present || echo missing",
    ).strip()
    current_hash = remote_file_text(config, stamp_path).strip()
    if image_present == "present" and current_hash == expected_hash:
        return
    print(f"=== Building scraper image ({image_name}) ===")
    ssh_exec(config, f"cd {dest_dir} && SCRAPER_IMAGE_NAME={image_name} sh ./docker/scraper/build_image.sh")
    ssh_exec(config, f"mkdir -p {dest_dir}/work/celery")
    ssh_copy_content(config, expected_hash + "\n", stamp_path)


def verify_scraping_services_running(config, dest_dir: str) -> str:
    verify_cmd = f"""
set -eu
cd {dest_dir}
running="$(docker compose -p {SCRAPING_COMPOSE_PROJECT} -f docker-compose.scraping.yml ps --status running --services)"
printf '%s\n' "$running"
echo "$running" | grep -qx 'scraper-redis'
echo "$running" | grep -qx 'scraper-gijiroku'
echo "$running" | grep -qx 'scraper-reiki'
echo "$running" | grep -qx 'scraper-gijiroku-index'
echo "$running" | grep -qx 'scraper-reiki-index'
echo "$running" | grep -qx 'scraper-news'
echo "$running" | grep -qx 'scraper-beat'
"""
    return ssh_exec(config, verify_cmd)


def enqueue_scraping_cycles(config, dest_dir: str) -> str:
    """Enqueues one immediate scraping cycle for both scraper queues."""
    # The periodic dispatchers intentionally skip work until the normal interval
    # passes after the latest status timestamp. A manual --restart-scraping is an
    # operator action, so it should bypass that due guard and restart work now.
    enqueue_cmd = f"""
set -eu
cd {dest_dir}
docker compose -p {SCRAPING_COMPOSE_PROJECT} -f docker-compose.scraping.yml exec -T scraper-gijiroku sh -lc 'cd /workspace && PYTHONPATH=/workspace python3 deploy/scraper_runtime/celery/enqueue.py gijiroku-cycle'
docker compose -p {SCRAPING_COMPOSE_PROJECT} -f docker-compose.scraping.yml exec -T scraper-reiki sh -lc 'cd /workspace && PYTHONPATH=/workspace python3 deploy/scraper_runtime/celery/enqueue.py reiki-cycle'
"""
    return ssh_exec(config, enqueue_cmd)

def reconcile_scraping_metadata(
    config,
    dest_dir: str,
    shared_data_dir: str,
    *,
    timeout_seconds: int = 1800,
) -> str:
    """Rebuilds task snapshots from files before a manual scraper restart."""
    # Restarting the scheduler is an operator boundary. Reconcile the compact
    # management metadata with the on-disk source files before new work starts,
    # otherwise dashboard counters can remain pinned to stale homepage caches.
    reconcile_cmd = f"""
set -eu
cd {dest_dir}
rm -f data/background_tasks/home_api_payload.json data/background_tasks/home_task_status_payload.json data/background_tasks/municipality_catalog_cache.json data/background_tasks/search_indexed_slug_cache.json data/background_tasks/home_api_filtered_v2_*.json data/background_tasks/home_api_filtered_v3_*.json
reconcile_container="{SCRAPING_COMPOSE_PROJECT}-metadata-reconcile"
docker rm -f "$reconcile_container" >/dev/null 2>&1 || true
cleanup_reconcile() {{
  docker rm -f "$reconcile_container" >/dev/null 2>&1 || true
}}
trap cleanup_reconcile INT TERM HUP EXIT
docker compose -p {SCRAPING_COMPOSE_PROJECT} -f docker-compose.scraping.yml run --name "$reconcile_container" --rm -T --no-deps --entrypoint sh -v {shared_data_dir}/reiki:/workspace/data/reiki -v {shared_data_dir}/work/reiki:/workspace/work/reiki scraper-gijiroku -lc 'cd /workspace && if command -v timeout >/dev/null 2>&1; then PYTHONPATH=/workspace timeout -k 30s {max(60, int(timeout_seconds))}s python3 tools/tasks/backfill.py --force-running --workspace-root /workspace --data-root /workspace/data --work-root /workspace/work; else PYTHONPATH=/workspace python3 tools/tasks/backfill.py --force-running --workspace-root /workspace --data-root /workspace/data --work-root /workspace/work; fi'
trap - INT TERM HUP EXIT
cleanup_reconcile
"""
    return ssh_exec(config, reconcile_cmd, stream=True, timeout_seconds=max(120, int(timeout_seconds) + 60))

def ensure_remote_shared_data_permissions(config, shared_data_dir, *, recursive=True):
    """Ensures shared non-boards directories support app writes.

    `recursive=False` は一番上の置き場だけを整える。共有データ全体をたどる find は
    HDD 上で 10 分を超える（2026-10-08 に本番で測った）ので、full deploy では
    正規化の前は一番上だけ、正規化のあとに 1 回だけ全体を整える。
    """
    web_group = str(config.get('web_group', 'www-data')).strip() or 'www-data'
    top_cmd = f"""
mkdir -p {shared_data_dir}
mkdir -p {shared_data_dir}/reiki {shared_data_dir}/gijiroku {shared_data_dir}/work {shared_data_dir}/work/gijiroku {shared_data_dir}/work/reiki {shared_data_dir}/work/celery {shared_data_dir}/news {shared_data_dir}/work/news {shared_data_dir}/gyosei {shared_data_dir}/hyoka
chgrp {web_group} {shared_data_dir}
chgrp {web_group} {shared_data_dir}/reiki {shared_data_dir}/gijiroku {shared_data_dir}/work {shared_data_dir}/work/gijiroku {shared_data_dir}/work/reiki {shared_data_dir}/work/celery {shared_data_dir}/news {shared_data_dir}/work/news {shared_data_dir}/gyosei {shared_data_dir}/hyoka
chmod 2775 {shared_data_dir}
chmod 2775 {shared_data_dir}/reiki {shared_data_dir}/gijiroku {shared_data_dir}/work {shared_data_dir}/work/gijiroku {shared_data_dir}/work/reiki {shared_data_dir}/work/celery {shared_data_dir}/news {shared_data_dir}/work/news {shared_data_dir}/gyosei {shared_data_dir}/hyoka
"""
    if not recursive:
        ssh_exec(config, top_cmd)
        return
    permission_cmd = top_cmd + f"""if [ -d {shared_data_dir}/reiki ]; then find {shared_data_dir}/reiki -type d -exec chgrp {web_group} {{}} + -exec chmod 2775 {{}} +; fi
if [ -d {shared_data_dir}/gijiroku ]; then find {shared_data_dir}/gijiroku -type d -exec chgrp {web_group} {{}} + -exec chmod 2775 {{}} +; fi
if [ -d {shared_data_dir}/news ]; then find {shared_data_dir}/news -type d -exec chgrp {web_group} {{}} + -exec chmod 2775 {{}} +; fi
if [ -d {shared_data_dir}/work ]; then find {shared_data_dir}/work -type d -exec chgrp {web_group} {{}} + -exec chmod 2775 {{}} +; fi
if [ -d {shared_data_dir}/reiki ]; then find {shared_data_dir}/reiki -type f -name '*.sqlite' -exec chgrp {web_group} {{}} + -exec chmod 664 {{}} +; fi
if [ -d {shared_data_dir}/gijiroku ]; then find {shared_data_dir}/gijiroku -type f -name '*.sqlite' -exec chgrp {web_group} {{}} + -exec chmod 664 {{}} +; fi
# 走査記録や進捗は公開画面の PHP（www-data）が読む。読めないと「記録が無い」
# として扱われ、取り切れているのに未判定のまま固定される。tempfile.mkstemp が
# 0600 で作った取りこぼしをここで戻す。書き込みは取得側だけなので読みだけ足す。
if [ -d {shared_data_dir}/work ]; then find {shared_data_dir}/work -type f ! -perm -g+r -exec chmod g+r,o+r {{}} +; fi
"""
    ssh_exec(config, permission_cmd)

def ensure_remote_gikai_live_data_permissions(config, gikai_live_data_dir):
    """Prepare the recorder directory even when shared-data maintenance is skipped."""
    web_group = str(config.get('web_group', 'www-data')).strip() or 'www-data'
    ssh_exec(config, f"""
mkdir -p {gikai_live_data_dir}
chgrp {web_group} {gikai_live_data_dir}
chmod 2775 {gikai_live_data_dir}
""")


def ensure_remote_service_data_permissions(config, dest_dir):
    """Ensures service-local poster-board data remains writable."""
    web_group = str(config.get('web_group', 'www-data')).strip() or 'www-data'
    permission_cmd = f"""
mkdir -p {dest_dir}/data {dest_dir}/data/boards
chgrp {web_group} {dest_dir}/data {dest_dir}/data/boards
chmod 2775 {dest_dir}/data {dest_dir}/data/boards
if [ -d {dest_dir}/data/boards ]; then find {dest_dir}/data/boards -path {dest_dir}/data/boards/records -prune -o -type d -exec chgrp {web_group} {{}} + -exec chmod 2775 {{}} +; fi
if [ -f {dest_dir}/data/boards/users.sqlite ]; then chgrp {web_group} {dest_dir}/data/boards/users.sqlite && chmod 664 {dest_dir}/data/boards/users.sqlite; fi
if [ -f {dest_dir}/data/config.json ]; then chgrp {web_group} {dest_dir}/data/config.json && chmod 664 {dest_dir}/data/config.json; fi
# 署名マップの名簿（私人の個人情報）とグループ（メンバーの名前と招待）と、掲示場のグループの記録と、議会中継の新着通知の購読と鍵と、
# スマホでパソコンにログインするときの使い捨ての番号（data/login）。
# 同期せずサーバーにだけ置き、ほかの人には読ませない。
for d in canvass groups boards/records alerts login; do
  mkdir -p {dest_dir}/data/$d
  chgrp {web_group} {dest_dir}/data/$d
  chmod 2770 {dest_dir}/data/$d
  find {dest_dir}/data/$d -mindepth 1 -type d -exec chgrp {web_group} {{}} + -exec chmod 2770 {{}} + 2>/dev/null || true
  find {dest_dir}/data/$d -type f -exec chgrp {web_group} {{}} + -exec chmod 660 {{}} + 2>/dev/null || true
done
"""
    ssh_exec(config, permission_cmd)

def normalize_remote_municipality_storage(config, dest_dir, shared_data_dir):
    """Normalizes remote municipality storage names and rebuilds task snapshots."""
    # 旧 slug の残骸があると一覧表示や task 集計がぶれるので、deploy 時に一度揃える。
    # /workspace/data 配下には boards と、shared volume が重なった reiki/gijiroku の両方が見える。
    print("=== Normalizing Remote Municipality Storage ===")
    normalization_cmd = f"""
set -eu
echo '[deploy] prepare municipality storage'
mkdir -p {dest_dir}/tools {dest_dir}/data/background_tasks {dest_dir}/data/municipalities {shared_data_dir}/reiki {shared_data_dir}/gijiroku {shared_data_dir}/work {shared_data_dir}/work/gijiroku {shared_data_dir}/work/reiki {shared_data_dir}/work/celery {shared_data_dir}/news {shared_data_dir}/work/news
if [ -f {dest_dir}/docker-compose.scraping.yml ]; then
  cd {dest_dir}
  # 正規化のために全部の worker を止めると、福岡県のような長い取得（25 時間）も殺す。
  # 先に止めずに下見し、動かすものが無ければ止めない（2026-10-08 の本番は 0 件だった）。
  plan="$(docker compose -p {SCRAPING_COMPOSE_PROJECT} -f docker-compose.scraping.yml run --rm -T --no-deps -v {shared_data_dir}/reiki:/workspace/data/reiki --entrypoint sh scraper-gijiroku -lc 'python3 /workspace/tools/normalize_municipality_storage.py --dry-run --workspace-root /workspace --data-root /workspace/data --work-root /workspace/work --background-task-dir /workspace/data/background_tasks' 2>/dev/null | tail -n 1 || true)"
  echo "[deploy] normalization plan: $plan"
  case "$plan" in
    *"directory_moves=0 task_files=0"*)
      echo '[deploy] nothing to normalize; keep scraper workers running'
      exit 0
      ;;
  esac
  running_scrapers="$(docker compose -p {SCRAPING_COMPOSE_PROJECT} -f docker-compose.scraping.yml ps --status running --services | grep -E '^(scraper-gijiroku|scraper-reiki|scraper-gijiroku-index|scraper-reiki-index|scraper-news|scraper-beat)$' || true)"
  restore_scrapers() {{
    if [ -n "$running_scrapers" ]; then
      echo '[deploy] restore scraper workers after normalization'
      docker compose -p {SCRAPING_COMPOSE_PROJECT} -f docker-compose.scraping.yml up -d $running_scrapers >/dev/null 2>&1 || true
    fi
  }}
  trap restore_scrapers EXIT
  echo '[deploy] stop scraper workers for normalization'
  cd {dest_dir}
  if [ -n "$running_scrapers" ]; then
    docker compose -p {SCRAPING_COMPOSE_PROJECT} -f docker-compose.scraping.yml stop $running_scrapers >/dev/null 2>&1 || true
  fi
  echo '[deploy] run municipality normalization container'
  docker compose -p {SCRAPING_COMPOSE_PROJECT} -f docker-compose.scraping.yml run --rm -T --no-deps -v {shared_data_dir}/reiki:/workspace/data/reiki --entrypoint sh scraper-gijiroku -lc '
set -eu
python3 /workspace/tools/normalize_municipality_storage.py --workspace-root /workspace --data-root /workspace/data --work-root /workspace/work --background-task-dir /workspace/data/background_tasks
python3 /workspace/tools/tasks/backfill.py --force-running --workspace-root /workspace --data-root /workspace/data --work-root /workspace/work
'
  trap - EXIT
  restore_scrapers
else
  printf '%s\n' 'SKIP: remote municipality normalization requires docker-compose.scraping.yml'
fi
"""
    output = ssh_exec(config, normalization_cmd, stream=True)
    if output:
        print(output)

def restart_scraping_services_if_present(
    config,
    dest_dir,
    shared_data_dir,
    scraper_image_name=DEFAULT_SCRAPER_IMAGE_NAME,
    *,
    reconcile_timeout_seconds: int = 1800,
):
    """Ensures the scraper stack exists and restarts it."""
    # deploy 単体でもスクレイパを確実に再開できるよう、compose と image をここで self-heal する。
    ensure_remote_scraping_compose(config, dest_dir, shared_data_dir, scraper_image_name)
    ensure_scraper_image(config, dest_dir, scraper_image_name)
    prepare_cmd = f"""
set -eu
cd {dest_dir}
{remote_stop_scraping_stack_cmd(scraper_image_name)}
{remote_scraping_compose_cmd(dest_dir, 'up -d scraper-redis')}
"""
    prepare_output = ssh_exec(config, prepare_cmd)
    reconcile_output = reconcile_scraping_metadata(
        config,
        dest_dir,
        shared_data_dir,
        timeout_seconds=reconcile_timeout_seconds,
    )
    restart_cmd = f"""
set -eu
{remote_scraping_compose_cmd(dest_dir, 'up -d --force-recreate --remove-orphans scraper-redis scraper-gijiroku scraper-reiki scraper-gijiroku-index scraper-reiki-index scraper-news scraper-beat')}
"""
    restart_output = ssh_exec(config, restart_cmd)
    verify_output = verify_scraping_services_running(config, dest_dir)
    enqueue_output = enqueue_scraping_cycles(config, dest_dir)
    return "\n".join(part for part in (prepare_output, reconcile_output, restart_output, verify_output, enqueue_output) if part)

# 全自治体分の payload を一度に組み立てるため、PHP 既定の 128M では足りない。
PREWARM_MEMORY_LIMIT = "1024M"


def prewarm_runtime_caches(config, dest_dir, *, timeout_seconds: int = 180):
    """Builds homepage / cross-search caches inside the php container after deploy."""
    prewarm_cmd = f"""
cd {dest_dir}
echo '[deploy] runtime cache prewarm starting'
if command -v timeout >/dev/null 2>&1; then
  prewarm_pid=
  cleanup_prewarm() {{
    if [ -n "$prewarm_pid" ] && kill -0 "$prewarm_pid" >/dev/null 2>&1; then
      kill "$prewarm_pid" >/dev/null 2>&1 || true
    fi
  }}
  trap cleanup_prewarm INT TERM HUP EXIT
  timeout -k 30s {max(1, int(timeout_seconds))}s docker compose exec -T -u www-data php php -d memory_limit={PREWARM_MEMORY_LIMIT} /var/www/lib/prewarm_runtime_caches.php &
  prewarm_pid=$!
  while kill -0 "$prewarm_pid" >/dev/null 2>&1; do
    sleep 30
    if kill -0 "$prewarm_pid" >/dev/null 2>&1; then
      date '+[deploy] runtime cache prewarm still running at %F %T %z'
    fi
  done
  wait "$prewarm_pid" || status=$?
  trap - INT TERM HUP EXIT
  if [ "${{status:-0}}" -eq 124 ]; then
    echo '[deploy] WARN: runtime cache prewarm timed out; continuing deployment'
    exit 0
  fi
  exit "${{status:-0}}"
fi
docker compose exec -T -u www-data php php -d memory_limit={PREWARM_MEMORY_LIMIT} /var/www/lib/prewarm_runtime_caches.php
"""
    return ssh_exec(config, prewarm_cmd, stream=True, timeout_seconds=max(30, int(timeout_seconds) + 90))

def sync_single_file(config, ssh_base, local_path, remote_path, dry_run=False, required=True, ignore_existing_remote=False):
    """Syncs a single file to the remote server using rsync."""
    if not os.path.exists(local_path):
        if required:
            print(f"Error: required file not found: {local_path}")
            sys.exit(1)
        print(f"Skipping {local_path} (not found locally)")
        return

    print(f"Syncing {local_path}...")
    dry_flag = " --dry-run" if dry_run else ""
    ignore_flag = " --ignore-existing" if ignore_existing_remote else ""
    rsync_cmd = (
        f"rsync -avz --chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r{ignore_flag}{dry_flag} "
        f"-e \"{ssh_base}\" {local_path} {config['user']}@{config['host']}:{remote_path}"
    )
    run_command(rsync_cmd, capture_output=False)

def sync_files(config, dest_dir, shared_data_dir, dry_run=False):
    """Syncs app/runtime files to remote, but leaves scraped shared data in place."""
    print("=== Syncing Code and Config Files ===")
    
    # Ensure remote directories exist
    ssh_exec(
        config,
        f"mkdir -p {dest_dir}/app {dest_dir}/lib {dest_dir}/domains {dest_dir}/nginx {dest_dir}/docker/php {dest_dir}/deploy/scraper_runtime {dest_dir}/tools {dest_dir}/data {dest_dir}/data/boards {dest_dir}/data/background_tasks {dest_dir}/data/municipalities {dest_dir}/work {dest_dir}/work/celery {shared_data_dir} {shared_data_dir}/reiki {shared_data_dir}/gijiroku {shared_data_dir}/work {shared_data_dir}/work/gijiroku {shared_data_dir}/work/reiki {shared_data_dir}/work/celery {shared_data_dir}/news {shared_data_dir}/work/news"
    )

    # Use rsync for better handling of large number of files
    # Note: rsync over ssh is more reliable for large directories
    rsync_key_path = str(config['key_path']).replace('\\', '/')
    if os.name == 'nt' and len(rsync_key_path) >= 3 and rsync_key_path[1:3] == ':/':
        rsync_key_path = f"/cygdrive/{rsync_key_path[0].lower()}/{rsync_key_path[3:]}"
    ssh_binary = "/usr/bin/ssh" if os.name == "nt" else "ssh"
    ssh_base = f"{ssh_binary} -i {rsync_key_path} -p {config.get('port', 22)} -o StrictHostKeyChecking=no"

    if not dry_run:
        # __pycache__ は転送対象外だが、残っていると空になった旧ディレクトリを
        # rsync --delete が消し切れないため、コード同期前に remote 側だけ掃除する。
        ssh_exec(
            config,
            f"find {dest_dir}/tools {dest_dir}/domains {dest_dir}/deploy/scraper_runtime -type d -name __pycache__ -prune -exec rm -rf {{}} + 2>/dev/null || true",
        )
    
    # Sync each directory separately for better error handling and progress tracking.
    # Scraped gijiroku/reiki data lives in shared_data_dir and is populated on the remote host,
    # so deploy must not mirror local development copies into those directories.
    # We still sync tools and municipality metadata so the remote host can normalize
    # existing shared data and rebuild task snapshots against the current slug rules.
    dirs_to_sync = [
        ("app/", f"{dest_dir}/app/"),
        ("lib/", f"{dest_dir}/lib/"),
        ("domains/", f"{dest_dir}/domains/"),
        ("nginx/", f"{dest_dir}/nginx/"),
        ("docker/", f"{dest_dir}/docker/"),
        ("deploy/scraper_runtime/", f"{dest_dir}/deploy/scraper_runtime/"),
        ("tools/", f"{dest_dir}/tools/"),
        ("data/municipalities/", f"{dest_dir}/data/municipalities/"),
        ("data/boards/", f"{dest_dir}/data/boards/"),
    ]
    
    # Rsync filters per sync directory.
    # - "protect:<pattern>": protect from --delete on remote
    # - "exclude:<pattern>": never transfer, never delete
    rsync_filters = {
        "docker/": [
            "exclude:mcp/node_modules/",
            "exclude:mcp/dist/",
        ],
        "data/boards/": [
            "exclude:tasks.sqlite*",      # server-created: task progress and SQLite sidecars
            "exclude:users.sqlite*",      # server-created: shared LINE users and SQLite sidecars
            "exclude:boards.sqlite*",     # managed separately; never overwrite remote edits or sidecars
            "exclude:/records/",          # server-created: group records (doc/groups.md 2.5). --delete must never remove them
        ],
    }
    rsync_delete_excluded = {
        "docker/": True,
    }

    # Sync root data files separately (rsync only handles directories above)
    sync_single_file(config, ssh_base, "data/config.json", f"{dest_dir}/data/config.json", dry_run=dry_run, required=True)
    sync_single_file(config, ssh_base, ".dockerignore", f"{dest_dir}/.dockerignore", dry_run=dry_run, required=False)
    for local_path, remote_path in dirs_to_sync:
        print(f"Syncing {local_path}...")
        # -a: archive mode (preserves permissions, times, etc.)
        # -v: verbose
        # -z: compress during transfer
        # --delete: remove files on remote that don't exist locally
        filter_opts = " --exclude='__pycache__/' --exclude='*.pyc' --exclude='*.pyo' --exclude='*.tmp'"
        for rule in rsync_filters.get(local_path, []):
            kind, pattern = rule.split(":", 1)
            if kind == "protect":
                # Protect from --delete, but still transfer if exists locally
                filter_opts += f" --filter='P {pattern}'"
            elif kind == "exclude":
                # Never transfer, never delete (dev-only files)
                filter_opts += f" --exclude='{pattern}'"
        dry_flag = " --dry-run" if dry_run else ""
        delete_excluded_flag = " --delete-excluded" if rsync_delete_excluded.get(local_path, False) else ""
        rsync_cmd = (
            f"rsync -avz --delete{delete_excluded_flag} --chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r{dry_flag}{filter_opts} "
            f"-e \"{ssh_base}\" {local_path} {config['user']}@{config['host']}:{remote_path}"
        )
        run_command(rsync_cmd, capture_output=False)
    
    print("Sync complete.")


def main():
    parser = argparse.ArgumentParser(description='Deploy script.')
    parser.add_argument('config_file', help='Path to configuration JSON file')
    parser.add_argument('--full', action='store_true', help='Perform full deployment including Docker build and push. Default is code-only sync.')
    parser.add_argument('--nginx-only', action='store_true', help='Build, push, and deploy only the nginx web image without syncing application or data files.')
    parser.add_argument('--dry-run', action='store_true', help='Show what would be synced without actually transferring files.')
    parser.add_argument(
        '--skip-normalize',
        action='store_true',
        help='Skip remote municipality storage normalization; useful for code-only scraper restarts.',
    )
    parser.add_argument(
        '--with-normalize',
        action='store_true',
        help='Run remote municipality storage normalization during a code-only deploy. Full deploys still run it by default.',
    )
    parser.add_argument(
        '--skip-data-maintenance',
        action='store_true',
        help='Skip remote shared-data permission and migration passes for fast code-only deploys.',
    )
    parser.add_argument(
        '--with-data-maintenance',
        action='store_true',
        help='Run remote shared-data permission and migration passes during a code-only deploy. Full deploys still run them by default.',
    )
    parser.add_argument(
        '--restart-scraping',
        action='store_true',
        help='Restart remote scraping workers and enqueue one immediate cycle after deployment. Disabled by default to avoid unintended load.',
    )
    parser.add_argument(
        '--restart-scraping-only',
        action='store_true',
        help='Only reconcile metadata, restart scraping workers, and enqueue one immediate cycle. Skip code sync, web restart, and prewarm.',
    )
    parser.add_argument(
        '--stop-scraping-only',
        action='store_true',
        help='Only stop remote scraping workers, remove the scraper Redis queue, and clean legacy scraper processes. Skip code sync and web restart.',
    )
    parser.add_argument(
        '--skip-prewarm',
        action='store_true',
        help='Skip runtime cache prewarm after web deployment.',
    )
    parser.add_argument(
        '--with-prewarm',
        action='store_true',
        help='Run runtime cache prewarm during a code-only deploy. Full deploys still run it by default.',
    )
    parser.add_argument(
        '--prewarm-timeout-seconds',
        type=int,
        default=180,
        help='Maximum seconds for runtime cache prewarm before continuing. Default: 180.',
    )
    parser.add_argument(
        '--reconcile-timeout-seconds',
        type=int,
        default=1800,
        help='Maximum seconds for restart-scraping metadata reconciliation. Default: 1800.',
    )
    
    args = parser.parse_args()

    if args.full and args.nginx_only:
        parser.error('--full and --nginx-only cannot be used together')
    if args.skip_normalize and args.with_normalize:
        parser.error('--skip-normalize and --with-normalize cannot be used together')
    if args.skip_data_maintenance and args.with_data_maintenance:
        parser.error('--skip-data-maintenance and --with-data-maintenance cannot be used together')
    if args.skip_prewarm and args.with_prewarm:
        parser.error('--skip-prewarm and --with-prewarm cannot be used together')

    if not args.full:
        args.skip_normalize = args.skip_normalize or not args.with_normalize
        args.skip_data_maintenance = args.skip_data_maintenance or not args.with_data_maintenance
        args.skip_prewarm = args.skip_prewarm or not args.with_prewarm

    config = load_config(args.config_file)
    
    # Prepare SSH key (copy to temp with restrictive permissions).
    prepare_ssh_key_from_config(config)
    
    registry = config['registry_domain']
    # Image names
    img_web = f"{registry}/miyabe-tools-web:latest"
    img_php = f"{registry}/miyabe-tools-php:latest"

    dest_dir = resolve_remote_dest_dir(config['dest_dir'])
    shared_data_dir = resolve_remote_shared_data_dir(config)

    if args.nginx_only:
        print("=== Docker Login ===")
        docker_login(registry, config['registry_user'], config['registry_pass'])

        print("=== Build & Push nginx Web Image ===")
        run_command(f"docker build --pull -t {img_web} -f docker/nginx/Dockerfile .", capture_output=False)
        run_command(f"docker push {img_web}", capture_output=False)

        print("=== Deploy nginx Web Image to Remote ===")
        remote_login = (
            f"cat <<'EOF' | docker login {shlex.quote(registry)} "
            f"-u {shlex.quote(config['registry_user'])} --password-stdin\n"
            f"{config['registry_pass']}\n"
            "EOF"
        )
        ssh_exec_sensitive(config, remote_login)
        ssh_exec(
            config,
            f"cd {dest_dir} && "
            "docker compose pull web && "
            "docker compose up -d --no-deps --force-recreate web && "
            "docker compose exec -T web nginx -v",
            stream=True,
            timeout_seconds=300,
        )
        print("=== nginx-only Deployment Complete ===")
        return

    if args.stop_scraping_only:
        print("=== Stopping scraping services only ===")
        stop_cmd = f"""
set -eu
cd {dest_dir}
{remote_stop_scraping_stack_cmd(DEFAULT_SCRAPER_IMAGE_NAME)}
if [ -f docker-compose.scraping.yml ]; then
  docker compose -p {SCRAPING_COMPOSE_PROJECT} -f docker-compose.scraping.yml ps -a
fi
"""
        stop_output = ssh_exec(config, stop_cmd, stream=True, timeout_seconds=120)
        if stop_output:
            print(stop_output)
        print("=== Scraping Stop Complete ===")
        return

    if args.restart_scraping_only:
        print("=== Restarting scraping services only ===")
        restart_output = restart_scraping_services_if_present(
            config,
            dest_dir,
            shared_data_dir,
            reconcile_timeout_seconds=args.reconcile_timeout_seconds,
        )
        if restart_output:
            print(restart_output)
        if args.skip_prewarm:
            print("=== Skipping runtime cache prewarm ===")
        else:
            print("=== Prewarming runtime caches ===")
            prewarm_output = prewarm_runtime_caches(
                config,
                dest_dir,
                timeout_seconds=args.prewarm_timeout_seconds,
            )
            if prewarm_output:
                print(prewarm_output)
        print("=== Scraping Restart Complete ===")
        return

    if args.full:
        print("=== 1. Docker Login ===")
        docker_login(registry, config['registry_user'], config['registry_pass'])

        print("=== 2. Build & Push Images ===")
        run_command(f"docker build -t {img_web} -f docker/nginx/Dockerfile .", capture_output=False)
        run_command(f"docker build -t {img_php} -f docker/php/Dockerfile .", capture_output=False)
        
        run_command(f"docker push {img_web}", capture_output=False)
        run_command(f"docker push {img_php}", capture_output=False)

    print("=== 3. Prepare Remote Environment ===")
    ssh_exec(config, f"mkdir -p {dest_dir}/data {dest_dir}/data/boards {shared_data_dir}")
    if args.dry_run:
        print("Skipping remote data migration in dry-run mode.")
    elif args.skip_data_maintenance:
        print("=== Skipping Remote Shared-Data Maintenance ===")
    else:
        # 全体をたどる整え直しは、正規化のあとの 1 回だけにする（下）。
        ensure_remote_shared_data_permissions(config, shared_data_dir, recursive=False)
        ensure_remote_service_data_permissions(config, dest_dir)
    
    # Always sync code now, to support volume mounts
    sync_files(config, dest_dir, shared_data_dir, dry_run=args.dry_run)
    if args.dry_run:
        print("=== Dry-run complete; skipping docker-compose update and service restart ===")
        return

    if args.skip_normalize:
        print("=== Skipping Remote Municipality Storage Normalization ===")
    else:
        normalize_remote_municipality_storage(config, dest_dir, shared_data_dir)
    if args.skip_data_maintenance:
        print("=== Skipping Remote Permission Refresh ===")
    else:
        ensure_remote_shared_data_permissions(config, shared_data_dir)
    # 同期は data/boards のフォルダを 755 に戻す。ここを飛ばすと、ポスター貼りツールの記録が
    # 保存できなくなる（2026-12-25 に本番で見つけた）。小さい置き場だけなので、いつも整える。
    ensure_remote_service_data_permissions(config, dest_dir)

    # Generate docker-compose.prod.yml
    # Keep the service's data directory mounted as before,
    # then overlay only large non-boards datasets from external storage.
    # OpenSearch のデータ置き場は deploy.json の opensearch_data_dir で差し替えられる
    # （HDD の shared_data_dir から NVMe へ移すときは設定 1 行で切り替える）。
    opensearch_data_dir = str(config.get('opensearch_data_dir') or f"{shared_data_dir}/opensearch-data")
    # 録音も gikai_live_data_dir で NVMe などへ移せる。未指定なら従来の置き場を使う。
    gikai_live_data_dir = str(config.get('gikai_live_data_dir') or f"{shared_data_dir}/work/gikai-live")
    ensure_remote_gikai_live_data_permissions(config, gikai_live_data_dir)
    # 議会中継の録音（gikai-live）は、録った物を web・php が読めるよう、サーバーの利用者の uid:gid で書く
    # （録音の置き場は群 web_group・setgid に整え、群を引き継ぐ）。録音は管理者だけが
    # /gikai-live/recordings/ から聞く。nginx は work を出さない。
    gikai_live_uid, gikai_live_gid = remote_user_ids(config)
    # nginx のログは web が nginx-logs ボリュームへ日ごとに書き、log-pruner が30日以内に消す
    # （プライバシーポリシーの保存期間）。日ごとのアクセスログはワーカー（nginx ユーザー）が
    # 開くので、web は置き場所の持ち主を nginx にしてから起動する。
    # ssh_copy_content はロケールの文字コードで送るので、この YAML には日本語を書かない。
    # 議会中継の文字起こし（gikai-live-transcribe）の一時ファイルは作業用の SSD に置く（deploy/scratch_tmp.py）。
    # 置き場が無ければ作らずに起動を失敗させる。書き起こし・要約の成果物（/data）は今までどおり。
    # 行政文書（gyosei、31GB）と事務事業評価の控え（hyoka、11GB）は /mnt/big に置き、web と php に
    # 読み取り専用で見せる（書くのは手元からの sync_gyosei.py と取得の容器の build_display_data.py）。
    # お知らせの置き場（news）は php にだけ読み取り専用で見せる。/api/news-item.php が
    # 索引（work/news/index.sqlite）に控えた位置から本文と添付の行を 1 行ずつ読む。
    docker_compose_prod = f"""version: '3'
services:
  web:
    image: {img_web}
    restart: unless-stopped
    entrypoint: ["/bin/sh", "-c", "mkdir -p /var/log/nginx/site && chown nginx:nginx /var/log/nginx/site && exec /docker-entrypoint.sh nginx -g 'daemon off;'"]
    ports:
      - "{config.get('app_port', 8301)}:80"
    volumes:
      - ./data:/var/www/data
      - {shared_data_dir}/reiki:/var/www/data/reiki
      - {shared_data_dir}/gijiroku:/var/www/data/gijiroku
      - {shared_data_dir}/gyosei:/var/www/data/gyosei:ro
      - {shared_data_dir}/hyoka:/var/www/data/hyoka:ro
      - {shared_data_dir}/work:/var/www/work
      - {gikai_live_data_dir}:/var/www/work/gikai-live:ro
      - ./app:/var/www/html
      - ./lib:/var/www/lib
      - ./nginx/default.conf:/etc/nginx/conf.d/default.conf
      - nginx-logs:/var/log/nginx/site
    depends_on:
      - php
      - mcp

  log-pruner:
    image: {img_web}
    restart: unless-stopped
    entrypoint: ["/bin/sh", "/prune-logs.sh"]
    volumes:
      - ./nginx/prune-logs.sh:/prune-logs.sh:ro
      - nginx-logs:/var/log/nginx/site

  gikai-live:
    build:
      context: ./docker/gikai-live
    image: miyabe-tools-gikai-live
    restart: unless-stopped
    init: true
    user: "{gikai_live_uid}:{gikai_live_gid}"
    cpus: "1.0"
    stop_grace_period: 2m
    volumes:
      - ./tools/gikai_live:/workspace/tools/gikai_live:ro
      - {gikai_live_data_dir}:/data

  gikai-live-transcribe:
    build:
      context: ./docker/gikai-live
    image: miyabe-tools-gikai-live
    restart: unless-stopped
    init: true
    user: "{gikai_live_uid}:{gikai_live_gid}"
    cpus: "0.5"
    stop_grace_period: 1m
    command: ["python3", "tools/gikai_live/transcriber.py", "--data-root", "/data", "--config", "/config/config.json"]
    environment:
      TMPDIR: {CONTAINER_TMP_DIR}
    volumes:
      - ./tools/gikai_live:/workspace/tools/gikai_live:ro
      - {gikai_live_data_dir}:/data
      - ./data/config.json:/config/config.json:ro
      - type: bind
        source: {SCRATCH_TMP_DIR}
        target: {CONTAINER_TMP_DIR}
        bind:
          create_host_path: false

  mcp:
    build:
      context: .
      dockerfile: docker/mcp/Dockerfile
    restart: unless-stopped
    environment:
      MIYABE_API_BASE_URL: ${{MIYABE_API_BASE_URL:-http://web}}
      MIYABE_PUBLIC_BASE_URL: ${{MIYABE_PUBLIC_BASE_URL:-https://tools.miya.be}}
      MCP_API_TIMEOUT_MS: ${{MCP_API_TIMEOUT_MS:-20000}}
      MCP_ALLOWED_HOSTS: ${{MCP_ALLOWED_HOSTS:-}}
      MCP_ALLOWED_ORIGINS: ${{MCP_ALLOWED_ORIGINS:-}}
      PORT: 3000

  php:
    image: {img_php}
    restart: unless-stopped
    environment:
      OPENSEARCH_URL: ${{OPENSEARCH_URL:-http://opensearch:9200}}
      OPENSEARCH_USER: ${{OPENSEARCH_USER:-}}
      OPENSEARCH_PASSWORD: ${{OPENSEARCH_PASSWORD:-}}
      OPENSEARCH_INSECURE_DEV: ${{OPENSEARCH_INSECURE_DEV:-true}}
      MIYABE_MINUTES_ALIAS: ${{MIYABE_MINUTES_ALIAS:-miyabe-minutes-current}}
      MIYABE_REIKI_ALIAS: ${{MIYABE_REIKI_ALIAS:-miyabe-reiki-current}}
      MANAGEMENT_DATABASE_URL: ${{MANAGEMENT_DATABASE_URL:-pgsql://miyabe:miyabe@postgres:5432/miyabe_management}}
    volumes:
      - ./data:/var/www/data
      - {shared_data_dir}/reiki:/var/www/data/reiki
      - {shared_data_dir}/gijiroku:/var/www/data/gijiroku
      - {shared_data_dir}/news:/var/www/data/news:ro
      - {shared_data_dir}/gyosei:/var/www/data/gyosei:ro
      - {shared_data_dir}/hyoka:/var/www/data/hyoka:ro
      - {shared_data_dir}/work:/var/www/work
      - {gikai_live_data_dir}:/var/www/work/gikai-live:ro
      - ./app:/var/www/html
      - ./lib:/var/www/lib
      - ./domains:/var/www/domains:ro
      - ./docker/php/zz-www-overrides.conf:/usr/local/etc/php-fpm.d/zz-www-overrides.conf:ro
    depends_on:
      opensearch:
        condition: service_healthy
      postgres:
        condition: service_healthy

  postgres:
    image: postgres:16-alpine
    restart: unless-stopped
    cpus: "0.5"
    environment:
      POSTGRES_DB: ${{POSTGRES_DB:-miyabe_management}}
      POSTGRES_USER: ${{POSTGRES_USER:-miyabe}}
      POSTGRES_PASSWORD: ${{POSTGRES_PASSWORD:-miyabe}}
    ports:
      - "127.0.0.1:{config.get('postgres_port', 5432)}:5432"
    volumes:
      - postgres-data:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U $${{POSTGRES_USER}} -d $${{POSTGRES_DB}}"]
      interval: 10s
      timeout: 5s
      retries: 30

  opensearch:
    image: opensearchproject/opensearch:2.19.8
    restart: unless-stopped
    cpus: "4.0"
    environment:
      discovery.type: single-node
      DISABLE_SECURITY_PLUGIN: "true"
      OPENSEARCH_JAVA_OPTS: "-Xms4g -Xmx4g"
    ports:
      - "{config.get('opensearch_port', 9200)}:9200"
    volumes:
      - {opensearch_data_dir}:/usr/share/opensearch/data
    healthcheck:
      test: ["CMD-SHELL", "curl -fsS http://localhost:9200/_cluster/health >/dev/null || exit 1"]
      interval: 10s
      timeout: 5s
      retries: 30

volumes:
  postgres-data:
  nginx-logs:
"""
    
    print("=== 4. Deploy to Remote ===")
    ssh_copy_content(config, docker_compose_prod, f"{dest_dir}/docker-compose.yml")
    
    if args.full:
        # Remote login and pull only if we pushed new images
        remote_login = (
            f"cat <<'EOF' | docker login {shlex.quote(registry)} "
            f"-u {shlex.quote(config['registry_user'])} --password-stdin\n"
            f"{config['registry_pass']}\n"
            "EOF"
        )
        ssh_exec_sensitive(config, remote_login)
        ssh_exec(config, f"cd {dest_dir} && docker compose pull web php postgres opensearch && docker compose up -d --build")
    else:
        print("=== Restarting services to pick up code changes ===")
        # Restart PHP first, then start/restart Nginx after the php service name
        # is present in Docker DNS. Restarting every service at once can leave
        # Nginx failing at startup with "host not found in upstream php".
        ssh_exec(
            config,
            f"cd {dest_dir} && docker compose up -d php opensearch && "
            # mcp はイメージに dist を焼き込むので、--build で作り直せばそれで足りる。
            "docker compose up -d --build mcp && "
            "docker compose restart php && sleep 2 && "
            "docker compose up -d web log-pruner && docker compose restart web"
        )
        # 議会中継の録音と、その書き起こし・要約（同じ像）。像か設定が替わったときだけ作り直す（中継の最中に
        # 起こし直すと数秒抜ける。5 分以内なら窓から取り戻す）。プログラムだけの変更は、手が空いたときに自分で読み直す。
        # 書き起こしは OpenAI のキーを data/config.json から読み取り専用で読む。
        print("=== Starting council live recorder and transcriber (gikai-live) ===")
        ssh_exec(config, f"cd {dest_dir} && docker compose up -d --build gikai-live gikai-live-transcribe")

    if args.skip_prewarm:
        print("=== Skipping runtime cache prewarm ===")
    else:
        print("=== Prewarming runtime caches ===")
        prewarm_output = prewarm_runtime_caches(
            config,
            dest_dir,
            timeout_seconds=args.prewarm_timeout_seconds,
        )
        if prewarm_output:
            print(prewarm_output)

    if args.restart_scraping:
        print("=== Restarting scraping services if configured ===")
        restart_output = restart_scraping_services_if_present(
            config,
            dest_dir,
            shared_data_dir,
            reconcile_timeout_seconds=args.reconcile_timeout_seconds,
        )
        if restart_output:
            print(restart_output)
    else:
        print("=== Skipping scraping service restart (use --restart-scraping to enable) ===")

    print("=== Deployment Complete ===")

if __name__ == "__main__":
    main()
