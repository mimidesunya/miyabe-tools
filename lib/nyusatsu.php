<?php
declare(strict_types=1);

// 入札の分析（/nyusatsu/）。自治体ごとに、公開されている入札結果を同じ物差しで調べた結果を載せる。
//
// 頁の元は lib/nyusatsu/<名前>.md（1 自治体 1 枚）。数字の計算と文の組み立てはリポジトリの外の台本でしていて、
// ここは読み込んで出すだけ。頭の欄・本文の Markdown・下書きの扱いは調査メモ（lib/notes.php）と同じ。
// 決まりは doc/nyusatsu.md。

require_once __DIR__ . DIRECTORY_SEPARATOR . 'notes.php';
require_once __DIR__ . DIRECTORY_SEPARATOR . 'municipalities.php';
require_once __DIR__ . DIRECTORY_SEPARATOR . 'nyusatsu_missing.php';

/** 判定。一覧はこの順に並べる。 */
const NYUSATSU_VERDICTS = [
    'fushin' => '不審な点あり',
    'kininaru' => '気になる点あり',
    'nashi' => '不審な点は見つからなかった',
    'tarinai' => 'データ不足のため判定なし',
];

/** 表の見出しに使う短い判定。 */
const NYUSATSU_VERDICT_SHORT = [
    'fushin' => '不審',
    'kininaru' => '気になる',
    'nashi' => '見つからず',
    'tarinai' => '判定なし',
];

/** 都道府県の一覧ページの名前（/nyusatsu/tokyo/ など）。1 自治体のページと同じ場所に並ぶので、名前を重ねない。 */
const NYUSATSU_PREF_SLUGS = [
    'hokkaido' => '北海道', 'aomori' => '青森県', 'iwate' => '岩手県', 'miyagi' => '宮城県', 'akita' => '秋田県',
    'yamagata' => '山形県', 'fukushima' => '福島県', 'ibaraki' => '茨城県', 'tochigi' => '栃木県', 'gunma' => '群馬県',
    'saitama' => '埼玉県', 'chiba' => '千葉県', 'tokyo' => '東京都', 'kanagawa' => '神奈川県', 'niigata' => '新潟県',
    'toyama' => '富山県', 'ishikawa' => '石川県', 'fukui' => '福井県', 'yamanashi' => '山梨県', 'nagano' => '長野県',
    'gifu' => '岐阜県', 'shizuoka' => '静岡県', 'aichi' => '愛知県', 'mie' => '三重県', 'shiga' => '滋賀県',
    'kyoto' => '京都府', 'osaka' => '大阪府', 'hyogo' => '兵庫県', 'nara' => '奈良県', 'wakayama' => '和歌山県',
    'tottori' => '鳥取県', 'shimane' => '島根県', 'okayama' => '岡山県', 'hiroshima' => '広島県', 'yamaguchi' => '山口県',
    'tokushima' => '徳島県', 'kagawa' => '香川県', 'ehime' => '愛媛県', 'kochi' => '高知県', 'fukuoka' => '福岡県',
    'saga' => '佐賀県', 'nagasaki' => '長崎県', 'kumamoto' => '熊本県', 'oita' => '大分県', 'miyazaki' => '宮崎県',
    'kagoshima' => '鹿児島県', 'okinawa' => '沖縄県',
];

/** 都道府県の一覧ページの URL。名前が分からなければ空。 */
function nyusatsu_pref_url(string $pref): string
{
    $slug = array_search($pref, NYUSATSU_PREF_SLUGS, true);
    return is_string($slug) ? '/nyusatsu/' . $slug . '/' : '';
}

/**
 * 都道府県を地方ごとに分ける。地方の区分は自治体一覧（/municipalities/）と同じ。
 *
 * @param list<string> $prefs
 * @return array<string, list<string>> 地方の名前 => 都道府県の名前
 */
function nyusatsu_prefs_by_region(array $prefs): array
{
    $codes = array_flip(municipality_prefecture_names());
    $regions = [];
    foreach (municipality_region_names() as $key => $name) {
        $in = array_values(array_filter($prefs, static fn(string $pref): bool => isset($codes[$pref]) && municipality_region_for_prefecture($codes[$pref]) === $key));
        if ($in !== []) {
            $regions[$name] = $in;
        }
    }
    return $regions;
}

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
 * $only に都道府県の名前を渡すと、その都道府県だけを返す。ほかの都道府県のコードで始まるファイルは読まない。
 *
 * @return array<string, array<string, list<array{slug: string, title: string, place: string, pref: string, municipality: string, verdict: string, date: string, period: string, cases: int, order: int, summary: string, chance: string, normal: string, draft: bool, body: string}>>>
 */
function nyusatsu_by_prefecture(string $only = ''): array
{
    $codes = array_flip(municipality_prefecture_names());
    $onlyCode = $only !== '' ? sprintf('%02d', (int)($codes[$only] ?? 0)) : '';
    $prefs = [];
    foreach (glob(nyusatsu_dir() . DIRECTORY_SEPARATOR . '*.md') ?: [] as $file) {
        $name = basename($file, '.md');
        if ($onlyCode !== '' && preg_match('/^(\d{2})\d{3}-/', $name, $m) === 1 && $m[1] !== $onlyCode) {
            continue;
        }
        $item = nyusatsu_load($name);
        if ($item !== null && ($only === '' || $item['pref'] === $only)) {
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
    uksort($prefs, static fn(string $a, string $b): int => (int)($codes[$a] ?? 99) <=> (int)($codes[$b] ?? 99));
    return $prefs;
}
