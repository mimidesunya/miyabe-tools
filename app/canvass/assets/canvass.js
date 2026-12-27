// 署名マップ（/canvass/）の地図。名簿の家を地図に出し、訪問結果とメモを記録してメンバーと共有する。
// 画面の決まり（2026-12-14 に作り直した。重なって出る欄や、位置の選び方が 2 通りあって分かりにくかった）:
// - 下の欄（#panel）はいつも 1 つだけ。家・検索・家を追加・使い方のどれかを出す。
// - 地図には凡例と件数をいつも出す。凡例を押すと、その訪問結果の家を出したり隠したりする。
// - 位置を選ぶ仕組みは 1 つ（位置を修正と家を追加で同じ）。欄は出したまま、地図をタップして選ぶ。
// 名簿の中身は全部 textContent で入れる（HTML として扱わない）。
(function () {
    'use strict';

    var config = JSON.parse(document.getElementById('canvass-config').textContent);
    var statuses = config.statuses;
    var apiBase = '/canvass/api.php?p=' + encodeURIComponent(config.project);
    // ここまで寄ると、家の印に訪問結果の絵文字を出す（離れているときは色の点だけ。家が多くても軽く出せる）。
    var EMOJI_ZOOM = 17;

    var state = {
        households: [],
        byId: {},
        markers: {},
        statusOn: {},
        sourceOn: {},
        sources: [],
        view: null,      // 下の欄に出しているもの: {mode: 'house'|'search'|'list'|'add'|'help', ...}
        pick: null,      // 地図をタップして位置を選んでいる間: {pin, opts}
        selected: null,  // 欄で開いている家（印を目立たせる）
        detailed: null,  // 印を絵文字つきで出しているか
        me: null,
        legendOpen: window.innerWidth >= 760,
    };
    Object.keys(statuses).forEach(function (key) { state.statusOn[key] = true; });

    // ---- 小さな道具 ----

    function $(id) { return document.getElementById(id); }

    function el(tag, attrs, children) {
        var node = document.createElement(tag);
        Object.keys(attrs || {}).forEach(function (k) {
            if (k === 'text') node.textContent = attrs[k];
            else if (k === 'class') node.className = attrs[k];
            else if (k.indexOf('on') === 0) node.addEventListener(k.slice(2), attrs[k]);
            else node.setAttribute(k, attrs[k]);
        });
        (children || []).forEach(function (c) { if (c) node.appendChild(typeof c === 'string' ? document.createTextNode(c) : c); });
        return node;
    }

    function toast(message) {
        var t = $('toast');
        t.textContent = message;
        t.hidden = false;
        clearTimeout(toast.timer);
        toast.timer = setTimeout(function () { t.hidden = true; }, Math.max(3000, message.length * 120));
    }

    function api(params, body) {
        var url = apiBase + (params ? '&' + params : '');
        var options = { credentials: 'same-origin', headers: {} };
        if (body) {
            options.method = 'POST';
            options.headers['Content-Type'] = 'application/json';
            options.headers['X-CSRF-Token'] = config.csrf;
            options.body = JSON.stringify(body);
        }
        return fetch(url, options).then(function (r) {
            return r.json().catch(function () { return {}; }).then(function (j) {
                if (!r.ok) throw new Error(j.error || ('通信できませんでした（' + r.status + '）'));
                return j;
            });
        });
    }

    // ひらがなをカタカナにし、空白を除いて、探しやすい形にそろえる。
    function fold(s) {
        return String(s || '')
            .replace(/[ぁ-ゖ]/g, function (c) { return String.fromCharCode(c.charCodeAt(0) + 0x60); })
            .replace(/[Ａ-Ｚａ-ｚ０-９]/g, function (c) { return String.fromCharCode(c.charCodeAt(0) - 0xFEE0); })
            .replace(/[\s　]+/g, '')
            .toLowerCase();
    }

    // DB の時刻（UTC の "YYYY-MM-DD HH:MM:SS"）を端末の時刻で「12/13 15:04」にする。
    function localTime(s) {
        var d = new Date(String(s || '').replace(' ', 'T') + 'Z');
        if (isNaN(d.getTime())) return s || '';
        var pad = function (n) { return (n < 10 ? '0' : '') + n; };
        return (d.getMonth() + 1) + '/' + d.getDate() + ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes());
    }

    function age(birth) {
        var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(birth || '');
        if (!m) return null;
        var now = new Date();
        var a = now.getFullYear() - Number(m[1]);
        if (now.getMonth() + 1 < Number(m[2]) || (now.getMonth() + 1 === Number(m[2]) && now.getDate() < Number(m[3]))) a--;
        return a;
    }

    function statusOf(k) { return statuses[k] || statuses.unvisited; }

    // 訪問結果の印（色の丸に絵文字）。凡例・ボタン・検索の結果で同じものを使う。
    function swatch(k) {
        var st = statusOf(k);
        return el('span', { class: 'sw', style: 'background:' + st.color, 'aria-hidden': 'true', text: st.emoji });
    }

    function statusText(k) {
        var st = statusOf(k);
        return (st.emoji ? st.emoji + ' ' : '') + st.label;
    }

    function namesOf(h) { return h.p.map(function (p) { return p.n; }).join('・'); }

    // 上の帯の高さ（地図の操作ボタンや、位置を選ぶ帯をその下に置く）を CSS に渡す。
    function syncBarHeight() {
        document.documentElement.style.setProperty('--bar-h', document.querySelector('.bar').offsetHeight + 'px');
    }
    syncBarHeight();
    window.addEventListener('resize', syncBarHeight);

    // ---- 地図 ----

    var gsiStd = L.tileLayer('https://cyberjapandata.gsi.go.jp/xyz/std/{z}/{x}/{y}.png', {
        maxNativeZoom: 18, maxZoom: 20,
        attribution: '<a href="https://maps.gsi.go.jp/development/ichiran.html" target="_blank" rel="noopener">地理院タイル</a>',
    });
    var gsiPhoto = L.tileLayer('https://cyberjapandata.gsi.go.jp/xyz/seamlessphoto/{z}/{x}/{y}.jpg', {
        maxNativeZoom: 18, maxZoom: 20,
        attribution: '<a href="https://maps.gsi.go.jp/development/ichiran.html" target="_blank" rel="noopener">地理院タイル</a>',
    });
    var osm = L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
        maxNativeZoom: 19, maxZoom: 20,
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a>',
    });
    var map = L.map('map', { zoomControl: true, layers: [gsiStd] }).setView([34.5, 135.6], 13);
    L.control.layers({ '地図（地理院）': gsiStd, '航空写真': gsiPhoto, 'OpenStreetMap': osm }, null, { position: 'topright' }).addTo(map);
    var markerLayer = L.layerGroup().addTo(map);

    map.on('click', function (e) {
        if (state.pick) placePin(e.latlng);
    });
    // 寄ったり動かしたりしたら、絵文字つきの印を見えている所だけ出し直す。
    map.on('moveend', function () {
        if (map.getZoom() >= EMOJI_ZOOM || state.detailed) drawMarkers();
    });

    // 同じ位置（町名までしか分からない家など）に重なる印を、小さな輪に並べる。
    function spreadPositions(list) {
        var groups = {};
        list.forEach(function (h) {
            if (h.lat === null || h.lon === null) return;
            var key = h.lat.toFixed(5) + ',' + h.lon.toFixed(5);
            (groups[key] = groups[key] || []).push(h);
        });
        var pos = {};
        Object.keys(groups).forEach(function (key) {
            var g = groups[key];
            if (g.length === 1) { pos[g[0].id] = [g[0].lat, g[0].lon]; return; }
            var r = 0.00005 * Math.ceil(Math.sqrt(g.length));
            g.forEach(function (h, i) {
                var a = 2 * Math.PI * i / g.length;
                pos[h.id] = [h.lat + r * Math.sin(a), h.lon + r * Math.cos(a) * 1.22];
            });
        });
        return pos;
    }

    function visible(h) {
        if (!state.statusOn[h.s]) return false;
        // 地図から追加した家で名前の無いものは、署名の種類で絞っても出す。
        if (state.sources.length === 0 || h.p.length === 0) return true;
        return h.p.some(function (p) {
            if (p.src.length === 0) return state.sourceOn[''] !== false;
            return p.src.some(function (s) { return state.sourceOn[s] !== false; });
        });
    }

    // 寄ったときの印。色の丸に訪問結果の絵文字、右上に 👤（自分が最後に記録）、左上に 💬（家のメモあり）。
    function markerIcon(h) {
        var st = statusOf(h.s);
        var node = el('div', { class: 'hm' + (h.g === 'approx' ? ' approx' : '') }, [
            el('span', { class: 'hm-dot', style: 'background:' + st.color, text: st.emoji }),
            h.w ? el('span', { class: 'hm-badge hm-me', text: '👤' }) : null,
            h.m ? el('span', { class: 'hm-badge hm-memo', text: '💬' }) : null,
        ]);
        return L.divIcon({ className: 'hm-icon' + (state.selected === h.id ? ' selected' : ''), html: node, iconSize: [30, 30], iconAnchor: [15, 15] });
    }

    function dotStyle(h) {
        var approx = h.g === 'approx';
        var sel = state.selected === h.id;
        return {
            radius: sel ? 11 : 8,
            color: sel ? '#111827' : (approx ? '#ffffff' : '#1f2933'),
            weight: sel ? 4 : (approx ? 2 : 1.5),
            dashArray: approx && !sel ? '3 3' : null,
            fillColor: statusOf(h.s).color,
            fillOpacity: 0.9,
        };
    }

    function drawMarkers() {
        markerLayer.clearLayers();
        state.markers = {};
        var shown = state.households.filter(visible);
        var pos = spreadPositions(shown);
        state.detailed = map.getZoom() >= EMOJI_ZOOM;
        var bounds = state.detailed ? map.getBounds().pad(0.5) : null;
        shown.forEach(function (h) {
            var p = pos[h.id];
            if (!p) return;
            if (bounds && !bounds.contains(p)) return;
            var marker = state.detailed
                ? L.marker(p, { icon: markerIcon(h), keyboard: false })
                : L.circleMarker(p, dotStyle(h));
            marker.bindTooltip(namesOf(h) || h.a, { direction: 'top', offset: state.detailed ? [0, -14] : [0, -6] });
            marker.on('click', function () { if (!state.pick) openHouse(h.id); });
            marker.addTo(markerLayer);
            state.markers[h.id] = marker;
        });
        renderLegend(shown.length);
    }

    // 欄で開いている家の印を目立たせる（前の家は元に戻す）。
    function select(id) {
        var prev = state.selected;
        state.selected = id;
        [prev, id].forEach(function (x) {
            var m = x === null ? null : state.markers[x];
            var h = x === null ? null : state.byId[x];
            if (!m || !h) return;
            if (m.setStyle) m.setStyle(dotStyle(h));
            else if (m.getElement()) m.getElement().classList.toggle('selected', x === id);
        });
    }

    // ---- 凡例（押すと、その訪問結果の家を出す・隠す） ----

    function renderLegend(shownCount) {
        var box = $('legend');
        box.textContent = '';
        var counts = {};
        var noPos = [];
        state.households.forEach(function (h) {
            counts[h.s] = (counts[h.s] || 0) + 1;
            if (h.lat === null) noPos.push(h);
        });
        var total = state.households.length;
        box.appendChild(el('button', { type: 'button', class: 'legend-head', 'aria-expanded': String(state.legendOpen), onclick: function () {
            state.legendOpen = !state.legendOpen;
            renderLegend(shownCount);
        } }, [
            el('span', { text: '訪問結果' }),
            el('small', { text: '全 ' + total + ' 軒' + (shownCount !== total ? '（表示 ' + shownCount + '）' : '') }),
            el('span', { class: 'caret', 'aria-hidden': 'true', text: state.legendOpen ? '▾' : '▸' }),
        ]));
        if (!state.legendOpen) return;
        var list = el('div', { class: 'legend-list' });
        Object.keys(statuses).forEach(function (k) {
            var on = state.statusOn[k];
            list.appendChild(el('button', {
                type: 'button', class: 'legend-item' + (on ? '' : ' off'), 'aria-pressed': String(on),
                title: statuses[k].hint + '（表示・非表示を切り替え）',
                onclick: function () { state.statusOn[k] = !state.statusOn[k]; drawMarkers(); },
            }, [swatch(k), el('span', { class: 'lg-label', text: statuses[k].label }), el('span', { class: 'lg-count', text: String(counts[k] || 0) })]));
        });
        box.appendChild(list);
        var hidden = Object.keys(statuses).filter(function (k) { return !state.statusOn[k]; });
        if (hidden.length) {
            box.appendChild(el('button', { type: 'button', class: 'linklike', text: 'すべての訪問結果を表示', onclick: function () {
                Object.keys(statuses).forEach(function (k) { state.statusOn[k] = true; });
                drawMarkers();
            } }));
        }
        box.appendChild(el('p', { class: 'legend-keys', text: '👤 自分が最後に記録　💬 家のメモあり' }));
        if (noPos.length) {
            box.appendChild(el('button', { type: 'button', class: 'linklike', text: '位置が未設定の家 ' + noPos.length + ' 軒', onclick: function () {
                openList('位置が未設定の家', noPos);
            } }));
        }
    }

    // ---- メニュー（名簿を選ぶ・名簿の管理・使い方・署名の種類で絞り込む） ----

    function closeMenu() {
        $('menu').hidden = true;
        $('menu-toggle').setAttribute('aria-expanded', 'false');
    }

    $('menu-toggle').addEventListener('click', function (e) {
        e.stopPropagation();
        var m = $('menu');
        m.hidden = !m.hidden;
        this.setAttribute('aria-expanded', String(!m.hidden));
    });
    document.addEventListener('click', function (e) {
        if (!$('menu').hidden && !e.target.closest('#menu') && !e.target.closest('#menu-toggle')) closeMenu();
    });
    $('help-open').addEventListener('click', function () { closeMenu(); openHelp(); });

    function buildSourceFilters() {
        var seen = {};
        state.households.forEach(function (h) { h.p.forEach(function (p) { p.src.forEach(function (s) { seen[s] = true; }); }); });
        state.sources = Object.keys(seen).sort();
        var box = $('source-filters');
        box.textContent = '';
        state.sources.forEach(function (s) {
            if (state.sourceOn[s] === undefined) state.sourceOn[s] = true;
            var input = el('input', { type: 'checkbox' });
            input.checked = state.sourceOn[s];
            input.addEventListener('change', function () { state.sourceOn[s] = input.checked; drawMarkers(); });
            box.appendChild(el('label', { class: 'chip' }, [input, s]));
        });
        $('source-box').hidden = state.sources.length === 0;
    }

    // ---- 下の欄（いつも 1 つだけ） ----

    function showPanel(view, build) {
        stopPicking();
        closeMenu();
        state.view = view;
        var panel = $('panel');
        panel.textContent = '';
        panel.className = 'panel panel-' + view.mode;
        panel.hidden = false;
        panel.scrollTop = 0;
        document.body.classList.add('panel-open');
        select(view.mode === 'house' ? view.id : null);
        build(panel);
    }

    function closePanel() {
        stopPicking();
        state.view = null;
        $('panel').hidden = true;
        document.body.classList.remove('panel-open');
        select(null);
    }

    // 欄の見出し。戻る先（検索の結果など）があれば「← 戻る」を出す。
    function panelHead(title, back) {
        return el('div', { class: 'panel-head' }, [
            back ? el('button', { type: 'button', class: 'back', text: '← ' + back.label, onclick: back.open }) : null,
            el('h2', { class: 'panel-title', text: title }),
            el('button', { type: 'button', class: 'close', 'aria-label': '閉じる', text: '×', onclick: closePanel }),
        ]);
    }

    // ---- 検索 ----

    function resultList(list, back) {
        var ul = el('ul', { class: 'result-list' });
        list.slice(0, 100).forEach(function (h) {
            ul.appendChild(el('li', {}, [el('button', { type: 'button', onclick: function () { openHouse(h.id, { fly: true, back: back }); } }, [
                swatch(h.s),
                el('span', { class: 'r-name', text: namesOf(h) || '（名前は未登録）' }),
                el('span', { class: 'r-addr', text: h.a }),
            ])]));
        });
        var box = el('div', {}, [ul]);
        if (list.length > 100) box.appendChild(el('p', { class: 'hint', text: '件数が多いため、先頭の 100 軒のみ表示しています。キーワードを追加して絞り込んでください。' }));
        return box;
    }

    function openSearch(q) {
        showPanel({ mode: 'search' }, function (panel) {
            var input = el('input', { type: 'search', class: 'field', placeholder: '名前・ふりがな・住所', 'aria-label': '名前・ふりがな・住所で検索', autocomplete: 'off' });
            input.value = q || '';
            var out = el('div', { class: 'result-box' });
            panel.appendChild(panelHead('🔍 検索'));
            panel.appendChild(input);
            panel.appendChild(out);
            var timer = null;
            function run() {
                out.textContent = '';
                var f = fold(input.value);
                if (f === '') { out.appendChild(el('p', { class: 'hint', text: '名前・ふりがな・住所の一部を入力してください。' })); return; }
                var hits = state.households.filter(function (h) {
                    if (fold(h.a).indexOf(f) >= 0) return true;
                    return h.p.some(function (p) { return fold(p.n).indexOf(f) >= 0 || fold(p.k).indexOf(f) >= 0; });
                });
                out.appendChild(el('p', { class: 'count', text: hits.length + ' 軒' }));
                var value = input.value;
                out.appendChild(resultList(hits, { label: '検索結果', open: function () { openSearch(value); } }));
            }
            input.addEventListener('input', function () { clearTimeout(timer); timer = setTimeout(run, 150); });
            run();
            if (!q) input.focus();
        });
    }

    function openList(title, list) {
        showPanel({ mode: 'list' }, function (panel) {
            panel.appendChild(panelHead(title + '（' + list.length + ' 軒）'));
            if (title === '位置が未設定の家') panel.appendChild(el('p', { class: 'hint', text: '住所から位置を特定できなかった家です。「位置を修正」で地図上の位置を指定してください。' }));
            panel.appendChild(resultList(list, { label: title, open: function () { openList(title, list.filter(function (h) { return state.byId[h.id] && state.byId[h.id].lat === null; })); } }));
        });
    }

    $('search-open').addEventListener('click', function () { openSearch(''); });

    // ---- 家 ----

    function openHouse(id, opts) {
        var h = state.byId[id];
        if (!h) return;
        opts = opts || {};
        showPanel({ mode: 'house', id: id, back: opts.back || null, s: h.s }, function (panel) { renderHouse(panel, h, null); });
        if (opts.fly && h.lat !== null) showAbovePanel(state.markers[id] ? state.markers[id].getLatLng() : L.latLng(h.lat, h.lon));
        api('action=detail&id=' + id).then(function (j) {
            if (houseOpen(id)) renderHouse($('panel'), h, j.household);
        }).catch(function (e) { toast(e.message); });
    }

    // 家の位置へ寄る。スマホでは下の欄に隠れないよう、欄の上の見えている所の真ん中に出す。
    function showAbovePanel(ll) {
        map.setView(ll, Math.max(map.getZoom(), 18), { animate: false });
        var panel = $('panel');
        if (window.innerWidth < 760 && !panel.hidden) map.panBy([0, panel.offsetHeight / 2], { animate: false });
    }

    function houseOpen(id) { return state.view && state.view.mode === 'house' && state.view.id === id; }

    function renderHouse(panel, h, detail) {
        state.view.s = h.s;
        panel.textContent = '';
        panel.appendChild(panelHead(h.a, state.view.back));

        var notes = el('div', { class: 'house-notes' }, [
            h.g === 'approx' ? el('p', { class: 'geo-note', text: '位置はおおよそです（番地まで特定できませんでした）。' }) : null,
            h.lat === null ? el('p', { class: 'geo-note', text: '位置が未設定です。「位置を修正」で地図上の位置を指定してください。' }) : null,
            h.ad ? el('p', { class: 'muted', text: detail && detail.added_by
                ? detail.added_by + ' さんが地図から追加した家（' + localTime(detail.added_at) + '）'
                : '地図から追加した家' }) : null,
        ]);
        panel.appendChild(notes);

        if (h.p.length) {
            var people = el('ul', { class: 'people-list' });
            h.p.forEach(function (p) {
                var a = age(p.b);
                people.appendChild(el('li', {}, [
                    el('span', { class: 'p-name', text: p.n }),
                    p.k ? el('span', { class: 'p-kana', text: p.k }) : null,
                    el('span', { class: 'p-age', text: a !== null ? a + '歳' : (p.br ? '生年月日: ' + p.br : '') }),
                    el('span', { class: 'p-src' }, p.src.map(function (s) { return el('span', { class: 'badge', text: s }); })),
                ]));
            });
            panel.appendChild(people);
        } else {
            panel.appendChild(el('p', { class: 'muted', text: '居住者の名前は未登録です。「＋家を追加」で同じ住所と名前を入力すると、この家に追加されます。' }));
        }

        // 訪問結果。メモを入れてから押すと、結果と一緒に履歴に残る。
        var note = el('input', { type: 'text', class: 'field', placeholder: '例: 夕方なら会える', maxlength: '200', 'aria-label': '訪問結果に添えるメモ' });
        var buttons = el('div', { class: 'status-buttons' });
        Object.keys(statuses).forEach(function (k) {
            var st = statuses[k];
            var current = h.s === k;
            buttons.appendChild(el('button', {
                type: 'button', class: 'status' + (current ? ' current' : ''), style: '--c:' + st.color,
                'aria-pressed': String(current), title: st.hint,
                onclick: function () {
                    api('', { action: 'status', id: h.id, status: k, note: note.value }).then(function (j) {
                        // 最後に記録したのが自分になる（読み直したあとの家に付ける）。
                        if (state.byId[h.id]) state.byId[h.id].w = true;
                        applyDetail(j.household);
                        toast('訪問結果を「' + statusText(k) + '」にしました');
                    }).catch(function (e) { toast(e.message); });
                },
            }, [swatch(k), el('span', { text: st.label })]));
        });
        panel.appendChild(el('section', { class: 'block' }, [
            el('h3', { text: '訪問結果' }),
            el('label', { class: 'sub' }, ['メモ（任意。入力してから訪問結果を押すと、履歴に一緒に保存されます）', note]),
            buttons,
        ]));

        var memo = el('textarea', { class: 'field', rows: '3', maxlength: '2000', placeholder: '例: 犬がいる。インターホンは裏口', 'aria-label': '家のメモ' });
        memo.value = detail ? (detail.memo || '') : (h.m || '');
        panel.appendChild(el('section', { class: 'block' }, [
            el('h3', { text: '💬 家のメモ' }),
            el('p', { class: 'hint', text: 'この家を訪問する人に常に表示されるメモです。' }),
            memo,
            el('button', { type: 'button', class: 'save', text: '保存', onclick: function () {
                api('', { action: 'memo', id: h.id, memo: memo.value }).then(function (j) {
                    applyDetail(j.household);
                    toast('家のメモを保存しました');
                }).catch(function (e) { toast(e.message); });
            } }),
        ]));

        var tools = el('div', { class: 'tools' });
        if (h.lat !== null) {
            tools.appendChild(el('a', { class: 'button', href: 'https://www.google.com/maps/dir/?api=1&destination=' + h.lat + ',' + h.lon, target: '_blank', rel: 'noopener', text: '🧭 Google マップで経路' }));
        }
        tools.appendChild(el('button', { type: 'button', text: '位置を修正', onclick: function () { startMove(h); } }));
        if (detail && detail.can_delete) {
            tools.appendChild(el('button', { type: 'button', class: 'danger', text: 'この家を削除', onclick: function () { confirmDelete(tools, h); } }));
        }
        panel.appendChild(tools);

        if (detail && detail.history && detail.history.length) {
            var ul = el('ul', { class: 'history' });
            detail.history.forEach(function (r) {
                var what = r.kind === 'status' ? '訪問結果: ' + statusText(r.status)
                    : r.kind === 'memo' ? '家のメモを更新' : r.kind === 'move' ? '位置を修正'
                    : r.kind === 'add' ? '地図から家を追加' : r.kind === 'person' ? '人を追加' : r.kind;
                ul.appendChild(el('li', {}, [
                    el('span', { class: 'h-when', text: localTime(r.created_at) }),
                    el('span', { class: 'h-who', text: r.user_name || '' }),
                    el('span', { class: 'h-what', text: what }),
                    (r.kind === 'status' || r.kind === 'person') && r.note ? el('span', { class: 'h-note', text: r.note }) : null,
                ]));
            });
            panel.appendChild(el('details', { class: 'history-box' }, [el('summary', { text: '履歴（' + detail.history.length + ' 件）' }), ul]));
        }
    }

    // 削除の確認は、ブラウザの確認窓でなく欄の中に出す。
    function confirmDelete(tools, h) {
        tools.textContent = '';
        tools.classList.add('confirm');
        tools.appendChild(el('p', { text: 'この家と、居住者・履歴を削除します。元に戻せません。' }));
        tools.appendChild(el('button', { type: 'button', class: 'danger-solid', text: '削除する', onclick: function () {
            api('', { action: 'delete', id: h.id }).then(function () {
                closePanel();
                return load(false);
            }).then(function () { toast('家を削除しました'); }).catch(function (e) { toast(e.message); });
        } }));
        tools.appendChild(el('button', { type: 'button', text: 'キャンセル', onclick: function () { openHouse(h.id, { back: state.view.back }); } }));
    }

    function applyDetail(d) {
        var h = state.byId[d.id];
        if (!h) return;
        h.s = d.status;
        h.m = (d.memo || '').slice(0, 80);
        h.lat = d.lat === null ? null : Number(d.lat);
        h.lon = d.lon === null ? null : Number(d.lon);
        h.g = d.geo_status;
        h.ad = d.added_at !== null && d.added_at !== undefined;
        drawMarkers();
        if (houseOpen(d.id)) renderHouse($('panel'), h, d);
    }

    // ---- 地図をタップして位置を選ぶ（位置を修正と家を追加で同じ仕組み） ----

    // opts: message（上の帯の案内）、placeNow（すぐピンを立てる）、start（はじめの位置）、
    //       onTap（ピンが立った・動いたとき）、okLabel と onOk（決めるボタン）、onCancel（やめたとき）
    function startPicking(opts) {
        stopPicking();
        state.pick = { pin: null, opts: opts };
        // 選んでいる間は家の印を押せなくし、薄くする。近くの家の印に当たると、選ぶのをやめてその家が開いていた。
        document.body.classList.add('picking');
        var start = opts.start || (state.me ? state.me.getLatLng() : null);
        if (start) map.setView(start, Math.max(map.getZoom(), 18));
        if (opts.placeNow) placePin(start || map.getCenter());
        var bar = $('pick-bar');
        bar.textContent = '';
        bar.appendChild(el('span', { class: 'pick-msg', text: opts.message }));
        if (opts.okLabel) {
            bar.appendChild(el('button', { type: 'button', class: 'primary', text: opts.okLabel, onclick: function () {
                if (!state.pick || !state.pick.pin) { toast('先に地図をタップしてください'); return; }
                opts.onOk(state.pick.pin.getLatLng());
            } }));
        }
        bar.appendChild(el('button', { type: 'button', text: 'キャンセル', onclick: function () {
            stopPicking();
            if (opts.onCancel) opts.onCancel();
        } }));
        bar.hidden = false;
    }

    function placePin(ll) {
        var p = state.pick;
        if (!p) return;
        if (!p.pin) {
            p.pin = L.marker(ll, { draggable: true, autoPan: true, zIndexOffset: 1000 }).addTo(map);
            p.pin.on('dragend', function () { if (p.opts.onTap) p.opts.onTap(p.pin.getLatLng()); });
        } else {
            p.pin.setLatLng(ll);
        }
        if (p.opts.onTap) p.opts.onTap(p.pin.getLatLng());
    }

    function pickedPosition() {
        return state.pick && state.pick.pin ? state.pick.pin.getLatLng() : null;
    }

    function stopPicking() {
        if (!state.pick) return;
        if (state.pick.pin) map.removeLayer(state.pick.pin);
        state.pick = null;
        document.body.classList.remove('picking');
        $('pick-bar').hidden = true;
    }

    function startMove(h) {
        startPicking({
            message: '地図をタップするか、ピンをドラッグして、正しい位置を指定してください。',
            start: h.lat !== null ? [h.lat, h.lon] : null,
            placeNow: true,
            okLabel: 'この位置に決定',
            onOk: function (ll) {
                api('', { action: 'move', id: h.id, lat: ll.lat, lon: ll.lng }).then(function (j) {
                    stopPicking();
                    applyDetail(j.household);
                    toast('位置を修正しました');
                }).catch(function (e) { toast(e.message); });
            },
        });
    }

    // ---- 家を追加 ----

    // 名簿にない家を、訪問している人が地図に追加する。「📍 地図をタップして位置を選ぶ」を押して地図をタップすると、
    // そこにピンが立ち、住所（市区町村と町名まで）が入る。番地と名前を書き足して「追加する」。
    // 地図を使わず住所だけ入れて追加すれば、住所から位置を探す。
    function openAdd() {
        showPanel({ mode: 'add' }, function (panel) {
            var exampleAddress = '例: 若葉町1丁目2-3 コーポ若葉101';
            var pick = el('button', { type: 'button', class: 'primary wide', text: '📍 地図をタップして位置を選ぶ' });
            var address = el('input', { type: 'text', class: 'field', maxlength: '200', autocomplete: 'off', placeholder: exampleAddress });
            var addressHint = el('p', { class: 'hint', text: config.prefix ? '「' + config.prefix + '」は省略できます。' : '' });
            var name = el('input', { type: 'text', class: 'field', maxlength: '100', autocomplete: 'off', placeholder: '例: 山田 太郎（分からなければ空欄）' });
            var kana = el('input', { type: 'text', class: 'field', maxlength: '100', autocomplete: 'off', placeholder: '例: やまだ たろう' });
            var submit = el('button', { type: 'button', class: 'primary', text: '追加する' });

            address.addEventListener('input', function () { address.dataset.auto = ''; });

            // ピンの位置の住所を調べて入れる（自分で書き換えたあとは上書きしない）。
            function lookUp(ll) {
                pick.textContent = '📍 ピンを立てました（地図をタップすると変更できます）';
                if (address.value !== '' && address.dataset.auto !== '1') return;
                address.value = '';
                address.placeholder = '住所を検索中…';
                api('action=reverse&lat=' + ll.lat + '&lon=' + ll.lng).then(function (j) {
                    if (address.value === '' && j.address) {
                        address.value = j.address;
                        address.dataset.auto = '1';
                        addressHint.textContent = '町名まで入力しました。番地と部屋番号を追加してください。';
                    }
                }).catch(function () {}).then(function () { address.placeholder = exampleAddress; });
            }

            function resetPick() {
                pick.classList.remove('active');
                pick.setAttribute('aria-pressed', 'false');
                pick.textContent = '📍 地図をタップして位置を選ぶ';
            }

            pick.addEventListener('click', function () {
                if (state.pick) return;
                startPicking({
                    message: '地図をタップするとピンが立ち、住所が自動で入力されます。',
                    onTap: lookUp,
                    onCancel: resetPick,
                });
                pick.classList.add('active');
                pick.setAttribute('aria-pressed', 'true');
                pick.textContent = '📍 地図をタップしてください';
            });

            submit.addEventListener('click', function () {
                var ll = pickedPosition();
                if (address.value.trim() === '') {
                    toast(ll ? '住所を検索中です。しばらくしてからもう一度お試しください' : '住所を入力するか、地図をタップして位置を指定してください');
                    return;
                }
                var who = name.value.trim();
                var body = { action: 'add', address: address.value, name: name.value, kana: kana.value };
                if (ll) { body.lat = ll.lat; body.lon = ll.lng; }
                submit.disabled = true;
                submit.textContent = '追加しています…';
                api('', body).then(function (j) {
                    stopPicking();
                    var d = j.household;
                    return load(false).then(function () {
                        var h = state.byId[d.id];
                        if (!h) return;
                        if (!j.created) {
                            toast(j.person_added ? 'この住所の家は登録済みのため、「' + who + '」さんを追加しました' : 'この住所の家は登録済みです');
                        } else if (d.lat === null) {
                            openHouse(d.id);
                            toast('家を追加しました。住所から位置を特定できなかったため、地図をタップして位置を指定してください');
                            startMove(h);
                            return;
                        } else {
                            toast(d.geo_status === 'approx' ? '家を追加しました。位置はおおよそです。ずれている場合は「位置を修正」で変更してください' : '家を追加しました');
                        }
                        openHouse(d.id, { fly: true });
                    });
                }).catch(function (e) {
                    toast(e.message);
                    submit.disabled = false;
                    submit.textContent = '追加する';
                });
            });

            panel.appendChild(panelHead('＋ 家を追加'));
            panel.appendChild(el('p', { class: 'hint', text: '名簿にない家を地図に追加します。追加した人と日時は履歴に保存されます。' }));
            panel.appendChild(el('div', { class: 'add-form' }, [
                pick,
                el('label', {}, ['住所', address]),
                addressHint,
                el('label', {}, ['名前', name]),
                el('label', {}, ['ふりがな（任意）', kana]),
                el('div', { class: 'actions' }, [submit, el('button', { type: 'button', text: 'キャンセル', onclick: closePanel })]),
            ]));
        });
    }

    $('add-house').addEventListener('click', openAdd);

    // ---- 使い方 ----

    function openHelp() {
        showPanel({ mode: 'help' }, function (panel) {
            panel.appendChild(panelHead('使い方'));
            var list = el('ul', { class: 'help-statuses' });
            Object.keys(statuses).forEach(function (k) {
                list.appendChild(el('li', {}, [swatch(k), el('b', { text: statuses[k].label }), el('span', { text: statuses[k].hint })]));
            });
            var section = function (title, items) {
                return el('section', { class: 'block' }, [el('h3', { text: title }), el('ul', { class: 'help-list' }, items.map(function (t) { return el('li', { text: t }); }))]);
            };
            panel.appendChild(el('section', { class: 'block' }, [el('h3', { text: '訪問結果' }), list]));
            panel.appendChild(section('地図のアイコン', [
                'アイコンの色と絵文字が訪問結果を表します。地図を拡大すると絵文字が表示されます。',
                '👤 は自分が最後に訪問結果を記録した家、💬 は家のメモがある家です。',
                '点線のアイコンは、位置がおおよその家です（番地まで特定できなかったもの）。',
                '凡例の訪問結果を押すと、該当する家の表示・非表示を切り替えられます。',
            ]));
            panel.appendChild(section('記録する', [
                '家のアイコンを押すと、詳細が表示されます。',
                '訪問結果のボタンを押すと保存され、他の人の地図にも反映されます（1 分ごとに更新）。',
                'メモを入力してから訪問結果を押すと、結果とともに履歴に保存されます。',
            ]));
            panel.appendChild(section('家を追加する', [
                '「＋家を追加」を押し、「📍 地図をタップして位置を選ぶ」を押して、地図をタップします。',
                '町名までの住所が自動で入力されるので、番地と部屋番号を追加して「追加する」を押します。',
                '同じ住所の家が登録済みの場合は、その家に名前を追加します。',
            ]));
            panel.appendChild(section('位置を修正する', [
                '家の詳細の「位置を修正」を押し、地図をタップするか、ピンをドラッグして「この位置に決定」を押します。',
            ]));
        });
    }

    // ---- 現在地 ----

    var watchId = null;
    $('gps').addEventListener('click', function () {
        var button = this;
        if (!navigator.geolocation) { toast('この端末では現在地を利用できません'); return; }
        if (watchId !== null) {
            navigator.geolocation.clearWatch(watchId);
            watchId = null;
            if (state.me) { map.removeLayer(state.me); state.me = null; }
            button.classList.remove('active');
            button.setAttribute('aria-pressed', 'false');
            return;
        }
        var first = true;
        button.classList.add('active');
        button.setAttribute('aria-pressed', 'true');
        watchId = navigator.geolocation.watchPosition(function (p) {
            var ll = [p.coords.latitude, p.coords.longitude];
            if (!state.me) state.me = L.circleMarker(ll, { radius: 7, color: '#ffffff', weight: 3, fillColor: '#1a73e8', fillOpacity: 1, interactive: false }).addTo(map);
            state.me.setLatLng(ll);
            if (first) { map.setView(ll, Math.max(map.getZoom(), 17)); first = false; }
        }, function () {
            toast('現在地を取得できませんでした');
            button.classList.remove('active');
            button.setAttribute('aria-pressed', 'false');
            watchId = null;
        }, { enableHighAccuracy: true, maximumAge: 10000 });
    });

    document.addEventListener('keydown', function (e) {
        if (e.key !== 'Escape') return;
        if (!$('menu').hidden) closeMenu();
        else if (state.pick) $('pick-bar').querySelector('button:last-child').click();
        else if (state.view) closePanel();
    });

    // ---- 読み込み ----

    function load(first) {
        return api('action=list').then(function (j) {
            state.households = j.households.map(function (h) {
                h.lat = h.lat === null ? null : Number(h.lat);
                h.lon = h.lon === null ? null : Number(h.lon);
                return h;
            });
            state.byId = {};
            state.households.forEach(function (h) { state.byId[h.id] = h; });
            if (first) buildSourceFilters();
            if (first) {
                var pts = state.households.filter(function (h) { return h.lat !== null; }).map(function (h) { return [h.lat, h.lon]; });
                if (pts.length) map.fitBounds(pts, { padding: [30, 30], maxZoom: 17, animate: false });
                if (state.households.length === 0) toast(config.canManage ? '名簿に家が登録されていません。メニューの「名簿の管理」から Excel を取り込んでください' : '名簿に家が登録されていません');
            }
            drawMarkers();
        }).catch(function (e) { toast(e.message); });
    }

    load(true);
    // メンバーが付けた記録を 1 分ごとに取り直す（入力中や位置を選んでいる間は待つ）。
    setInterval(function () {
        var active = document.activeElement;
        if (state.pick || (active && /^(INPUT|TEXTAREA)$/.test(active.tagName) && active.closest('#panel'))) return;
        load(false).then(function () {
            var v = state.view;
            if (!v || v.mode !== 'house') return;
            var h = state.byId[v.id];
            if (!h) { closePanel(); return; }
            // 開いている家の訪問結果がほかの人に変えられていたら、欄を出し直す。
            if (h.s !== v.s) openHouse(v.id, { back: v.back });
        });
    }, 60000);
})();
