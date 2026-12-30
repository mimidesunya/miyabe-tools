<?php
declare(strict_types=1);

// 調査メモ（lib/notes.php）。`php tests/notes_test.php` で走る。

require_once dirname(__DIR__) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'notes.php';

$failures = 0;

function check(string $label, bool $ok): void
{
    global $failures;
    if (!$ok) {
        $failures++;
        fwrite(STDERR, "FAIL: {$label}\n");
        return;
    }
    echo "ok: {$label}\n";
}

// 頭の欄
$parsed = notes_parse("---\r\ntitle: 題\r\ndate: 2026-12-04\r\ndraft: true\r\n---\r\n本文\r\n");
check('頭の欄を読む（CRLF でも）', $parsed['meta'] === ['title' => '題', 'date' => '2026-12-04', 'draft' => 'true']);
check('本文は欄のあと', $parsed['body'] === "本文\n");
check('欄が無ければ全部が本文', notes_parse("本文だけ")['body'] === '本文だけ');

// 本文
$html = notes_render_markdown(implode("\n", [
    '## 見出し',
    '一行目',
    '二行目',
    '',
    '- 箇条 **太字**',
    '- [サイト内](/search/?q=a&b=c)',
    '1. 番号',
    '',
    '| いつ | 何 |',
    '|---|---|',
    '| 2026年 | できごと |',
    '',
    '> 注記',
    '',
    '<script>alert(1)</script> [悪い](javascript:alert(1)) [外](https://example.com/a)',
]));
check('見出し', str_contains($html, '<h2>見出し</h2>'));
check('続く行は空白なしでつなぐ', str_contains($html, '<p>一行目二行目</p>'));
check('箇条書きと太字', str_contains($html, '<ul><li>箇条 <strong>太字</strong></li>'));
check('サイト内のリンクは同じタブで、& はエスケープ', str_contains($html, '<a href="/search/?q=a&amp;b=c">サイト内</a>'));
check('番号付きは別の並び', str_contains($html, '</ul>') && str_contains($html, '<ol><li>番号</li></ol>'));
$wide = notes_render_markdown("| 時期 | 自治体 | 内容 |\n|---|---|---|\n| 2026年 | [池田市](/a) | 市が、**指定管理者**の募集を始めた。応募は1団体だけだった。 |");
check('欄の長い 3 列の表は、スマホで積み重ねる印と列の名前を付ける', str_contains($wide, '<table class="table-stack">') && str_contains($wide, '<td>2026年</td><td class="is-short" data-label="自治体"><span><a href="/a">池田市</a></span></td>') && str_contains($wide, '<td data-label="内容">'));
check('欄の短い 3 列の表は表のまま', str_contains(notes_render_markdown("| 団体 | 前回 | 今回 |\n|---|---|---|\n| A | 1 | 2 |"), '<table class="table-cols">'));
check('表は見出しの行を th に', str_contains($html, '<th scope="col">いつ</th>') && str_contains($html, '<td>2026年</td>') && !str_contains($html, '---'));
check('注記', str_contains($html, '<div class="docs-note">注記</div>'));
check('HTML はエスケープ', str_contains($html, '&lt;script&gt;') && !str_contains($html, '<script>'));
check('javascript: のリンクは作らない', !str_contains($html, 'href="javascript'));
check('外へのリンクは新しいタブ', str_contains($html, '<a href="https://example.com/a" target="_blank" rel="noopener">外</a>'));

// 図
$figure = notes_render_markdown("前の段落\n![補助金の流れ <b>](hojokin-flow-2.svg)\n後の段落");
check('図は figure と見出しにし、説明はエスケープ', str_contains($figure, '<figure class="notes-figure"><img src="/notes/img/hojokin-flow-2.svg" alt="補助金の流れ &lt;b&gt;" loading="lazy"><figcaption>補助金の流れ &lt;b&gt;</figcaption></figure>'));
check('図の前後の段落は分ける', str_contains($figure, '<p>前の段落</p>') && str_contains($figure, '<p>後の段落</p>'));
check('PNG も図にする', str_contains(notes_render_markdown('![写真](a.png)'), '<img src="/notes/img/a.png"'));
foreach (['![x](https://example.com/a.svg)', '![x](/data/a.svg)', '![x](../a.svg)', '![x](A.svg)', '![x](a.svg.php)', '![x](a.gif)', '![x](a b.svg)', '文中の ![x](a.svg) は図にしない'] as $bad) {
    check('図にしない: ' . $bad, !str_contains(notes_render_markdown($bad), '<img'));
}
$nginx = (string)file_get_contents(dirname(__DIR__) . '/nginx/default.conf');
check('nginx は /notes/img/ を lib/notes/img/ から同じ名前の決まりで出す', str_contains($nginx, 'location ^~ /notes/img/') && str_contains($nginx, '[a-z0-9][a-z0-9-]{0,80}\.(?:svg|png))$') && str_contains($nginx, 'alias /var/www/lib/notes/img/$1;'));

// 読み込みと下書き
$dir = sys_get_temp_dir() . DIRECTORY_SEPARATOR . 'notes-test-' . bin2hex(random_bytes(4));
mkdir($dir);
file_put_contents($dir . '/2026-01-a.md', "---\ntitle: 古い\ndate: 2026-01-01\n---\n本文\n");
file_put_contents($dir . '/2026-02-b.md', "---\ntitle: 新しい\ndate: 2026-02-01\nplace: 某市\n---\n本文\n");
file_put_contents($dir . '/2026-03-c.md', "---\ntitle: 下書き\ndate: 2026-03-01\ndraft: true\n---\n本文\n");
putenv('MIYABE_NOTES_DIR=' . $dir);
putenv('MIYABE_NOTES_SHOW_DRAFTS');
check('新しい順・下書きは出さない', array_column(notes_all(), 'title') === ['新しい', '古い']);
check('下書きは開けない', notes_load('2026-03-c') === null);
check('おかしな名前は読まない', notes_load('../2026-01-a') === null && notes_load('') === null);
check('欄を返す', (notes_load('2026-02-b')['place'] ?? '') === '某市');
putenv('MIYABE_NOTES_SHOW_DRAFTS=1');
check('下書きを除いた一覧（トップページ用）は、管理者でも下書きを出さない', array_column(notes_all(false), 'title') === ['新しい', '古い']);
check('手元では下書きも出す', count(notes_all()) === 3 && notes_load('2026-03-c')['draft'] === true);
putenv('MIYABE_NOTES_SHOW_DRAFTS');
array_map('unlink', glob($dir . '/*.md') ?: []);
rmdir($dir);
putenv('MIYABE_NOTES_DIR');

// 置いてある記事は読めて、頭の欄がそろっている
putenv('MIYABE_NOTES_SHOW_DRAFTS=1');
foreach (glob(dirname(__DIR__) . '/lib/notes/*.md') ?: [] as $file) {
    $note = notes_load(basename($file, '.md'));
    check(basename($file) . ' は読めて、題・日付・まとめがある', $note !== null && $note['title'] !== basename($file, '.md')
        && preg_match('/^\d{4}-\d{2}-\d{2}$/', $note['date']) === 1 && $note['summary'] !== '');
}
putenv('MIYABE_NOTES_SHOW_DRAFTS');

check('日付の書き方', notes_format_date('2026-12-04') === '2026年12月4日');

exit($failures === 0 ? 0 : 1);
