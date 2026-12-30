<?php
declare(strict_types=1);

require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'php' . DIRECTORY_SEPARATOR . 'records.php';
require_once dirname(__DIR__, 4) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'site_assets.php';

function h(?string $value): string
{
    return htmlspecialchars($value ?? '', ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
}

$requestedSlug = $_GET['slug'] ?? null;
redirect_to_canonical_boards_slug_if_needed(is_string($requestedSlug) ? $requestedSlug : null);
$slug = get_slug();
$requestSlug = municipality_public_slug($slug);
$municipality = poster_boards_municipality_entry($slug);
if ($municipality === null) {
    http_response_code(404);
    echo '自治体が見つかりません。';
    exit;
}

// ?r=<記録> があればグループの記録（doc/groups.md 2.8）。メンバーでなければここで断る。
$record = boards_record_gate($_GET['r'] ?? null, $slug, true, '/boards/' . $requestSlug . '/?r=' . (string)($_GET['r'] ?? ''));
$recordQuery = $record !== null ? '&r=' . rawurlencode($record['record']) : '';
$switcherItems = $record === null ? poster_boards_municipality_switcher_items() : [];
// 川崎市のように区で分けられるときは、市全体か区かを選べる（市長の選挙は市全体、市議会の選挙は区ごと）。
$boardsPdo = !empty($municipality['boards']['has_data']) ? poster_boards_open_boards_pdo($slug) : null;
$wards = $boardsPdo !== null ? poster_boards_wards($boardsPdo) : [];
$ward = poster_boards_selected_ward($wards, $_GET['ku'] ?? null);
$wardQuery = poster_boards_ward_query($ward);
$mapBaseUrl = '/boards/' . $requestSlug . '/' . ($record !== null ? '?r=' . rawurlencode($record['record']) : '');
$listNotice = poster_boards_list_notice($slug);
$pageTitle = $record !== null ? (string)$record['item']['title'] . '｜' . (string)$record['group']['name']
    : (string)($municipality['boards']['title'] ?? ($municipality['name'] . ' ポスター掲示場'));
if ($ward !== null) {
    $pageTitle .= '（' . $ward . '）';
}
?><!DOCTYPE html>
<html lang="ja">

<head>
  <meta charset="UTF-8">
  <title><?php echo h($pageTitle); ?></title>
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <?php if ($record !== null): ?><meta name="robots" content="noindex, nofollow"><?php else: echo poster_boards_page_meta($pageTitle, 'map', $slug, (string)$municipality['name'], $ward, $boardsPdo) . "\n"; endif; ?>
  <?php echo site_render_favicon_links(); ?>
  <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css" />
  <?php
  $assetFiles = array_values(array_filter(array_map(
      'site_asset_disk_path',
      [
          'boards/assets/css/style.css',
          'boards/assets/js/api.js',
          'boards/assets/js/main.js',
          'boards/assets/js/map.js',
          'boards/assets/js/ui.js',
      ]
  )));
  $assetVer = $assetFiles !== [] ? max(array_map('filemtime', $assetFiles)) : 1;
  ?>
  <link rel="stylesheet" href="/boards/assets/css/style.css?v=<?php echo $assetVer; ?>" />
  <script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
  <style>
    #page-header {
      position: fixed;
      top: 8px;
      left: 8px;
      z-index: 1300;
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 6px;
      max-width: min(680px, calc(100vw - 16px));
      padding: 7px 10px;
      border-radius: 10px;
      border: 1px solid rgba(15, 23, 42, 0.12);
      background: rgba(255, 255, 255, 0.94);
      box-shadow: 0 4px 14px rgba(15, 23, 42, 0.12);
      backdrop-filter: blur(10px);
    }
    .page-links {
      display: flex;
      flex-wrap: nowrap;
      gap: 5px;
      margin-left: auto;
      align-items: center;
    }
    .page-links a {
      font-size: 12px;
      border-radius: 999px;
      border: 1px solid #d4dbe3;
      background: #fff;
      color: #1f2937;
      text-decoration: none;
      padding: 5px 10px;
      white-space: nowrap;
    }
    .page-links a.kml-link {
      font-size: 10px;
      padding: 4px 7px;
      color: #999;
      border-color: #e8eaed;
    }
    .page-links select {
      font-size: 12px;
      border-radius: 999px;
      border: 1px solid #d4dbe3;
      background: #fff;
      color: #1f2937;
      padding: 5px 8px;
      max-width: 160px;
    }
    .record-banner {
      flex: 1 1 100%;
      font-size: 12px;
      color: #1f2937;
    }
    .record-banner b { font-size: 13px; }
    .list-notice {
      padding: 4px 8px;
      border-radius: 6px;
      background: #fff4d6;
      line-height: 1.5;
    }
    .gps-hint {
      display: block;
      font-size: 10px;
      font-weight: normal;
      opacity: 0.65;
      line-height: 1.2;
    }
    #gps-btn.active .gps-hint { display: none; }
    /* 地図の拡大・縮小と種類のボタンが上の帯の裏に隠れないよう、帯の下に置く */
    #map .leaflet-top.leaflet-left { top: var(--boards-map-buttons-top, 90px); }
    #map .leaflet-top.leaflet-left .leaflet-control { margin-top: 4px; }
    @media (max-width: 480px) {
      #page-header {
        right: 8px;
      }
      .page-links { flex-wrap: wrap; width: 100%; margin-left: 0; }
      .page-links select { max-width: 100%; flex: 1 1 auto; }
    }
    @media (max-width: 600px) {
      .page-links select { padding: 4px 8px; font-size: 16px; }
      .page-links a { padding: 7px 11px; font-size: 13px; }
      .page-links a.kml-link { padding: 7px 9px; color: #667; font-size: 12px; }
      .gps-hint { font-size: 11px; opacity: 0.8; }
    }
  </style>
</head>

<body>
  <script>if(/Line\//i.test(navigator.userAgent)&&!location.search.includes('openExternalBrowser=1')){var u=new URL(location.href);u.searchParams.set('openExternalBrowser','1');location.replace(u.toString());}</script>
  <div id="page-header">
    <?php if ($record !== null): ?>
      <div class="record-banner"><b><?php echo h((string)$record['item']['title']); ?></b>　グループ「<?php echo h((string)$record['group']['name']); ?>」の記録（グループの参加者のみ閲覧可）</div>
    <?php endif; ?>
    <?php if ($listNotice !== null): ?>
      <div class="record-banner list-notice"><?php echo h($listNotice['text']); ?></div>
    <?php endif; ?>
    <div class="page-links">
      <?php if ($wards !== []): ?>
      <select aria-label="市全体か区か" onchange="window.location.href = this.value;">
        <option value="<?php echo h($mapBaseUrl); ?>" <?php echo $ward === null ? 'selected' : ''; ?>>市全体</option>
        <?php foreach ($wards as $wardName): ?>
          <option value="<?php echo h($mapBaseUrl . ($record !== null ? '&' : '?') . 'ku=' . rawurlencode($wardName)); ?>" <?php echo $wardName === $ward ? 'selected' : ''; ?>><?php echo h($wardName); ?></option>
        <?php endforeach; ?>
      </select>
      <?php endif; ?>
      <a href="<?php echo h((string)$municipality['boards']['list_url'] . $recordQuery . $wardQuery); ?>">一覧</a>
      <a href="/boards/api/kml.php?slug=<?php echo h($requestSlug . $recordQuery . $wardQuery); ?>" download class="kml-link">KML</a>
      <?php if ($record !== null): ?>
      <a href="/boards/records.php">記録の一覧</a>
      <?php else: ?>
      <select aria-label="自治体を選ぶ" onchange="if (this.value) { window.location.href = this.value; }">
        <?php foreach ($switcherItems as $item): ?>
          <?php if (!$item['enabled'] && $item['slug'] !== $slug) continue; ?>
          <option value="<?php echo h($item['url']); ?>" <?php echo $item['slug'] === $slug ? 'selected' : ''; ?>>
            <?php echo h($item['name']); ?>
          </option>
        <?php endforeach; ?>
        <?php // 一覧の無い自治体の人があきらめないよう、選ぶ欄の最後に追加の頼み方を出す（doc/groups.md R17）。 ?>
        <option value="/support/#boards-list">一覧にない自治体の追加を依頼</option>
      </select>
      <?php endif; ?>
    </div>
  </div>
  <div id="controls">
    <div id="auth" style="display:flex; gap:8px; align-items:center; justify-content:flex-end;">
      <span id="auth-name" style="display:none;"></span>
      <a id="auth-login" href="/line/login.php?slug=<?php echo h($requestSlug); ?>" style="display:none;">LINEでログインして記録</a>
      <a id="auth-logout" href="/line/logout.php" style="display:none;">ログアウト</a>
    </div>
    <div style="display:flex; gap:6px; align-items:center;">
      <input id="search-input" type="text" placeholder="番号・住所・場所で検索" />
      <button id="search-btn">検索</button>
      <button id="help-btn">使い方</button>
    </div>
    <div style="display:flex; gap:6px; align-items:center; justify-content:flex-end;">
      <button id="gps-btn"><span id="gps-label">現在地を追跡</span><span class="gps-hint">移動に合わせて地図が動きます</span></button>
    </div>

  </div>
  <div id="map"></div>
  <div id="legend-wrap">
    <div id="legend">
      <div>
        <span class="legend-swatch status-in_progress">⏳ 着手</span>
        <span class="legend-count" id="legend-count-in_progress">—</span>
      </div>
      <div>
        <span class="legend-swatch status-done">✅ 掲示</span>
        <span class="legend-count" id="legend-count-done">—</span>
      </div>
      <div>
        <span class="legend-swatch status-issue">⚠️ 異常</span>
        <span class="legend-count" id="legend-count-issue">—</span>
      </div>
      <hr style="border:none;border-top:1px solid #eee;margin:8px 0;">
      <div style="font-size:13px; color:#333; line-height:1.3;">
        <div>👤 自分が記録</div>
        <div>💬 コメントあり</div>
      </div>
    </div>
    <button id="offset-toggle" style="display:none;">位置を修正</button>
  </div>
  <div id="help-modal"
    style="display:none; position:fixed; inset:0; background: rgba(0,0,0,0.4); z-index:2000; align-items:center; justify-content:center;">
    <div
      style="background:#fff; max-width: 92vw; width: 600px; max-height: 86vh; overflow:auto; border-radius:10px; box-shadow:0 6px 24px rgba(0,0,0,0.25);">
      <div
        style="padding:14px 16px; border-bottom:1px solid #eee; display:flex; justify-content:space-between; align-items:center;">
        <div style="font-weight:700;">使い方</div>
        <button id="help-close"
          style="border:none; background:#f3f4f6; border-radius:6px; padding:6px 10px; cursor:pointer;">閉じる</button>
      </div>
      <div style="padding:14px 16px; font-size:14px; color:#333; line-height:1.7;">
        <p style="margin-bottom: 1em;">選挙ポスター掲示場の場所と、ポスター貼りの進捗をボランティアと共有するための地図です。記録した内容は、他の人の地図にもすぐ反映されます。</p>
        <?php if ($record !== null): ?>
        <p style="margin-bottom: 1em;">表示しているのは、グループ「<?php echo h((string)$record['group']['name']); ?>」の記録です。状態とコメントを閲覧できるのは、このグループの参加者だけです。他のグループや共有の記録とは別に保存されます。</p>
        <?php else: ?>
        <p style="margin-bottom: 1em;">表示しているのは共有の記録で、誰でも閲覧できます。陣営や団体の中だけで記録する場合は、<a href="/team/">グループの記録</a>をご利用ください。</p>
        <?php endif; ?>
        <p style="margin-bottom: 1em;"><b>利用したい自治体が一覧にない場合:</b> 選択できるのは、掲示場の一覧を取り込んだ自治体だけです。その他の自治体は、サイト管理者に一覧の追加を依頼してください（<a href="/support/#boards-list">一覧の追加を依頼する方法</a>）。</p>
        <?php if ($wards !== []): ?>
        <p style="margin-bottom: 1em;">選挙区は、市長選挙では市全体、市議会議員選挙では区ごとです。上部の「市全体」を区に切り替えると、地図・一覧・件数がその区の掲示場だけになります。記録は市全体と区で共通です。</p>
        <?php endif; ?>

        <h3 style="font-size:15px; font-weight:700; margin:1em 0 0.5em; border-left:4px solid #34a853; padding-left:8px;">表示・検索</h3>
        <ul style="padding-left: 20px; margin: 0;">
          <li><b>検索:</b> 掲示場の番号・住所・設置場所の名前で検索できます。</li>
          <li><b>現在地を追跡:</b> 押すと、移動に合わせて地図が動きます。もう一度押すと停止します。</li>
          <li><b>掲示場の番号を押す:</b> 設置場所の説明と、Google マップへのリンクが表示されます。</li>
        </ul>

        <h3 style="font-size:15px; font-weight:700; margin:1em 0 0.5em; border-left:4px solid #34a853; padding-left:8px;">状態を記録する（LINE でのログインが必要）</h3>
        <ul style="padding-left: 20px; margin: 0;">
          <li>ログインしてから掲示場の番号を押し、状態を選択します。</li>
          <li><b>未着手:</b> 作業を始めていない。</li>
          <li><b>⏳ 着手:</b> これから貼る、または作業中。</li>
          <li><b>✅ 掲示:</b> 貼り終えた（はがす作業では、はがし終えた）。</li>
          <li><b>⚠️ 異常:</b> 掲示場の破損、他のポスターなどのため貼れない。</li>
          <li>異常の場合は、コメントに状況を記入してください。</li>
        </ul>

        <h3 style="font-size:15px; font-weight:700; margin:1em 0 0.5em; border-left:4px solid #34a853; padding-left:8px;">アイコンの意味</h3>
        <ul style="padding-left: 20px; margin: 0;">
          <li>👤: 自分が最後に記録した掲示場。</li>
          <li>💬: コメントのある掲示場。</li>
        </ul>

      <div id="help-offset-section" style="display:none;">
        <h3 style="font-size:15px; font-weight:700; margin:1em 0 0.5em; border-left:4px solid #34a853; padding-left:8px;">位置を修正する（ログインが必要）</h3>
        <p style="margin:0;">
          掲示場が移設された場合や、地図の位置が実際と異なる場合に利用します。<br>
          右下の「位置を修正」を押してから、掲示場の番号を正しい場所にドラッグします。<br>
          修正した位置は、他の人の地図にも反映されます。
        </p>
      </div>
      </div>
    </div>
  </div>
  <script>
  (function(){
    function adjust(){
      var h=document.getElementById('page-header');
      var c=document.getElementById('controls');
      if(!h||!c) return;
      var bottom=h.getBoundingClientRect().bottom;
      c.style.top=(bottom+8)+'px';
      // 狭い画面では検索欄が左端まで来るので、地図のボタンはその下に置く
      var s=document.getElementById('search-input');
      if(s&&window.innerWidth<=600) bottom=Math.max(bottom, s.getBoundingClientRect().bottom);
      document.documentElement.style.setProperty('--boards-map-buttons-top', bottom+'px');
    }
    adjust();
    window.addEventListener('resize',adjust);
    if(window.ResizeObserver) {
      var o=new ResizeObserver(adjust);
      o.observe(document.getElementById('page-header'));
      o.observe(document.getElementById('controls'));
    }
  })();
  </script>
  <script type="module" src="/boards/assets/js/main.js?v=<?php echo $assetVer; ?>"></script>
</body>

</html>
