# syntax=docker/dockerfile:1

FROM debian:bookworm-slim AS builder

ARG BLOOD_VERSION=0.0.30
ARG TARGETARCH

RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates \
        clang-19 \
        curl \
        git \
        lld-19 \
    && ln -sf /usr/bin/clang-19 /usr/local/bin/clang \
    && ln -sf /usr/bin/ld.lld-19 /usr/local/bin/ld.lld \
    && rm -rf /var/lib/apt/lists/*

RUN set -eu; \
    case "${TARGETARCH}" in \
        amd64) host="linux-x86_64" ;; \
        arm64) host="linux-arm64" ;; \
        *) echo "unsupported TARGETARCH: ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    archive="blood-${BLOOD_VERSION}-${host}.tar.gz"; \
    base="https://github.com/anomalyco/blood/releases/download/v${BLOOD_VERSION}"; \
    tmp="$(mktemp -d)"; \
    curl -fsSL "${base}/${archive}" -o "${tmp}/${archive}"; \
    curl -fsSL "${base}/SHA256SUMS.txt" -o "${tmp}/SHA256SUMS.txt"; \
    (cd "${tmp}" && grep "  ${archive}\$" SHA256SUMS.txt > archive.sha256 && sha256sum -c archive.sha256); \
    mkdir -p /opt/blood; \
    tar -xzf "${tmp}/${archive}" -C /opt/blood; \
    rm -rf "${tmp}"

ENV PATH="/opt/blood:${PATH}"
ENV BLOOD_CC="clang-19"
ENV BLOOD_CPU="generic"

WORKDIR /app
COPY package.blood package.lock ./
RUN blood pkg fetch

COPY . .
RUN blood --frozen check --all-errors \
    && blood --frozen test \
    && blood --frozen build my_app.main --opt 3 --lto thin -o /out/my_app

FROM debian:bookworm-slim AS runtime

RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --uid 10001 --create-home --shell /usr/sbin/nologin aortix

COPY --from=builder /out/my_app /usr/local/bin/my_app

USER aortix
EXPOSE 8080
STOPSIGNAL SIGTERM

ENTRYPOINT ["/usr/local/bin/my_app"]
CMD ["0.0.0.0:8080"]
