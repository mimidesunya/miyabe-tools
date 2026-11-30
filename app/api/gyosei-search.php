<?php
declare(strict_types=1);

// 行政文書の全文検索（頁ごとの文字・件名・文書の名前・機関）。地域・機関・分野・年・入手の経路・案件で絞る。

require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'gyosei_search.php';

gyosei_search_handle();
