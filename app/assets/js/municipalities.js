// 自治体一覧の絞り込み。表はサーバーが全部書き出しているので、合わない行を隠すだけ。
(() => {
    const form = document.querySelector('[data-list-filter]');
    if (!form) return;
    const nameInput = form.querySelector('[data-list-filter-name]');
    const prefSelect = form.querySelector('[data-list-filter-pref]');
    const status = form.querySelector('[data-list-filter-status]');
    const regionIndex = document.querySelector('[data-list-regions]');
    const normalize = (value) => String(value || '').normalize('NFKC').replace(/\s+/g, '').toLowerCase();

    const regions = Array.from(document.querySelectorAll('.region')).map((element) => ({
        element,
        prefectures: Array.from(element.querySelectorAll('[data-pref]')).map((section) => ({
            element: section,
            code: section.dataset.pref,
            rows: Array.from(section.querySelectorAll('tbody tr')).map((row) => ({
                element: row,
                // 「神奈川県川崎市」「川崎市」「14130」のどれでも見つかるようにする
                text: normalize(section.dataset.prefName + row.querySelector('.col-name').textContent
                    + ' ' + row.querySelector('.col-code').textContent),
            })),
        })),
    }));

    function apply() {
        const needle = normalize(nameInput.value);
        const pref = prefSelect.value;
        let total = 0;
        regions.forEach((region) => {
            let regionCount = 0;
            region.prefectures.forEach((prefecture) => {
                const inPref = pref === '' || prefecture.code === pref;
                let count = 0;
                prefecture.rows.forEach((row) => {
                    const show = inPref && (needle === '' || row.text.includes(needle));
                    row.element.hidden = !show;
                    if (show) count += 1;
                });
                prefecture.element.hidden = count === 0;
                regionCount += count;
            });
            region.element.hidden = regionCount === 0;
            total += regionCount;
        });
        const active = needle !== '' || pref !== '';
        if (regionIndex) regionIndex.hidden = active;
        status.textContent = !active
            ? ''
            : (total > 0 ? `${total.toLocaleString('ja-JP')} 自治体を表示中` : '一致する自治体はありません。');
    }

    let timer = 0;
    nameInput.addEventListener('input', () => {
        window.clearTimeout(timer);
        timer = window.setTimeout(apply, 150);
    });
    prefSelect.addEventListener('change', apply);
    form.addEventListener('submit', (event) => {
        event.preventDefault();
        apply();
        nameInput.blur();
    });
    form.hidden = false;
    // 「戻る」で入力が残っているとき
    if (nameInput.value !== '' || prefSelect.value !== '') apply();
})();
