/*
 * 行政文書のポスト（lib/gyosei_submit.php の gyosei_post_render()）。
 *
 * ファイルを落とすか選んだ時点で /gyosei/submit/ へ送る（送る釦は要らない）。送れたら受付番号と
 * 書き添えの欄を出す。JavaScript が無いときは、ふつうのフォームとして「送る」で送る。
 * 時刻の印が古ければ取り直して 1 回だけ送り直す。印を受け取ってすぐの送信はサーバーが断るので、少し待ってから送る。
 */
(function () {
    'use strict';

    var TOKEN_WAIT_MS = 2500;
    var TYPES = /\.(pdf|jpe?g|png)$/i;
    var MIMES = ['application/pdf', 'image/jpeg', 'image/png'];

    function label(bytes) {
        return bytes >= 1e6 ? (bytes / 1e6).toFixed(1) + 'MB' : Math.max(1, Math.round(bytes / 1e3)) + 'KB';
    }

    function parse(text) {
        try {
            return JSON.parse(text);
        } catch (error) {
            return null;
        }
    }

    function setup(section) {
        var form = section.querySelector('[data-gyosei-post]');
        var input = section.querySelector('[data-gyosei-post-input]');
        var drop = section.querySelector('[data-gyosei-post-drop]');
        var status = section.querySelector('[data-gyosei-post-status]');
        var progress = section.querySelector('[data-gyosei-post-progress]');
        var message = section.querySelector('[data-gyosei-post-message]');
        var done = section.querySelector('[data-gyosei-post-done]');
        var noteForm = section.querySelector('[data-gyosei-post-note]');
        var noteMessage = section.querySelector('[data-gyosei-post-note-message]');
        var again = section.querySelector('[data-gyosei-post-again]');
        var maxBytes = Number(section.getAttribute('data-max-bytes')) || 100 * 1024 * 1024;
        var maxFiles = Number(section.getAttribute('data-max-files')) || 20;
        var tokenAt = Date.now();
        var busy = false;
        if (!form || !input || !drop || !status || !done || typeof FormData === 'undefined' || typeof XMLHttpRequest === 'undefined') {
            return;
        }
        section.classList.add('is-enhanced');
        // 選んだらすぐ送られることが分かるように。指で触る端末では「落とす」は言わない。
        var hint = section.querySelector('[data-gyosei-post-hint]');
        if (hint) {
            var coarse = window.matchMedia && window.matchMedia('(pointer: coarse)').matches;
            hint.textContent = coarse ? '選択するとすぐに送信されます' : 'ドラッグ＆ドロップするか、選択するとすぐに送信されます';
        }

        function show(text, isError) {
            status.hidden = false;
            status.classList.toggle('is-error', !!isError);
            progress.hidden = !!isError;
            message.textContent = text;
        }

        function check(files) {
            var total = 0;
            if (!files.length) {
                return 'ファイルを選択してください。';
            }
            if (files.length > maxFiles) {
                return 'ファイルは 1 回に ' + maxFiles + ' 個までです。複数回に分けて送信してください。';
            }
            for (var i = 0; i < files.length; i++) {
                total += files[i].size;
                if (!TYPES.test(files[i].name) && MIMES.indexOf(files[i].type) < 0) {
                    return '「' + files[i].name + '」は送信できません。PDF・JPEG・PNG を選択してください。';
                }
                if (!files[i].size) {
                    return '「' + files[i].name + '」は空のファイルです。';
                }
            }
            if (total > maxBytes) {
                return '合計が 100MB を超えています（' + label(total) + '）。複数回に分けて送信してください。';
            }
            return '';
        }

        function refreshToken() {
            return fetch('/gyosei/submit/?token=1', { headers: { Accept: 'application/json' }, credentials: 'same-origin' })
                .then(function (response) { return response.json(); })
                .then(function (body) {
                    form.elements.token.value = body.token;
                    tokenAt = Date.now();
                });
        }

        function finish() {
            busy = false;
            section.classList.remove('is-busy');
            input.value = '';
        }

        function fail(body, code) {
            var text = 'ファイルを送信できませんでした。通信状態を確認して、もう一度お試しください。';
            if (body && body.errors && body.errors.length) {
                text = body.errors.join(' ');
            } else if (code === 413) {
                text = 'ファイルが大きすぎます。1 回の合計は 100MB までです。複数回に分けて送信してください。';
            } else if (code === 429) {
                text = '短時間に送信が集中しています。1 分ほど待ってから、もう一度お試しください。';
            }
            show(text, true);
            finish();
        }

        function succeed(body) {
            finish();
            status.hidden = true;
            form.hidden = true;
            section.querySelector('[data-gyosei-post-id]').textContent = body.id;
            if (noteForm) {
                noteForm.hidden = false;
                noteForm.reset();
                noteForm.elements.id.value = body.id;
                noteForm.elements.key.value = body.key;
                noteMessage.textContent = '';
            }
            done.hidden = false;
            done.focus();
        }

        function upload(files, retried) {
            var data = new FormData(form);
            data.delete('files[]');
            for (var i = 0; i < files.length; i++) {
                data.append('files[]', files[i], files[i].name);
            }
            var request = new XMLHttpRequest();
            // 送り先は属性から読む（書き添えのフォームには name="action" の欄があり、form.action はその欄を指す）。
            request.open('POST', form.getAttribute('action'));
            request.setRequestHeader('Accept', 'application/json');
            request.upload.onprogress = function (event) {
                if (event.lengthComputable) {
                    var percent = Math.round(event.loaded / event.total * 100);
                    progress.value = percent;
                    show('送信中… ' + percent + '%');
                }
            };
            request.onload = function () {
                var body = parse(request.responseText);
                if (request.status === 200 && body && body.ok) {
                    succeed(body);
                } else if (body && body.token && !retried) {
                    refreshToken()
                        .then(function () { setTimeout(function () { upload(files, true); }, TOKEN_WAIT_MS); })
                        .catch(function () { fail(null, 0); });
                } else {
                    fail(body, request.status);
                }
            };
            request.onerror = function () { fail(null, 0); };
            request.send(data);
        }

        function send(fileList) {
            var files = Array.prototype.slice.call(fileList || []);
            if (busy) {
                return;
            }
            var problem = check(files);
            if (problem) {
                show(problem, true);
                input.value = '';
                return;
            }
            busy = true;
            section.classList.add('is-busy');
            progress.value = 0;
            show('送信中… ' + files.length + ' 個・' + label(files.reduce(function (sum, file) { return sum + file.size; }, 0)));
            setTimeout(function () { upload(files, false); }, Math.max(0, TOKEN_WAIT_MS - (Date.now() - tokenAt)));
        }

        input.addEventListener('change', function () {
            if (input.files && input.files.length) {
                send(input.files);
            }
        });
        ['dragenter', 'dragover'].forEach(function (name) {
            drop.addEventListener(name, function (event) {
                event.preventDefault();
                drop.classList.add('is-over');
            });
        });
        ['dragleave', 'dragend', 'drop'].forEach(function (name) {
            drop.addEventListener(name, function () { drop.classList.remove('is-over'); });
        });
        drop.addEventListener('drop', function (event) {
            event.preventDefault();
            if (event.dataTransfer && event.dataTransfer.files && event.dataTransfer.files.length) {
                send(event.dataTransfer.files);
            }
        });
        form.addEventListener('submit', function (event) {
            event.preventDefault();
            send(input.files);
        });

        if (noteForm) {
            noteForm.addEventListener('submit', function (event) {
                event.preventDefault();
                var request = new XMLHttpRequest();
                request.open('POST', noteForm.getAttribute('action'));
                request.setRequestHeader('Accept', 'application/json');
                noteMessage.textContent = '補足を送信中…';
                request.onload = function () {
                    var body = parse(request.responseText);
                    if (request.status === 200 && body && body.ok) {
                        noteMessage.textContent = '補足を受け付けました。ありがとうございます。';
                    } else {
                        noteMessage.textContent = body && body.errors && body.errors.length ? body.errors.join(' ') : '補足を送信できませんでした。もう一度お試しください。';
                    }
                };
                request.onerror = function () { noteMessage.textContent = '補足を送信できませんでした。通信状態を確認して、もう一度お試しください。'; };
                request.send(new FormData(noteForm));
            });
        }

        if (again) {
            again.addEventListener('click', function () {
                done.hidden = true;
                form.hidden = false;
                status.hidden = true;
                input.value = '';
                input.focus();
            });
        }
    }

    Array.prototype.forEach.call(document.querySelectorAll('.gyosei-post'), setup);
})();
