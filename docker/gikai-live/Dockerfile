# 議会中継の録音（tools/gikai_live/recorder.py）。Python の標準ライブラリと ffmpeg だけで動く。
# プログラムは置き場ごと読み取り専用で mount する（替わったら、録っていない間に自分で起こし直す）。
FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /workspace
CMD ["python3", "tools/gikai_live/recorder.py", "--data-root", "/data"]
