# order-api と inventory の共通ビルド。SVC に order-api か inventory を渡す。
FROM golang:1.26.0-bookworm AS build
ARG SVC
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY . .
RUN CGO_ENABLED=0 go build -o /out/app ./${SVC}

FROM gcr.io/distroless/static-debian12:nonroot
COPY --from=build /out/app /app
ENTRYPOINT ["/app"]
