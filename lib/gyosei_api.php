<?php
declare(strict_types=1);

// 行政文書の API（/api/gyosei-cases.php・/api/gyosei-document.php・/api/gyosei-search.php）と MCP の道具の土台。
// 一覧と 1 件は公開用の束（index.json・case.json・<nn>.json）を読むだけで、OpenSearch は使わない。
// 全文検索は lib/gyosei_search.php。

require_once __DIR__ . DIRECTORY_SEPARATOR . 'gyosei.php';

const GYOSEI_API_MAX_PER_PAGE = 100;
const GYOSEI_API_DEFAULT_CHARS = 20000;
const GYOSEI_API_MAX_CHARS = 200000;

final class GyoseiApiError extends RuntimeException
{
    public function __construct(
        public readonly int $httpStatus,
        public readonly string $statusCode,
        string $message
    ) {
        parent::__construct($message);
    }
}

function gyosei_api_param(array $query, string $key): ?string
{
    if (!array_key_exists($key, $query) || $query[$key] === null) {
        return null;
    }
    $value = $query[$key];
    if (!is_string($value) && !is_int($value)) {
        throw new GyoseiApiError(400, 'invalid_request', "{$key} は 1 つの値で指定してください。");
    }
    $value = trim((string)$value);
    return $value === '' ? null : $value;
}

function gyosei_api_int(array $query, string $key, int $default, int $min, int $max): int
{
    $value = gyosei_api_param($query, $key);
    if ($value === null) {
        return $default;
    }
    if (preg_match('/^\d{1,7}$/', $value) !== 1 || (int)$value < $min || (int)$value > $max) {
        throw new GyoseiApiError(400, 'invalid_request', "{$key} は {$min}〜{$max} の整数です。");
    }
    return (int)$value;
}

function gyosei_api_year(array $query, string $key): ?string
{
    $value = gyosei_api_param($query, $key);
    if ($value !== null && preg_match('/^(19|20)\d{2}$/', $value) !== 1) {
        throw new GyoseiApiError(400, 'invalid_request', "{$key} は西暦 4 桁の年です。");
    }
    return $value;
}

/** 地域の鍵（kuni・01〜47・sonota）。area か pref_code（1〜47）で受ける。 */
function gyosei_api_area(array $query): ?string
{
    $area = gyosei_api_param($query, 'area');
    $pref = gyosei_api_param($query, 'pref_code');
    if ($area !== null && $pref !== null) {
        throw new GyoseiApiError(400, 'invalid_request', 'area と pref_code はどちらか一方にしてください。');
    }
    $value = $area ?? $pref;
    if ($value === null) {
        return null;
    }
    if ($value === 'kuni' || $value === 'sonota') {
        return $value;
    }
    if (preg_match('/^(0?[1-9]|[1-3][0-9]|4[0-7])$/', $value) !== 1) {
        throw new GyoseiApiError(400, 'invalid_request', 'area は kuni（国）・sonota（その他）か、1〜47 の都道府県コードです。');
    }
    return sprintf('%02d', (int)$value);
}

/** 分野の鍵。決まりに無い鍵は断る（黙って 0 件にしない）。 */
function gyosei_api_tag(array $query, array $tags): ?string
{
    $tag = gyosei_api_param($query, 'tag');
    if ($tag !== null && !isset($tags[$tag])) {
        throw new GyoseiApiError(400, 'invalid_request', 'tag は次のいずれかを指定してください: ' . implode('・', array_keys($tags)) . '。');
    }
    return $tag;
}

function gyosei_api_respond(array $payload, int $status = 200, bool $cacheable = false): never
{
    http_response_code($status);
    header('Content-Type: application/json; charset=UTF-8');
    header('X-Content-Type-Options: nosniff');
    // 束は手で作り直して送るときだけ変わる。
    header($cacheable ? 'Cache-Control: public, max-age=600' : 'Cache-Control: no-store');
    echo json_encode($payload, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_INVALID_UTF8_SUBSTITUTE) . "\n";
    exit;
}

function gyosei_api_handle(callable $action, string $label): never
{
    try {
        gyosei_api_respond($action($_GET), 200, true);
    } catch (GyoseiApiError $error) {
        gyosei_api_respond(['status' => $error->statusCode, 'error' => $error->getMessage()], $error->httpStatus);
    } catch (Throwable $error) {
        error_log("[api/{$label}] " . $error->getMessage());
        gyosei_api_respond(['status' => 'error', 'error' => '行政文書を読めませんでした。'], 500);
    }
}

function gyosei_api_case_url(string $caseId): string
{
    return '/gyosei/?case=' . rawurlencode($caseId);
}

function gyosei_api_doc_url(string $caseId, string $doc): string
{
    return gyosei_api_case_url($caseId) . '&doc=' . rawurlencode($doc);
}

/** 地域の名前（国・都道府県・その他）。 */
function gyosei_api_area_name(array $case): string
{
    $key = gyosei_area_key($case);
    return $key === 'kuni' ? '国' : ($key === 'sonota' ? 'その他' : (string)($case['group'] ?? ''));
}

/** 分野の鍵の並びを、名前つきにする（決まりに無い鍵は落とす）。 */
function gyosei_api_tag_list(array $keys, array $tags): array
{
    $out = [];
    foreach ($keys as $key) {
        if (isset($tags[(string)$key])) {
            $out[] = ['key' => (string)$key, 'label' => $tags[(string)$key]['label']];
        }
    }
    return $out;
}

/** 一覧の 1 件（index.json の 1 件か case.json）を応答の形にする。 */
function gyosei_api_case_summary(array $case, array $tags): array
{
    $id = (string)$case['id'];
    $documents = $case['documents'] ?? 0;
    return [
        'id' => $id,
        'title' => (string)($case['title'] ?? ''),
        'agency' => (string)($case['agency'] ?? ''),
        'subgroup' => (string)($case['subgroup'] ?? ''),
        'area' => gyosei_area_key($case),
        'area_name' => gyosei_api_area_name($case),
        'route' => (string)($case['route'] ?? ''),
        'date_heading' => gyosei_date_heading($case),
        'requested_on' => (string)($case['requested_on'] ?? ''),
        'year' => gyosei_case_year($case) !== '' ? gyosei_case_year($case) : null,
        'tags' => gyosei_api_tag_list((array)($case['tags'] ?? []), $tags),
        'summary' => (string)($case['summary'] ?? '') !== '' ? (string)$case['summary'] : null,
        'documents' => is_array($documents) ? count($documents) : (int)$documents,
        'pages' => is_array($documents)
            ? array_sum(array_map(static fn($doc): int => (int)($doc['pages'] ?? 0), $documents))
            : (int)($case['pages'] ?? 0),
        'url' => gyosei_api_case_url($id),
        'api_case_url' => '/api/gyosei-document.php?case=' . rawurlencode($id),
    ];
}

/** 分野の決まりを、件数つきの並びにする（一覧の応答に添えて、使える tag を知らせる）。 */
function gyosei_api_tag_catalog(array $cases, array $tags): array
{
    $counts = gyosei_tag_counts($cases, $tags);
    $out = [];
    foreach ($tags as $key => $tag) {
        $out[] = ['key' => $key, 'label' => $tag['label'], 'description' => $tag['description'], 'cases' => $counts[$key] ?? 0];
    }
    return $out;
}

/**
 * /api/gyosei-cases.php: 案件の一覧。地域・機関・分野・年・入手の経路・件名の言葉で絞り、日付の新しい順。
 * 本文の全文検索ではない（それは /api/gyosei-search.php）。
 */
function gyosei_cases_api(array $query): array
{
    $tags = gyosei_tags();
    $area = gyosei_api_area($query);
    $agency = gyosei_api_param($query, 'agency');
    $tag = gyosei_api_tag($query, $tags);
    $year = gyosei_api_year($query, 'year');
    $route = gyosei_api_param($query, 'route');
    $q = gyosei_api_param($query, 'q');
    if ($q !== null && mb_strlen($q) > 100) {
        throw new GyoseiApiError(400, 'invalid_request', 'q は 100 文字以内で指定してください。');
    }
    $page = gyosei_api_int($query, 'page', 1, 1, 1000);
    $perPage = gyosei_api_int($query, 'per_page', 30, 1, GYOSEI_API_MAX_PER_PAGE);

    $all = gyosei_cases();
    $words = $q === null ? [] : preg_split('/[\s　]+/u', $q, -1, PREG_SPLIT_NO_EMPTY);
    $found = array_values(array_filter($all, static function (array $case) use ($area, $agency, $tag, $year, $route, $words): bool {
        if ($area !== null && gyosei_area_key($case) !== $area) {
            return false;
        }
        if ($agency !== null && !str_contains((string)($case['agency'] ?? '') . ' ' . (string)($case['subgroup'] ?? ''), $agency)) {
            return false;
        }
        if ($tag !== null && !in_array($tag, (array)($case['tags'] ?? []), true)) {
            return false;
        }
        if ($year !== null && gyosei_case_year($case) !== $year) {
            return false;
        }
        if ($route !== null && (string)($case['route'] ?? '') !== $route) {
            return false;
        }
        $haystack = (string)($case['title'] ?? '') . ' ' . (string)($case['agency'] ?? '') . ' ' . (string)($case['summary'] ?? '');
        foreach ($words as $word) {
            if (!str_contains($haystack, $word)) {
                return false;
            }
        }
        return true;
    }));
    $items = array_map(static fn(array $case): array => gyosei_api_case_summary($case, $tags),
        array_slice($found, ($page - 1) * $perPage, $perPage));
    return [
        'status' => 'ok',
        'total' => count($found),
        'page' => $page,
        'per_page' => $perPage,
        'filters' => (object)array_filter(compact('area', 'agency', 'tag', 'year', 'route', 'q'), static fn($value) => $value !== null),
        'tags' => gyosei_api_tag_catalog($all, $tags),
        'items' => $items,
    ];
}

/** 頁の文字から、文字起こしの Markdown の印を外す（tools/gyosei/gyosei_search.py の plain_text と同じ）。 */
function gyosei_api_plain_text(string $text, string $format): string
{
    if ($format === 'markdown') {
        $text = preg_replace('/<!--.*?-->/su', ' ', $text) ?? $text;
        $lines = [];
        foreach (preg_split('/\R/u', $text) ?: [] as $line) {
            if (preg_match('/^###\s*--/u', $line) === 1) {
                continue;
            }
            $stripped = trim($line);
            if (str_starts_with($stripped, '|')) {
                $cells = array_map('trim', explode('|', trim($stripped, '|')));
                if (preg_match('/^:?-{2,}:?$/', $cells[0] ?? '') === 1) {
                    continue;
                }
                $line = implode(' ', array_filter($cells, static fn(string $cell): bool => $cell !== ''));
            }
            $line = preg_replace('/^#{1,6}\s+/u', '', $line) ?? $line;
            $line = preg_replace('/<br\s*\/?>/iu', ' ', $line) ?? $line;
            $lines[] = str_replace('**', '', $line);
        }
        $text = implode("\n", $lines);
    }
    $text = preg_replace('/[ \t\x{3000}]+/u', ' ', $text) ?? $text;
    $text = preg_replace('/ *\n */u', "\n", $text) ?? $text;
    return trim(preg_replace('/\n{3,}/u', "\n\n", $text) ?? $text);
}

/**
 * /api/gyosei-document.php: 案件 1 件（請求の中身・決定・文書の一覧）と、doc を渡せばその文書の頁の文字。
 * 頁は page_from〜page_to、字数は max_chars まで。頁ごとに〔N頁〕の印を付ける。
 */
function gyosei_document_api(array $query): array
{
    $caseId = gyosei_api_param($query, 'case');
    $docId = gyosei_api_param($query, 'doc');
    // 検索結果の id（gyosei:<案件>:<番号>）もそのまま受ける。
    $id = gyosei_api_param($query, 'id');
    if ($id !== null) {
        if ($caseId !== null || preg_match('/^gyosei:([a-z0-9][a-z0-9-]*)(?::([0-9]{2,3}))?$/', $id, $m) !== 1) {
            throw new GyoseiApiError(400, 'invalid_request', 'id は検索結果の id（gyosei:<案件>:<番号>）です。case と一緒には使えません。');
        }
        $caseId = $m[1];
        $docId = $docId ?? (($m[2] ?? '') !== '' ? $m[2] : null);
    }
    if ($caseId === null) {
        throw new GyoseiApiError(400, 'invalid_request', 'case（案件の id）か id を指定してください。');
    }
    $case = gyosei_case($caseId);
    if ($case === null) {
        throw new GyoseiApiError(404, 'not_found', '該当する案件がありません。');
    }
    $tags = gyosei_tags();
    $documents = [];
    foreach ((array)($case['documents'] ?? []) as $item) {
        $nn = gyosei_doc_id($item);
        $documents[] = [
            'doc' => $nn,
            'label' => gyosei_document_label($item),
            'kind' => (string)($item['kind'] ?? ''),
            'date' => (string)($item['date'] ?? ''),
            'pages' => (int)($item['pages'] ?? 0),
            'dropped_pages' => (int)($item['dropped_pages'] ?? 0),
            'url' => gyosei_api_doc_url($caseId, $nn),
            'pdf_url' => gyosei_pdf_url($case, $item),
            'source_url' => isset($item['source_url']) ? (string)$item['source_url'] : null,
        ];
    }
    $payload = [
        'status' => 'ok',
        'case' => gyosei_api_case_summary($case, $tags) + [
            'body' => (string)($case['body'] ?? '') !== '' ? (string)$case['body'] : null,
            'request_kind' => (string)($case['request_kind'] ?? '') !== '' ? (string)$case['request_kind'] : null,
            'legal_basis' => (string)($case['legal_basis'] ?? '') !== '' ? (string)$case['legal_basis'] : null,
            'request_text' => (string)($case['request_text'] ?? '') !== '' ? (string)$case['request_text'] : null,
            'source' => is_array($case['source'] ?? null) && (string)($case['source']['label'] ?? '') !== '' ? [
                'label' => (string)$case['source']['label'],
                'url' => (string)($case['source']['url'] ?? '') !== '' ? (string)$case['source']['url'] : null,
                'posts' => array_values(array_map(static fn($post): array => [
                    'url' => (string)($post['url'] ?? ''),
                    'date' => (string)($post['date'] ?? ''),
                ], array_filter((array)($case['source']['posts'] ?? []), 'is_array'))),
            ] : null,
            'decisions' => array_values(array_map(static fn($decision): array => [
                'date' => (string)($decision['date'] ?? ''),
                'number' => (string)($decision['number'] ?? ''),
                'result' => (string)($decision['result'] ?? ''),
                'withheld_reason' => (string)($decision['withheld_reason'] ?? ''),
            ], array_filter((array)($case['decisions'] ?? []), 'is_array'))),
            'document_list' => $documents,
            'omitted' => array_values(array_map(static fn($item): array => [
                'name' => (string)($item['name'] ?? ''),
                'reason' => (string)($item['reason'] ?? ''),
            ], array_filter((array)($case['omitted'] ?? []), 'is_array'))),
        ],
    ];
    if ($docId === null) {
        return $payload;
    }
    $document = gyosei_document($case, $docId);
    if ($document === null) {
        throw new GyoseiApiError(404, 'not_found', '該当する文書がありません。doc は案件の document_list の doc（01 など）です。');
    }
    $text = gyosei_document_text($case, $document);
    $pages = $text['pages'];
    $count = count($pages);
    $from = $count > 0 ? gyosei_api_int($query, 'page_from', 1, 1, $count) : 1;
    $to = $count > 0 ? gyosei_api_int($query, 'page_to', $count, 1, $count) : 0;
    if ($count > 0 && $from > $to) {
        throw new GyoseiApiError(400, 'invalid_request', 'page_from は page_to 以下にしてください。');
    }
    $maxChars = gyosei_api_int($query, 'max_chars', GYOSEI_API_DEFAULT_CHARS, 0, GYOSEI_API_MAX_CHARS);
    $parts = [];
    $used = 0;
    $last = $from - 1;
    $truncated = false;
    for ($number = $from; $number <= $to; $number++) {
        $page = gyosei_api_plain_text((string)($pages[$number - 1] ?? ''), $text['format']);
        $chunk = "〔{$number}頁〕\n" . ($page !== '' ? $page : '（文字なし）');
        $length = mb_strlen($chunk);
        if ($used + $length > $maxChars) {
            // 1 頁目から上限を超えるときは、その頁の頭だけを返す。
            if ($parts === [] && $maxChars > 0) {
                $parts[] = mb_substr($chunk, 0, $maxChars);
                $last = $number;
            }
            $truncated = true;
            break;
        }
        $parts[] = $chunk;
        $used += $length;
        $last = $number;
    }
    $nn = gyosei_doc_id($document);
    $payload['document'] = [
        'id' => "gyosei:{$caseId}:{$nn}",
        'doc' => $nn,
        'label' => gyosei_document_label($document),
        'kind' => (string)($document['kind'] ?? ''),
        'date' => (string)($document['date'] ?? ''),
        'pages' => $count,
        'page_from' => $from,
        'page_to' => $last,
        'next_page' => $last < $to ? $last + 1 : null,
        'truncated' => $truncated,
        'text_source' => (string)($document['text_source'] ?? ''),
        'url' => gyosei_api_doc_url($caseId, $nn),
        'pdf_url' => gyosei_pdf_url($case, $document),
        'source_url' => isset($document['source_url']) ? (string)$document['source_url'] : null,
        'text' => implode("\n\n", $parts),
    ];
    return $payload;
}
