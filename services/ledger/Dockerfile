FROM golang:1.26-bookworm AS build
ARG LEDGER_REVISION=50e0c969d4895148a01600df1aa423a85de77572
WORKDIR /src
RUN git init \
    && git remote add origin https://github.com/ulekarsiddhant0-boop/ledger-engine.git \
    && git fetch --depth=1 origin "${LEDGER_REVISION}" \
    && git checkout --detach FETCH_HEAD \
    && test "$(git rev-parse HEAD)" = "${LEDGER_REVISION}"
RUN go mod download
RUN CGO_ENABLED=0 go build -trimpath -o /out/server ./cmd/server \
    && CGO_ENABLED=0 go build -trimpath -o /out/migrate ./cmd/migrate

FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl \
    && rm -rf /var/lib/apt/lists/* && useradd --system ledger
COPY --from=build /out/server /usr/local/bin/ledger-server
COPY --from=build /out/migrate /usr/local/bin/ledger-migrate
USER ledger
ENTRYPOINT ["/usr/local/bin/ledger-server"]
