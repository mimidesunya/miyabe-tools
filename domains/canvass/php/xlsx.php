<?php
declare(strict_types=1);

// 戸別訪問マップの取り込み用の、小さな xlsx の読み書き。
//
// 本番と手元の PHP には zip の拡張が無いので、zip の中身は自前で読む（zlib の gzinflate を使う）。
// 読むのはセルの値だけ（共有文字列・インライン文字列・数値）。書式や数式は見ない。日付は Excel の
// 通し番号（数値）のまま返すので、生年月日などは呼ぶ側で直す。
// 書くほうは開発・試験用のダミーを作るためだけのもの（無圧縮の zip）。

/**
 * zip の中のファイルを全部読む。戻り値は [パス => 中身]。
 * @return array<string, string>
 */
function canvass_zip_read(string $bytes): array
{
    $eocd = strrpos($bytes, "PK\x05\x06");
    if ($eocd === false || strlen($bytes) < $eocd + 22) {
        throw new RuntimeException('zip の形ではありません（xlsx ではないファイルです）');
    }
    $end = unpack('vdisk/vcdDisk/vcountDisk/vcount/Vsize/Voffset', substr($bytes, $eocd + 4, 16));
    $pos = (int)$end['offset'];
    $files = [];
    for ($i = 0; $i < (int)$end['count']; $i++) {
        if (substr($bytes, $pos, 4) !== "PK\x01\x02") {
            throw new RuntimeException('zip の目次が壊れています');
        }
        $h = unpack('vmade/vneed/vflags/vmethod/vtime/vdate/Vcrc/Vcsize/Vusize/vnlen/velen/vclen/vdisk/viattr/Veattr/Vlocal', substr($bytes, $pos + 4, 42));
        $name = substr($bytes, $pos + 46, (int)$h['nlen']);
        $pos += 46 + (int)$h['nlen'] + (int)$h['elen'] + (int)$h['clen'];
        $local = (int)$h['local'];
        if (substr($bytes, $local, 4) !== "PK\x03\x04") {
            throw new RuntimeException('zip の中身が壊れています');
        }
        $lh = unpack('vnlen/velen', substr($bytes, $local + 26, 4));
        $data = substr($bytes, $local + 30 + (int)$lh['nlen'] + (int)$lh['elen'], (int)$h['csize']);
        if ((int)$h['method'] === 8) {
            $data = gzinflate($data);
            if ($data === false) {
                throw new RuntimeException('zip の中身を展開できません: ' . $name);
            }
        } elseif ((int)$h['method'] !== 0) {
            throw new RuntimeException('対応していない zip の圧縮方式です: ' . $name);
        }
        $files[$name] = $data;
    }
    return $files;
}

/** "AB12" の列の部分を 0 始まりの番号にする。 */
function canvass_xlsx_column_index(string $ref): int
{
    $letters = preg_replace('/[^A-Z]/', '', strtoupper($ref)) ?? '';
    $n = 0;
    foreach (str_split($letters) as $c) {
        $n = $n * 26 + (ord($c) - 64);
    }
    return max(0, $n - 1);
}

/** 名前空間の付かない属性を読む（children($ns) で取った要素の [] は名前空間付きの属性を探してしまう）。 */
function canvass_attr(SimpleXMLElement $el, string $name): string
{
    $attrs = $el->attributes();
    return $attrs !== null && isset($attrs[$name]) ? (string)$attrs[$name] : '';
}

function canvass_xml(string $xml): SimpleXMLElement
{
    $previous = libxml_use_internal_errors(true);
    try {
        $doc = simplexml_load_string($xml, SimpleXMLElement::class, LIBXML_NONET | LIBXML_COMPACT);
    } finally {
        libxml_use_internal_errors($previous);
    }
    if ($doc === false) {
        throw new RuntimeException('xlsx の XML を読めません');
    }
    return $doc;
}

/** 文字列のセル（<si> や <is>）の文字をつなげる。ふりがな（rPh）は除く。 */
function canvass_xlsx_text(SimpleXMLElement $node): string
{
    $ns = $node->getNamespaces(true)[''] ?? null;
    $children = $ns !== null ? $node->children($ns) : $node->children();
    $text = '';
    if (isset($children->t)) {
        $text .= (string)$children->t;
    }
    foreach ($children->r ?? [] as $run) {
        $runChildren = $ns !== null ? $run->children($ns) : $run->children();
        $text .= (string)$runChildren->t;
    }
    return $text;
}

/**
 * xlsx のシートを全部読む。戻り値は [['name' => シート名, 'rows' => [[セル, ...], ...]], ...]。
 * セルは文字列か数値（int|float）か null。行の長さはそろえない。
 * @return list<array{name: string, rows: list<list<string|int|float|null>>}>
 */
function canvass_xlsx_read(string $bytes): array
{
    $files = canvass_zip_read($bytes);
    if (!isset($files['xl/workbook.xml'])) {
        throw new RuntimeException('xlsx の形ではありません（workbook.xml がありません）');
    }
    $shared = [];
    if (isset($files['xl/sharedStrings.xml'])) {
        $sst = canvass_xml($files['xl/sharedStrings.xml']);
        $ns = $sst->getNamespaces(true)[''] ?? null;
        foreach (($ns !== null ? $sst->children($ns) : $sst->children())->si as $si) {
            $shared[] = canvass_xlsx_text($si);
        }
    }
    $targets = [];
    if (isset($files['xl/_rels/workbook.xml.rels'])) {
        $rels = canvass_xml($files['xl/_rels/workbook.xml.rels']);
        foreach ($rels->children() as $rel) {
            $target = canvass_attr($rel, 'Target');
            $target = str_starts_with($target, '/') ? ltrim($target, '/') : 'xl/' . $target;
            $targets[canvass_attr($rel, 'Id')] = $target;
        }
    }
    $workbook = canvass_xml($files['xl/workbook.xml']);
    $ns = $workbook->getNamespaces(true)[''] ?? null;
    $wb = $ns !== null ? $workbook->children($ns) : $workbook->children();
    $sheets = [];
    $index = 0;
    foreach ($wb->sheets->sheet ?? [] as $sheet) {
        $index++;
        $rid = (string)($sheet->attributes('http://schemas.openxmlformats.org/officeDocument/2006/relationships')['id'] ?? '');
        $path = $targets[$rid] ?? 'xl/worksheets/sheet' . $index . '.xml';
        if (!isset($files[$path])) {
            continue;
        }
        $sheets[] = ['name' => canvass_attr($sheet, 'name'), 'rows' => canvass_xlsx_sheet_rows($files[$path], $shared)];
    }
    return $sheets;
}

/**
 * @param list<string> $shared
 * @return list<list<string|int|float|null>>
 */
function canvass_xlsx_sheet_rows(string $xml, array $shared): array
{
    $doc = canvass_xml($xml);
    $ns = $doc->getNamespaces(true)[''] ?? null;
    $root = $ns !== null ? $doc->children($ns) : $doc->children();
    $rows = [];
    foreach ($root->sheetData->row ?? [] as $row) {
        $rowNumber = (int)canvass_attr($row, 'r');
        $cells = [];
        $next = 0;
        foreach (($ns !== null ? $row->children($ns) : $row->children())->c as $c) {
            $col = canvass_attr($c, 'r') !== '' ? canvass_xlsx_column_index(canvass_attr($c, 'r')) : $next;
            $next = $col + 1;
            $type = canvass_attr($c, 't');
            $cc = $ns !== null ? $c->children($ns) : $c->children();
            $raw = isset($cc->v) ? (string)$cc->v : null;
            $value = null;
            if ($type === 's') {
                $value = $raw !== null ? ($shared[(int)$raw] ?? '') : null;
            } elseif ($type === 'inlineStr') {
                $value = isset($cc->is) ? canvass_xlsx_text($cc->is) : null;
            } elseif ($type === 'str' || $type === 'e') {
                $value = $raw;
            } elseif ($type === 'b') {
                $value = $raw === null ? null : (int)$raw;
            } elseif ($raw !== null && $raw !== '') {
                $value = preg_match('/^-?[0-9]+$/', $raw) === 1 ? (int)$raw : (float)$raw;
            }
            $cells[$col] = $value;
        }
        if ($cells === []) {
            continue;
        }
        $line = array_fill(0, max(array_keys($cells)) + 1, null);
        foreach ($cells as $col => $value) {
            $line[$col] = $value;
        }
        // 行番号が飛んでいても詰める（空行は取り込みで捨てるだけなので、位置は要らない）。
        $rows[$rowNumber > 0 ? $rowNumber : count($rows) + 1] = $line;
    }
    ksort($rows);
    return array_values($rows);
}

/** 数字の列番号（0 始まり）を "A" "AB" にする。 */
function canvass_xlsx_column_name(int $index): string
{
    $name = '';
    $n = $index + 1;
    while ($n > 0) {
        $m = ($n - 1) % 26;
        $name = chr(65 + $m) . $name;
        $n = intdiv($n - 1, 26);
    }
    return $name;
}

/**
 * 試験・開発用のダミーの xlsx を作る（無圧縮の zip。文字列はインライン、数値はそのまま）。
 * @param list<array{name: string, rows: list<list<string|int|float|null>>}> $sheets
 */
function canvass_xlsx_build(array $sheets, bool $excelLike = false): string
{
    // $excelLike: Excel が書くのと同じく、文字列を共有文字列にし、zip を deflate で圧縮する（読む側の試験用）。
    $shared = [];
    $x = static fn(string $s): string => htmlspecialchars($s, ENT_XML1 | ENT_QUOTES, 'UTF-8');
    $files = [];
    $files['[Content_Types].xml'] = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        . '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        . '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        . '<Default Extension="xml" ContentType="application/xml"/>'
        . '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>';
    foreach ($sheets as $i => $_) {
        $files['[Content_Types].xml'] .= '<Override PartName="/xl/worksheets/sheet' . ($i + 1) . '.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>';
    }
    $files['[Content_Types].xml'] .= '</Types>';
    $files['_rels/.rels'] = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        . '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        . '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>';
    $wb = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        . '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>';
    $rels = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        . '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">';
    foreach ($sheets as $i => $sheet) {
        $n = $i + 1;
        $wb .= '<sheet name="' . $x($sheet['name']) . '" sheetId="' . $n . '" r:id="rId' . $n . '"/>';
        $rels .= '<Relationship Id="rId' . $n . '" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet' . $n . '.xml"/>';
        $xml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            . '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>';
        foreach ($sheet['rows'] as $r => $row) {
            $xml .= '<row r="' . ($r + 1) . '">';
            foreach ($row as $c => $value) {
                if ($value === null || $value === '') {
                    continue;
                }
                $ref = canvass_xlsx_column_name($c) . ($r + 1);
                if (is_int($value) || is_float($value)) {
                    $xml .= '<c r="' . $ref . '"><v>' . $value . '</v></c>';
                } elseif ($excelLike) {
                    $key = (string)$value;
                    if (!isset($shared[$key])) {
                        $shared[$key] = count($shared);
                    }
                    $xml .= '<c r="' . $ref . '" t="s"><v>' . $shared[$key] . '</v></c>';
                } else {
                    $xml .= '<c r="' . $ref . '" t="inlineStr"><is><t>' . $x((string)$value) . '</t></is></c>';
                }
            }
            $xml .= '</row>';
        }
        $files['xl/worksheets/sheet' . $n . '.xml'] = $xml . '</sheetData></worksheet>';
    }
    if ($shared !== []) {
        $sst = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">';
        foreach (array_keys($shared) as $s) {
            $sst .= '<si><r><t>' . $x((string)$s) . '</t></r><rPh sb="0" eb="1"><t>ヨミ</t></rPh></si>';
        }
        $files['xl/sharedStrings.xml'] = $sst . '</sst>';
        $rels .= '<Relationship Id="rIdS" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>';
    }
    $files['xl/workbook.xml'] = $wb . '</sheets></workbook>';
    $files['xl/_rels/workbook.xml.rels'] = $rels . '</Relationships>';

    $out = '';
    $central = '';
    foreach ($files as $name => $data) {
        $crc = crc32($data);
        $len = strlen($data);
        $method = $excelLike ? 8 : 0;
        $stored = $excelLike ? (string)gzdeflate($data) : $data;
        $clen = strlen($stored);
        $offset = strlen($out);
        $out .= "PK\x03\x04" . pack('vvvvvVVVvv', 20, 0x0800, $method, 0, 0x21, $crc, $clen, $len, strlen($name), 0) . $name . $stored;
        $central .= "PK\x01\x02" . pack('vvvvvvVVVvvvvvVV', 20, 20, 0x0800, $method, 0, 0x21, $crc, $clen, $len, strlen($name), 0, 0, 0, 0, 0, $offset) . $name;
    }
    return $out . $central . "PK\x05\x06" . pack('vvvvVVv', 0, 0, count($files), count($files), strlen($central), strlen($out), 0);
}
