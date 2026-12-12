# SPDX-FileCopyrightText: 2026 Verge
# SPDX-License-Identifier: AGPL-3.0-or-later

FROM python:3.12-alpine@sha256:bc21b0346f531d55bcf3759f1f03df668fa0f0ba6bb1f5fa50f395f9dd680ea7
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=UTC
WORKDIR /app
COPY requirements.txt ./
RUN apk upgrade --no-cache \
    && printf '%s\n' 'pip==26.3.1 --hash=sha256:5a08f47025d7d2502ca1434017098ba9ad26ab253cbfde8065aa4accc0d22afb' > /tmp/build-pip.txt \
    && python -m pip install --no-cache-dir --only-binary=:all: --require-hashes -r /tmp/build-pip.txt \
    && python -m pip install --no-cache-dir --only-binary=:all: --require-hashes -r requirements.txt \
    && python -m pip uninstall --yes pip \
    && rm -rf /tmp/build-pip.txt /usr/local/lib/python3.12/ensurepip \
    && addgroup -g 10001 faucet \
    && adduser -D -H -u 10001 -G faucet -h /data -s /sbin/nologin faucet \
    && install -d -m 0700 -o faucet -g faucet /data \
    && install -m 0600 -o faucet -g faucet /dev/null /data/.volume-ready
COPY faucet ./faucet
COPY LICENSE NOTICE ./
COPY docs/VERGE-LOGO-LICENSE ./VERGE-LOGO-LICENSE
ENV DATABASE_PATH=/data/faucet.sqlite APP_BIND=0.0.0.0 APP_PORT=8080
USER 10001:10001
EXPOSE 8080
STOPSIGNAL SIGTERM
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-m", "faucet.health"]
ENTRYPOINT ["python", "-m", "faucet"]
CMD ["serve"]
