<?php
declare(strict_types=1);

// 調査メモ（/notes/）。会議録などを調べて分かったことを、ときどき短くまとめて載せる。
//
// 記事は lib/notes/<名前>.md に 1 本ずつ置く。頭に「---」で挟んだ欄（title・date など）を書き、
// その下に本文を Markdown で書く。書き方の決まりは doc/notes.md。
// 本文の Markdown は、ここで扱う書き方（見出し・段落・箇条書き・表・注記・太字・リンク）だけを HTML にし、
// それ以外の文字はすべてエスケープする。

const NOTES_SLUG_PATTERN = '/^[a-z0-9][a-z0-9-]{0,80}$/';
// 本文の図の行（![説明](名前.svg)）。名前は nginx（/notes/img/）と dev/preview/router.php の決まりと同じ。
const NOTES_FIGURE_PATTERN = '/^!\[([^\[\]]*)\]\(([a-z0-9][a-z0-9-]{0,80}\.(?:svg|png))\)$/u';

function notes_dir(): string
{
    $override = getenv('MIYABE_NOTES_DIR');
    return is_string($override) && $override !== '' ? $override : __DIR__ . DIRECTORY_SEPARATOR . 'notes';
}

/**
 * 下書き（draft: true）も出すか。手元の確かめ（dev/preview/router.php が環境変数を付ける）と、
 * 本番で LINE でログインした管理者（公開する前に読むため）だけに出す。
 * ログインしていない人のためにセッションを開かないよう、セッションの Cookie があるときだけ管理者かを見る。
 */
function notes_show_drafts(): bool
{
    if (getenv('MIYABE_NOTES_SHOW_DRAFTS') === '1') {
        return true;
    }
    if (PHP_SAPI === 'cli' || !isset($_COOKIE[session_name()])) {
        return false;
    }
    static $show = null;
    if ($show !== null) {
        return $show;
    }
    require_once dirname(__DIR__) . '/domains/election_poster_boards/php/runtime.php';
    $show = poster_boards_is_admin(poster_boards_current_user());
    if ($show) {
        // 下書きを見せた応答は控えに残さない
        header('Cache-Control: private, no-store');
        header('X-Robots-Tag: noindex, nofollow, noarchive');
    }
    return $show;
}

/** 下書きの記事だけ（ログインのポータルの管理者の欄に出す）。下書きを見られない人には空。 */
function notes_drafts(): array
{
    if (!notes_show_drafts()) {
        return [];
    }
    return array_values(array_filter(notes_all(), static fn(array $note): bool => $note['draft']));
}

function notes_h(?string $value): string
{
    return htmlspecialchars($value ?? '', ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
}

/**
 * 頭の欄と本文に分ける。欄は「名前: 値」の 1 行ずつ。
 *
 * @return array{meta: array<string, string>, body: string}
 */
function notes_parse(string $text): array
{
    $text = str_replace(["\r\n", "\r"], "\n", $text);
    if (str_starts_with($text, "\u{FEFF}")) {
        $text = substr($text, 3);
    }
    $meta = [];
    if (preg_match('/^---\n(.*?)\n---\n?/s', $text, $m) === 1) {
        foreach (explode("\n", $m[1]) as $line) {
            if (preg_match('/^([a-z_]+):\s*(.*)$/', trim($line), $kv) === 1) {
                $meta[$kv[1]] = trim($kv[2]);
            }
        }
        $text = substr($text, strlen($m[0]));
    }
    return ['meta' => $meta, 'body' => $text];
}

/**
 * 1 本を読む。無い・名前がおかしい・下書きで出さないときは null。
 * $withDrafts を false にすると、管理者かどうかを調べずに（セッションを開かずに）下書きを除く。
 *
 * @return array{slug: string, title: string, date: string, updated: string, place: string, municipality: string, summary: string, draft: bool, body: string}|null
 */
function notes_load(string $slug, bool $withDrafts = true): ?array
{
    if (preg_match(NOTES_SLUG_PATTERN, $slug) !== 1) {
        return null;
    }
    $file = notes_dir() . DIRECTORY_SEPARATOR . $slug . '.md';
    if (!is_file($file)) {
        return null;
    }
    $parsed = notes_parse((string)file_get_contents($file));
    $meta = $parsed['meta'];
    $note = [
        'slug' => $slug,
        'title' => (string)($meta['title'] ?? $slug),
        'date' => (string)($meta['date'] ?? ''),
        'updated' => (string)($meta['updated'] ?? ''),
        'place' => (string)($meta['place'] ?? ''),
        'municipality' => (string)($meta['municipality'] ?? ''),
        'summary' => (string)($meta['summary'] ?? ''),
        'draft' => in_array(strtolower((string)($meta['draft'] ?? '')), ['true', 'yes', '1'], true),
        'body' => $parsed['body'],
    ];
    if ($note['draft'] && (!$withDrafts || !notes_show_drafts())) {
        return null;
    }
    return $note;
}

/**
 * 載せる記事を新しい順に。
 *
 * @return list<array{slug: string, title: string, date: string, updated: string, place: string, municipality: string, summary: string, draft: bool, body: string}>
 */
function notes_all(bool $withDrafts = true): array
{
    $notes = [];
    foreach (glob(notes_dir() . DIRECTORY_SEPARATOR . '*.md') ?: [] as $file) {
        $note = notes_load(basename($file, '.md'), $withDrafts);
        if ($note !== null) {
            $notes[] = $note;
        }
    }
    usort($notes, static fn(array $a, array $b): int => [$b['date'], $b['slug']] <=> [$a['date'], $a['slug']]);
    return $notes;
}

/** 2026-12-04 → 2026年12月4日。形が違えばそのまま。 */
function notes_format_date(string $date): string
{
    if (preg_match('/^(\d{4})-(\d{2})-(\d{2})$/', $date, $m) !== 1) {
        return $date;
    }
    return $m[1] . '年' . (int)$m[2] . '月' . (int)$m[3] . '日';
}

/** 行の中の書き方。太字（**…**）とリンク（[文字](URL)）だけ。URL は http(s) かサイト内（/ で始まる）に限る。 */
function notes_render_inline(string $text): string
{
    $html = notes_h($text);
    $html = preg_replace_callback(
        '/\[([^\[\]]+)\]\(((?:https?:\/\/|\/)[^\s()]*)\)/u',
        static function (array $m): string {
            $external = !str_starts_with($m[2], '/');
            return '<a href="' . $m[2] . '"' . ($external ? ' target="_blank" rel="noopener"' : '') . '>' . $m[1] . '</a>';
        },
        $html
    ) ?? $html;
    return preg_replace('/\*\*(.+?)\*\*/u', '<strong>$1</strong>', $html) ?? $html;
}

/** 表の欄の長さ（半角 1・全角 2）。太字の印とリンク先は数えない。 */
function notes_cell_width(string $cell): int
{
    return mb_strwidth(notes_cell_text($cell), 'UTF-8');
}

/** 欄の文字だけ（太字の印とリンク先を外す）。 */
function notes_cell_text(string $cell): string
{
    return str_replace('**', '', preg_replace('/\[([^\[\]]+)\]\([^\s()]*\)/u', '$1', $cell) ?? $cell);
}

/**
 * 表を HTML にする。狭い画面で列が 1 文字幅まで縮まないよう、列の数と欄の長さで印を付ける（見た目は site.css の .notes-body）。
 * - table-stack: 3 列以上で欄が長い表。スマホでは列に分けず、1 行ずつ積み重ねる（列の名前は data-label から出す）
 * - table-cols: 3 列以上で欄が短い表。スマホでも表のまま
 * - table-long-first: 2 列で、1 列目が長い表。スマホでは 1 列目を折り返す
 *
 * @param list<string>|null $head
 * @param list<list<string>> $rows
 */
function notes_render_table(?array $head, array $rows): string
{
    $widths = [];
    foreach ($rows as $cells) {
        foreach ($cells as $i => $cell) {
            $widths[$i] = max($widths[$i] ?? 0, notes_cell_width($cell));
        }
    }
    $class = '';
    if (count($widths) >= 3) {
        $class = $head !== null && array_sum($widths) > 40 ? 'table-stack' : 'table-cols';
    } elseif (count($widths) === 2 && $widths[0] > 16) {
        $class = 'table-long-first';
    }
    $html = '<div class="table-scroll"><table' . ($class !== '' ? ' class="' . $class . '"' : '') . '>';
    if ($head !== null) {
        $html .= '<thead><tr>' . implode('', array_map(static fn(string $cell): string => '<th scope="col">' . notes_render_inline($cell) . '</th>', $head)) . '</tr></thead>';
    }
    $html .= '<tbody>';
    foreach ($rows as $cells) {
        $html .= '<tr>';
        foreach ($cells as $i => $cell) {
            $attributes = '';
            $content = notes_render_inline($cell);
            if ($class === 'table-stack' && $i > 0) {
                $attributes = ' data-label="' . notes_h(notes_cell_text($head[$i] ?? '')) . '"';
                if ($widths[$i] <= 30) {
                    // 列の名前と横に並べるので、太字などで文字が分かれないよう 1 つにまとめる
                    $attributes = ' class="is-short"' . $attributes;
                    $content = $content !== '' ? '<span>' . $content . '</span>' : '';
                }
            }
            $html .= '<td' . $attributes . '>' . $content . '</td>';
        }
        $html .= '</tr>';
    }
    return $html . '</tbody></table></div>';
}

/**
 * 本文の Markdown を HTML にする。扱うのは次だけ。
 * 「## 」「### 」の見出し、段落（続く行はそのままつなぐ。日本語の文なので空白を挟まない）、
 * 「- 」の箇条書き、「1. 」の番号付き、「|」で始まる表（2 行目が区切りなら 1 行目を見出しにする）、
 * 「> 」の注記、1 行だけの「![説明](名前.svg)」の図（lib/notes/img/ のファイル。/notes/img/ で配る）。
 */
function notes_render_markdown(string $markdown): string
{
    $out = [];
    $paragraph = [];
    $list = null; // ['tag' => 'ul'|'ol', 'items' => list<string>]
    $table = [];
    $quote = [];

    $flush = static function () use (&$out, &$paragraph, &$list, &$table, &$quote): void {
        if ($paragraph !== []) {
            $out[] = '<p>' . notes_render_inline(implode('', $paragraph)) . '</p>';
            $paragraph = [];
        }
        if ($list !== null) {
            $items = array_map(static fn(string $item): string => '<li>' . notes_render_inline($item) . '</li>', $list['items']);
            $out[] = '<' . $list['tag'] . '>' . implode('', $items) . '</' . $list['tag'] . '>';
            $list = null;
        }
        if ($table !== []) {
            $rows = array_map(static fn(string $line): array => array_map('trim', explode('|', trim(trim($line), '|'))), $table);
            $head = null;
            if (count($rows) >= 2 && preg_match('/^:?-{1,}:?$/', $rows[1][0] ?? '') === 1) {
                $head = $rows[0];
                $rows = array_slice($rows, 2);
            }
            $out[] = notes_render_table($head, $rows);
            $table = [];
        }
        if ($quote !== []) {
            $out[] = '<div class="docs-note">' . notes_render_inline(implode('', $quote)) . '</div>';
            $quote = [];
        }
    };

    foreach (preg_split('/\R/u', $markdown) ?: [] as $line) {
        $trimmed = trim($line);
        if ($trimmed === '') {
            $flush();
            continue;
        }
        if (preg_match('/^(#{2,3})\s+(.+)$/u', $trimmed, $m) === 1) {
            $flush();
            $tag = strlen($m[1]) === 2 ? 'h2' : 'h3';
            $out[] = '<' . $tag . '>' . notes_render_inline($m[2]) . '</' . $tag . '>';
            continue;
        }
        // 図。ファイル名は lib/notes/img/ の中の名前だけ（外の URL やパスは受け付けず、文字のまま出す）。
        if (preg_match(NOTES_FIGURE_PATTERN, $trimmed, $m) === 1) {
            $flush();
            $alt = notes_h($m[1]);
            $out[] = '<figure class="notes-figure"><img src="/notes/img/' . $m[2] . '" alt="' . $alt . '" loading="lazy">'
                . ($alt !== '' ? '<figcaption>' . $alt . '</figcaption>' : '') . '</figure>';
            continue;
        }
        if (str_starts_with($trimmed, '|')) {
            if ($table === []) {
                $flush();
            }
            $table[] = $trimmed;
            continue;
        }
        if (preg_match('/^>\s?(.*)$/u', $trimmed, $m) === 1) {
            if ($quote === []) {
                $flush();
            }
            $quote[] = $m[1];
            continue;
        }
        if (preg_match('/^(?:([-*])|\d+\.)\s+(.+)$/u', $trimmed, $m) === 1) {
            $tag = $m[1] !== '' ? 'ul' : 'ol';
            if ($list === null || $list['tag'] !== $tag) {
                $flush();
                $list = ['tag' => $tag, 'items' => []];
            }
            $list['items'][] = $m[2];
            continue;
        }
        if ($list !== null || $table !== [] || $quote !== []) {
            $flush();
        }
        $paragraph[] = $trimmed;
    }
    $flush();
    return implode("\n", $out);
}
