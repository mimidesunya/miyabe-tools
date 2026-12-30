<?php
declare(strict_types=1);

// 入札の分析（/nyusatsu/）。自治体ごとに、公開されている入札結果を同じ物差しで調べた結果を載せる。
//
// 頁の元は lib/nyusatsu/<名前>.md（1 自治体 1 枚）。数字の計算と文の組み立てはリポジトリの外の台本でしていて、
// ここは読み込んで出すだけ。頭の欄・本文の Markdown・下書きの扱いは調査メモ（lib/notes.php）と同じ。
// 決まりは doc/nyusatsu.md。

require_once __DIR__ . DIRECTORY_SEPARATOR . 'notes.php';
require_once __DIR__ . DIRECTORY_SEPARATOR . 'municipalities.php';

/** 判定。一覧はこの順に並べる。 */
const NYUSATSU_VERDICTS = [
    'fushin' => '不審な点あり',
    'kininaru' => '気になる点あり',
    'nashi' => '不審な点は見つからなかった',
    'tarinai' => 'データ不足のため判定なし',
];

/**
 * ページのない市町村と、その理由。ページのある都県だけを載せる（東京都内の区市町村と茨城県は、画面にまとめて書いてある）。
 * ページを足したらここから消す。tests/nyusatsu_test.php が、ページとこの一覧で都県の全市町村がそろうかを見る。
 *
 * @var array<string, list<array{places: list<string>, reason: string}>>
 */
const NYUSATSU_MISSING = [
    '埼玉県' => [
        ['places' => ['越生町', '滑川町'], 'reason' => '公式サイトのPDFに各社の応札額まで掲載されているが、まだ集計していない'],
    ],
    '千葉県' => [
        ['places' => ['松戸市', '流山市', '我孫子市', '多古町'], 'reason' => '公式サイトのPDFに各社の応札額まで掲載されているが、まだ集計していない'],
        ['places' => ['神崎町'], 'reason' => '公式サイトで入札結果が見つからない'],
    ],
    '富山県' => [
        ['places' => ['朝日町'], 'reason' => '公式サイトのPDFやExcelに各社の応札額まで掲載されているが、まだ集計していない'],
        ['places' => ['舟橋村'], 'reason' => '公式サイトで入札結果が見つからない'],
    ],
    '静岡県' => [
        ['places' => ['松崎町'], 'reason' => '予定価格250万円以上の工事の入札結果は、役場の産業建設課で閲覧する方式で、公式サイトには掲載されていない'],
    ],
    '岡山県' => [
        ['places' => ['岡山市'], 'reason' => '市の入札結果のシステムが、プログラムによる収集を受け付けない。公式サイトに掲載されている業務委託などの結果は、予定価格にあたる「許容価格」がほとんど非公表'],
    ],
    '熊本県' => [
        ['places' => ['湯前町', '水上村', '五木村'], 'reason' => '公式サイトのPDFに各社の応札額まで掲載されているが、まだ集計していない'],
        ['places' => ['水俣市', '産山村', '芦北町', '山江村'], 'reason' => '公式サイトの入札結果に、落札した会社の金額しか掲載されていない'],
        ['places' => ['錦町'], 'reason' => '公式サイトの入札結果が手書きの書類の画像で、予定価格が記載されていない'],
        ['places' => ['津奈木町'], 'reason' => '公式サイトに随意契約の一覧はあるが、入札結果が見つからない'],
        ['places' => ['相良村'], 'reason' => '公式サイトがプログラムによる収集を受け付けず、入札結果が公開されているかを確認できていない'],
    ],
    '群馬県' => [
        ['places' => ['太田市', '富岡市', '榛東村', '甘楽町', '川場村'], 'reason' => '公式サイトのPDFに各社の応札額まで掲載されているが、まだ集計していない'],
        ['places' => ['上野村', '神流町', '南牧村'], 'reason' => '公式サイトで入札結果が見つからない'],
    ],
];

function nyusatsu_dir(): string
{
    $override = getenv('MIYABE_NYUSATSU_DIR');
    return is_string($override) && $override !== '' ? $override : __DIR__ . DIRECTORY_SEPARATOR . 'nyusatsu';
}

/**
 * 1 自治体を読む。無い・名前がおかしい・判定の値がおかしい・下書きで出さないときは null。
 *
 * @return array{slug: string, title: string, place: string, pref: string, municipality: string, verdict: string, date: string, period: string, cases: int, order: int, summary: string, chance: string, normal: string, draft: bool, body: string}|null
 */
function nyusatsu_load(string $slug): ?array
{
    if (preg_match(NOTES_SLUG_PATTERN, $slug) !== 1) {
        return null;
    }
    $file = nyusatsu_dir() . DIRECTORY_SEPARATOR . $slug . '.md';
    if (!is_file($file)) {
        return null;
    }
    $parsed = notes_parse((string)file_get_contents($file));
    $meta = $parsed['meta'];
    $verdict = (string)($meta['verdict'] ?? '');
    if (!isset(NYUSATSU_VERDICTS[$verdict])) {
        return null;
    }
    $item = [
        'slug' => $slug,
        'title' => (string)($meta['title'] ?? $slug),
        'place' => (string)($meta['place'] ?? ''),
        'pref' => (string)($meta['pref'] ?? ''),
        'municipality' => (string)($meta['municipality'] ?? ''),
        'verdict' => $verdict,
        'date' => (string)($meta['date'] ?? ''),
        'period' => (string)($meta['period'] ?? ''),
        'cases' => (int)($meta['cases'] ?? 0),
        'order' => (int)($meta['order'] ?? 0),
        'summary' => (string)($meta['summary'] ?? ''),
        'chance' => (string)($meta['chance'] ?? ''),
        'normal' => (string)($meta['normal'] ?? ''),
        'draft' => in_array(strtolower((string)($meta['draft'] ?? '')), ['true', 'yes', '1'], true),
        'body' => $parsed['body'],
    ];
    if ($item['draft'] && !notes_show_drafts()) {
        return null;
    }
    return $item;
}

/**
 * 載せる自治体を都道府県ごと・判定ごとに分ける。都道府県は国のコードの順、判定の中は自治体の順（order）。空の判定は入れない。
 *
 * @return array<string, array<string, list<array{slug: string, title: string, place: string, pref: string, municipality: string, verdict: string, date: string, period: string, cases: int, order: int, summary: string, chance: string, normal: string, draft: bool, body: string}>>>
 */
function nyusatsu_by_prefecture(): array
{
    $prefs = [];
    foreach (glob(nyusatsu_dir() . DIRECTORY_SEPARATOR . '*.md') ?: [] as $file) {
        $item = nyusatsu_load(basename($file, '.md'));
        if ($item !== null) {
            $prefs[$item['pref']] ??= array_fill_keys(array_keys(NYUSATSU_VERDICTS), []);
            $prefs[$item['pref']][$item['verdict']][] = $item;
        }
    }
    foreach ($prefs as &$groups) {
        foreach ($groups as &$items) {
            usort($items, static fn(array $a, array $b): int => [$a['order'], $a['slug']] <=> [$b['order'], $b['slug']]);
        }
        unset($items);
        $groups = array_filter($groups, static fn(array $items): bool => $items !== []);
    }
    unset($groups);
    $codes = array_flip(municipality_prefecture_names());
    uksort($prefs, static fn(string $a, string $b): int => (int)($codes[$a] ?? 99) <=> (int)($codes[$b] ?? 99));
    return $prefs;
}
