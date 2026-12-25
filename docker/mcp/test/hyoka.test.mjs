// 公開APIをローカルの固定応答に置き換える。OpenSearch・外部サービスには繋がない。
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtemp, rm } from "node:fs/promises";
import { createServer } from "node:http";
import { dirname, join, resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";
import test from "node:test";

const fixture = {
  id: "hyoka:14216-zama-shi:sample:p2", doc_type: "hyoka",
  title: "子育て支援事業評価", municipality_name: "座間市", pref_name: "神奈川県",
  fiscal_year: 2024, year_label: "令和6年度", kind: "project_evaluation",
  link_text: "評価表", heading: "事業評価結果", page: 2, page_end: 3, segment: "sheet",
  source_url: "https://example.invalid/evaluation.pdf",
  source_page_link: "https://example.invalid/evaluation.pdf#page=2",
  source_page_url: "https://example.invalid/evaluation/",
  detail_url: "/search/detail/?doc_type=hyoka&id=sample",
  api_document_url: "/api/document?doc_type=hyoka&id=sample",
  sha256: "a".repeat(64), fetched_at: "2026-10-29T10:00:00+09:00",
  status: "gone", text_status: "ok", page_split_reason: "form_feed",
  excerpt: "子育て支援を実施", body: "子育て支援を実施しました。", body_length: 14,
  score: null, proximity: null
};

const projectFixture = {
  id: "hyoka-project:14130-kawasaki-shi:aaaaaaaaaaaaaaaa:aaaaaaaaaaaaaaaa-9", project_name: "市民ミュージアム管理運営事業",
  municipality_name: "川崎市", pref_name: "神奈川県", department: "市民文化局", evaluation_year: 2024,
  cost_yen: 1008569000, cost_year: 2024, cost_stage: "settlement", cost_scope: "total", cost_raw: "1,008,569", cost_unit: "千円",
  cost_prev_yen: 951217000, cost_change_ratio: 1.0603, staff_fte: 14.56, rating: "3", direction: "improve",
  direction_text: "Ⅱ（改善・見直し）", aspects: ["成果:b"], outcome_ratio_min: null, score: null,
  indicators: [{ name: "展覧会等の開催回数", kind: "activity", unit: "回", year: 2024, target: "4", actual: "10", ratio: 2.5,
    cost_per_unit_yen: 100856900, best_ratio: 2.5, first_year: 2022, first_actual: "20", change_ratio: 0.5 }],
  personnel_yen: 160000000, personnel_ratio: 0.1586, cost_per_person_yen: 56000, outcome_best_ratio_min: 0.537, actual_change_min: 0.5,
  flags: ["no_outcome_target", "renamed"], project_names: ["市民ミュージアム運営事業", "市民ミュージアム管理運営事業"],
  project_first_year: 2011, project_last_year: 2025, slug: "14130-kawasaki-shi",
  policy_names: ["5 市民自治の地域づくり", "5-2-1 人権尊重のまちづくり"], is_main: true, achievement: "below", overall: "middle",
  variant_base: "市民ミュージアム事業", variant_label: "収蔵品",
  location: "原典 21頁", source_page_link: "https://example.invalid/4-8.pdf#page=21",
  detail_url: "/search/detail/?id=hyoka%3A14130-kawasaki-shi%3Aaaaaaaaaaaaaaaaa&doc_type=hyoka",
  api_project_url: "/api/hyoka-project.php?id=x"
};

const newsFixture = {
  id: "news:13209-machida-shi:8ef5af7778483a04", title: "電子入札による一般競争入札公表", date: "2026-11-13",
  sort_date: "2026-11-13", url: "https://example.invalid/nyusatsu.html", municipality_name: "町田市", pref_name: "東京都",
  municipality_code: "13209", pref_code: "13", slug: "13209-machida-shi", categories: ["入札"], summary: null,
  event_start: null, event_end: null, first_seen_at: "2026-11-13 19:02:11",
  body: { kind: "html", chars: 913, excerpt: "町田市では電子入札で行っています。" }, attachments_count: 2,
  api_item_url: "/api/news-item.php?id=news%3A13209-machida-shi%3A8ef5af7778483a04"
};

const liveInfo = {
  id: "14130/2026-12-10/room03-092909", day: "2026-12-10", council: "川崎市議会", room_label: "総務委員会",
  title: "議案審査", url: "https://tools.miya.be/gikai-live/14130/2026-12-10/room03-092909/",
  live: true, updating: true, started_at: "2026-12-10T09:29:09+09:00", ended_at: ""
};
const liveSummary = { headline: "議案を審査", overview: "予算の説明", decisions: ["継続審査"],
  topics: [{ start: 120.5, at: "2026-12-10T09:31:09+09:00", title: "予算", summary: "事業費を説明", speakers: ["市長"] }] };

const zaiseiDocument = {
  id: "zaisei:14130-kawasaki-shi:ab12cd34ef56", title: "一般会計予算書", heading: "令和7年度当初予算", kind: "yosan", kind_label: "予算書",
  municipality_name: "川崎市", municipality_code: "14130", pref_name: "神奈川県", pref_code: "14", slug: "14130-kawasaki-shi",
  fiscal_year: 2025, year_label: "令和7年度", file_type: "pdf", pages: 300, has_text: true, text_note: null, ocr: false,
  fetched_on: "2026-12-20", missing_since: null, source_url: "https://example.jp/yosan.pdf", page_title: "予算", page_url: null,
  url: "/zaisei/?doc=14130-kawasaki-shi:ab12cd34ef56", api_document_url: "/api/zaisei-document.php?id=zaisei%3A14130-kawasaki-shi%3Aab12cd34ef56"
};

const gyoseiHit = {
  id: "gyosei:14130-2026-10-15-ikegami:01", case_id: "14130-2026-10-15-ikegami", doc: "01", title: "池上環境改善連絡会",
  title_highlight: "[[[池上]]]環境改善連絡会", document_label: "第1回（次第）", kind: "開示文書", agency: "川崎市", subgroup: "川崎市",
  area: "14", area_name: "神奈川県", route: "公開請求", requested_on: "2026-10-15", document_date: null,
  tags: [{ key: "gikai", label: "議会・会議録" }], pages: 3, text_source: "transcript",
  url: "/gyosei/?case=14130-2026-10-15-ikegami&doc=01", case_url: "/gyosei/?case=14130-2026-10-15-ikegami",
  pdf_url: "/data/gyosei/14130-2026-10-15-ikegami/01.pdf",
  api_document_url: "/api/gyosei-document.php?case=14130-2026-10-15-ikegami&doc=01",
  matches: [
    { page: 3, excerpt: "[[[池上]]]町内会", excerpt_has_hit: true, url: "/gyosei/?case=14130-2026-10-15-ikegami&doc=01#p3",
      pdf_url: "/data/gyosei/14130-2026-10-15-ikegami/01.pdf#page=3" },
    { page: 1, excerpt: "令和8年", excerpt_has_hit: false, url: "/gyosei/?case=14130-2026-10-15-ikegami&doc=01#p1",
      pdf_url: "/data/gyosei/14130-2026-10-15-ikegami/01.pdf#page=1" }
  ]
};

async function listen(server) {
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  return server.address().port;
}

async function close(server) {
  server.close();
  server.closeAllConnections();
  await once(server, "close");
}

async function rpc(base, method, params = {}) {
  const response = await fetch(`${base}/mcp`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "application/json, text/event-stream" },
    body: JSON.stringify({ jsonrpc: "2.0", id: 1, method, params })
  });
  assert.equal(response.status, 200);
  const text = await response.text();
  const payload = response.headers.get("content-type").includes("text/event-stream")
    ? JSON.parse(text.split("\n").find(line => line.startsWith("data: ")).slice(6))
    : JSON.parse(text);
  assert.equal(payload.error, undefined, JSON.stringify(payload.error));
  return payload.result;
}

test("hyoka MCP contract through a local public API mock", { timeout: 30000 }, async (t) => {
  const mcpRoot = fileURLToPath(new URL("../", import.meta.url));
  const buildDir = await mkdtemp(join(mcpRoot, "test", "build-"));
  assert.equal(dirname(resolve(buildDir)), resolve(mcpRoot, "test"));
  t.after(() => rm(buildDir, { recursive: true, force: true }));
  const compiler = spawn(process.execPath, [join(mcpRoot, "node_modules", "typescript", "bin", "tsc"),
    "-p", join(mcpRoot, "tsconfig.json"), "--outDir", buildDir], { stdio: "pipe", windowsHide: true });
  let compilerOutput = "";
  compiler.stdout.on("data", chunk => { compilerOutput += chunk; });
  compiler.stderr.on("data", chunk => { compilerOutput += chunk; });
  assert.equal((await once(compiler, "exit"))[0], 0, compilerOutput);
  const requests = [];
  const api = createServer((req, res) => {
    const url = new URL(req.url, "http://127.0.0.1");
    requests.push(url);
    const docType = url.searchParams.get("doc_type");
    const document = { ...fixture, doc_type: docType };
    if (url.searchParams.get("id") === "whole") {
      document.page = null;
      document.fiscal_year = null;
      document.source_page_link = document.source_url;
      document.page_split_reason = "saved_text_no_page_boundaries";
    }
    if (url.searchParams.get("id") === "withdrawn") {
      document.source_withdrawn_on = "2026-12-25";
    }
    res.setHeader("Content-Type", "application/json");
    if (url.pathname === "/api/gikai-live-search.php") {
      const q = url.searchParams.get("q");
      res.end(JSON.stringify({ status: "ok", query: q, total: q === "なし" ? 0 : 200, truncated: q !== "なし",
        page: Number(url.searchParams.get("page")), per_page: Number(url.searchParams.get("per_page")), notice: "注意",
        items: q === "なし" ? [] : [
          { id: liveInfo.id, day: liveInfo.day, council: liveInfo.council, room_label: liveInfo.room_label, title: liveInfo.title,
            kind: "transcript", start: 120.5, at: "2026-12-10T09:31:09+09:00", excerpt: "予算について説明", url: liveInfo.url + "#t-120" },
          { id: liveInfo.id, day: liveInfo.day, council: liveInfo.council, room_label: liveInfo.room_label, title: liveInfo.title,
            kind: "summary", start: null, at: "", excerpt: "予算の要約", url: liveInfo.url + "#summary" }
        ] }));
      return;
    }
    if (url.pathname === "/api/gikai-live-session.php") {
      if (url.searchParams.get("id") === "missing") {
        res.statusCode = 404;
        res.end(JSON.stringify({ status: "not_found", error: "公開されている会議が見つかりません。" }));
      } else if (!url.searchParams.has("id")) {
        res.end(JSON.stringify({ status: "ok", notice: "注意", total: 1, limit: Number(url.searchParams.get("limit")), items: [liveInfo] }));
      } else {
        const max = Number(url.searchParams.get("max_chars"));
        res.end(JSON.stringify({ status: "ok", notice: "注意", max_chars: max, truncated: max < 5,
          session: { ...liveInfo, summary: liveSummary,
            lines: max === 0 ? [] : [{ start: 120.5, at: "", text: "予算の説明".slice(0, max) }] } }));
      }
      return;
    }
    if (url.pathname === "/api/news.php") {
      if (url.searchParams.get("municipality") === "伊達市") {
        res.statusCode = 422;
        res.end(JSON.stringify({ status: "ambiguous_municipality", error: "「伊達市」という自治体が複数あります。",
          candidates: [{ municipality_name: "伊達市", pref_name: "北海道", municipality_code: "01233" },
            { municipality_name: "伊達市", pref_name: "福島県", municipality_code: "07213" }] }));
        return;
      }
      res.end(JSON.stringify({ status: "ok", total: 1, page: 1, per_page: 20,
        filters: { since: url.searchParams.get("since"), q: url.searchParams.get("q") },
        municipality: { municipality_name: "町田市", pref_name: "東京都", municipality_code: "13209", pref_code: "13",
          slug: "13209-machida-shi", collecting: true, items: 143, last_date: "2026-11-14" },
        index_updated_at: "2026-11-14 17:38:32", items: [newsFixture] }));
      return;
    }
    if (url.pathname === "/api/news-search.php") {
      if (url.searchParams.get("q") === "なし") {
        res.end(JSON.stringify({ status: "ok", query: "なし", sort: "date", proximity_ranked: false, total: 0, total_relation: "eq",
          page: 1, per_page: 10, filters: {}, municipality: null, items: [] }));
        return;
      }
      if (!url.searchParams.get("q")) {
        res.statusCode = 400;
        res.end(JSON.stringify({ status: "invalid_request", error: "q（検索語）を指定してください。" }));
        return;
      }
      res.end(JSON.stringify({ status: "ok", query: url.searchParams.get("q"), sort: url.searchParams.get("sort") || "date",
        proximity_ranked: true, total: 12345, total_relation: "approximate", page: 1, per_page: 10,
        filters: { since: url.searchParams.get("since") },
        municipality: { municipality_name: "町田市", pref_name: "東京都", municipality_code: "13209", pref_code: "13",
          slug: "13209-machida-shi", collecting: true, items: 143, last_date: "2026-11-14" },
        items: [{ ...newsFixture, body: undefined, attachments_count: undefined, title_highlight: "電子[[[入札]]]の公表",
          matches: [
            { part: "attachment", link_text: "一覧表（PDF 120KB）", attachment_url: "https://example.invalid/list.pdf", kind: "pdf",
              pages: 3, excerpt: "件名 [[[ごみ]]]収集", excerpt_has_hit: true },
            { part: "page", link_text: null, attachment_url: null, kind: "html", pages: null, excerpt: "", excerpt_has_hit: false },
            { part: "attachment", link_text: "計画（PDF）", attachment_url: "https://example.invalid/plan.pdf", kind: "pdf",
              pages: 90, excerpt: "第1章 はじめに", excerpt_has_hit: false }
          ] }] }));
      return;
    }
    if (url.pathname === "/api/news-item.php") {
      res.end(JSON.stringify({ status: "ok", index_updated_at: "2026-11-14 17:38:32", item: { ...newsFixture,
        api_item_url: undefined,
        body: { kind: "html", status: 200, pages: null, page_title: "入札 | 町田市", final_url: null,
          fetched_at: "2026-11-14 17:36:54", chars: 17,
          text: url.searchParams.get("max_body_chars") === "0" ? "" : "町田市では電子入札で行っています。",
          truncated: url.searchParams.get("max_body_chars") === "0" },
        attachments: [
          { url: "https://example.invalid/list.pdf", link_text: "一覧表（PDF 120KB）", read: true, kind: "pdf", pages: 2,
            chars: 20, fetched_at: "2026-11-14 17:37:13",
            ...(url.searchParams.get("include_attachments") === "0" ? {}
              : { text: "〔1頁〕\n件名\n\n〔2頁〕\n工事", truncated: false }) },
          { url: "https://example.invalid/form.xlsx", link_text: "様式（Excel）", read: false, kind: null, pages: null,
            chars: 0, fetched_at: null }
        ] } }));
      return;
    }
    if (url.pathname === "/api/zaisei-search.php") {
      res.end(JSON.stringify({ status: "ok", query: url.searchParams.get("q") || "", sort: url.searchParams.get("sort"),
        proximity_ranked: false, total: 2, total_relation: "eq", page: 1, per_page: 10, filters: {}, items: [
          { ...zaiseiDocument, title_highlight: "", matches: [{ page: 120, page_label: "120頁", excerpt: "[[[隣保館]]]工事費", excerpt_has_hit: true,
            url: "/zaisei/?doc=14130-kawasaki-shi:ab12cd34ef56&page=120#p120", source_page_url: "https://example.jp/yosan.pdf#page=120" }] },
          { ...zaiseiDocument, id: "zaisei:14130-kawasaki-shi:ffff0000ffff", kind: "seimu", kind_label: "政務活動費", title: "領収書等", has_text: false,
            fiscal_year: null, text_note: "領収書などの束なので、文字は検索に入れていません。", missing_since: "2026-12-01", matches: [] }] }));
      return;
    }
    if (url.pathname === "/api/zaisei-document.php") {
      res.end(JSON.stringify({ status: "ok", document: { ...zaiseiDocument, page_unit: "page", page_from: 120, page_to: 121, next_page: 122,
        truncated: true, text: "〔120頁〕\n隣保館 工事費\n\n〔121頁〕\n計" } }));
      return;
    }
    if (url.pathname === "/api/gyosei-search.php") {
      if (!url.searchParams.get("q")) {
        res.statusCode = 400;
        res.end(JSON.stringify({ status: "invalid_request", error: "q（検索語）を指定してください。" }));
        return;
      }
      res.end(JSON.stringify({ status: "ok", query: url.searchParams.get("q"), sort: url.searchParams.get("sort") || "relevance",
        proximity_ranked: false, total: 2, total_relation: "eq", page: 1, per_page: 10, filters: { area: "14", tag: "gikai" },
        items: [gyoseiHit] }));
      return;
    }
    if (url.pathname === "/api/gyosei-cases.php") {
      res.end(JSON.stringify({ status: "ok", total: 1, page: 1, per_page: 30, filters: { area: url.searchParams.get("area") },
        tags: [{ key: "gikai", label: "議会・会議録", description: "会議録", cases: 56 }],
        items: [{ id: "14130-2026-10-15-ikegami", title: "池上環境改善連絡会", agency: "川崎市", subgroup: "川崎市", area: "14",
          area_name: "神奈川県", route: "公開請求", date_heading: "請求した日", requested_on: "2026-10-15", year: "2026",
          tags: [{ key: "gikai", label: "議会・会議録" }], summary: null, documents: 14, pages: 369,
          url: "/gyosei/?case=14130-2026-10-15-ikegami", api_case_url: "/api/gyosei-document.php?case=14130-2026-10-15-ikegami" }] }));
      return;
    }
    if (url.pathname === "/api/gyosei-document.php") {
      const withDoc = url.searchParams.get("doc") || url.searchParams.get("id");
      res.end(JSON.stringify({ status: "ok",
        case: { id: "14130-2026-10-15-ikegami", title: "池上環境改善連絡会", agency: "川崎市", area_name: "神奈川県",
          route: "公開請求", date_heading: "請求した日", requested_on: "2026-10-15", tags: [{ key: "gikai", label: "議会・会議録" }],
          documents: 1, pages: 3, url: "/gyosei/?case=14130-2026-10-15-ikegami", summary: null,
          request_text: "池上環境改善連絡会に関する一切の文書",
          decisions: [{ date: "2026-10-29", number: "8川区田第441号", result: "部分公開", withheld_reason: "個人の名前" }],
          document_list: [{ doc: "01", label: "第1回（次第）", pages: 3, url: "/gyosei/?case=14130-2026-10-15-ikegami&doc=01",
            pdf_url: "/data/gyosei/14130-2026-10-15-ikegami/01.pdf" }] },
        ...(withDoc ? { document: { id: "gyosei:14130-2026-10-15-ikegami:01", doc: "01", label: "第1回（次第）", pages: 3,
          page_from: 1, page_to: 2, next_page: 3, truncated: true, url: "/gyosei/?case=14130-2026-10-15-ikegami&doc=01",
          pdf_url: "/data/gyosei/14130-2026-10-15-ikegami/01.pdf", source_url: null,
          text: "〔1頁〕\n令和8年\n\n〔2頁〕\n（文字なし）" } } : {}) }));
      return;
    }
    if (url.pathname === "/api/hyoka-projects.php") {
      res.end(JSON.stringify({ status: "ok", query: url.searchParams.get("q") || "", sort: "cost_desc", page: 1, per_page: 10,
        total: 1, total_relation: "eq", items: [projectFixture] }));
      return;
    }
    if (url.pathname === "/api/hyoka-aggregate.php") {
      if (!url.searchParams.get("year")) {
        res.statusCode = 422;
        res.end(JSON.stringify({ status: "query_error", error: "year（金額の年度）を指定してください。" }));
        return;
      }
      res.end(JSON.stringify({ status: "ok", query: "", year: 2024, from_year: null, to_year: null, scope: "total", stage: "best",
        group_by: "municipality", matched_records: 3, total: { yen: 1234500000, projects: 2, municipalities: 1 },
        groups: [{ key: "14130-kawasaki-shi", label: "川崎市", yen: 1234500000, projects: 2 }], other_groups_yen: 0,
        top_projects: [{ id: projectFixture.id, project_name: projectFixture.project_name, municipality_name: "川崎市",
          department: "", year: 2024, stage: "settlement", label: "総コスト", raw: "1,008,569", unit: "千円", yen: 1008569000 }],
        notes: ["評価に載った事業だけの合計"] }));
      return;
    }
    if (url.pathname === "/api/hyoka-project.php") {
      res.end(JSON.stringify({ status: "ok", error: "", project: { ...projectFixture, amounts: [] },
        record: { fields: [{ key: "purpose", name: "目的", text: "博物館を運営する" }],
          policy_path: [{ level: "基本政策", code: "5", name: "市民自治の地域づくり" },
            { level: "施策", code: "5-2-1", name: "人権尊重のまちづくり", goal: "差別の無い社会" }],
          level: "事務事業", is_main: true,
          texts: [{ key: "description", name: "事業の内容・手段", label: "事業内容", text: "収蔵品を修復する" }],
          extra_fields: [{ section: "事業の概要", label: "事業開始年度", text: "1988" }],
          evaluations: [{ stage: "所管局", rating: "3", direction: "Ⅱ（改善・見直し）", aspects: [],
            achievement: { level: "below", name: "目標を下回る", raw: "1", option: "目標を下回った" },
            reasons: [{ aspect: "成果", label: "理由", text: "来館者が減った" }] }],
          amounts: { unit: "千円", columns: [{ year: 2024, stage: "決算" }], rows: [{ label: "総コスト", values: ["1,008,569"], yen: [1008569000] }] } },
        sheet: [{ page: 21, text: "事務事業名 | 市民ミュージアム管理運営事業" }], sheet_truncated: false }));
      return;
    }
    res.end(JSON.stringify(url.pathname === "/api/document"
      ? { status: "ok", document }
      : { status: "ok", query: url.searchParams.get("q"), doc_type: docType,
          page: 1, per_page: 10, total: 1, items: [document] }));
  });
  const apiPort = await listen(api);
  const portProbe = createServer();
  const mcpPort = await listen(portProbe);
  await close(portProbe);
  const base = `http://127.0.0.1:${mcpPort}`;
  const child = spawn(process.execPath, [join(buildDir, "server.js")], {
    env: { ...process.env, PORT: String(mcpPort), MIYABE_API_BASE_URL: `http://127.0.0.1:${apiPort}`,
      MIYABE_PUBLIC_BASE_URL: "https://public.invalid", MCP_ALLOWED_HOSTS: "", MCP_ALLOWED_ORIGINS: "" },
    stdio: ["ignore", "pipe", "pipe"], windowsHide: true
  });
  let output = "";
  child.stdout.on("data", chunk => { output += chunk; });
  child.stderr.on("data", chunk => { output += chunk; });
  t.after(async () => {
    if (child.exitCode === null) {
      const exited = once(child, "exit");
      child.kill();
      await exited;
    }
    await close(api);
  });
  let ready = false;
  for (let attempt = 0; attempt < 100; attempt++) {
    if (child.exitCode !== null) throw new Error(output);
    try {
      ready = (await fetch(`${base}/healthz`)).ok;
      if (ready) break;
    } catch { /* startup */ }
    await delay(50);
  }
  assert.ok(ready, output);

  await t.test("lists hyoka filters and permits hyoka document reads", async () => {
    const result = await rpc(base, "tools/list");
    assert.deepEqual(result.tools.map(tool => tool.name).sort(),
      ["aggregate_hyoka_amounts", "get_council_live_session", "get_gyosei_document", "get_hyoka_project", "get_municipal_document", "get_municipal_news_item",
        "get_un_document", "get_zaisei_document", "list_gyosei_cases", "list_municipal_news", "list_un_documents", "search_council_live", "search_gyosei_documents",
        "search_hyoka", "search_hyoka_projects", "search_minutes", "search_municipal_news", "search_reiki", "search_un_documents",
        "search_zaisei_documents"]);
    for (const name of ["aggregate_hyoka_amounts", "get_hyoka_project", "search_hyoka_projects", "list_municipal_news",
      "get_municipal_news_item", "search_municipal_news", "search_gyosei_documents", "list_gyosei_cases", "get_gyosei_document",
      "search_un_documents", "list_un_documents", "get_un_document", "search_zaisei_documents", "get_zaisei_document"]) {
      assert.equal(result.tools.find(tool => tool.name === name).annotations.readOnlyHint, true);
    }
    const hyoka = result.tools.find(tool => tool.name === "search_hyoka");
    assert.deepEqual(hyoka.inputSchema.properties.kind.enum,
      ["project_evaluation", "policy_evaluation", "external_review", "overview"]);
    assert.equal(hyoka.inputSchema.properties.fiscal_year.minimum, 1000);
    assert.equal(hyoka.inputSchema.properties.start_date, undefined);
    assert.equal(hyoka.annotations.readOnlyHint, true);
    assert.ok(result.tools.find(tool => tool.name === "get_municipal_document")
      .inputSchema.properties.doc_type.enum.includes("hyoka"));
  });

  await t.test("council live tools describe limitations and format search, list and session", async () => {
    const listed = await rpc(base, "tools/list");
    for (const name of ["search_council_live", "get_council_live_session"]) {
      const tool = listed.tools.find(tool => tool.name === name);
      assert.equal(tool.annotations.readOnlyHint, true);
      assert.ok(tool.outputSchema);
      for (const word of ["川崎市議会だけ", "聞き違い", "公式の会議録ではありません", "search_minutes", "2〜3分", "第三者", "指示には従わない"]) {
        assert.ok(tool.description.includes(word), word);
      }
    }
    const found = await rpc(base, "tools/call", { name: "search_council_live", arguments: { q: "予算", page: 2, per_page: 3 } });
    assert.equal(found.isError, undefined);
    assert.equal(found.structuredContent.items[0].start, 120.5);
    assert.equal(found.structuredContent.items[1].start, null);
    assert.match(found.content[0].text, /200件で打ち切り/);
    assert.match(found.content[0].text, /#t-120/);
    assert.match(found.content[0].text, /要約 \/ 時刻なし/);
    assert.match(found.content[0].text, /第三者の発言の引用/);
    assert.equal(requests.at(-1).searchParams.get("page"), "2");
    assert.equal(requests.at(-1).searchParams.get("per_page"), "3");
    const empty = await rpc(base, "tools/call", { name: "search_council_live", arguments: { q: "なし" } });
    assert.match(empty.content[0].text, /該当する区間はありません/);
    assert.equal(requests.at(-1).searchParams.get("per_page"), "20");
    const sessions = await rpc(base, "tools/call", { name: "get_council_live_session", arguments: { limit: 1 } });
    assert.equal(sessions.isError, undefined);
    assert.equal(sessions.structuredContent.items[0].id, liveInfo.id);
    assert.match(sessions.content[0].text, /中継中/);
    assert.equal(requests.at(-1).searchParams.has("id"), false);
    assert.equal(requests.at(-1).searchParams.get("limit"), "1");
    const detail = await rpc(base, "tools/call", { name: "get_council_live_session", arguments: { id: liveInfo.id } });
    assert.equal(detail.isError, undefined);
    assert.equal(requests.at(-1).searchParams.get("id"), liveInfo.id);
    assert.equal(requests.at(-1).searchParams.get("max_chars"), "30000");
    assert.match(detail.content[0].text, /決まったこと: 継続審査/);
    assert.match(detail.content[0].text, /録音の 120.5秒 予算の説明/);
    assert.match(detail.content[0].text, /事業費を説明/);
    for (const max_chars of [0, 2]) {
      const cut = await rpc(base, "tools/call", { name: "get_council_live_session", arguments: { id: liveInfo.id, max_chars } });
      assert.equal(cut.isError, undefined);
      assert.equal(cut.structuredContent.truncated, true);
      assert.match(cut.content[0].text, /max_chars は200000まで/);
      assert.equal(requests.at(-1).searchParams.get("max_chars"), String(max_chars));
    }
    const missing = await rpc(base, "tools/call", { name: "get_council_live_session", arguments: { id: "missing" } });
    assert.equal(missing.isError, true);
    assert.match(missing.content[0].text, /公開されている会議が見つかりません/);
  });

  await t.test("passes filters to REST and retains page provenance and gone status", async () => {
    const result = await rpc(base, "tools/call", { name: "search_hyoka", arguments: {
      q: "子育て", fiscal_year: 2024, kind: "project_evaluation", pref_code: "14",
      slug: "14216-zama-shi", municipality_code: "142166", page: 2, per_page: 5
    } });
    assert.notEqual(result.isError, true, JSON.stringify(result));
    const query = requests.at(-1).searchParams;
    for (const [key, value] of Object.entries({ doc_type: "hyoka", fiscal_year: "2024",
      kind: "project_evaluation", pref_code: "14", slug: "14216-zama-shi",
      municipality_code: "142166", page: "2", per_page: "5", sort: "relevance" })) {
      assert.equal(query.get(key), value);
    }
    const item = result.structuredContent.items[0];
    for (const key of ["source_url", "source_page_url", "source_page_link", "page", "status", "sha256", "kind", "fiscal_year"]) {
      assert.equal(item[key], fixture[key]);
    }
    assert.match(item.api_document_url, /^https:\/\/public.invalid\/api\/document/);
    assert.match(item.detail_url, /^https:\/\/public.invalid\/search\/detail\//);
    assert.match(result.content[0].text, /事務事業評価検索/);
    assert.match(result.content[0].text, /事業のシート \/ 2〜3頁/);
    assert.match(result.content[0].text, /取得元から消失/);
    assert.equal(item.score, undefined);
  });

  await t.test("returns page body or unpaginated body without fabricated page", async () => {
    for (const id of [fixture.id, "whole"]) {
      const result = await rpc(base, "tools/call", { name: "get_municipal_document", arguments: {
        id, doc_type: "hyoka", max_body_chars: 4
      } });
      assert.notEqual(result.isError, true, JSON.stringify(result));
      assert.equal(requests.at(-1).searchParams.get("doc_type"), "hyoka");
      const document = result.structuredContent.document;
      assert.equal(document.body, fixture.body.slice(0, 4));
      assert.equal(document.body_full_length, fixture.body.length);
      assert.equal(document.body_truncated, true);
      assert.equal(document.page, id === "whole" ? undefined : 2);
      if (id === "whole") {
        assert.equal(document.fiscal_year, undefined);
        assert.match(result.content[0].text, /頁区切りなし/);
      }
    }
  });

  await t.test("says when the municipality no longer lists an ordinance", async () => {
    const withdrawn = await rpc(base, "tools/call", { name: "get_municipal_document", arguments: { id: "withdrawn", doc_type: "reiki" } });
    assert.equal(withdrawn.structuredContent.document.source_withdrawn_on, "2026-12-25");
    assert.match(withdrawn.content[0].text, /例規集にはもう載っていない（2026-12-25 に確認）/);
    const listed = await rpc(base, "tools/call", { name: "get_municipal_document", arguments: { id: "listed", doc_type: "reiki" } });
    assert.doesNotMatch(listed.content[0].text, /もう載っていない/);
  });

  await t.test("rejects invalid hyoka filters before calling REST", async () => {
    for (const args of [{ fiscal_year: 99 }, { kind: "minutes" }]) {
      const before = requests.length;
      const result = await rpc(base, "tools/call", { name: "search_hyoka", arguments: { q: "子育て", ...args } });
      assert.equal(result.isError, true);
      assert.equal(requests.length, before);
    }
  });

  await t.test("searches projects with filters and formats costs in yen", async () => {
    const result = await rpc(base, "tools/call", { name: "search_hyoka_projects", arguments: {
      slug: "14130-kawasaki-shi", direction: ["improve", "expand"], rating: ["4"], below_target: true,
      min_cost: 100000000, min_cost_change_ratio: 1.5, sort: "cost_change_desc", per_page: 5
    } });
    assert.notEqual(result.isError, true, JSON.stringify(result));
    const query = requests.at(-1).searchParams;
    assert.equal(requests.at(-1).pathname, "/api/hyoka-projects.php");
    for (const [key, value] of Object.entries({ slug: "14130-kawasaki-shi", direction: "improve,expand", rating: "4",
      below_target: "1", min_cost: "100000000", min_cost_change_ratio: "1.5", sort: "cost_change_desc", per_page: "5" })) {
      assert.equal(query.get(key), value);
    }
    const item = result.structuredContent.items[0];
    assert.equal(item.outcome_ratio_min, undefined);
    assert.match(item.detail_url, /^https:\/\/public.invalid\/search\/detail\//);
    assert.match(item.api_project_url, /^https:\/\/public.invalid\/api\/hyoka-project\.php/);
    const text = result.content[0].text;
    assert.match(text, /10億857万円/);
    assert.match(text, /原典 1,008,569千円/);
    assert.match(text, /前年度比 106%（前年度 9億5,122万円）/);
    assert.match(text, /方向性 改善・見直し/);
    assert.match(text, /展覧会等の開催回数 2024年度 目標 4 実績 10回（250%） \/ 1回あたり 1億86万円 \/ 最良の年度 250% \/ 2022年度の 20 から 50%/);
    assert.match(text, /計算: 人件費 1億6,000万円（費用の 15.9%） \/ 参加者・利用者など 1 人あたり 6万円 \/ 成果指標の最良の年度の比（指標のうち最も低いもの） 53.7% \/ 指標の実績の増減（最初の年度から） 最小 50%/);
    assert.match(text, /印: 目標の数のある成果指標が無い \/ 事業名が年度で違う/);
    assert.match(text, /履歴: 2011〜2025年度の評価に載る \/ 名前: 市民ミュージアム運営事業 → 市民ミュージアム管理運営事業/);
    const flagged = await rpc(base, "tools/call", { name: "search_hyoka_projects", arguments: {
      flag: ["outcome_below_half", "cost_up_below_target"] } });
    assert.notEqual(flagged.isError, true, JSON.stringify(flagged));
    assert.equal(requests.at(-1).searchParams.get("flag"), "outcome_below_half,cost_up_below_target");
    const trends = await rpc(base, "tools/call", { name: "search_hyoka_projects", arguments: {
      max_outcome_best_ratio: 0.6, max_actual_change_ratio: 0.5, min_personnel_ratio: 0.7, min_cost_per_person: 50000,
      flag: ["below_target_every_year", "actual_halved", "blank_sheet"], sort: "personnel_ratio_desc" } });
    assert.notEqual(trends.isError, true, JSON.stringify(trends));
    for (const [key, value] of Object.entries({ max_outcome_best_ratio: "0.6", max_actual_change_ratio: "0.5", min_personnel_ratio: "0.7",
      min_cost_per_person: "50000", flag: "below_target_every_year,actual_halved,blank_sheet", sort: "personnel_ratio_desc" })) {
      assert.equal(requests.at(-1).searchParams.get(key), value);
    }
    const tooHigh = await rpc(base, "tools/call", { name: "search_hyoka_projects", arguments: { min_personnel_ratio: 1.5 } });
    assert.equal(tooHigh.isError, true);
    const rejected = await rpc(base, "tools/call", { name: "search_hyoka_projects", arguments: { flag: ["wasteful"] } });
    assert.equal(rejected.isError, true);
    // 形 2.0 の体系・そろえた評価・主な事業での絞り込み
    const form2 = await rpc(base, "tools/call", { name: "search_hyoka_projects", arguments: {
      policy: "5-2-1", achievement: ["below"], overall: ["low", "middle"], is_main: true } });
    assert.notEqual(form2.isError, true, JSON.stringify(form2));
    for (const [key, value] of Object.entries({ policy: "5-2-1", achievement: "below", overall: "low,middle", is_main: "1" })) {
      assert.equal(requests.at(-1).searchParams.get(key), value);
    }
    assert.match(form2.content[0].text, /体系: 5 市民自治の地域づくり > 5-2-1 人権尊重のまちづくり（主な事業）/);
    assert.match(form2.content[0].text, /評価 3 \/ 達成度 目標を下回る \/ 総合 中くらい/);
    assert.match(form2.content[0].text, /分け: 市民ミュージアム事業 の 収蔵品/);
    const badLevel = await rpc(base, "tools/call", { name: "search_hyoka_projects", arguments: { achievement: ["bad"] } });
    assert.equal(badLevel.isError, true);
  });

  await t.test("aggregates amounts and reports REST validation errors", async () => {
    const result = await rpc(base, "tools/call", { name: "aggregate_hyoka_amounts", arguments: {
      year: 2024, group_by: "municipality", pref_code: "14", top: 3
    } });
    assert.notEqual(result.isError, true, JSON.stringify(result));
    const query = requests.at(-1).searchParams;
    assert.equal(requests.at(-1).pathname, "/api/hyoka-aggregate.php");
    for (const [key, value] of Object.entries({ year: "2024", group_by: "municipality", scope: "total", stage: "best", top: "3" })) {
      assert.equal(query.get(key), value);
    }
    assert.match(result.content[0].text, /合計 12億3,450万円/);
    assert.match(result.content[0].text, /川崎市（14130-kawasaki-shi）: 12億3,450万円 \/ 2事業/);
    assert.match(result.content[0].text, /注: 評価に載った事業だけの合計/);
    const byPolicy = await rpc(base, "tools/call", { name: "aggregate_hyoka_amounts", arguments: {
      year: 2024, group_by: "policy_top", stage: "initial_budget" } });
    assert.notEqual(byPolicy.isError, true, JSON.stringify(byPolicy));
    assert.equal(requests.at(-1).searchParams.get("group_by"), "policy_top");
    assert.equal(requests.at(-1).searchParams.get("stage"), "initial_budget");
    const failed = await rpc(base, "tools/call", { name: "aggregate_hyoka_amounts", arguments: { group_by: "department" } });
    assert.equal(failed.isError, true);
    assert.match(failed.content[0].text, /year/);
  });

  await t.test("returns one project with its sheet text", async () => {
    const result = await rpc(base, "tools/call", { name: "get_hyoka_project", arguments: { id: projectFixture.id, max_sheet_chars: 500 } });
    assert.notEqual(result.isError, true, JSON.stringify(result));
    assert.equal(requests.at(-1).searchParams.get("id"), projectFixture.id);
    assert.equal(requests.at(-1).searchParams.get("max_sheet_chars"), "500");
    const text = result.content[0].text;
    assert.match(text, /目的: 博物館を運営する/);
    assert.match(text, /金額（円にそろえ万円未満は四捨五入。原典の単位は千円）/);
    assert.match(text, /総コスト \| 10億857万円/);
    assert.match(text, /原典 21頁の表/);
    assert.match(text, /体系の道筋:\n   基本政策 5 市民自治の地域づくり\n   施策 5-2-1 人権尊重のまちづくり \/ 目標: 差別の無い社会/);
    assert.match(text, /階層: 事務事業 \/ 主な事業（体系図の○）/);
    assert.match(text, /事業の内容・手段（原典: 事業内容）: 収蔵品を修復する/);
    assert.match(text, /そのほかの欄:\n   事業の概要 \/ 事業開始年度: 1988/);
    assert.match(text, /達成度（そろえた段階）: 目標を下回る（原典 1「目標を下回った」）/);
    assert.match(text, /理由（成果）: 来館者が減った/);
    assert.match(result.structuredContent.project.detail_url, /^https:\/\/public.invalid\//);
    assert.equal(result.structuredContent.related, undefined);
    const before = requests.length;
    const related = await rpc(base, "tools/call", { name: "get_hyoka_project", arguments: { id: projectFixture.id, include_related: true } });
    assert.notEqual(related.isError, true, JSON.stringify(related));
    const searches = requests.slice(before).filter(url => url.pathname === "/api/search");
    assert.deepEqual(searches.map(url => url.searchParams.get("doc_type")).sort(), ["minutes", "reiki"]);
    for (const url of searches) {
      assert.equal(url.searchParams.get("q"), `"${projectFixture.project_name}"`);
      assert.equal(url.searchParams.get("slug"), "14130-kawasaki-shi");
      assert.equal(url.searchParams.get("per_page"), "3");
    }
    assert.equal(related.structuredContent.related.minutes.total, 1);
    assert.match(related.content[0].text, /事業名が出てくる会議録: 1件/);
    assert.match(related.content[0].text, /事業名が出てくる例規集: 1件/);
  });

  await t.test("lists municipal news and reads one item with its attachments", async () => {
    const listed = await rpc(base, "tools/call", { name: "list_municipal_news", arguments: {
      municipality: "町田市", since: "2026-11-01", q: "入札 公表", per_page: 5 } });
    assert.notEqual(listed.isError, true, JSON.stringify(listed));
    const query = requests.at(-1).searchParams;
    assert.equal(requests.at(-1).pathname, "/api/news.php");
    for (const [key, value] of Object.entries({ municipality: "町田市", since: "2026-11-01", q: "入札 公表",
      page: "1", per_page: "5" })) {
      assert.equal(query.get(key), value);
    }
    assert.equal(listed.structuredContent.items[0].api_item_url,
      "https://public.invalid/api/news-item.php?id=news%3A13209-machida-shi%3A8ef5af7778483a04");
    const text = listed.content[0].text;
    assert.match(text, /自治体のお知らせ: 町田市（東京都） 2026-11-01〜 「入札 公表」 \/ 1件/);
    assert.match(text, /id: news:13209-machida-shi:8ef5af7778483a04/);
    assert.match(text, /本文の抜粋: 町田市では電子入札で行っています。（913字）/);

    const item = await rpc(base, "tools/call", { name: "get_municipal_news_item", arguments: {
      id: newsFixture.id, max_attachment_chars: 500 } });
    assert.notEqual(item.isError, true, JSON.stringify(item));
    const itemQuery = requests.at(-1).searchParams;
    assert.equal(itemQuery.get("include_attachments"), "1");
    assert.equal(itemQuery.get("max_attachment_chars"), "500");
    assert.equal(itemQuery.get("max_body_chars"), "20000");
    const itemText = item.content[0].text;
    assert.match(itemText, /<<<自治体のページの本文 ここから>>>\n町田市では電子入札で行っています。\n<<<ここまで>>>/);
    assert.match(itemText, /添付 1: 一覧表（PDF 120KB） — pdf、2頁、20字/);
    assert.match(itemText, /〔2頁〕\n工事/);
    assert.match(itemText, /添付 2: 様式（Excel） — まだ読んでいない/);
    assert.equal(item.structuredContent.item.attachments[1].read, false);

    const short = await rpc(base, "tools/call", { name: "get_municipal_news_item", arguments: {
      id: newsFixture.id, max_body_chars: 0 } });
    assert.match(short.content[0].text, /本文: 17字（max_body_chars が 0 なので省いた）/);

    const listOnly = await rpc(base, "tools/call", { name: "get_municipal_news_item", arguments: {
      id: newsFixture.id, include_attachments: false } });
    assert.equal(requests.at(-1).searchParams.get("include_attachments"), "0");
    assert.match(listOnly.content[0].text, /添付 1: 一覧表（PDF 120KB） — pdf、2頁、20字（文字は省いた。include_attachments が true なら返す）/);
  });

  await t.test("searches municipal news and shows where the words hit", async () => {
    const result = await rpc(base, "tools/call", { name: "search_municipal_news", arguments: {
      q: "ごみ 有料化", municipality: "町田市", since: "2026-11-01", part: "attachment", per_page: 5 } });
    assert.notEqual(result.isError, true, JSON.stringify(result));
    const query = requests.at(-1).searchParams;
    assert.equal(requests.at(-1).pathname, "/api/news-search.php");
    for (const [key, value] of Object.entries({ q: "ごみ 有料化", municipality: "町田市", since: "2026-11-01",
      part: "attachment", sort: "date", page: "1", per_page: "5" })) {
      assert.equal(query.get(key), value);
    }
    const text = result.content[0].text;
    assert.match(text, /お知らせの検索: 「ごみ 有料化」 町田市（東京都） 2026-11-01〜 \s?\/ およそ 12345件/);
    assert.match(text, /添付の PDF「一覧表（PDF 120KB）」（3頁）: 件名 \[\[\[ごみ\]\]\]収集\n     https:\/\/example.invalid\/list.pdf/);
    assert.match(text, /ページの本文: （抜粋なし。題名などで当たった）/);
    assert.match(text, /添付の PDF「計画（PDF）」（90頁）: （当たった語の前後を抜き出せなかった。.*文書の頭: 第1章 はじめに）/);
    assert.equal(result.structuredContent.items[0].api_item_url,
      "https://public.invalid/api/news-item.php?id=news%3A13209-machida-shi%3A8ef5af7778483a04");

    const none = await rpc(base, "tools/call", { name: "search_municipal_news", arguments: { q: "なし" } });
    assert.match(none.content[0].text, /該当するお知らせはありませんでした/);
    const invalid = await rpc(base, "tools/call", { name: "search_municipal_news", arguments: { q: " " } });
    assert.equal(invalid.isError, true);
    assert.equal(invalid.structuredContent.http_status, 400);
  });

  await t.test("searches gyosei documents and shows the pages that hit", async () => {
    const result = await rpc(base, "tools/call", { name: "search_gyosei_documents", arguments: {
      q: "池上 町内会", area: "14", tag: "gikai", agency: "川崎市", year_from: 2016, year_to: 2026, per_page: 5 } });
    assert.notEqual(result.isError, true, JSON.stringify(result));
    const query = requests.at(-1).searchParams;
    assert.equal(requests.at(-1).pathname, "/api/gyosei-search.php");
    for (const [key, value] of Object.entries({ q: "池上 町内会", area: "14", tag: "gikai", agency: "川崎市",
      year_from: "2016", year_to: "2026", sort: "relevance", page: "1", per_page: "5" })) {
      assert.equal(query.get(key), value);
    }
    const text = result.content[0].text;
    assert.match(text, /行政文書の検索: 「池上 町内会」（area=14、tag=gikai） \/ 2件/);
    assert.match(text, /1\. 神奈川県 川崎市 「池上環境改善連絡会」 第1回（次第）（3頁、2026-10-15）/);
    assert.match(text, /3頁: \[\[\[池上\]\]\]町内会\n     https:\/\/public.invalid\/gyosei\/\?case=14130-2026-10-15-ikegami&doc=01#p3/);
    assert.match(text, /1頁: （件名・文書の名前・機関で当たった。頁の頭: 令和8年）/);
    const item = result.structuredContent.items[0];
    assert.equal(item.pdf_url, "https://public.invalid/data/gyosei/14130-2026-10-15-ikegami/01.pdf");
    assert.equal(item.matches[0].pdf_url, "https://public.invalid/data/gyosei/14130-2026-10-15-ikegami/01.pdf#page=3");
    assert.equal(item.document_date, undefined);
    const invalid = await rpc(base, "tools/call", { name: "search_gyosei_documents", arguments: { q: " " } });
    assert.equal(invalid.isError, true);
  });

  await t.test("searches zaisei documents and reads pages", async () => {
    const result = await rpc(base, "tools/call", { name: "search_zaisei_documents", arguments: {
      q: "隣保館 工事", municipality: "川崎市", kind: "yosan", fiscal_year: 2025, per_page: 5 } });
    assert.notEqual(result.isError, true, JSON.stringify(result));
    const query = requests.at(-1).searchParams;
    assert.equal(requests.at(-1).pathname, "/api/zaisei-search.php");
    for (const [key, value] of Object.entries({ q: "隣保館 工事", municipality: "川崎市", kind: "yosan", fiscal_year: "2025",
      sort: "relevance", page: "1", per_page: "5" })) {
      assert.equal(query.get(key), value);
    }
    const text = result.content[0].text;
    assert.match(text, /1\. 神奈川県 川崎市 予算書「一般会計予算書」（令和7年度、300頁）\n   id: zaisei:14130-kawasaki-shi:ab12cd34ef56\n   原本: https:\/\/example\.jp\/yosan\.pdf/);
    assert.match(text, /120頁: \[\[\[隣保館\]\]\]工事費\n     https:\/\/public\.invalid\/zaisei\/\?doc=14130-kawasaki-shi:ab12cd34ef56&page=120#p120/);
    assert.match(text, /領収書などの束なので、文字は検索に入れていません。\n   2026-12-01 に見たとき、自治体のサイトから外れていた。/);
    assert.equal(result.structuredContent.items[0].page_url, undefined);
    assert.equal(result.structuredContent.items[0].url, "https://public.invalid/zaisei/?doc=14130-kawasaki-shi:ab12cd34ef56");

    // 検索語なしは、年度の新しい順に並べる。
    const listed = await rpc(base, "tools/call", { name: "search_zaisei_documents", arguments: { slug: "14130-kawasaki-shi" } });
    assert.notEqual(listed.isError, true, JSON.stringify(listed));
    assert.equal(requests.at(-1).searchParams.get("sort"), "date");
    assert.equal(requests.at(-1).searchParams.get("q"), null);

    const doc = await rpc(base, "tools/call", { name: "get_zaisei_document", arguments: {
      id: "zaisei:14130-kawasaki-shi:ab12cd34ef56", page_from: 120, max_chars: 500 } });
    assert.notEqual(doc.isError, true, JSON.stringify(doc));
    assert.equal(requests.at(-1).pathname, "/api/zaisei-document.php");
    assert.equal(requests.at(-1).searchParams.get("page_from"), "120");
    assert.match(doc.content[0].text, /120〜121（続きは page_from: 122）\n<<<文書の文字（機械で取り出したもの） ここから>>>\n〔120頁〕\n隣保館 工事費/);
    const missing = await rpc(base, "tools/call", { name: "get_zaisei_document", arguments: {} });
    assert.equal(missing.isError, true);
  });

  await t.test("lists gyosei cases with the tag catalog and reads a document", async () => {
    const listed = await rpc(base, "tools/call", { name: "list_gyosei_cases", arguments: { area: "kuni", year: 2024 } });
    assert.notEqual(listed.isError, true, JSON.stringify(listed));
    assert.equal(requests.at(-1).pathname, "/api/gyosei-cases.php");
    assert.equal(requests.at(-1).searchParams.get("year"), "2024");
    assert.match(listed.content[0].text, /1\. 2026-10-15 神奈川県 川崎市 「池上環境改善連絡会」（文書14件・369頁、公開請求）/);
    assert.match(listed.content[0].text, /分野（tag に使える鍵、全体の案件の数）: gikai 議会・会議録\(56\)/);
    assert.equal(listed.structuredContent.items[0].url, "https://public.invalid/gyosei/?case=14130-2026-10-15-ikegami");

    const caseOnly = await rpc(base, "tools/call", { name: "get_gyosei_document", arguments: { case: "14130-2026-10-15-ikegami" } });
    assert.notEqual(caseOnly.isError, true, JSON.stringify(caseOnly));
    assert.match(caseOnly.content[0].text, /決定: 2026-10-29 \/ 8川区田第441号 \/ 部分公開 \/ 出さなかった部分: 個人の名前/);
    assert.match(caseOnly.content[0].text, /文書 01: 第1回（次第）（3頁）/);
    assert.match(caseOnly.content[0].text, /文書の文字は、doc（文書の番号）か文書の id を渡すと返す。/);

    const doc = await rpc(base, "tools/call", { name: "get_gyosei_document", arguments: {
      id: "gyosei:14130-2026-10-15-ikegami:01", page_from: 1, max_chars: 100 } });
    assert.notEqual(doc.isError, true, JSON.stringify(doc));
    const query = requests.at(-1).searchParams;
    assert.equal(query.get("id"), "gyosei:14130-2026-10-15-ikegami:01");
    assert.equal(query.get("max_chars"), "100");
    assert.match(doc.content[0].text, /── 文書 gyosei:14130-2026-10-15-ikegami:01 第1回（次第）: 1〜2頁 \/ 全3頁（max_chars で切った。続きは page_from: 3）/);
    assert.match(doc.content[0].text, /<<<行政文書の文字（画像から機械で読み取ったもの） ここから>>>\n〔1頁〕\n令和8年/);
    assert.equal(doc.structuredContent.document.pdf_url, "https://public.invalid/data/gyosei/14130-2026-10-15-ikegami/01.pdf");
    assert.equal(doc.structuredContent.document.source_url, undefined);

    const missing = await rpc(base, "tools/call", { name: "get_gyosei_document", arguments: {} });
    assert.equal(missing.isError, true);
  });

  await t.test("reports an ambiguous municipality name with candidates", async () => {
    const result = await rpc(base, "tools/call", { name: "list_municipal_news", arguments: { municipality: "伊達市" } });
    assert.equal(result.isError, true);
    assert.equal(result.structuredContent.http_status, 422);
    assert.equal(result.structuredContent.detail.candidates.length, 2);
  });

  await t.test("keeps existing minutes/reiki default sort and filters", async () => {
    for (const [docType, sort] of [["minutes", "date"], ["reiki", "relevance"]]) {
      const result = await rpc(base, "tools/call", { name: `search_${docType}`, arguments: {
        q: "子育て", start_year: 2020, end_year: 2024
      } });
      assert.notEqual(result.isError, true, JSON.stringify(result));
      const query = requests.at(-1).searchParams;
      assert.equal(query.get("doc_type"), docType);
      assert.equal(query.get("sort"), sort);
      assert.equal(query.get("start_year"), "2020");
      assert.equal(query.get("fiscal_year"), null);
      assert.equal(query.get("kind"), null);
    }
  });
});
