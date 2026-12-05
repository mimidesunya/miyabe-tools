FROM nginx:1.30.8@sha256:755983e0e0e568e4c86297cc91485d7a6f9fb73e42d8a19cdba3eac9e8b8cfc9

RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get upgrade -y \
    && rm -rf /var/lib/apt/lists/*

# default.conf のログは日ごとのファイルでここへ書く。本番は nginx-logs ボリュームを
# 重ね、起動時にも作るが、ボリュームの無い `nginx -t` / `nginx -T`（CI）でも開けるようにする。
RUN mkdir -p /var/log/nginx/site && chown nginx:nginx /var/log/nginx/site

COPY ./nginx/default.conf /etc/nginx/conf.d/default.conf
COPY ./app /var/www/html
COPY ./lib /var/www/lib
