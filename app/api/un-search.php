<?php
declare(strict_types=1);

// 国連の人権文書と勧告の全文検索（英語の本文。日本語の決まった言葉は英語に広げる）。

require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'un_docs_search.php';

un_search_handle();
