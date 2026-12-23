"""本番の容器の一時ファイル（TMPDIR）を risu の /mnt/scratch（作業用の SSD）へ置く設定。

risu 側は HQ の台本（管理/risu-scratch-tmp-setup.sh）が用意する。

- /mnt/scratch/miyabe-tools/tmp（1777、/tmp と同じ）
- SSD が外れているときは、下の /mnt/scratch に書けない（chattr +i）
- 14 日より古い物は /etc/cron.daily で毎日消す

一時の容器（docker run）は、頭で `mountpoint -q /mnt/scratch` を見てから起こす。
見ないと、SSD が外れているときに docker が下の空の場所へ作りに行ってつまずく。
常駐の worker（docker-compose.scraping.yml）は、長い書き方の bind で
`create_host_path: false` にして、無い場所を作らせない（起動に失敗する）。
"""

from __future__ import annotations

SCRATCH_MOUNT = "/mnt/scratch"
SCRATCH_TMP_DIR = f"{SCRATCH_MOUNT}/miyabe-tools/tmp"
CONTAINER_TMP_DIR = "/scratch-tmp"


def docker_run_guard() -> str:
    """一時の容器を起こす台本の頭に置く。SSD が付いていなければ何もせずに終える。"""
    return (
        f"mountpoint -q {SCRATCH_MOUNT} || "
        f"{{ echo '{SCRATCH_MOUNT} がマウントされていないので止めます（一時ファイルの置き場）' >&2; exit 1; }}; "
    )


def docker_run_options() -> str:
    """`docker run` に足す一時ファイルの置き場の指定（末尾に空白付き）。"""
    return f"-v {SCRATCH_TMP_DIR}:{CONTAINER_TMP_DIR} -e TMPDIR={CONTAINER_TMP_DIR} "


def compose_volume() -> dict[str, object]:
    """常駐の worker の volumes に足す bind。置き場が無ければ作らずに起動を失敗させる。"""
    return {
        "type": "bind",
        "source": SCRATCH_TMP_DIR,
        "target": CONTAINER_TMP_DIR,
        "bind": {"create_host_path": False},
    }
