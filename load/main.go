// load は order-api へ負荷をかけ、正解の記録（JSONL）を残す。
// traceparent を自分で作って送るので、各リクエストの trace_id を知っている。
//
// 環境変数: TARGET, RATE, DURATION, RUN_ID, FAULT_N_PLUS_ONE, FAULT_SLOW, FAULT_ERROR, OUT_DIR
package main

import (
	"bytes"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"log"
	mrand "math/rand/v2"
	"net/http"
	"os"
	"strconv"
	"sync"
	"time"
)

type record struct {
	TS         string  `json:"ts"`
	TraceID    string  `json:"trace_id"`
	Method     string  `json:"method"`
	Route      string  `json:"route"`
	Fault      string  `json:"fault"`
	Status     int     `json:"status"`
	DurationMS float64 `json:"duration_ms"`
}

func envF(k string, d float64) float64 {
	if v, err := strconv.ParseFloat(os.Getenv(k), 64); err == nil {
		return v
	}
	return d
}
func envS(k, d string) string {
	if v := os.Getenv(k); v != "" {
		return v
	}
	return d
}
func randHex(n int) string {
	b := make([]byte, n)
	_, _ = rand.Read(b)
	return hex.EncodeToString(b)
}

type gen struct {
	target string
	client *http.Client
	out    *json.Encoder
	mu     sync.Mutex
	ids    []int64
}

// do は 1 リクエストを送り、結果を記録する。成功した POST の order_id は返す。
func (g *gen) do(method, route, path, fault string, body []byte) {
	traceID := randHex(16)
	req, _ := http.NewRequest(method, g.target+path, bytes.NewReader(body))
	req.Header.Set("traceparent", "00-"+traceID+"-"+randHex(8)+"-01")
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	if fault != "" {
		req.Header.Set("X-Lab-Fault", fault)
	}
	start := time.Now()
	status := 0
	resp, err := g.client.Do(req)
	if err == nil {
		b, _ := io.ReadAll(resp.Body)
		_ = resp.Body.Close()
		status = resp.StatusCode
		if method == "POST" && status == http.StatusCreated {
			var r struct {
				OrderID int64 `json:"order_id"`
			}
			if json.Unmarshal(b, &r) == nil && r.OrderID > 0 {
				g.mu.Lock()
				g.ids = append(g.ids, r.OrderID)
				g.mu.Unlock()
			}
		}
	}
	rec := record{
		TS: start.UTC().Format(time.RFC3339Nano), TraceID: traceID, Method: method, Route: route,
		Fault: fault, Status: status, DurationMS: float64(time.Since(start).Microseconds()) / 1000,
	}
	g.mu.Lock()
	_ = g.out.Encode(rec)
	g.mu.Unlock()
}

func (g *gen) post(fault string) {
	n := 1 + mrand.IntN(4)
	items := make([]map[string]any, 0, n)
	for range n {
		items = append(items, map[string]any{"sku": fmt.Sprintf("SKU-%04d", 1+mrand.IntN(200)), "qty": 1 + mrand.IntN(3)})
	}
	b, _ := json.Marshal(map[string]any{"customer_id": fmt.Sprintf("c-%04d", mrand.IntN(1000)), "items": items})
	g.do("POST", "/orders", "/orders", fault, b)
}

func (g *gen) get(fault string) {
	g.mu.Lock()
	var id int64
	if len(g.ids) > 0 {
		id = g.ids[mrand.IntN(len(g.ids))]
	}
	g.mu.Unlock()
	if id == 0 {
		g.post("")
		return
	}
	g.do("GET", "/orders/{id}", "/orders/"+strconv.FormatInt(id, 10), fault, nil)
}

func main() {
	rate := envF("RATE", 20)
	dur, err := time.ParseDuration(envS("DURATION", "30s"))
	if err != nil {
		log.Fatal(err)
	}
	runID := envS("RUN_ID", "run-"+strconv.FormatInt(time.Now().Unix(), 10))
	pN, pS, pE := envF("FAULT_N_PLUS_ONE", 0.03), envF("FAULT_SLOW", 0.02), envF("FAULT_ERROR", 0.01)
	outDir := envS("OUT_DIR", "out")
	_ = os.MkdirAll(outDir, 0o755)
	f, err := os.Create(outDir + "/" + runID + ".jsonl")
	if err != nil {
		log.Fatal(err)
	}
	defer f.Close()

	g := &gen{target: envS("TARGET", "http://order-api:8080"), out: json.NewEncoder(f),
		client: &http.Client{Timeout: 20 * time.Second}}

	// 準備: 不具合なしの注文を作り、GET で引ける ID を用意する
	for range 20 {
		g.post("")
	}

	var wg sync.WaitGroup
	tick := time.NewTicker(time.Duration(float64(time.Second) / rate))
	defer tick.Stop()
	deadline := time.Now().Add(dur)
	n := 0
	for time.Now().Before(deadline) {
		<-tick.C
		n++
		// 不具合は確率で入れる。ただし短い実行でも 3 種類が揃うよう、最初の 3 件分は固定の番号で必ず入れる
		kind := "get"
		if mrand.Float64() < 0.3 {
			kind = "post"
		}
		fault := ""
		switch {
		case n == 10:
			kind, fault = "get", "n_plus_one"
		case n == 20:
			kind, fault = "post", "slow_inventory"
		case n == 30:
			kind, fault = "post", "inventory_error"
		case kind == "get" && mrand.Float64() < pN:
			fault = "n_plus_one"
		case kind == "post":
			r := mrand.Float64()
			if r < pS {
				fault = "slow_inventory"
			} else if r < pS+pE {
				fault = "inventory_error"
			}
		}
		wg.Add(1)
		go func() {
			defer wg.Done()
			if kind == "post" {
				g.post(fault)
			} else {
				g.get(fault)
			}
		}()
	}
	wg.Wait()
	fmt.Printf("負荷を終えました。run_id=%s 記録=%s/%s.jsonl\n", runID, outDir, runID)
}
