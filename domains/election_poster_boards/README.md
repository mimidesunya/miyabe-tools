# Election Poster Boards domain

This directory owns the election poster-board application. It is intentionally
separate from the municipal-document domains (`minutes`, `reiki`, search,
OpenAPI and MCP).

## Boundary

- `php/`: LINE session handling, authorization and the mutable SQLite stores.
- `tools/`: database initialization and poster-board source-data maintenance.
- `tools/schema/`: SQLite schemas owned by this domain.
- `tests/`: boundary and compatibility tests.

The public `/boards/*` and `/line/*` paths remain in `app/` as stable HTTP
entry points. Shared code is limited to municipality identity/canonical slugs,
configuration loading and common site assets. This domain must not depend on
the minutes/reiki crawlers, OpenSearch, `/api/search`, or `/api/document`.

Runtime data remains below `data/boards/`, including the shared LINE user
database `data/boards/users.sqlite`.

Deployment excludes `boards.sqlite`, `tasks.sqlite`, and `users.sqlite` from
the directory mirror so remote location edits, progress, and identities are
never overwritten by a code deployment.

## 区で絞る（`?ku=`）

政令市（今は川崎市）では、市長の選挙は市全体が、市議会の選挙は区ごとが選挙区になる。
住所が「中原区 …」のように区の名前と空白で始まり、区が 2 つ以上ある自治体では、地図・一覧・凡例の数・KML を
`?ku=<区の名前>` で区に絞れる（`poster_boards_wards()` ほか、`php/runtime.php`）。記録（状態）は市全体と区で共通。
京都市のように区ごとに別の自治体として持っているところは、区が 1 つなので分けない。
試験は `tests/boards_wards_test.php`。
