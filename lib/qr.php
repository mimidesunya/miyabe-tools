<?php
declare(strict_types=1);

// QR コードを作る（外のサービスを使わない。招待リンクの鍵を外へ出さないため。doc/groups.md R15）。
// バイトモード・誤り訂正 M・型番 1〜10（213 バイトまで）。マスクは 8 通りを試し、減点のいちばん少ないものを使う。
// 作りは ISO/IEC 18004 の手順どおり（Nayuki の QR Code generator の組み立て方に倣った）。

/** 型番ごとの [全体のコード語の数, 1 ブロックの誤り訂正の数, ブロックの数]（誤り訂正 M）。 */
const QR_M_TABLE = [
    1 => [26, 10, 1], 2 => [44, 16, 1], 3 => [70, 26, 1], 4 => [100, 18, 2], 5 => [134, 24, 2],
    6 => [172, 16, 4], 7 => [196, 18, 4], 8 => [242, 22, 4], 9 => [292, 22, 5], 10 => [346, 26, 5],
];
/** 位置合わせの模様の中心。 */
const QR_ALIGN = [
    1 => [], 2 => [6, 18], 3 => [6, 22], 4 => [6, 26], 5 => [6, 30], 6 => [6, 34],
    7 => [6, 22, 38], 8 => [6, 24, 42], 9 => [6, 26, 46], 10 => [6, 28, 50],
];

/**
 * 文字列（UTF-8 のバイト列）を QR の升目にする。true が黒。
 * @return list<list<bool>>
 */
function qr_matrix(string $text, ?int $forceMask = null): array
{
    $bytes = array_values(unpack('C*', $text) ?: []);
    $version = 0;
    foreach (QR_M_TABLE as $v => [$total, $ec, $blocks]) {
        $capacityBits = ($total - $ec * $blocks) * 8;
        $needBits = 4 + ($v <= 9 ? 8 : 16) + 8 * count($bytes);
        if ($needBits <= $capacityBits) {
            $version = $v;
            break;
        }
    }
    if ($version === 0) {
        throw new InvalidArgumentException('QR にするには長すぎます');
    }
    [$total, $ecLen, $numBlocks] = QR_M_TABLE[$version];
    $dataLen = $total - $ecLen * $numBlocks;

    // データのビット列
    $bits = [];
    $push = static function (int $value, int $len) use (&$bits): void {
        for ($i = $len - 1; $i >= 0; $i--) {
            $bits[] = ($value >> $i) & 1;
        }
    };
    $push(0b0100, 4);
    $push(count($bytes), $version <= 9 ? 8 : 16);
    foreach ($bytes as $b) {
        $push($b, 8);
    }
    $capacity = $dataLen * 8;
    $push(0, min(4, $capacity - count($bits)));
    $push(0, (8 - count($bits) % 8) % 8);
    for ($pad = 0xEC; count($bits) < $capacity; $pad ^= 0xEC ^ 0x11) {
        $push($pad, 8);
    }
    $data = [];
    for ($i = 0; $i < count($bits); $i += 8) {
        $v = 0;
        for ($j = 0; $j < 8; $j++) {
            $v = ($v << 1) | $bits[$i + $j];
        }
        $data[] = $v;
    }

    // ブロックに分けて誤り訂正を足し、互い違いに並べる
    $numShort = $numBlocks - $total % $numBlocks;
    $shortLen = intdiv($total, $numBlocks);
    $divisor = qr_rs_divisor($ecLen);
    $blocks = [];
    for ($i = 0, $k = 0; $i < $numBlocks; $i++) {
        $len = $shortLen - $ecLen + ($i < $numShort ? 0 : 1);
        $dat = array_slice($data, $k, $len);
        $k += $len;
        $ecc = qr_rs_remainder($dat, $divisor);
        if ($i < $numShort) {
            $dat[] = 0;
        }
        $blocks[] = array_merge($dat, $ecc);
    }
    $codewords = [];
    for ($i = 0; $i < count($blocks[0]); $i++) {
        foreach ($blocks as $j => $block) {
            if ($i !== $shortLen - $ecLen || $j >= $numShort) {
                $codewords[] = $block[$i];
            }
        }
    }

    // 決まった模様を描き、データを置く
    $size = $version * 4 + 17;
    $m = array_fill(0, $size, array_fill(0, $size, false));
    $fn = array_fill(0, $size, array_fill(0, $size, false));
    $set = static function (int $x, int $y, bool $dark) use (&$m, &$fn): void {
        $m[$y][$x] = $dark;
        $fn[$y][$x] = true;
    };
    for ($i = 0; $i < $size; $i++) {
        $set(6, $i, $i % 2 === 0);
        $set($i, 6, $i % 2 === 0);
    }
    foreach ([[3, 3], [$size - 4, 3], [3, $size - 4]] as [$cx, $cy]) {
        for ($dy = -4; $dy <= 4; $dy++) {
            for ($dx = -4; $dx <= 4; $dx++) {
                $x = $cx + $dx;
                $y = $cy + $dy;
                if ($x >= 0 && $x < $size && $y >= 0 && $y < $size) {
                    $dist = max(abs($dx), abs($dy));
                    $set($x, $y, $dist !== 2 && $dist !== 4);
                }
            }
        }
    }
    $align = QR_ALIGN[$version];
    $n = count($align);
    for ($i = 0; $i < $n; $i++) {
        for ($j = 0; $j < $n; $j++) {
            if (($i === 0 && $j === 0) || ($i === 0 && $j === $n - 1) || ($i === $n - 1 && $j === 0)) {
                continue;
            }
            for ($dy = -2; $dy <= 2; $dy++) {
                for ($dx = -2; $dx <= 2; $dx++) {
                    $set($align[$i] + $dx, $align[$j] + $dy, max(abs($dx), abs($dy)) !== 1);
                }
            }
        }
    }
    qr_draw_format($set, $size, 0); // 場所を取っておく（マスクを決めてから描き直す）
    if ($version >= 7) {
        $rem = $version;
        for ($i = 0; $i < 12; $i++) {
            $rem = ($rem << 1) ^ (($rem >> 11) * 0x1F25);
        }
        $vbits = ($version << 12) | $rem;
        for ($i = 0; $i < 18; $i++) {
            $bit = (($vbits >> $i) & 1) === 1;
            $a = $size - 11 + $i % 3;
            $b = intdiv($i, 3);
            $set($a, $b, $bit);
            $set($b, $a, $bit);
        }
    }

    $i = 0;
    $totalBits = count($codewords) * 8;
    for ($right = $size - 1; $right >= 1; $right -= 2) {
        if ($right === 6) {
            $right = 5;
        }
        for ($vert = 0; $vert < $size; $vert++) {
            for ($j = 0; $j < 2; $j++) {
                $x = $right - $j;
                $upward = (($right + 1) & 2) === 0;
                $y = $upward ? $size - 1 - $vert : $vert;
                if (!$fn[$y][$x] && $i < $totalBits) {
                    $m[$y][$x] = (($codewords[$i >> 3] >> (7 - ($i & 7))) & 1) === 1;
                    $i++;
                }
            }
        }
    }

    // マスクを選ぶ
    $best = null;
    $bestPenalty = PHP_INT_MAX;
    for ($mask = 0; $mask < 8; $mask++) {
        if ($forceMask !== null && $mask !== $forceMask) {
            continue;
        }
        $candidate = qr_apply_mask($m, $fn, $mask);
        $setOn = static function (int $x, int $y, bool $dark) use (&$candidate): void {
            $candidate[$y][$x] = $dark;
        };
        qr_draw_format($setOn, $size, $mask);
        $penalty = qr_penalty($candidate);
        if ($penalty < $bestPenalty) {
            $bestPenalty = $penalty;
            $best = $candidate;
        }
    }
    return $best;
}

/** 書式の情報（誤り訂正 M とマスクの番号）を 2 か所に描く。 */
function qr_draw_format(callable $set, int $size, int $mask): void
{
    $data = (0b00 << 3) | $mask; // M は 00
    $rem = $data;
    for ($i = 0; $i < 10; $i++) {
        $rem = ($rem << 1) ^ (($rem >> 9) * 0x537);
    }
    $bits = (($data << 10) | $rem) ^ 0x5412;
    $bit = static fn(int $i): bool => (($bits >> $i) & 1) === 1;
    for ($i = 0; $i <= 5; $i++) {
        $set(8, $i, $bit($i));
    }
    $set(8, 7, $bit(6));
    $set(8, 8, $bit(7));
    $set(7, 8, $bit(8));
    for ($i = 9; $i < 15; $i++) {
        $set(14 - $i, 8, $bit($i));
    }
    for ($i = 0; $i < 8; $i++) {
        $set($size - 1 - $i, 8, $bit($i));
    }
    for ($i = 8; $i < 15; $i++) {
        $set(8, $size - 15 + $i, $bit($i));
    }
    $set(8, $size - 8, true);
}

/**
 * @param list<list<bool>> $m
 * @param list<list<bool>> $fn
 * @return list<list<bool>>
 */
function qr_apply_mask(array $m, array $fn, int $mask): array
{
    $size = count($m);
    for ($y = 0; $y < $size; $y++) {
        for ($x = 0; $x < $size; $x++) {
            if ($fn[$y][$x]) {
                continue;
            }
            $invert = match ($mask) {
                0 => ($x + $y) % 2 === 0,
                1 => $y % 2 === 0,
                2 => $x % 3 === 0,
                3 => ($x + $y) % 3 === 0,
                4 => (intdiv($x, 3) + intdiv($y, 2)) % 2 === 0,
                5 => ($x * $y) % 2 + ($x * $y) % 3 === 0,
                6 => (($x * $y) % 2 + ($x * $y) % 3) % 2 === 0,
                default => ((($x + $y) % 2) + ($x * $y) % 3) % 2 === 0,
            };
            if ($invert) {
                $m[$y][$x] = !$m[$y][$x];
            }
        }
    }
    return $m;
}

/** 読み取りにくさの減点（規格の 4 つの決まり）。 */
function qr_penalty(array $m): int
{
    $size = count($m);
    $penalty = 0;
    $lines = [];
    for ($i = 0; $i < $size; $i++) {
        $row = [];
        $col = [];
        for ($j = 0; $j < $size; $j++) {
            $row[] = $m[$i][$j];
            $col[] = $m[$j][$i];
        }
        $lines[] = $row;
        $lines[] = $col;
    }
    $finder = [true, false, true, true, true, false, true];
    foreach ($lines as $line) {
        // 1: 同じ色が 5 つ以上続く
        $run = 1;
        for ($j = 1; $j <= $size; $j++) {
            if ($j < $size && $line[$j] === $line[$j - 1]) {
                $run++;
                continue;
            }
            if ($run >= 5) {
                $penalty += 3 + ($run - 5);
            }
            $run = 1;
        }
        // 3: 位置検出の模様に似たもの（1:1:3:1:1 の片側に白 4 つ）
        for ($j = 0; $j + 7 <= $size; $j++) {
            if (array_slice($line, $j, 7) !== $finder) {
                continue;
            }
            $lightBefore = true;
            $lightAfter = true;
            for ($k = 1; $k <= 4; $k++) {
                if ($j - $k >= 0 && $line[$j - $k]) {
                    $lightBefore = false;
                }
                if ($j + 6 + $k < $size && $line[$j + 6 + $k]) {
                    $lightAfter = false;
                }
            }
            if ($lightBefore || $lightAfter) {
                $penalty += 40;
            }
        }
    }
    // 2: 2×2 の同じ色
    $dark = 0;
    for ($y = 0; $y < $size; $y++) {
        for ($x = 0; $x < $size; $x++) {
            if ($m[$y][$x]) {
                $dark++;
            }
            if ($x + 1 < $size && $y + 1 < $size) {
                $c = $m[$y][$x];
                if ($c === $m[$y][$x + 1] && $c === $m[$y + 1][$x] && $c === $m[$y + 1][$x + 1]) {
                    $penalty += 3;
                }
            }
        }
    }
    // 4: 黒の割合が 50% から離れている
    $totalModules = $size * $size;
    $k = intdiv(abs($dark * 20 - $totalModules * 10) + $totalModules - 1, $totalModules) - 1;
    $penalty += max(0, $k) * 10;
    return $penalty;
}

/** @return list<int> */
function qr_rs_divisor(int $degree): array
{
    $result = array_fill(0, $degree, 0);
    $result[$degree - 1] = 1;
    $root = 1;
    for ($i = 0; $i < $degree; $i++) {
        for ($j = 0; $j < $degree; $j++) {
            $result[$j] = qr_gf_mul($result[$j], $root);
            if ($j + 1 < $degree) {
                $result[$j] ^= $result[$j + 1];
            }
        }
        $root = qr_gf_mul($root, 0x02);
    }
    return $result;
}

/**
 * @param list<int> $data
 * @param list<int> $divisor
 * @return list<int>
 */
function qr_rs_remainder(array $data, array $divisor): array
{
    $result = array_fill(0, count($divisor), 0);
    foreach ($data as $b) {
        $factor = $b ^ array_shift($result);
        $result[] = 0;
        foreach ($divisor as $i => $coef) {
            $result[$i] ^= qr_gf_mul($coef, $factor);
        }
    }
    return $result;
}

function qr_gf_mul(int $x, int $y): int
{
    $z = 0;
    for ($i = 7; $i >= 0; $i--) {
        $z = ($z << 1) ^ (($z >> 7) * 0x11D);
        $z ^= (($y >> $i) & 1) * $x;
    }
    return $z;
}

/** QR を SVG にする（白い縁は 4 升）。大きさは CSS で決める。 */
function qr_svg(string $text, string $label = 'QR コード'): string
{
    $m = qr_matrix($text);
    $size = count($m);
    $full = $size + 8;
    $path = '';
    foreach ($m as $y => $row) {
        foreach ($row as $x => $dark) {
            if ($dark) {
                $path .= 'M' . ($x + 4) . ' ' . ($y + 4) . 'h1v1h-1z';
            }
        }
    }
    return '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ' . $full . ' ' . $full . '" shape-rendering="crispEdges" role="img" aria-label="'
        . htmlspecialchars($label, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8') . '">'
        . '<rect width="' . $full . '" height="' . $full . '" fill="#fff"/><path fill="#000" d="' . $path . '"/></svg>';
}
