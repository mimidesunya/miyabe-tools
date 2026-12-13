"""招待リンクの QR（lib/qr.php）が、実際に読み取れるかを OpenCV で確かめる。doc/groups.md R15。

OpenCV（cv2）と php が無い環境では飛ばす。OpenCV の読み取りは、正しい QR でもまれに位置を見失う
（300 本に 1 本ほど。マスクを変えると読める）ので、決まった中身だけを使い、大きさを変えて読めればよいとする。
"""

from __future__ import annotations

import json
import random
import shutil
import string
import subprocess
from pathlib import Path

import pytest

cv2 = pytest.importorskip("cv2")
np = pytest.importorskip("numpy")

ROOT = Path(__file__).resolve().parents[3]

DUMP = r"""
require 'lib/qr.php';
$out = [];
foreach (json_decode(stream_get_contents(STDIN), true) as [$text, $mask]) {
    $out[] = array_map(fn($r) => implode('', array_map(fn($b) => $b ? '1' : '0', $r)), qr_matrix($text, $mask));
}
echo json_encode($out);
"""


def _matrices(cases: list[tuple[str, int | None]]) -> list[list[str]]:
    if shutil.which("php") is None:
        pytest.skip("php がありません")
    done = subprocess.run(["php", "-r", DUMP], input=json.dumps(cases).encode(), capture_output=True, check=True, cwd=ROOT)
    return json.loads(done.stdout)


def _decode(rows: list[str]) -> str:
    for scale in (8, 6, 10, 4):
        size = (len(rows) + 8) * scale
        img = np.full((size, size), 255, np.uint8)
        for y, row in enumerate(rows):
            for x, cell in enumerate(row):
                if cell == "1":
                    img[(y + 4) * scale:(y + 5) * scale, (x + 4) * scale:(x + 5) * scale] = 0
        value, _, _ = cv2.QRCodeDetector().detectAndDecode(img)
        if value:
            return value
    return ""


def test_invite_links_decode() -> None:
    rng = random.Random(20261213)
    alphabet = string.ascii_letters + string.digits + "-_"
    urls = ["https://tools.miya.be/groups/join.php?t=" + "".join(rng.choice(alphabet) for _ in range(43)) for _ in range(12)]
    for url, rows in zip(urls, _matrices([(u, None) for u in urls])):
        assert _decode(rows) == url


@pytest.mark.parametrize("length", [1, 14, 26, 42, 62, 84, 106, 122, 152, 180, 213])
def test_each_version_decodes(length: int) -> None:
    text = ("miya" * 60)[:length]
    [rows] = _matrices([(text, None)])
    assert _decode(rows) == text


def test_every_mask_decodes() -> None:
    text = "https://tools.miya.be/groups/join.php?t=" + "A" * 43
    for mask, rows in enumerate(_matrices([(text, m) for m in range(8)])):
        assert _decode(rows) == text, f"mask {mask}"
