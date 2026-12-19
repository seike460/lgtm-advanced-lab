// order-api は注文の受付と参照を行う。不具合 n_plus_one をここで再現する。
package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"net/http"
	"os"
	"strconv"
	"time"

	"github.com/exaring/otelpgx"
	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/seike460/lgtm-advanced-lab/apps/telemetry"
	"go.opentelemetry.io/contrib/instrumentation/net/http/otelhttp"
	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/trace"
)

type item struct {
	SKU string `json:"sku"`
	Qty int    `json:"qty"`
}

type server struct {
	db           *pgxpool.Pool
	log          *slog.Logger
	inventoryURL string
	client       *http.Client
}

func (s *server) createOrder(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()
	span := trace.SpanFromContext(ctx)
	fault := r.Header.Get("X-Lab-Fault")
	span.SetAttributes(attribute.String("lab.fault", fault))

	var req struct {
		CustomerID string `json:"customer_id"`
		Items      []item `json:"items"`
	}
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil || req.CustomerID == "" || len(req.Items) == 0 {
		http.Error(w, "bad request", http.StatusBadRequest)
		return
	}

	// 在庫を引き当てる。不具合の指定はそのまま渡す
	body, _ := json.Marshal(map[string]any{"order_ref": req.CustomerID, "items": req.Items})
	ireq, _ := http.NewRequestWithContext(ctx, http.MethodPost, s.inventoryURL+"/reserve", bytes.NewReader(body))
	ireq.Header.Set("Content-Type", "application/json")
	if fault != "" {
		ireq.Header.Set("X-Lab-Fault", fault)
	}
	resp, err := s.client.Do(ireq)
	if err != nil {
		s.log.ErrorContext(ctx, "inventory を呼べません", "err", err.Error(), "lab.fault", fault)
		http.Error(w, "inventory unreachable", http.StatusBadGateway)
		return
	}
	_ = resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		s.log.ErrorContext(ctx, "inventory がエラーを返しました", "status", resp.StatusCode, "lab.fault", fault)
		http.Error(w, "inventory failed", http.StatusBadGateway)
		return
	}

	tx, err := s.db.BeginTx(ctx, pgx.TxOptions{})
	if err != nil {
		http.Error(w, "db error", http.StatusInternalServerError)
		return
	}
	defer tx.Rollback(ctx)
	var orderID int64
	if err := tx.QueryRow(ctx, "INSERT INTO orders (customer_id) VALUES ($1) RETURNING id", req.CustomerID).Scan(&orderID); err != nil {
		http.Error(w, "db error", http.StatusInternalServerError)
		return
	}
	span.SetAttributes(attribute.String("order_id", strconv.FormatInt(orderID, 10)))
	for _, it := range req.Items {
		if _, err := tx.Exec(ctx, "INSERT INTO order_items (order_id, sku, qty) VALUES ($1, $2, $3)", orderID, it.SKU, it.Qty); err != nil {
			http.Error(w, "db error", http.StatusInternalServerError)
			return
		}
	}
	if err := tx.Commit(ctx); err != nil {
		http.Error(w, "db error", http.StatusInternalServerError)
		return
	}
	s.log.InfoContext(ctx, "注文を受け付けました", "order_id", orderID, "items", len(req.Items), "lab.fault", fault)
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(http.StatusCreated)
	_ = json.NewEncoder(w).Encode(map[string]any{"order_id": orderID})
}

func (s *server) getOrder(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()
	span := trace.SpanFromContext(ctx)
	fault := r.Header.Get("X-Lab-Fault")
	id, err := strconv.ParseInt(r.PathValue("id"), 10, 64)
	if err != nil {
		http.Error(w, "bad id", http.StatusBadRequest)
		return
	}
	span.SetAttributes(attribute.String("order_id", strconv.FormatInt(id, 10)), attribute.String("lab.fault", fault))

	var items []item
	var customer string
	if fault == "n_plus_one" {
		// 不具合: 注文を 1 回、明細を 1 件ごとに 1 回引く
		if err := s.db.QueryRow(ctx, "SELECT customer_id FROM orders WHERE id = $1", id).Scan(&customer); err != nil {
			s.notFound(ctx, w, id, err)
			return
		}
		rows, err := s.db.Query(ctx, "SELECT id FROM order_items WHERE order_id = $1", id)
		if err != nil {
			http.Error(w, "db error", http.StatusInternalServerError)
			return
		}
		var itemIDs []int64
		for rows.Next() {
			var iid int64
			if err := rows.Scan(&iid); err != nil {
				rows.Close()
				http.Error(w, "db error", http.StatusInternalServerError)
				return
			}
			itemIDs = append(itemIDs, iid)
		}
		rows.Close()
		for _, iid := range itemIDs {
			var it item
			if err := s.db.QueryRow(ctx, "SELECT sku, qty FROM order_items WHERE id = $1", iid).Scan(&it.SKU, &it.Qty); err != nil {
				http.Error(w, "db error", http.StatusInternalServerError)
				return
			}
			items = append(items, it)
		}
	} else {
		// 通常: JOIN の 1 クエリ
		rows, err := s.db.Query(ctx,
			"SELECT o.customer_id, i.sku, i.qty FROM orders o JOIN order_items i ON i.order_id = o.id WHERE o.id = $1", id)
		if err != nil {
			http.Error(w, "db error", http.StatusInternalServerError)
			return
		}
		for rows.Next() {
			var it item
			if err := rows.Scan(&customer, &it.SKU, &it.Qty); err != nil {
				rows.Close()
				http.Error(w, "db error", http.StatusInternalServerError)
				return
			}
			items = append(items, it)
		}
		rows.Close()
		if len(items) == 0 {
			s.notFound(ctx, w, id, pgx.ErrNoRows)
			return
		}
	}
	s.log.InfoContext(ctx, "注文を返しました", "order_id", id, "items", len(items), "lab.fault", fault)
	w.Header().Set("Content-Type", "application/json")
	_ = json.NewEncoder(w).Encode(map[string]any{"order_id": id, "customer_id": customer, "items": items})
}

func (s *server) notFound(ctx context.Context, w http.ResponseWriter, id int64, err error) {
	if errors.Is(err, pgx.ErrNoRows) {
		http.Error(w, "not found", http.StatusNotFound)
		return
	}
	s.log.ErrorContext(ctx, "注文を引けません", "order_id", id, "err", err.Error())
	http.Error(w, "db error", http.StatusInternalServerError)
}

func main() {
	ctx := context.Background()
	logger, shutdown, err := telemetry.Setup(ctx, "order-api")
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
	cfg.MaxConns = 10
	db, err := pgxpool.NewWithConfig(ctx, cfg)
	if err != nil {
		slog.Error("DB に接続できません", "err", err)
		os.Exit(1)
	}
	inv := os.Getenv("INVENTORY_URL")
	if inv == "" {
		inv = "http://inventory:8081"
	}
	s := &server{db: db, log: logger, inventoryURL: inv,
		client: &http.Client{Transport: otelhttp.NewTransport(http.DefaultTransport), Timeout: 10 * time.Second}}

	mux := http.NewServeMux()
	mux.HandleFunc("POST /orders", s.createOrder)
	mux.HandleFunc("GET /orders/{id}", s.getOrder)
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, _ *http.Request) { fmt.Fprint(w, "ok") })
	h := otelhttp.NewHandler(mux, "order-api", otelhttp.WithFilter(func(r *http.Request) bool { return r.URL.Path != "/healthz" }))
	telemetry.Serve(":8080", h, func(c context.Context) error { db.Close(); return shutdown(c) })
}
