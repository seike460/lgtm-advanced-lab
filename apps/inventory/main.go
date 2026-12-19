// inventory は在庫の引き当てを行う。不具合 slow_inventory と inventory_error をここで再現する。
package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"log/slog"
	"net/http"
	"os"
	"time"

	"github.com/exaring/otelpgx"
	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/seike460/lgtm-advanced-lab/apps/telemetry"
	"go.opentelemetry.io/contrib/instrumentation/net/http/otelhttp"
	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/trace"
	"math/rand/v2"
)

type item struct {
	SKU string `json:"sku"`
	Qty int    `json:"qty"`
}

type server struct {
	db  *pgxpool.Pool
	log *slog.Logger
}

// recomputeStockChecksum は在庫の整合性チェックを装った CPU 計算。
// sleep ではなく計算で時間を使うので、プロファイルにこの関数名が出る。
func recomputeStockChecksum(seed string, d time.Duration) [32]byte {
	sum := sha256.Sum256([]byte(seed))
	deadline := time.Now().Add(d)
	for time.Now().Before(deadline) {
		for i := 0; i < 20000; i++ {
			sum = sha256.Sum256(sum[:])
		}
	}
	return sum
}

func (s *server) reserve(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()
	span := trace.SpanFromContext(ctx)
	fault := r.Header.Get("X-Lab-Fault")
	span.SetAttributes(attribute.String("lab.fault", fault))

	var req struct {
		OrderRef string `json:"order_ref"`
		Items    []item `json:"items"`
	}
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil || len(req.Items) == 0 {
		http.Error(w, "bad request", http.StatusBadRequest)
		return
	}
	s.log.InfoContext(ctx, "在庫の引き当てを始めます", "items", len(req.Items), "lab.fault", fault)

	if fault == "inventory_error" {
		s.log.ErrorContext(ctx, "在庫の引き当てに失敗しました", "lab.fault", fault)
		http.Error(w, "inventory error", http.StatusInternalServerError)
		return
	}
	if fault == "slow_inventory" {
		d := time.Duration(800+rand.IntN(700)) * time.Millisecond
		_ = recomputeStockChecksum(req.OrderRef, d)
		s.log.WarnContext(ctx, "在庫の整合性チェックに時間がかかりました", "lab.fault", fault, "cpu_ms", d.Milliseconds())
	}

	tx, err := s.db.BeginTx(ctx, pgx.TxOptions{})
	if err != nil {
		http.Error(w, "db error", http.StatusInternalServerError)
		return
	}
	defer tx.Rollback(ctx)
	for _, it := range req.Items {
		var qty int
		if err := tx.QueryRow(ctx, "SELECT qty FROM stock WHERE sku = $1 FOR UPDATE", it.SKU).Scan(&qty); err != nil || qty < it.Qty {
			http.Error(w, "out of stock", http.StatusConflict)
			return
		}
		if _, err := tx.Exec(ctx, "UPDATE stock SET qty = qty - $1 WHERE sku = $2", it.Qty, it.SKU); err != nil {
			http.Error(w, "db error", http.StatusInternalServerError)
			return
		}
	}
	if err := tx.Commit(ctx); err != nil {
		http.Error(w, "db error", http.StatusInternalServerError)
		return
	}
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(http.StatusOK)
	_, _ = w.Write([]byte(`{"reserved":true}`))
}

func main() {
	ctx := context.Background()
	logger, shutdown, err := telemetry.Setup(ctx, "inventory")
	if err != nil {
		slog.Error("初期化に失敗しました", "err", err)
		os.Exit(1)
	}
	cfg, err := pgxpool.ParseConfig(os.Getenv("DATABASE_URL"))
	if err != nil {
		slog.Error("DATABASE_URL が不正です", "err", err)
		os.Exit(1)
	}
	cfg.ConnConfig.Tracer = otelpgx.NewTracer(otelpgx.WithAttributes(attribute.String("db.system", "postgresql")))
	cfg.MaxConns = 8
	db, err := pgxpool.NewWithConfig(ctx, cfg)
	if err != nil {
		slog.Error("DB に接続できません", "err", err)
		os.Exit(1)
	}
	s := &server{db: db, log: logger}

	mux := http.NewServeMux()
	mux.HandleFunc("POST /reserve", s.reserve)
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, _ *http.Request) { w.WriteHeader(http.StatusOK) })
	h := otelhttp.NewHandler(mux, "inventory", otelhttp.WithFilter(func(r *http.Request) bool { return r.URL.Path != "/healthz" }))
	telemetry.Serve(":8081", h, func(c context.Context) error { db.Close(); return shutdown(c) })
}
