<?php
declare(strict_types=1);

// 国連の人権文書 1 つ（頁ごとの文字）か、UHRI の勧告の段落 1 つ。

require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'un_docs_api.php';

un_api_handle('un_api_document', 'un-document');
