// 議会中継の録音（管理者だけの画面）: 要約・書き起こしの時刻を押すと、その所から聞く。
// 録っている途中の再生は、いまの区間（part）だけなので、audio の data-offset（その区間が録音の何秒目から
// 始まるか）を引いて位置を決める。
document.addEventListener('click', (event) => {
    const button = event.target.closest('button[data-seek]');
    if (!button) {
        return;
    }
    const audio = button.closest('.recording')?.querySelector('audio');
    if (!audio) {
        return;
    }
    const position = Number(button.dataset.seek) - Number(audio.dataset.offset || 0);
    if (!(position >= 0)) {
        return;
    }
    audio.currentTime = position;
    audio.play().catch(() => {});
    audio.scrollIntoView({ block: 'nearest' });
});
