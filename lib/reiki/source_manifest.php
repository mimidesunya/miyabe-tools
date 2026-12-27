<?php
declare(strict_types=1);

/**
 * 例規の収録一覧（source_manifest.json.gz）を 1 件ずつ引く関数。例規の画面と検索 API の両方で使う。
 */

// 収録一覧から、保存ファイル名に対応する行を引く。一覧は数百 KB あるので、要るときだけ呼ぶ。
function reiki_source_manifest_record(string $workDir, string $fileName): ?array
{
    $path = rtrim($workDir, '/\\') . DIRECTORY_SEPARATOR . 'source_manifest.json.gz';
    if ($workDir === '' || !is_file($path)) {
        return null;
    }
    $raw = @file_get_contents($path);
    if (!is_string($raw) || $raw === '') {
        return null;
    }
    $decoded = @gzdecode($raw);
    $records = json_decode(is_string($decoded) ? $decoded : $raw, true);
    if (!is_array($records)) {
        return null;
    }
    $stem = preg_replace('/\.(?:html?)(?:\.gz)?$/i', '', basename($fileName)) ?? $fileName;
    foreach ($records as $record) {
        if (!is_array($record)) {
            continue;
        }
        $source = preg_replace('/\.(?:html?)(?:\.gz)?$/i', '', (string)($record['source_file'] ?? '')) ?? '';
        if ($source !== '' && $source === $stem) {
            return $record;
        }
    }
    return null;
}

// 取得元の個票の URL。本文に相対の画像があるときだけ呼ぶ。
function reiki_source_document_url(string $workDir, string $fileName): string
{
    $url = trim((string)(reiki_source_manifest_record($workDir, $fileName)['detail_url'] ?? ''));
    return preg_match('#^https?://#i', $url) === 1 ? $url : '';
}

// 自治体が公開の例規集から外した例規なら、外れているのを確かめた日（日本時間の YYYY-MM-DD）。
// 外されていなければ空文字。大船渡市は 2026-12 に要綱・規程など 222 件をまとめて外し、
// 前に取った本文だけが残っている。印（source_withdrawn_at）は taikei・g-reiki の取得器が付ける。
//
// 外れた例規のある自治体は少ないので、件数を書いた小さい記録（source_coverage.json）を先に見て、
// 1 件も無ければ大きい一覧は読まない。
function reiki_source_withdrawn_date(string $workDir, string $fileName): string
{
    $coveragePath = rtrim($workDir, '/\\') . DIRECTORY_SEPARATOR . 'source_coverage.json';
    if ($workDir === '' || !is_file($coveragePath)) {
        return '';
    }
    $coverage = json_decode((string)@file_get_contents($coveragePath), true);
    if (!is_array($coverage) || (int)($coverage['withdrawn'] ?? 0) <= 0) {
        return '';
    }
    $marked = trim((string)(reiki_source_manifest_record($workDir, $fileName)['source_withdrawn_at'] ?? ''));
    $time = $marked === '' ? false : strtotime($marked);
    if ($time === false) {
        return '';
    }
    return (new DateTimeImmutable('@' . $time))->setTimezone(new DateTimeZone('Asia/Tokyo'))->format('Y-m-d');
}

// 利用者に見せる一文。画面と検索の詳細で同じ言い方にする。
function reiki_withdrawn_notice(string $date): string
{
    $parts = explode('-', $date);
    if (count($parts) !== 3) {
        return '';
    }
    return sprintf(
        '自治体の例規集には現在掲載されていません（%d年%d月%d日に確認）。以前に収集した本文を表示しています。廃止されたのか、公開を終了しただけなのかは不明です。',
        (int)$parts[0],
        (int)$parts[1],
        (int)$parts[2]
    );
}
