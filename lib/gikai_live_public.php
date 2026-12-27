<?php
declare(strict_types=1);

require_once __DIR__ . '/gikai_live.php';

function gikai_live_public_text(mixed $value): string
{
    return is_string($value) ? trim($value) : '';
}

function gikai_live_public_h(mixed $value): string
{
    return htmlspecialchars((string)$value, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
}

/** 公開用には表示する項目だけを取り出す。events・transcribe.json・音声は読まない。 */
function gikai_live_public_session(string $id, ?string $root = null, ?array $meta = null): ?array
{
    if (!gikai_live_valid_id($id)) {
        return null;
    }
    $meta ??= gikai_live_read_json($id, 'meta.json', $root);
    if ($meta === null || ($meta['status'] ?? '') === 'empty') {
        return null;
    }
    $transcript = [];
    $until = 0.0;
    foreach (gikai_live_transcript($id, $root) as $line) {
        if ((float)$line['start'] < 0 || (float)$line['end'] <= (float)$line['start']) {
            continue;
        }
        $until = max($until, (float)$line['end']);
        $text = gikai_live_public_text($line['text'] ?? null);
        if ($text !== '' && empty($line['silent']) && empty($line['error'])) {
            $transcript[] = ['start' => (float)$line['start'], 'at' => gikai_live_public_text($line['at'] ?? null), 'text' => $text];
        }
    }
    // failed でも読める書き起こしがあれば出す。無音や失敗だけの物は出さない。
    if ($transcript === []) {
        return null;
    }
    usort($transcript, static fn(array $a, array $b): int => $a['start'] <=> $b['start']);
    $anchors = [];
    foreach ($transcript as &$line) {
        $anchor = 't-' . (int)floor($line['start']);
        $anchors[$anchor] = ($anchors[$anchor] ?? 0) + 1;
        $line['anchor'] = $anchor . ($anchors[$anchor] > 1 ? '-' . $anchors[$anchor] : '');
    }
    unset($line);
    $rawSummary = gikai_live_summary($id, $root) ?? [];
    $summary = [
        'headline' => gikai_live_public_text($rawSummary['headline'] ?? null),
        'overview' => gikai_live_public_text($rawSummary['overview'] ?? null),
        'until' => is_numeric($rawSummary['until'] ?? null) ? max(0, (float)$rawSummary['until']) : 0,
        'complete' => ($rawSummary['complete'] ?? false) === true,
        'topics' => [], 'decisions' => [],
    ];
    foreach (is_array($rawSummary['topics'] ?? null) ? $rawSummary['topics'] : [] as $topic) {
        if (!is_array($topic)) {
            continue;
        }
        $summary['topics'][] = [
            'start' => is_numeric($topic['start'] ?? null) ? max(0, (float)$topic['start']) : 0,
            'at' => gikai_live_public_text($topic['at'] ?? null),
            'title' => gikai_live_public_text($topic['title'] ?? null),
            'summary' => gikai_live_public_text($topic['summary'] ?? null),
            'speakers' => array_values(array_filter(array_map('gikai_live_public_text', is_array($topic['speakers'] ?? null) ? $topic['speakers'] : []))),
        ];
    }
    $summary['decisions'] = array_values(array_filter(array_map('gikai_live_public_text', is_array($rawSummary['decisions'] ?? null) ? $rawSummary['decisions'] : [])));
    $duration = $meta['audio_duration'] ?? $meta['duration'] ?? null;
    $duration = is_numeric($duration) ? max(0, (float)$duration) : $until;
    $live = ($meta['status'] ?? '') === 'recording';
    $updating = $live || ($meta['status'] ?? '') === 'finalizing'
        || $until + 1 < $duration || !$summary['complete'] || $summary['until'] + 1 < $until;
    return [
        'id' => $id, 'day' => explode('/', $id)[1],
        'council' => gikai_live_public_text($meta['council'] ?? null),
        'room_label' => gikai_live_public_text($meta['room_label'] ?? null),
        'title' => gikai_live_public_text($meta['title'] ?? null),
        'started_at' => gikai_live_public_text($meta['started_at'] ?? null),
        'ended_at' => $live ? '' : gikai_live_public_text($meta['ended_at'] ?? null),
        'duration' => $duration, 'until' => $until, 'live' => $live, 'updating' => $updating,
        'summary' => $summary, 'transcript' => $transcript,
    ];
}

/** @return list<array<string, mixed>> */
function gikai_live_public_sessions(?string $root = null, bool $withTranscript = false): array
{
    $items = [];
    foreach (gikai_live_sessions($root) as $meta) {
        $item = gikai_live_public_session($meta['id'], $root, $meta);
        if ($item !== null) {
            if (!$withTranscript) {
                unset($item['transcript']);
            }
            $items[] = $item;
        }
    }
    usort($items, static fn(array $a, array $b): int => strcmp($b['day'], $a['day']) ?: strcmp($b['started_at'], $a['started_at']));
    return $items;
}

function gikai_live_public_cache_control(array $sessions, bool $search = false): string
{
    if ($search) {
        return 'public, max-age=60';
    }
    foreach ($sessions as $session) {
        if ($session['updating']) {
            return 'public, max-age=60';
        }
    }
    return 'public, max-age=600';
}

/** 公開できる中継を優先し、無ければ最新の公開録音を返す。内部の項目を引き継がない。 */
function gikai_live_public_latest(?string $root = null): array
{
    $metas = gikai_live_sessions($root);
    usort($metas, static fn(array $a, array $b): int => strcmp(explode('/', $b['id'])[1], explode('/', $a['id'])[1])
        ?: strcmp((string)($b['started_at'] ?? ''), (string)($a['started_at'] ?? '')));
    $project = static function (array $session): array {
        return [
            'id' => $session['id'], 'day' => $session['day'],
            'council' => $session['council'], 'room_label' => $session['room_label'],
            'title' => $session['title'], 'url' => '/gikai-live/' . $session['id'] . '/',
            'lines' => array_map(static fn(array $line): array => [
                'start' => $line['start'], 'at' => $line['at'], 'text' => $line['text'],
            ], array_slice($session['transcript'], -6)) ?: [
                // 始まったばかりで書き起こしがまだ無い会議も、掲示板に出す
                ['start' => 0, 'at' => (string)($session['started_at'] ?? ''), 'text' => '書き起こしを準備中です（2〜3 分遅れで表示します）'],
            ],
        ];
    };
    $live = [];
    foreach ($metas as $meta) {
        if (($meta['status'] ?? '') !== 'recording') {
            continue;
        }
        $session = gikai_live_public_session($meta['id'], $root, $meta);
        if ($session !== null) {
            $live[] = $project($session);
        }
    }
    // 掲示板は開催中（中継中）の会議だけを全部出す。終わった会議は出さない（recent は互換のため null で残す）
    return ['live' => $live, 'recent' => null];
}

/** SSR と JSON で同じ公開データを使う。動く文字は読み上げ対象から外す。 */
function gikai_live_public_ticker(array $latest): string
{
    $items = $latest['live'];
    $h = 'gikai_live_public_h';
    $html = '<div class="gikai-ticker" data-gikai-ticker' . ($items === [] ? ' hidden' : '') . '>'
        . '<div class="gikai-ticker-rows">';
    foreach ($items as $item) {
        $label = '● 中継中 ' . ($item['room_label'] !== '' ? $item['room_label'] : $item['title']);
        $html .= '<a class="gikai-ticker-row" href="' . $h($item['url']) . '" data-id="' . $h($item['id'])
            . '" data-lines="' . $h(json_encode($item['lines'], JSON_UNESCAPED_UNICODE | JSON_INVALID_UTF8_SUBSTITUTE)) . '">'
            . '<span class="gikai-ticker-label">' . $h($label) . '</span>'
            . '<span class="gikai-ticker-window" aria-hidden="true"><span class="gikai-ticker-track">'
            . $h(implode(' ◆ ', array_column($item['lines'], 'text'))) . '</span>'
            . '<span class="gikai-ticker-still">' . $h($item['lines'][count($item['lines']) - 1]['text']) . '</span></span>'
            . '<span class="gikai-ticker-readable"><span>' . $h($item['council']) . '</span>';
        foreach ($item['lines'] as $line) {
            $html .= '<span>' . $h(gikai_live_public_time($line) . ' ' . $line['text']) . '</span>';
        }
        $html .= '</span></a>';
    }
    return $html . '</div><p class="gikai-ticker-note"' . ($items === [] ? ' hidden' : '')
        . '>自動の書き起こしのため誤りを含みます。公式の会議録ではありません。</p>'
        . '<button class="gikai-ticker-toggle" type="button" hidden>停止</button></div>';
}

/** 英数字と空白の幅をそろえる。文字数は変えず、抜粋は元の表記を残す。 */
function gikai_live_public_normalize(string $text): string
{
    return strtolower(mb_convert_kana($text, 'as', 'UTF-8'));
}

function gikai_live_public_query(mixed $query): string
{
    if (!is_string($query)) {
        return '';
    }
    return trim(mb_substr(mb_scrub($query, 'UTF-8'), 0, 100, 'UTF-8'));
}

/** @return list<string> */
function gikai_live_public_terms(string $query): array
{
    return array_values(array_unique(preg_split('/\s+/u', trim(gikai_live_public_normalize(gikai_live_public_query($query))), -1, PREG_SPLIT_NO_EMPTY) ?: []));
}

function gikai_live_public_matches(string $text, array $terms): bool
{
    if ($terms === []) {
        return false;
    }
    $normalized = gikai_live_public_normalize($text);
    foreach ($terms as $term) {
        if (!str_contains($normalized, $term)) {
            return false;
        }
    }
    return true;
}

/** 各検索語の最初の一致の前後を抜き出す。HTML は必ず逃がしてから mark を足す。 */
function gikai_live_public_excerpt(string $text, array $terms): string
{
    $normalized = gikai_live_public_normalize($text);
    $length = mb_strlen($text, 'UTF-8');
    $windows = [];
    foreach ($terms as $term) {
        $position = mb_strpos($normalized, $term, 0, 'UTF-8');
        if ($position !== false) {
            $windows[] = [max(0, $position - 35), min($length, $position + mb_strlen($term, 'UTF-8') + 65)];
        }
    }
    if ($windows === []) {
        return gikai_live_public_h(mb_substr($text, 0, 100, 'UTF-8')) . ($length > 100 ? '…' : '');
    }
    sort($windows);
    $merged = [];
    foreach ($windows as [$start, $end]) {
        $last = count($merged) - 1;
        if ($last >= 0 && $start <= $merged[$last][1]) {
            $merged[$last][1] = max($merged[$last][1], $end);
        } else {
            $merged[] = [$start, $end];
        }
    }
    usort($terms, static fn(string $a, string $b): int => mb_strlen($b, 'UTF-8') <=> mb_strlen($a, 'UTF-8'));
    $pattern = '/' . implode('|', array_map(static fn(string $term): string => preg_quote($term, '/'), $terms)) . '/u';
    $html = $merged[0][0] > 0 ? '…' : '';
    foreach ($merged as $index => [$start, $end]) {
        if ($index > 0) {
            $html .= '…';
        }
        $excerpt = mb_substr($text, $start, $end - $start, 'UTF-8');
        $normalExcerpt = gikai_live_public_normalize($excerpt);
        preg_match_all($pattern, $normalExcerpt, $matches, PREG_OFFSET_CAPTURE);
        $cursor = 0;
        foreach ($matches[0] as [$match, $byteOffset]) {
            $offset = mb_strlen(substr($normalExcerpt, 0, $byteOffset), 'UTF-8');
            $matchLength = mb_strlen($match, 'UTF-8');
            $html .= gikai_live_public_h(mb_substr($excerpt, $cursor, $offset - $cursor, 'UTF-8'));
            $html .= '<mark>' . gikai_live_public_h(mb_substr($excerpt, $offset, $matchLength, 'UTF-8')) . '</mark>';
            $cursor = $offset + $matchLength;
        }
        $html .= gikai_live_public_h(mb_substr($excerpt, $cursor, null, 'UTF-8'));
    }
    return $html . ($merged[count($merged) - 1][1] < $length ? '…' : '');
}

/** public_sessions(..., true) または public_session の結果だけを渡す。上限は要約も含む。 */
function gikai_live_public_search(array $sessions, string $query, int $limit = 200): array
{
    $terms = gikai_live_public_terms($query);
    $result = ['groups' => [], 'count' => 0, 'transcript_count' => 0, 'summary_count' => 0, 'truncated' => false];
    if ($terms === []) {
        return $result;
    }
    $limit = max(1, min(200, $limit));
    usort($sessions, static fn(array $a, array $b): int => strcmp($b['day'], $a['day']) ?: strcmp($b['started_at'], $a['started_at']));
    foreach ($sessions as $session) {
        $candidates = [];
        foreach ($session['transcript'] as $line) {
            $candidates[] = $line + ['kind' => 'transcript'];
        }
        $summary = $session['summary'];
        $candidates[] = ['kind' => 'summary', 'anchor' => 'summary', 'text' => $summary['headline'] . "\n" . $summary['overview']];
        foreach ($summary['topics'] as $index => $topic) {
            $candidates[] = $topic + ['kind' => 'summary', 'anchor' => 'summary-topic-' . $index,
                'text' => implode("\n", [$topic['title'], implode('、', $topic['speakers']), $topic['summary']])];
        }
        foreach ($candidates as $candidate) {
            if (!gikai_live_public_matches($candidate['text'], $terms)) {
                continue;
            }
            if ($result['count'] >= $limit) {
                $result['truncated'] = true;
                return $result;
            }
            $id = $session['id'];
            if (!isset($result['groups'][$id])) {
                $info = $session;
                unset($info['transcript'], $info['summary']);
                $result['groups'][$id] = ['session' => $info, 'hits' => []];
            }
            $result['groups'][$id]['hits'][] = [
                'kind' => $candidate['kind'], 'anchor' => $candidate['anchor'],
                'start' => $candidate['start'] ?? null, 'at' => $candidate['at'] ?? '',
                'time' => isset($candidate['start']) ? gikai_live_public_time($candidate) : '',
                'excerpt' => gikai_live_public_excerpt($candidate['text'], $terms),
            ];
            $result['count']++;
            $result[$candidate['kind'] . '_count']++;
        }
    }
    return $result;
}

function gikai_live_public_clock(string $value, string $format = 'H:i:s'): string
{
    if ($value === '') {
        return '';
    }
    try {
        return (new DateTimeImmutable($value))->setTimezone(new DateTimeZone('Asia/Tokyo'))->format($format);
    } catch (Exception) {
        return '';
    }
}

/** 配信時刻がないときは、録音の位置であることを明記する。開始日時から推測しない。 */
function gikai_live_public_time(array $item): string
{
    $clock = gikai_live_public_clock($item['at']);
    return $clock !== '' ? $clock : '録音の ' . gikai_live_format_position($item['start']);
}

function gikai_live_public_notice(): string
{
    return '<aside class="docs-caution" aria-label="書き起こしと要約について">'
        . '<p>これは公式の会議録ではありません。AI が自動で作成した書き起こしと要約で、誤りを含みます。'
        . '正確な内容は、議会の会議録・<a href="https://kawasaki-city.stream.jfit.co.jp/">川崎市議会の録画中継</a>で確認してください。</p></aside>';
}

/** 議会中継の新着通知（/alerts/）への案内の枠。トップページと議会中継の頁で同じ物を出す（見た目は site.css の .alerts-invite）。 */
function gikai_live_public_alerts_invite(): string
{
    return '<aside class="alerts-invite" aria-labelledby="alerts-invite-title"><div>'
        . '<p id="alerts-invite-title" class="alerts-invite-title">議会中継の新着を通知で受け取る</p>'
        . '<p>要約が完成した日の夕方に、スマホやパソコンへ通知を 1 件お送りします。登録やログインは不要です。</p>'
        . '</div><a class="button" href="/alerts/">通知を受け取る</a></aside>';
}

function gikai_live_public_progress(array $session): string
{
    $minutes = (int)floor($session['until'] / 60);
    return ($session['live'] ? '中継中・' : '書き起こしと要約は作成途中です。')
        . '録音の' . $minutes . '分までの書き起こしです。今後更新されます。';
}
