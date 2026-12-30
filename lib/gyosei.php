<?php
declare(strict_types=1);

// 行政文書（情報公開請求などで得た文書）の公開用の束を読む。
// 束は tools/gyosei/build_public.py が作り、deploy/sync_gyosei.py が本番の data/gyosei/ へ送る。
//
//     data/gyosei/<案件のid>/case.json   案件の情報と文書の一覧
//     data/gyosei/<案件のid>/<nn>.pdf    画像にして作り直した PDF（nginx が /data/gyosei/... で出す）
//     data/gyosei/<案件のid>/<nn>.json   頁ごとの文字起こし（nginx は出さない。PHP が読む）

const GYOSEI_ID_PATTERN = '/^[a-z0-9][a-z0-9-]*$/';
const GYOSEI_DOC_PATTERN = '/^[0-9]{2,3}$/';

function gyosei_data_dir(): string
{
    $configured = trim((string)getenv('MIYABE_GYOSEI_DIR'));
    return $configured !== '' ? rtrim($configured, '/\\') : dirname(__DIR__) . DIRECTORY_SEPARATOR . 'data' . DIRECTORY_SEPARATOR . 'gyosei';
}

/** @return array<string,mixed>|null */
function gyosei_read_json(string $path): ?array
{
    if (!is_file($path)) {
        return null;
    }
    $data = json_decode((string)file_get_contents($path), true);
    return is_array($data) ? $data : null;
}

/**
 * 案件の一覧（請求日の新しい順）。束の index.json（build_public.py が作る）を読み、無ければ case.json を集める。
 * 1 件は id・group（国・都道府県・その他）・subgroup（府省・団体）・agency・agency_code・title・route・requested_on・
 * summary・tags（分野の鍵）・documents（件数）・pages。
 *
 * @return list<array<string,mixed>>
 */
function gyosei_cases(): array
{
    $cases = [];
    $index = gyosei_read_json(gyosei_data_dir() . DIRECTORY_SEPARATOR . 'index.json');
    if ($index !== null) {
        foreach ((array)($index['cases'] ?? []) as $item) {
            if (is_array($item) && preg_match(GYOSEI_ID_PATTERN, (string)($item['id'] ?? '')) === 1) {
                $cases[] = $item;
            }
        }
    } else {
        foreach (glob(gyosei_data_dir() . DIRECTORY_SEPARATOR . '*' . DIRECTORY_SEPARATOR . 'case.json') ?: [] as $path) {
            $case = gyosei_read_json($path);
            if ($case === null || preg_match(GYOSEI_ID_PATTERN, (string)($case['id'] ?? '')) !== 1) {
                continue;
            }
            $documents = (array)($case['documents'] ?? []);
            $cases[] = [
                'id' => $case['id'],
                'group' => (string)($case['group'] ?? ''),
                'subgroup' => (string)($case['subgroup'] ?? $case['agency'] ?? ''),
                'agency' => (string)($case['agency'] ?? ''),
                'agency_code' => (string)($case['agency_code'] ?? ''),
                'title' => (string)($case['title'] ?? ''),
                'route' => (string)($case['route'] ?? ''),
                'requested_on' => (string)($case['requested_on'] ?? ''),
                'summary' => (string)($case['summary'] ?? ''),
                'tags' => array_values(array_map('strval', (array)($case['tags'] ?? []))),
                'documents' => count($documents),
                'pages' => array_sum(array_map(static fn($doc): int => (int)($doc['pages'] ?? 0), $documents)),
            ];
        }
    }
    usort($cases, static fn(array $a, array $b): int => strcmp((string)($b['requested_on'] ?? ''), (string)($a['requested_on'] ?? '')));
    return $cases;
}

/**
 * 分野のタグの決まり（index.json の tags、台帳の順）。鍵 → label・description。index.json が無ければ空。
 *
 * @return array<string, array{label:string, description:string}>
 */
function gyosei_tags(): array
{
    $index = gyosei_read_json(gyosei_data_dir() . DIRECTORY_SEPARATOR . 'index.json');
    $tags = [];
    foreach ((array)($index['tags'] ?? []) as $item) {
        $key = is_array($item) ? (string)($item['key'] ?? '') : '';
        if (preg_match('/^[a-z][a-z0-9_-]*$/', $key) === 1) {
            $tags[$key] = ['label' => (string)($item['label'] ?? $key), 'description' => (string)($item['description'] ?? '')];
        }
    }
    return $tags;
}

/**
 * 分野ごとの件数。決まりの順で、1 件も無い分野は出さない。
 *
 * @param list<array<string,mixed>> $cases
 * @param array<string, array{label:string, description:string}> $tags
 * @return array<string,int>
 */
function gyosei_tag_counts(array $cases, array $tags): array
{
    $counts = [];
    foreach (array_keys($tags) as $key) {
        $count = count(array_filter($cases, static fn(array $case): bool => in_array($key, (array)($case['tags'] ?? []), true)));
        if ($count > 0) {
            $counts[$key] = $count;
        }
    }
    return $counts;
}

/** 地域の鍵（URL の area=）。国は kuni、都道府県は団体コードの上 2 桁（01〜47）、ほかは sonota。 */
function gyosei_area_key(array $case): string
{
    $group = (string)($case['group'] ?? '');
    if ($group === '国') {
        return 'kuni';
    }
    if ($group !== '' && $group !== 'その他' && preg_match('/^(\d{2})\d{3}$/', (string)($case['agency_code'] ?? ''), $m) === 1) {
        return $m[1];
    }
    return 'sonota';
}

/** 案件の年（請求した日。ウェブは保存した日、ほかは手に入れた日）。分からなければ空。 */
function gyosei_case_year(array $case): string
{
    $year = substr((string)($case['requested_on'] ?? ''), 0, 4);
    return preg_match('/^\d{4}$/', $year) === 1 && $year !== '0000' ? $year : '';
}

/**
 * 年ごとの件数。新しい年から。年の分からない物は数えない。
 *
 * @param list<array<string,mixed>> $cases
 * @return array<string,int>
 */
function gyosei_year_counts(array $cases): array
{
    $counts = [];
    foreach ($cases as $case) {
        $year = gyosei_case_year($case);
        if ($year !== '') {
            $counts[$year] = ($counts[$year] ?? 0) + 1;
        }
    }
    krsort($counts, SORT_STRING);
    return $counts;
}

/**
 * 地域の中を団体（府省・自治体）ごとに分け、団体の中を年ごとに分ける。順は gyosei_case_groups() の並びのまま
 * （県を先に、市町村はコードの順、年は新しい順）。
 *
 * @param list<array<string,mixed>> $cases gyosei_case_groups() の 1 地域の cases
 * @return list<array{name:string,count:int,years:list<array{year:string,cases:list<array<string,mixed>>}>}>
 */
function gyosei_agency_years(array $cases): array
{
    $agencies = [];
    foreach ($cases as $case) {
        $name = (string)(($case['subgroup'] ?? '') !== '' ? $case['subgroup'] : ($case['agency'] ?? ''));
        $agencies[$name][gyosei_case_year($case)][] = $case;
    }
    $result = [];
    foreach ($agencies as $name => $years) {
        $items = [];
        foreach ($years as $year => $yearCases) {
            $items[] = ['year' => (string)$year, 'cases' => $yearCases];
        }
        $result[] = ['name' => (string)$name, 'count' => array_sum(array_map('count', $years)), 'years' => $items];
    }
    return $result;
}

/**
 * 一覧を国・都道府県（団体コードの順）・その他に分ける。中は府省・団体ごと、その中は請求日の新しい順。
 * key は URL の area=（gyosei_area_key()）。
 *
 * @param list<array<string,mixed>> $cases
 * @return list<array{key:string,name:string,cases:list<array<string,mixed>>}>
 */
function gyosei_case_groups(array $cases): array
{
    $groups = [];
    $order = [];
    foreach ($cases as $case) {
        $name = (string)($case['group'] ?? '') !== '' ? (string)$case['group'] : 'その他';
        $groups[$name][] = $case;
        $code = (string)($case['agency_code'] ?? '');
        $rank = $name === '国' ? '0' : ($name === 'その他' ? '9' : '1' . substr($code . '00', 0, 2));
        $order[$name] = min($order[$name] ?? $rank, $rank);
    }
    uksort($groups, static fn(string $a, string $b): int => strcmp($order[$a], $order[$b]) ?: strcmp($a, $b));
    $result = [];
    foreach ($groups as $name => $items) {
        usort($items, static function (array $a, array $b): int {
            // 都道府県そのもの → 同じコードのほかの団体（県の法人など）→ 市町村（コードの順）
            $self = static fn(array $case): int => (string)($case['subgroup'] ?? '') === (string)($case['group'] ?? '') ? 0 : 1;
            $prefecture = static fn(array $case): int => str_ends_with((string)($case['agency_code'] ?? ''), '000') ? 0 : 1;
            return $prefecture($a) <=> $prefecture($b)
                ?: $self($a) <=> $self($b)
                ?: strcmp((string)($a['agency_code'] ?? ''), (string)($b['agency_code'] ?? ''))
                ?: strcmp((string)($a['subgroup'] ?? ''), (string)($b['subgroup'] ?? ''))
                ?: strcmp((string)($b['requested_on'] ?? ''), (string)($a['requested_on'] ?? ''));
        });
        $result[] = ['key' => gyosei_area_key($items[0]), 'name' => $name, 'cases' => $items];
    }
    return $result;
}

/** 案件の日付の見出し。請求したものは「請求した日」、ウェブは「保存した日」、ほかは「手に入れた日」。 */
function gyosei_date_heading(array $case): string
{
    $route = (string)($case['route'] ?? '');
    if (in_array($route, ['公開請求', '公開申出', '司法行政文書開示申出', '事務文書開示請求'], true)) {
        return '請求した日';
    }
    return $route === 'ウェブ' ? '保存した日' : '入手した日';
}

/** @return array<string,mixed>|null */
function gyosei_case(string $id): ?array
{
    if (preg_match(GYOSEI_ID_PATTERN, $id) !== 1) {
        return null;
    }
    $case = gyosei_read_json(gyosei_data_dir() . DIRECTORY_SEPARATOR . $id . DIRECTORY_SEPARATOR . 'case.json');
    return $case !== null && ($case['id'] ?? '') === $id ? $case : null;
}

/** @return array<string,mixed>|null 案件の documents のうち file が <doc>.pdf のもの */
function gyosei_document(array $case, string $doc): ?array
{
    if (preg_match(GYOSEI_DOC_PATTERN, $doc) !== 1) {
        return null;
    }
    foreach ((array)($case['documents'] ?? []) as $document) {
        if (is_array($document) && ($document['file'] ?? '') === $doc . '.pdf') {
            return $document;
        }
    }
    return null;
}

/** @return list<string> 頁ごとの文字（文字起こしの Markdown か、OCR のそのままの文字） */
function gyosei_document_pages(array $case, array $document): array
{
    return gyosei_document_text($case, $document)['pages'];
}

/**
 * 頁ごとの文字と、その書き方（markdown＝文字起こし、plain＝OCR のそのままの行）。
 *
 * @return array{pages:list<string>,format:string}
 */
function gyosei_document_text(array $case, array $document): array
{
    $text = (string)($document['text'] ?? '');
    if (preg_match('/^[0-9]{2,3}\.json$/', $text) !== 1) {
        return ['pages' => [], 'format' => 'plain'];
    }
    $data = gyosei_read_json(gyosei_data_dir() . DIRECTORY_SEPARATOR . (string)$case['id'] . DIRECTORY_SEPARATOR . $text);
    return [
        'pages' => array_values(array_map('strval', (array)($data['pages'] ?? []))),
        'format' => ($data['format'] ?? 'markdown') === 'plain' ? 'plain' : 'markdown',
    ];
}

/** OCR のそのままの文字を HTML にする。行はそのまま改行、空いた行で段落を分ける。すべてエスケープする。 */
function gyosei_render_plain(string $text): string
{
    $out = [];
    foreach (preg_split('/\R{2,}/u', trim($text)) ?: [] as $block) {
        $lines = array_filter(array_map('trim', preg_split('/\R/u', $block) ?: []), static fn(string $line): bool => $line !== '');
        if ($lines !== []) {
            $out[] = '<p>' . implode('<br>', array_map(static fn(string $line): string => htmlspecialchars($line, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8'), $lines)) . '</p>';
        }
    }
    return implode("\n", $out);
}

function gyosei_pdf_url(array $case, array $document): string
{
    return '/data/gyosei/' . rawurlencode((string)$case['id']) . '/' . rawurlencode((string)$document['file']);
}

function gyosei_doc_id(array $document): string
{
    return basename((string)($document['file'] ?? ''), '.pdf');
}

/** 文書の名前。「部分公開_田島支所」→「部分公開（田島支所）」のように、補足の 2 つ目からを括弧に入れる。 */
function gyosei_document_label(array $document): string
{
    $detail = (string)($document['detail'] ?? '');
    if ($detail === '') {
        return (string)($document['kind'] ?? '');
    }
    $parts = explode('_', $detail);
    $head = array_shift($parts);
    return $parts === [] ? $head : $head . '（' . implode('・', $parts) . '）';
}

function gyosei_date_label(string $date): string
{
    if (preg_match('/^(\d{4})-(\d{2})-(\d{2})$/', $date, $m) !== 1) {
        return $date;
    }
    if ($m[2] === '00') {
        return $m[1] . '年';
    }
    if ($m[3] === '00') {
        return $m[1] . '年' . (int)$m[2] . '月';
    }
    return $m[1] . '年' . (int)$m[2] . '月' . (int)$m[3] . '日';
}

function gyosei_bytes_label(int $bytes): string
{
    if ($bytes >= 1000000) {
        return number_format($bytes / 1000000, 1) . 'MB';
    }
    return max(1, (int)round($bytes / 1000)) . 'KB';
}

/**
 * 表の欄の長さの区分。全角 6 文字までは無印（折り返さない）、20 文字までは ocr-m、それより長ければ ocr-l。
 * 狭い画面で列が 1 文字幅まで縮まないように、gyosei.css が最低の幅を付ける。
 */
function gyosei_ocr_cell_class(string $cell): string
{
    $width = 0;
    foreach (preg_split('/<br\s*\/?>/i', str_replace('**', '', $cell)) ?: [] as $line) {
        $width = max($width, mb_strwidth(trim($line), 'UTF-8'));
    }
    return $width <= 12 ? '' : ($width <= 40 ? ' class="ocr-m"' : ' class="ocr-l"');
}

/**
 * 文字起こしの Markdown を HTML にする。mimi-ocr の書き方（見出し・表・太字・`### --右` の寄せの印）だけを扱う。
 * 中身はすべてエスケープし、表の中の <br> だけを改行に戻す。
 */
function gyosei_render_ocr(string $markdown): string
{
    $h = static fn(string $value): string => htmlspecialchars($value, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
    $inline = static function (string $value) use ($h): string {
        $html = $h(trim($value));
        $html = preg_replace('/&lt;br\s*\/?&gt;/i', '<br>', $html) ?? $html;
        return preg_replace('/\*\*(.+?)\*\*/u', '<strong>$1</strong>', $html) ?? $html;
    };
    $out = [];
    $paragraph = [];
    $table = [];
    $flushParagraph = static function () use (&$paragraph, &$out): void {
        if ($paragraph !== []) {
            $out[] = '<p>' . implode('<br>', $paragraph) . '</p>';
            $paragraph = [];
        }
    };
    $flushTable = static function () use (&$table, &$out, $inline): void {
        if ($table === []) {
            return;
        }
        $rows = '';
        foreach ($table as $line) {
            $cells = explode('|', trim(trim($line), '|'));
            if (preg_match('/^\s*:?-{2,}:?\s*$/', $cells[0] ?? '') === 1) {
                continue; // 見出しの下の区切り
            }
            $rows .= '<tr>' . implode('', array_map(static fn(string $cell): string => '<td' . gyosei_ocr_cell_class($cell) . '>' . $inline($cell) . '</td>', $cells)) . '</tr>';
        }
        $out[] = '<div class="table-scroll"><table class="ocr-table">' . $rows . '</table></div>';
        $table = [];
    };
    foreach (preg_split('/\R/u', $markdown) ?: [] as $line) {
        if (preg_match('/^###\s*--/u', $line) === 1) {
            continue; // 寄せ（右・左）の印
        }
        if (str_starts_with(ltrim($line), '|')) {
            $flushParagraph();
            $table[] = $line;
            continue;
        }
        $flushTable();
        if (trim($line) === '') {
            $flushParagraph();
            continue;
        }
        if (preg_match('/^#{1,6}\s+(.*)$/u', $line, $m) === 1) {
            $flushParagraph();
            $out[] = '<p class="ocr-heading">' . $inline($m[1]) . '</p>';
            continue;
        }
        $paragraph[] = $inline($line);
    }
    $flushTable();
    $flushParagraph();
    return implode("\n", $out);
}
