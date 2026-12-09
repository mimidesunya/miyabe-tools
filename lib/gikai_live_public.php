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
        . '<p>これは公式の会議録ではありません。AI による機械の書き起こしと要約で、誤りを含みます。'
        . '正確な内容は、議会の会議録・<a href="https://kawasaki-city.stream.jfit.co.jp/">川崎市議会の録画中継</a>で確かめてください。</p></aside>';
}

function gikai_live_public_progress(array $session): string
{
    $minutes = (int)floor($session['until'] / 60);
    return ($session['live'] ? '中継中・' : '書き起こしと要約は作成途中です。')
        . '録音の' . $minutes . '分までの書き起こし。あとで書き直されます。';
}
