# 土台を上げたら requirements.txt の playwright の版も同じにする（同梱のブラウザと組になる）。
FROM mcr.microsoft.com/playwright/python:v1.65.3-noble

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update \
    && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends \
        php-cli \
        php-curl \
        php-mbstring \
        php-xml \
        php-sqlite3 \
        libgl1 \
        libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

COPY docker/scraper/requirements.txt /tmp/scraper-requirements.txt
RUN pip install --no-cache-dir -r /tmp/scraper-requirements.txt

# onnxruntime-gpu は CUDA・cuDNN を pip の nvidia-* から読むが、その場所を知らないと
# 何も言わずに CPU で動く（2026-12-19 に risu で確かめた）。ld.so に場所を登録しておく。
RUN python3 -c "import glob, os, nvidia; print('\n'.join(sorted(glob.glob(os.path.join(list(nvidia.__path__)[0], '*', 'lib')))))" \
        > /etc/ld.so.conf.d/pip-nvidia.conf \
    && ldconfig

WORKDIR /workspace
