<?php
declare(strict_types=1);

// 署名マップの地図の画面。名簿のグループの仲間だけが開ける。?p= が無ければ名簿の一覧（list.php）。

require_once dirname(__DIR__) . '/php/canvass.php';
require_once dirname(__DIR__, 3) . '/lib/site_assets.php';

if (canvass_project() === null) {
    require __DIR__ . '/list.php';
    return;
}
$gate = canvass_gate(true, '/canvass/');
$pdo = $gate['pdo'];
$project = $gate['project'];
$h = static fn(mixed $value): string => htmlspecialchars((string)$value, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
$title = (string)$gate['roster']['title'];
// 版の番号（?v=）は site_asset_url で付ける。本番のコンテナには app/ が無く（html/ にある）、
// 自分で app/ を見ると番号が 0 のままになり、直した JavaScript がブラウザに届かなかった（2026-12-14）。
$config = [
    'project' => $project,
    'csrf' => canvass_csrf_token(),
    'statuses' => CANVASS_STATUSES,
    'me' => (string)($gate['user']['name'] ?? ''),
    'canManage' => $gate['can_manage'],
    'prefix' => canvass_meta($pdo, 'prefix'),
];
$query = '?p=' . rawurlencode($project);
?><!DOCTYPE html>
<html lang="ja">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
    <meta name="robots" content="noindex, nofollow">
    <title><?php echo $h($title); ?></title>
    <?php echo site_render_favicon_links(); ?>
    <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css" integrity="sha256-p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY=" crossorigin="">
    <link rel="stylesheet" href="<?php echo $h(site_asset_url('canvass/assets/canvass.css')); ?>">
    <script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js" integrity="sha256-20nQCchB9co0qIjJZRGuk2/Z9VM+kNiyxNV1lvTlZBo=" crossorigin=""></script>
</head>
<body class="canvass-map">
<script>if(/Line\//i.test(navigator.userAgent)&&!location.search.includes('openExternalBrowser=1')){var u=new URL(location.href);u.searchParams.set('openExternalBrowser','1');location.replace(u.toString());}</script>
<header class="bar">
    <h1><?php echo $h($title); ?></h1>
    <input type="search" id="search" placeholder="名前・ふりがな・住所で探す" aria-label="名前・ふりがな・住所で探す" autocomplete="off">
    <button type="button" id="filter-toggle" aria-expanded="false" aria-controls="filters">絞り込み</button>
    <button type="button" id="gps">現在地</button>
    <button type="button" id="add-house">家を足す</button>
    <a href="/canvass/">一覧</a>
    <?php if ($config['canManage']): ?><a href="/canvass/admin.php<?php echo $h($query); ?>">世話役</a><?php endif; ?>
</header>
<div id="filters" class="filters" hidden>
    <fieldset>
        <legend>状態</legend>
        <div id="status-filters"></div>
    </fieldset>
    <fieldset>
        <legend>どの署名の人か</legend>
        <div id="source-filters"></div>
    </fieldset>
    <p id="summary" class="summary"></p>
</div>
<div id="results" class="results" hidden></div>
<div id="map" aria-label="地図"></div>
<section id="panel" class="panel" hidden aria-live="polite"></section>
<p id="toast" class="toast" role="status" hidden></p>
<script id="canvass-config" type="application/json"><?php echo json_encode($config, JSON_UNESCAPED_UNICODE | JSON_HEX_TAG | JSON_HEX_AMP); ?></script>
<script src="<?php echo $h(site_asset_url('canvass/assets/canvass.js')); ?>"></script>
</body>
</html>
