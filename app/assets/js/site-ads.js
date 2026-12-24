// 広告（Google AdSense）を置く。1 ページに 2 枚まで（本文の途中と、本文の終わり）。
// ページの一番上には置かない。AdSense の「自動広告」は 1 ページ 6 枚までしか減らせず、
// 「詳細を見る」とだけ書いた広告がヘッダーのすぐ下に出て、サイトのボタンと見分けが付かなかった
// ので、管理画面で切ってある（2026-12-24）。
// 読み込んでよいページかどうかは lib/site_assets.php の site_render_analytics() が決める。
(function () {
    'use strict';

    var LIBRARY = 'https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client=';
    // 本文がこれより短いページ（見つからない・入力欄だけ）には出さない。
    var MIN_TEXT = 600;
    // 途中の広告は、本文の頭からも終わりからもこれだけ離れた所にだけ置く（px）。
    var MIN_GAP = 1200;

    /** 本文の真ん中にいちばん近い区切りの番号。頭と終わりから gap 離れた区切りが無ければ -1。 */
    function pickMiddle(offsets, height, gap) {
        var best = -1;
        offsets.forEach(function (offset, index) {
            if (offset < gap || height - offset < gap) {
                return;
            }
            if (best < 0 || Math.abs(offset - height / 2) < Math.abs(offsets[best] - height / 2)) {
                best = index;
            }
        });
        return best;
    }

    if (typeof module !== 'undefined' && module.exports) {
        module.exports = { pickMiddle: pickMiddle };
        return;
    }

    var config = window.siteAds;
    if (!config || !config.client) {
        return;
    }

    function box(slot) {
        var wrap = document.createElement('aside');
        wrap.className = 'site-ad';
        wrap.setAttribute('aria-label', '広告');
        var label = document.createElement('p');
        label.className = 'site-ad-label';
        label.textContent = '広告';
        var unit = document.createElement('ins');
        unit.className = 'adsbygoogle';
        unit.style.display = 'block';
        unit.dataset.adClient = config.client;
        unit.dataset.adSlot = slot;
        unit.dataset.adFormat = 'auto';
        // true だとスマホで本文の幅からはみ出し、画面いっぱいに広がる。
        unit.dataset.fullWidthResponsive = 'false';
        wrap.appendChild(label);
        wrap.appendChild(unit);
        return wrap;
    }

    function place() {
        var main = document.querySelector('main');
        var footer = document.querySelector('.site-footer');
        if (!main || !footer || main.textContent.replace(/\s+/g, '').length < MIN_TEXT) {
            return;
        }
        var top = main.getBoundingClientRect().top;
        var breaks = Array.prototype.slice.call(main.querySelectorAll('.notes-body > h2, #main > section'));
        var middle = pickMiddle(breaks.map(function (element) {
            return element.getBoundingClientRect().top - top;
        }), main.offsetHeight, Math.max(MIN_GAP, window.innerHeight));

        var boxes = [];
        if (middle >= 0) {
            boxes.push(box(config.middle));
            breaks[middle].parentNode.insertBefore(boxes[0], breaks[middle]);
        }
        var end = box(config.end);
        end.classList.add('site-ad-end');
        footer.parentNode.insertBefore(end, footer);
        boxes.push(end);

        var library = document.createElement('script');
        library.async = true;
        library.crossOrigin = 'anonymous';
        library.src = LIBRARY + encodeURIComponent(config.client);
        document.head.appendChild(library);
        boxes.forEach(function () {
            (window.adsbygoogle = window.adsbygoogle || []).push({});
        });
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', place);
    } else {
        place();
    }
}());
