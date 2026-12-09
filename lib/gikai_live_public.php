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
function gikai_live_public_sessions(?string $root = null): array
{
    $items = [];
    foreach (gikai_live_sessions($root) as $meta) {
        $item = gikai_live_public_session($meta['id'], $root, $meta);
        if ($item !== null) {
            // 一覧に全文を保持しない。
            unset($item['transcript']);
            $items[] = $item;
        }
    }
    usort($items, static fn(array $a, array $b): int => strcmp($b['day'], $a['day']) ?: strcmp($b['started_at'], $a['started_at']));
    return $items;
}

function gikai_live_public_cache_control(array $sessions): string
{
    foreach ($sessions as $session) {
        if ($session['updating']) {
            return 'public, max-age=60';
        }
    }
    return 'public, max-age=600';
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
